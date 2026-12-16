"""Generador de mapas (PNG estático y HTML interactivo) a partir del resultado de una consulta.

La consulta debe devolver ``cvegeo`` (de 5 dígitos para municipio o de 13 para AGEB) y una columna de valor.
Reglas fijas en el código, no a cargo del modelo: los NULL («dato protegido») van en gris con su propia
entrada de leyenda, y toda leyenda lleva la línea de fuentes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from shapely import wkt  # noqa: E402

from ..esquema import linea_fuentes  # noqa: E402
from .sql_seguro import EjecutorSeguro  # noqa: E402

GRIS = "#bdbdbd"
NIVEL_POR_LARGO = {5: "municipio", 13: "ageb"}


class MapaError(ValueError):
    pass


@dataclass
class MapaGenerado:
    ruta: Path
    n_poligonos: int
    n_sin_dato: int
    nivel: str
    aviso: str = ""


def _geodataframe(
    ej: EjecutorSeguro, claves: list[str], valores: dict[str, float | None], nivel: str
) -> gpd.GeoDataFrame:
    lista = ",".join(f"'{c}'" for c in claves)
    # ST_SimplifyPreserveTopology (~20 m en grados) mantiene el HTML por debajo de unos pocos MB
    r = ej.consultar(
        f"SELECT cvegeo, ST_AsText(ST_SimplifyPreserveTopology(geom_wgs84, 0.0002)) AS wkt FROM {nivel} "
        f"WHERE cvegeo IN ({lista}) AND geom IS NOT NULL",
        max_filas=20000,
    )
    gdf = gpd.GeoDataFrame(
        {"cvegeo": [f[0] for f in r.filas], "valor": [valores.get(f[0]) for f in r.filas]},
        geometry=[wkt.loads(f[1]) for f in r.filas],
        crs="EPSG:4326",
    )
    return gdf


def preparar(ej: EjecutorSeguro, sql: str) -> tuple[gpd.GeoDataFrame, str, str]:
    res = ej.consultar(sql, max_filas=20000)
    cols = [c.lower() for c in res.columnas]
    if "cvegeo" not in cols:
        raise MapaError("La consulta debe devolver una columna `cvegeo`.")
    i_clave = cols.index("cvegeo")
    otras = [i for i in range(len(cols)) if i != i_clave]
    i_val = next((i for i in otras if all(isinstance(f[i], (int, float)) or f[i] is None for f in res.filas)), None)
    if i_val is None:
        raise MapaError("La consulta debe devolver una columna numérica de valor además de `cvegeo`.")
    claves = [str(f[i_clave]) for f in res.filas]
    if not claves:
        raise MapaError("La consulta no devolvió filas.")
    largos = {len(c) for c in claves}
    if len(largos) != 1 or next(iter(largos)) not in NIVEL_POR_LARGO:
        raise MapaError("Los cvegeo deben ser todos de municipio (5 dígitos) o de AGEB (13 dígitos).")
    nivel = NIVEL_POR_LARGO[next(iter(largos))]
    valores = {str(f[i_clave]): (None if f[i_val] is None else float(f[i_val])) for f in res.filas}
    gdf = _geodataframe(ej, claves, valores, nivel)
    if gdf.empty:
        raise MapaError("Ninguna clave tiene polígono.")
    return gdf, nivel, res.columnas[i_val]


def _avisos(columna: str, gdf: gpd.GeoDataFrame) -> str:
    c = columna.lower()
    esconteo = not any(k in c for k in ("pct", "porcentaje", "tasa", "por_", "densidad", "prom", "indice", "razon"))
    if esconteo and gdf["valor"].dropna().gt(1).any():
        return (
            "El valor parece un conteo absoluto: las zonas grandes siempre salen más oscuras. "
            "Considera mapear una tasa (por ejemplo, por cada 10 mil habitantes)."
        )
    return ""


def hacer_mapa_png(
    ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, tablas: set[str] | None = None, clases: int = 5
) -> MapaGenerado:
    gdf, nivel, columna = preparar(ej, sql)
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 7.5), dpi=130)
    from matplotlib.patches import Patch

    sin = gdf[gdf["valor"].isna()]
    con = gdf[gdf["valor"].notna()].copy()
    handles, etiquetas = [], []
    if not sin.empty:
        sin.plot(ax=ax, color=GRIS, edgecolor="white", linewidth=0.2)
    if not con.empty:
        k = max(1, min(clases, con["valor"].nunique()))
        cortes = np.unique(np.quantile(con["valor"], np.linspace(0, 1, k + 1)))
        n_clases = max(1, len(cortes) - 1)
        colores = matplotlib.colormaps["YlGnBu"](np.linspace(0.2, 0.95, n_clases))
        con["clase"] = np.clip(np.searchsorted(cortes[1:-1], con["valor"], side="right"), 0, n_clases - 1)
        for i in range(n_clases):
            sub = con[con["clase"] == i]
            if not sub.empty:
                sub.plot(ax=ax, color=colores[i], edgecolor="white", linewidth=0.2)
            lo, hi = (cortes[i], cortes[i + 1]) if len(cortes) > 1 else (cortes[0], cortes[0])
            handles.append(Patch(facecolor=colores[i]))
            etiquetas.append(f"{lo:,.1f} a {hi:,.1f}")
    if not sin.empty:
        handles.append(Patch(facecolor=GRIS))
        etiquetas.append("Dato protegido o sin dato")
    ax.legend(
        handles,
        etiquetas,
        loc="center left",
        bbox_to_anchor=(1.0, 0.5),
        title=columna,
        fontsize=8,
        title_fontsize=9,
        frameon=False,
    )
    ax.set_axis_off()
    ax.set_title(titulo, fontsize=12, loc="left")
    fuente = linea_fuentes(tablas or {nivel})
    fig.text(0.01, 0.01, _ajustar(fuente, 120), fontsize=6.5, color="#444", va="bottom")
    fig.savefig(salida, bbox_inches="tight")
    plt.close(fig)
    return MapaGenerado(salida, len(gdf), len(sin), nivel, _avisos(columna, gdf))


def hacer_mapa_html(
    ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, tablas: set[str] | None = None
) -> MapaGenerado:
    import folium

    gdf, nivel, columna = preparar(ej, sql)
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    b = gdf.total_bounds
    m = folium.Map(location=[(b[1] + b[3]) / 2, (b[0] + b[2]) / 2], zoom_start=9, tiles="OpenStreetMap")
    con = gdf[gdf["valor"].notna()]
    if not con.empty:
        folium.Choropleth(
            geo_data=con.to_json(),
            data=con,
            columns=["cvegeo", "valor"],
            key_on="feature.properties.cvegeo",
            fill_color="YlGnBu",
            fill_opacity=0.8,
            line_opacity=0.3,
            legend_name=columna,
            nan_fill_color=GRIS,
        ).add_to(m)
    sin = gdf[gdf["valor"].isna()]
    if not sin.empty:
        folium.GeoJson(
            sin.to_json(),
            style_function=lambda _: {"fillColor": GRIS, "color": "white", "weight": 0.3, "fillOpacity": 0.8},
            tooltip="Dato protegido o sin dato",
        ).add_to(m)
    folium.GeoJson(
        gdf.to_json(),
        style_function=lambda _: {"fillOpacity": 0, "weight": 0},
        tooltip=folium.GeoJsonTooltip(fields=["cvegeo", "valor"]),
    ).add_to(m)
    fuente = linea_fuentes(tablas or {nivel})
    m.get_root().html.add_child(
        folium.Element(
            f'<div style="position:fixed;top:8px;left:50px;z-index:9999;background:white;padding:4px 8px;font:13px sans-serif">'
            f"<b>{titulo}</b></div>"
            f'<div style="position:fixed;bottom:4px;left:50px;z-index:9999;background:white;padding:2px 6px;font:10px sans-serif;max-width:80%">{fuente}</div>'
        )
    )
    m.save(str(salida))
    return MapaGenerado(salida, len(gdf), len(sin), nivel, _avisos(columna, gdf))


def hacer_mapa(ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, **kw) -> MapaGenerado:
    if str(salida).lower().endswith(".html"):
        return hacer_mapa_html(ej, sql, titulo, salida, kw.get("tablas"))
    return hacer_mapa_png(ej, sql, titulo, salida, **kw)


def _ajustar(texto: str, ancho: int) -> str:
    palabras, linea, out = texto.split(), "", []
    for p in palabras:
        if len(linea) + len(p) + 1 > ancho:
            out.append(linea)
            linea = p
        else:
            linea = f"{linea} {p}".strip()
    out.append(linea)
    return "\n".join(out)
