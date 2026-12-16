"""Esquema público: tablas que el agente puede consultar y sus fuentes por código."""

TABLAS_VISIBLES = {
    "entidad": "Estado de México: total estatal y polígono.",
    "municipio": "1 fila por municipio: censo 2020 (ITER) + marginación CONAPO + polígono. Clave cvegeo (5).",
    "municipio_vecino": "Pares (cvegeo, cvegeo_vecino) de municipios que colindan (ST_Intersects).",
    "localidad": "Localidades urbanas y rurales (ITER). Clave cvegeo (9). agrupada = localidades de 1 o 2 viviendas.",
    "ageb": "AGEB urbanas (4,465): censo + marginación urbana CONAPO + polígono. Clave cvegeo (13).",
    "manzana": "Manzanas urbanas (sin polígono). Clave cvegeo (16).",
    "denue_conteo": "Conteo de establecimientos por municipio, AGEB, actividad SCIAN y estrato (sin datos de negocios).",
    "scian": "Catálogo de actividades económicas (SCIAN).",
    "municipio_metricas": "Vista limpia: una columna por métrica del catálogo, por municipio.",
    "localidad_metricas": "Vista limpia: una columna por métrica del catálogo, por localidad.",
    "ageb_metricas": "Vista limpia: una columna por métrica del catálogo, por AGEB urbana.",
    "manzana_metricas": "Vista limpia: una columna por métrica del catálogo, por manzana.",
}
TABLAS_AUXILIARES = {"denue_edicion"}

FUENTES_POR_TABLA = {
    "entidad": ["INEGI, Censo de Población y Vivienda 2020 (ITER)", "INEGI, Marco Geoestadístico, Censo 2020"],
    "municipio": [
        "INEGI, Censo de Población y Vivienda 2020 (ITER)",
        "CONAPO, Índice de marginación 2020",
        "INEGI, Marco Geoestadístico, Censo 2020",
    ],
    "municipio_vecino": ["INEGI, Marco Geoestadístico, Censo 2020"],
    "localidad": ["INEGI, Censo de Población y Vivienda 2020 (ITER)"],
    "ageb": [
        "INEGI, Censo de Población y Vivienda 2020 (resultados por AGEB y manzana urbana)",
        "CONAPO, Índice de marginación urbana 2020",
        "INEGI, Marco Geoestadístico, Censo 2020",
    ],
    "manzana": ["INEGI, Censo de Población y Vivienda 2020 (resultados por AGEB y manzana urbana)"],
    "denue_conteo": ["INEGI, DENUE (conteos agregados)"],
    "scian": ["INEGI, DENUE"],
}
for _n in ("municipio", "localidad", "ageb", "manzana"):
    FUENTES_POR_TABLA[f"{_n}_metricas"] = FUENTES_POR_TABLA[_n]
FUENTES_POR_TABLA["municipio_metricas"] = FUENTES_POR_TABLA["municipio"] + ["INEGI, DENUE (conteos agregados)"]
FUENTES_POR_TABLA["ageb_metricas"] = FUENTES_POR_TABLA["ageb"] + ["INEGI, DENUE (conteos agregados)"]


def linea_fuentes(tablas: set[str] | list[str]) -> str:
    """Arma la línea de fuentes a partir de las tablas usadas (nunca la escribe el modelo)."""
    fuentes: list[str] = []
    for t in sorted(set(tablas)):
        for f in FUENTES_POR_TABLA.get(t, []):
            if f not in fuentes:
                fuentes.append(f)
    if not fuentes:
        return ""
    return "Fuente: " + "; ".join(fuentes) + ". Cálculos propios; no los hizo ni los avala el INEGI ni el CONAPO."
