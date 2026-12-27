"""Generador de mapas (PNG estático y HTML interactivo) a partir del resultado de una consulta.

La consulta debe devolver ``cvegeo`` (de 5 dígitos para municipio o de 13 para AGEB), una fila por zona, y una
columna numérica de valor. Reglas fijas en el código, no a cargo del modelo:

* los NULL («dato protegido») van en gris con su propia entrada de leyenda;
* todo mapa lleva la línea de fuentes armada con las tablas y columnas que usó la consulta;
* el índice de marginación del CONAPO (más alto = MENOS marginación) se pinta al revés, para que el color más
  oscuro siempre sea «más marginación», y la leyenda lo dice;
* el título y los rótulos se escriben como texto, nunca como HTML ni como fórmulas.
"""

from __future__ import annotations

import html
import json
import math
import re
import secrets
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import patheffects  # noqa: E402
from matplotlib.colors import to_hex  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from shapely import wkt  # noqa: E402

from .. import catalogo  # noqa: E402
from ..esquema import MARGINACION_INVERTIDA, linea_fuentes  # noqa: E402
from .sql_seguro import EjecutorSeguro  # noqa: E402

GRIS = "#bdbdbd"
NIVEL_POR_LARGO = {5: "municipio", 13: "ageb"}
MAX_TITULO = 160
SIN_DATO = "Dato protegido o sin dato"
UNIDADES_DE_CONTEO = {"personas", "viviendas", "establecimientos"}
NOTA_INVERTIDA = "Más oscuro = MÁS marginación (índice más bajo)"
AVISO_INVERTIDA = (
    "Índice de marginación del CONAPO: un valor más alto significa MENOS marginación. Para que el mapa se lea solo, "
    "los colores van al revés: el más oscuro marca las zonas MÁS marginadas (índice más bajo); la leyenda lo dice."
)
AVISO_MARGINACION_SIN_NOMBRE = (
    "La consulta usa el índice de marginación del CONAPO con otro nombre de columna: recuerda que más alto = MENOS "
    "marginación. Para que el mapa lo rotule solo, llama a la columna `indice_marginacion` o usa `marginacion_severidad`."
)


class MapaError(ValueError):
    pass


@dataclass
class MapaGenerado:
    ruta: Path
    n_poligonos: int
    n_sin_dato: int
    nivel: str
    aviso: str = ""
    fuentes: str = ""


@dataclass
class _Datos:
    gdf: gpd.GeoDataFrame
    nivel: str
    columna: str
    tablas: set[str]
    columnas_sql: set[str] | None
    avisos: list[str] = field(default_factory=list)


