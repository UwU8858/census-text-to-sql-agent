"""buscar_lugar y describir_tabla: herramientas de consulta para el agente."""

from __future__ import annotations

from ..catalogo import normalizar
from ..esquema import TABLAS_VISIBLES
from .sql_seguro import EjecutorSeguro

ALIAS = {
    "neza": "nezahualcoyotl",
    "ciudad nezahualcoyotl": "nezahualcoyotl",
    "ecatepec": "ecatepec de morelos",
    "naucalpan": "naucalpan de juarez",
    "tlalnepantla": "tlalnepantla de baz",
    "cuautitlan izcalli": "cuautitlan izcalli",
    "chalco": "chalco",
    "texcoco": "texcoco",
    "atizapan": "atizapan de zaragoza",
    "huixquilucan": "huixquilucan",
    "coacalco": "coacalco de berriozabal",
    "valle de chalco": "valle de chalco solidaridad",
    "tecamac": "tecamac",
    "ixtapaluca": "ixtapaluca",
    "zumpango": "zumpango",
    "toluca de lerdo": "toluca",
}


def buscar_lugar(ej: EjecutorSeguro, nombre: str, nivel: str = "municipio", n: int = 8) -> dict:
    """Resuelve un nombre a ``cvegeo``. Tolera acentos y alias, y avisa si hay ambigüedad."""
    if nivel not in ("municipio", "localidad"):
        return {"error": "nivel debe ser 'municipio' o 'localidad'"}
    columna = "NOM_MUN" if nivel == "municipio" else "NOM_LOC"
    objetivo = normalizar(nombre)
    objetivo = ALIAS.get(objetivo, objetivo)
    filas = ej.consultar(
        f"SELECT cvegeo, {columna} AS nombre, POBTOT FROM {nivel} ORDER BY POBTOT DESC NULLS LAST", max_filas=10000
    ).filas
    exactos, parciales = [], []
    for cve, nom, pob in filas:
        nn = normalizar(nom)
        if nn == objetivo:
            exactos.append((cve, nom, pob))
        elif objetivo and (objetivo in nn or nn in objetivo):
            parciales.append((cve, nom, pob))
    candidatos = (exactos or parciales)[:n]
    res: dict = {"candidatos": [{"cvegeo": c, "nombre": nm, "poblacion": p} for c, nm, p in candidatos]}
    if len(candidatos) > 1:
        res["aviso"] = "Hay más de un candidato; confirma cuál o dilo en la respuesta."
    if nivel == "localidad" and not candidatos:
        res["aviso"] = "Sin coincidencias de localidad; prueba con nivel 'municipio'."
    if nivel == "municipio" and objetivo == "toluca":
        res["aviso"] = "«Toluca» también es una localidad (Toluca de Lerdo); sin más contexto se usa el municipio."
    return res


def describir_tabla(ej: EjecutorSeguro, tabla: str, n_filas: int = 3) -> dict:
    tabla = tabla.lower()
    if tabla not in TABLAS_VISIBLES:
        return {"error": f"Tabla desconocida. Disponibles: {', '.join(TABLAS_VISIBLES)}"}
    cols = ej.con.sql(f"DESCRIBE {tabla}").fetchall()
    base = [c for c in cols if "GEOMETRY" not in str(c[1])]
    descripcion = [{"columna": c[0], "tipo": "GEOMETRY" if "GEOMETRY" in str(c[1]) else str(c[1])} for c in cols]
    # no se devuelven las 290 columnas de ejemplo: las 12 primeras no geométricas
    muestra_cols = ", ".join(f'"{c[0]}"' for c in base[:12])
    r = ej.consultar(f"SELECT {muestra_cols} FROM {tabla} LIMIT {n_filas}")
    return {
        "tabla": tabla,
        "descripcion": TABLAS_VISIBLES[tabla],
        "n_columnas": len(cols),
        "columnas": descripcion,
        "ejemplo": r.como_dicts(),
    }
