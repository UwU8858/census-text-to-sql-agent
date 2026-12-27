"""Esquema público: tablas que el agente puede consultar y sus fuentes por código."""

TABLAS_VISIBLES = {
    "entidad": "Estado de México: total estatal y polígono.",
    "municipio": "1 fila por municipio: censo 2020 (ITER) + marginación CONAPO + polígono. Clave cvegeo (5).",
    "municipio_vecino": "Pares (cvegeo, cvegeo_vecino) de municipios que colindan (ST_Intersects).",
    "localidad": "Localidades urbanas y rurales (ITER). Clave cvegeo (9). Las filas con agrupada = true («Localidades de una/dos viviendas») son agregados, no lugares: filtra con NOT agrupada.",
    "ageb": "AGEB urbanas (4,465): censo + marginación urbana CONAPO + polígono. Clave cvegeo (13).",
    "manzana": "Manzanas urbanas (sin polígono). Clave cvegeo (16).",
    "denue_conteo": "Conteo de establecimientos por municipio, AGEB, actividad SCIAN y estrato (sin datos de negocios).",
    "scian": "Catálogo de actividades económicas (SCIAN).",
    "municipio_metricas": "Vista limpia: una columna por métrica del catálogo, por municipio.",
    "localidad_metricas": "Vista limpia: una columna por métrica del catálogo, por localidad (trae cvegeo_mun y agrupada; filtra con NOT agrupada).",
    "ageb_metricas": "Vista limpia: una columna por métrica del catálogo, por AGEB urbana (trae cvegeo_mun).",
    "manzana_metricas": "Vista limpia: una columna por métrica del catálogo, por manzana (trae cvegeo_mun).",
}
TABLAS_AUXILIARES = {"denue_edicion"}

CENSO_ITER = "INEGI, Censo de Población y Vivienda 2020 (ITER)"
CENSO_AGEB = "INEGI, Censo de Población y Vivienda 2020 (resultados por AGEB y manzana urbana)"
CONAPO_MUN = "CONAPO, Índice de marginación 2020 (CC BY 4.0)"
CONAPO_AGEB = "CONAPO, Índice de marginación urbana 2020 (CC BY 4.0)"
MARCO = "INEGI, Marco Geoestadístico, Censo 2020"
DENUE = "INEGI, DENUE 11/2026 (conteos agregados)"

FUENTES_POR_TABLA = {
    "entidad": [CENSO_ITER, MARCO],
    "municipio": [CENSO_ITER, CONAPO_MUN, MARCO],
    "municipio_vecino": [MARCO],
    "localidad": [CENSO_ITER],
    "ageb": [CENSO_AGEB, CONAPO_AGEB, MARCO],
    "manzana": [CENSO_AGEB],
    "denue_conteo": [DENUE],
    "scian": [DENUE],
}
for _n in ("municipio", "localidad", "ageb", "manzana"):
    FUENTES_POR_TABLA[f"{_n}_metricas"] = FUENTES_POR_TABLA[_n]
FUENTES_POR_TABLA["municipio_metricas"] = FUENTES_POR_TABLA["municipio"] + [DENUE]
FUENTES_POR_TABLA["ageb_metricas"] = FUENTES_POR_TABLA["ageb"] + [DENUE]

# Columnas (en minúsculas) que vienen de cada fuente secundaria. Si la consulta dice qué columnas usó, una fuente
# secundaria solo se cita cuando alguna de las suyas aparece; el censo (fuente base de la tabla) se cita siempre.
_COLUMNAS_CONAPO = {
    "im_2020", "gm_2020", "imn_2020", "analf", "sbasc", "ovsde", "ovsee", "ovsae", "ovpt", "vhac", "pl_5000",
    "po2sm", "p6a14nae", "psdss", "ovsref", "ovsint", "ovscel", "ovhac", "indice_marginacion",
    "marginacion_severidad", "grado_marginacion", "indice_marginacion_normalizado",
}  # fmt: skip
# Columnas donde un valor más alto significa MENOS marginación (CONAPO 2020, método DP2).
MARGINACION_INVERTIDA = {"im_2020", "imn_2020", "indice_marginacion", "indice_marginacion_normalizado"}
_COLUMNAS_MARCO = {"geom", "geom_wgs84", "area_km2", "capa_geometria", "densidad_hab_km2"}
_TABLAS_CON_FUENTE_SECUNDARIA = {"municipio", "ageb", "municipio_metricas", "ageb_metricas", "entidad"}


def _columnas_denue() -> set[str]:
    from .catalogo import DENUE_CATEGORIAS

    return {k for k in DENUE_CATEGORIAS} | {f"{k}_por_10k" for k in DENUE_CATEGORIAS}


def linea_fuentes(tablas: set[str] | list[str], columnas: set[str] | None = None, con_poligonos: bool = False) -> str:
    """Arma la línea de fuentes a partir de las tablas usadas (nunca la escribe el modelo).

    ``columnas``: las columnas que nombra la consulta, en minúsculas (``"*"`` si pide todas). Con ellas no se
    cita de más: el CONAPO, el DENUE y el Marco Geoestadístico solo aparecen si se usó alguna columna suya.
    Sin ``columnas`` se citan todas las fuentes de cada tabla. ``con_poligonos`` fuerza el Marco (mapas).

    La línea dice de dónde vienen las tablas leídas; no certifica cada número que el SQL calcule o escriba.
    """
    cols = None if columnas is None or "*" in columnas else {c.lower() for c in columnas}
    secundarias = {DENUE: _columnas_denue(), CONAPO_MUN: _COLUMNAS_CONAPO, CONAPO_AGEB: _COLUMNAS_CONAPO}
    fuentes: list[str] = []
    for t in sorted(set(tablas)):
        for f in FUENTES_POR_TABLA.get(t, []):
            if cols is not None and t in _TABLAS_CON_FUENTE_SECUNDARIA:
                if f in secundarias and not (cols & secundarias[f]):
                    continue
                if f == MARCO and not (con_poligonos or cols & _COLUMNAS_MARCO):
                    continue
            if f not in fuentes:
                fuentes.append(f)
    if con_poligonos and fuentes and MARCO not in fuentes:
        fuentes.append(MARCO)
    if not fuentes:
        return ""
    return "Fuente: " + "; ".join(fuentes) + ". Cálculos propios; no los hizo ni los avala el INEGI ni el CONAPO."