def _numero(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def _a_float(v) -> float | None:
    if v is None:
        return None
    x = float(v)
    return x if math.isfinite(x) else None  # NaN e infinito no se pueden pintar: van como «sin dato»


def _geodataframe(ej: EjecutorSeguro, valores: dict[str, float | None], nivel: str) -> gpd.GeoDataFrame:
    columnas = {c for c, _ in ej.columnas_de(nivel)}
    nombre = "NOM_MUN" if "NOM_MUN" in columnas else "NULL"
    # se filtra por municipio (lista corta) y no por cada clave: con 4,465 AGEB el SQL no cabría
    if nivel == "municipio":
        donde = ""
    else:
        municipios = sorted({c[:5] for c in valores})
        donde = f" AND cvegeo_mun IN ({', '.join(repr(m) for m in municipios)})" if "cvegeo_mun" in columnas else ""
    # ST_SimplifyPreserveTopology (~20 m en grados) mantiene el HTML por debajo de unos pocos MB
    r = ej.consultar(
        f"SELECT cvegeo, {nombre} AS nombre, ST_AsText(ST_SimplifyPreserveTopology(geom_wgs84, 0.0002)) AS wkt "
        f"FROM {nivel} WHERE geom IS NOT NULL{donde}",
        max_filas=20000,
    )
    filas = [f for f in r.filas if f[0] in valores and f[2]]
    return gpd.GeoDataFrame(
        {
            "cvegeo": [f[0] for f in filas],
            "nombre": [f[1] or "" for f in filas],
            "valor": np.array([np.nan if valores[f[0]] is None else valores[f[0]] for f in filas], dtype=float),
        },
        geometry=[wkt.loads(f[2]) for f in filas],
        crs="EPSG:4326",
    )


def preparar(ej: EjecutorSeguro, sql: str) -> _Datos:
    res = ej.consultar(sql, max_filas=20000)
    cols = [c.lower() for c in res.columnas]
    if "cvegeo" not in cols:
        raise MapaError("La consulta debe devolver una columna `cvegeo`.")
    if not res.filas:
        raise MapaError("La consulta no devolvió filas.")
    i_clave = cols.index("cvegeo")
    otras = [i for i in range(len(cols)) if i != i_clave]
    i_val = next(
        (
            i
            for i in otras
            if all(_numero(f[i]) or f[i] is None for f in res.filas) and any(f[i] is not None for f in res.filas)
        ),
        None,
    )
    if i_val is None:
        raise MapaError(
            "La consulta debe devolver, además de `cvegeo`, una columna numérica con al menos un valor (no texto ni solo NULL)."
        )
    claves = [str(f[i_clave]) for f in res.filas]
    largos = {len(c) for c in claves}
    if len(largos) != 1 or next(iter(largos)) not in NIVEL_POR_LARGO:
        raise MapaError("Los cvegeo deben ser todos de municipio (5 dígitos) o de AGEB (13 dígitos).")
    if len(set(claves)) != len(claves):
        repetida = next(c for c in claves if claves.count(c) > 1)
        raise MapaError(
            f"La consulta devuelve varias filas para el mismo cvegeo (por ejemplo {repetida}): el mapa necesita una "
            "fila por zona. Agrupa con GROUP BY cvegeo."
        )
    nivel = NIVEL_POR_LARGO[next(iter(largos))]
    valores = {str(f[i_clave]): _a_float(f[i_val]) for f in res.filas}
    gdf = _geodataframe(ej, valores, nivel)
    if gdf.empty:
        raise MapaError("Ninguna clave tiene polígono.")
    datos = _Datos(gdf, nivel, res.columnas[i_val], set(res.tablas), res.columnas_sql)
    if res.truncado:
        datos.avisos.append("La consulta devolvió más de 20,000 filas: el mapa solo usa las primeras 20,000.")
    faltan = len(valores) - len(gdf)
    if faltan:
        datos.avisos.append(f"{faltan:,} de {len(valores):,} claves no tienen polígono y no aparecen en el mapa.")
    return datos


def _invertida(datos: _Datos) -> bool:
    return datos.columna.lower() in MARGINACION_INVERTIDA


def _rotulo(columna: str) -> str:
    """Nombre legible para la leyenda: el del catálogo, con su unidad, si la columna es una métrica."""
    m = catalogo.metrica(columna)
    if not m:
        return columna
    unidad = m.get("unidad", "")
    return f"{m['nombre']} ({unidad})" if unidad and unidad.lower() not in m["nombre"].lower() else m["nombre"]


def _avisos(datos: _Datos) -> str:
    avisos = list(datos.avisos)
    c = datos.columna.lower()
    m = catalogo.metrica(c)
    if m:
        es_conteo = m.get("unidad") in UNIDADES_DE_CONTEO
    else:
        no_es = ("pct", "porcentaje", "tasa", "por_", "densidad", "prom", "indice", "razon", "area", "km2", "grado")
        no_es += ("superficie", "rel_", "gra", "im_", "imn_", "marginacion")
        es_conteo = not any(k in c for k in no_es)
    if es_conteo and datos.gdf["valor"].dropna().gt(1).any():
        avisos.append(
            "El valor parece un conteo absoluto: las zonas grandes siempre salen más oscuras. "
            "Considera mapear una tasa (por ejemplo, por cada 10 mil habitantes)."
        )
    if _invertida(datos):
        avisos.append(AVISO_INVERTIDA)
    elif c != "marginacion_severidad" and (datos.columnas_sql or set()) & MARGINACION_INVERTIDA:
        avisos.append(AVISO_MARGINACION_SIN_NOMBRE)
    return " ".join(avisos)


def _fuentes(datos: _Datos, tablas: set[str] | None) -> str:
    if tablas:
        return linea_fuentes(tablas, None, con_poligonos=True)
    return linea_fuentes(datos.tablas or {datos.nivel}, datos.columnas_sql, con_poligonos=True)


def _fmt(x: float, enteros: bool) -> str:
    return f"{x:,.0f}" if enteros else f"{x:,.1f}"


def _clasificar(datos: _Datos, clases: int = 5) -> tuple[list[str], list[str], np.ndarray]:
    """Clases por cuantiles. Devuelve (colores, etiquetas, clase de cada fila; -1 = sin dato)."""
    valores = datos.gdf["valor"].to_numpy(dtype=float)
    hay = ~np.isnan(valores)
    clase = np.full(len(valores), -1, dtype=int)
    if not hay.any():
        return [], [], clase
    con = valores[hay]
    k = max(1, min(clases, len(np.unique(con))))
    cortes = np.unique(np.quantile(con, np.linspace(0, 1, k + 1)))
    n = max(1, len(cortes) - 1)
    clase[hay] = np.clip(np.searchsorted(cortes[1:-1], con, side="right"), 0, n - 1)
    tonos = np.linspace(0.2, 0.95, n)
    if _invertida(datos):
        tonos = tonos[::-1]  # índice bajo = más marginación = más oscuro
    colores = [to_hex(c) for c in matplotlib.colormaps["YlGnBu"](tonos)]
    enteros = bool(np.all(con == np.round(con))) and float(np.max(np.abs(con))) >= 10
    etiquetas = []
    for i in range(n):
        lo, hi = (cortes[i], cortes[i + 1]) if len(cortes) > 1 else (cortes[0], cortes[0])
        etiquetas.append(_fmt(lo, enteros) if lo == hi else f"{_fmt(lo, enteros)} a {_fmt(hi, enteros)}")
    return colores, etiquetas, clase


def _plano(texto: str) -> str:
    """Texto literal para matplotlib: sin fórmulas (``$``) ni saltos raros."""
    return " ".join(str(texto).split()).replace("$", r"\$")


def _sin_llaves(texto_html: str) -> str:
    """Texto HTML sin llaves literales. folium también evalúa como plantilla los datos del GeoJSON (los nombres de
    los municipios): con las llaves escritas como entidades HTML se ven igual y no hay nada que evaluar."""
    return texto_html.replace("{", "&#123;").replace("}", "&#125;")


def _titulo(titulo: str) -> str:
    return " ".join(str(titulo or "").split())[:MAX_TITULO] or "Mapa"


def _destacados(datos: _Datos, n: int = 5) -> list[tuple[str, float, object]]:
    """Los ``n`` municipios del extremo oscuro del mapa: (nombre, valor, punto). Vacío en mapas por AGEB."""
    if datos.nivel != "municipio":
        return []
    con = datos.gdf[datos.gdf["valor"].notna()]
    if len(con) < 2:
        return []
    orden = con.sort_values("valor", ascending=_invertida(datos)).head(n)
    return [(f.nombre or f.cvegeo, f.valor, f.geometry.representative_point()) for f in orden.itertuples()]


def hacer_mapa_png(
    ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, tablas: set[str] | None = None, clases: int = 5
) -> MapaGenerado:
    datos = preparar(ej, sql)
    gdf = datos.gdf
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    colores, etiquetas, clase = _clasificar(datos, clases)
    fig, ax = plt.subplots(figsize=(8.6, 7.5), dpi=130)
    sin = gdf[clase == -1]
    handles, textos = [], []
    if not sin.empty:
        sin.plot(ax=ax, color=GRIS, edgecolor="white", linewidth=0.2)
    for i, color in enumerate(colores):
        sub = gdf[clase == i]
        if not sub.empty:
            sub.plot(ax=ax, color=color, edgecolor="white", linewidth=0.2)
        handles.append(Patch(facecolor=color, edgecolor="#888", linewidth=0.3))
        textos.append(_plano(etiquetas[i]))
    if not sin.empty:
        handles.append(Patch(facecolor=GRIS, edgecolor="#888", linewidth=0.3))
        textos.append(SIN_DATO)
    rotulo = _ajustar(_plano(_rotulo(datos.columna)), 30)
    if _invertida(datos):
        rotulo += "\n" + _ajustar(NOTA_INVERTIDA, 30)
    leyenda = ax.legend(
        handles,
        textos,
        loc="upper left",
        bbox_to_anchor=(1.0, 1.0),
        title=rotulo,
        fontsize=8,
        title_fontsize=8.5,
        frameon=False,
        alignment="left",
    )
    extras = [leyenda]  # lo que queda fuera de los ejes: hay que decírselo a savefig para que no lo recorte
    destacados = _destacados(datos)
    if destacados:
        halo = [patheffects.withStroke(linewidth=2.2, foreground="white")]
        lineas = ["Más marginados" if _invertida(datos) else "Valores más altos"]
        enteros = all(float(v).is_integer() for _, v, _ in destacados) and max(abs(v) for _, v, _ in destacados) >= 10
        for i, (nombre, valor, punto) in enumerate(destacados, start=1):
            ax.annotate(
                str(i), (punto.x, punto.y), ha="center", va="center", fontsize=7.5, fontweight="bold", path_effects=halo
            )
            lineas.append(f"{i}. {_plano(nombre)}: {_fmt(valor, enteros)}")
        extras.append(
            ax.text(
                1.02,
                0.02,
                "\n".join(_ajustar(linea, 34) for linea in lineas),
                transform=ax.transAxes,
                fontsize=7.5,
                va="bottom",
                ha="left",
                linespacing=1.35,
            )
        )
    ax.set_axis_off()
    ax.set_title(_ajustar(_plano(_titulo(titulo)), 78), fontsize=12, loc="left")
    fuente = _fuentes(datos, tablas)
    extras.append(fig.text(0.01, 0.01, _ajustar(_plano(fuente), 135), fontsize=6.5, color="#444", va="bottom"))
    fig.savefig(salida, bbox_inches="tight", bbox_extra_artists=extras)
    plt.close(fig)
    return MapaGenerado(salida, len(gdf), len(sin), datos.nivel, _avisos(datos), fuente)


_ESTILO_HTML = """
<style>
  .pac-titulo, .pac-panel { position: fixed; z-index: 9999; background: rgba(255,255,255,.94); color: #1b1b1b;
    font: 13px/1.35 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; border-radius: 6px;
    box-shadow: 0 1px 4px rgba(0,0,0,.3); box-sizing: border-box; }
  .pac-titulo { top: 10px; left: 54px; max-width: min(560px, calc(100vw - 64px)); padding: 6px 10px; margin: 0;
    font-size: 15px; font-weight: 600; overflow-wrap: anywhere; }
  .pac-panel { right: 10px; bottom: 26px; width: min(290px, calc(100vw - 20px)); padding: 8px 10px;
    max-height: 60vh; overflow: auto; }
  .pac-panel summary { font-weight: 600; cursor: pointer; overflow-wrap: anywhere; }
  .pac-panel ul { list-style: none; margin: 6px 0 0; padding: 0; }
  .pac-panel li { display: flex; align-items: center; gap: 8px; margin: 2px 0; font-variant-numeric: tabular-nums; }
  .pac-panel i { flex: none; width: 18px; height: 12px; border: 1px solid rgba(0,0,0,.35); }
  .pac-nota { margin: 6px 0 0; font-weight: 600; }
  .pac-fuente { margin: 8px 0 0; padding-top: 6px; border-top: 1px solid #ddd; font-size: 10.5px; color: #444;
    overflow-wrap: anywhere; }
  .leaflet-tooltip { white-space: normal !important; width: max-content; max-width: min(340px, 70vw); }
  .leaflet-tooltip th { padding-right: 8px; text-align: left; vertical-align: top; font-weight: 600; }
  .leaflet-tooltip td { vertical-align: top; overflow-wrap: anywhere; }
  @media (max-width: 480px) {
    .pac-titulo { font-size: 13.5px; }
    .pac-panel { left: 10px; right: 10px; width: auto; max-height: 42vh; font-size: 12px; }
    .pac-panel ul { display: flex; flex-wrap: wrap; gap: 2px 14px; }
    .leaflet-tooltip { max-width: 44vw; font-size: 12px; }
    .leaflet-tooltip th, .leaflet-tooltip td { display: block; padding: 0; }
    .leaflet-tooltip td { margin-bottom: 4px; }
  }
</style>
"""


def hacer_mapa_html(
    ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, tablas: set[str] | None = None, clases: int = 5
) -> MapaGenerado:
    import folium

    datos = preparar(ej, sql)
    gdf = datos.gdf.copy()
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    colores, etiquetas, clase = _clasificar(datos, clases)
    esc = html.escape  # todo texto que llega de fuera (título, alias de columna, nombres) va escapado
    titulo_txt, rotulo = _titulo(titulo), _rotulo(datos.columna)
    con = gdf["valor"].dropna()
    enteros = bool(len(con)) and bool((con == con.round()).all()) and float(con.abs().max()) >= 10
    gdf["color"] = [GRIS if c == -1 else colores[c] for c in clase]
    gdf["valor_txt"] = [SIN_DATO if np.isnan(v) else _fmt(v, enteros) for v in gdf["valor"]]
    gdf["lugar"] = [_sin_llaves(esc(n)) if n else "" for n in gdf["nombre"]]
    b = gdf.total_bounds
    m = folium.Map(location=[(b[1] + b[3]) / 2, (b[0] + b[2]) / 2], zoom_start=9, tiles="OpenStreetMap")
    # El texto que llega de fuera (título, alias de columna, fuentes) NO se le da a folium: folium compila lo que
    # recibe como plantilla Jinja2 (los `Element` y también los alias del tooltip) y `html.escape` no toca las
    # llaves, así que `{{ ... }}` se evaluaría en este proceso. A folium solo se le dan marcas fijas y el texto se
    # pone después, sobre el archivo ya guardado.
    marca = f"PACMARCA{secrets.token_hex(12)}"
    cabeza, cuerpo, m_rotulo = f"<!--{marca}A-->", f"<!--{marca}B-->", f"{marca}R"
    campos = ["lugar", "cvegeo", "valor_txt"] if gdf["lugar"].any() else ["cvegeo", "valor_txt"]
    alias = {"lugar": "Municipio", "cvegeo": "Clave (cvegeo)", "valor_txt": m_rotulo}
    folium.GeoJson(
        gdf[["cvegeo", "lugar", "valor_txt", "color", "geometry"]].to_json(),
        style_function=lambda f: {
            "fillColor": f["properties"]["color"],
            "color": "white",
            "weight": 0.4,
            "fillOpacity": 0.82,
        },
        highlight_function=lambda _: {"weight": 2, "color": "#222"},
        tooltip=folium.GeoJsonTooltip(fields=campos, aliases=[alias[c] for c in campos], sticky=True),
    ).add_to(m)
    m.fit_bounds([[b[1], b[0]], [b[3], b[2]]])
    fuente = _fuentes(datos, tablas)
    filas = "".join(f'<li><i style="background:{c}"></i>{esc(e)}</li>' for c, e in zip(colores, etiquetas, strict=True))
    if (clase == -1).any():
        filas += f'<li><i style="background:{GRIS}"></i>{SIN_DATO}</li>'
    nota = f'<p class="pac-nota">{esc(NOTA_INVERTIDA)}</p>' if _invertida(datos) else ""
    piezas = {
        cabeza: f"<title>{esc(titulo_txt)}</title>",
        cuerpo: (
            f'{_ESTILO_HTML}<h1 class="pac-titulo">{esc(titulo_txt)}</h1>'
            f'<details class="pac-panel" open><summary>{esc(rotulo)}</summary><ul>{filas}</ul>{nota}'
            f'<p class="pac-fuente">{esc(fuente)}</p></details>'
        ),
        # el alias vive dentro de un texto de JavaScript que luego se escribe como HTML: se escapa para los dos
        m_rotulo: json.dumps(esc(rotulo), ensure_ascii=True)[1:-1],
    }
    m.get_root().header.add_child(folium.Element(cabeza))
    m.get_root().html.add_child(folium.Element(cuerpo))
    m.save(str(salida))
    texto = salida.read_text(encoding="utf-8").replace("<html>", '<html lang="es">', 1)
    # una sola pasada: lo que se inserta no se vuelve a examinar
    texto = re.sub("|".join(re.escape(k) for k in piezas), lambda c: piezas[c.group(0)], texto)
    salida.write_text(texto, encoding="utf-8")
    return MapaGenerado(salida, len(gdf), int((clase == -1).sum()), datos.nivel, _avisos(datos), fuente)


_CERROJO_DIBUJO = threading.Lock()  # pyplot guarda estado global: dos mapas a la vez en hilos distintos se pisan


def hacer_mapa(ej: EjecutorSeguro, sql: str, titulo: str, salida: str | Path, **kw) -> MapaGenerado:
    """Mapa PNG (por omisión) o HTML (si ``salida`` termina en ``.html``). Si ``salida`` es una carpeta, escribe
    ``mapa.png`` dentro. Un fallo al escribir el archivo es un ``MapaError`` con el motivo, no un traceback."""
    texto = str(salida)
    ruta = Path(salida)
    if texto.endswith(("/", "\\")) or ruta.is_dir():
        ruta = ruta / "mapa.png"
    with _CERROJO_DIBUJO:
        try:
            if ruta.suffix.lower() == ".html":
                return hacer_mapa_html(ej, sql, titulo, ruta, **kw)
            return hacer_mapa_png(ej, sql, titulo, ruta, **kw)
        except OSError as e:
            raise MapaError(f"No se pudo escribir el mapa en {ruta}: {e.strerror or e}") from e
        finally:
            plt.close("all")


def _ajustar(texto: str, ancho: int) -> str:
    palabras, linea, out = texto.split(), "", []
    for p in palabras:
        if linea and len(linea) + len(p) + 1 > ancho:
            out.append(linea)
            linea = p
        else:
            linea = f"{linea} {p}".strip()
    out.append(linea)
    return "\n".join(out)
