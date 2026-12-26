"""buscar_lugar y describir_tabla: herramientas de consulta para el agente."""

from __future__ import annotations

import difflib

from ..catalogo import normalizar
from ..esquema import TABLAS_VISIBLES
from .sql_seguro import EjecutorSeguro

# Apodo -> nombre oficial (ya normalizado). Solo apodos que NO son el nombre oficial de otro municipio:
# «Atizapán» es el municipio 15012 y no puede ser apodo de Atizapán de Zaragoza (15013).
ALIAS = {
    "neza": "nezahualcoyotl",
    "ciudad neza": "nezahualcoyotl",
    "ciudad nezahualcoyotl": "nezahualcoyotl",
    "ecatepec": "ecatepec de morelos",
    "naucalpan": "naucalpan de juarez",
    "tlalnepantla": "tlalnepantla de baz",
    "coacalco": "coacalco de berriozabal",
    "valle de chalco": "valle de chalco solidaridad",
    "izcalli": "cuautitlan izcalli",
    "toluca de lerdo": "toluca",
}
ALIAS_LOCALIDAD = {
    "neza": "ciudad nezahualcoyotl",
    "ciudad neza": "ciudad nezahualcoyotl",
    "nezahualcoyotl": "ciudad nezahualcoyotl",
}
ABREVIATURAS = {"cd": "ciudad", "sn": "san", "sta": "santa", "sto": "santo", "mpio": "municipio"}
PREFIJOS = (
    "el municipio de",
    "municipio de",
    "la localidad de",
    "localidad de",
    "el pueblo de",
    "pueblo de",
    "ayuntamiento de",
)
SUFIJOS = ("estado de mexico", "edo de mexico", "edo mexico", "edo mex", "edomex", "mexico", "mex")
VACIAS = {"de", "del", "la", "las", "los", "el", "y", "a", "en", "al"}
MAX_NOMBRE = 120


def limpiar_nombre(nombre: str) -> str:
    """Normaliza y quita lo que la gente agrega alrededor del nombre («municipio de…», «…, Estado de México»)."""
    t = " ".join(ABREVIATURAS.get(p, p) for p in normalizar(nombre[:MAX_NOMBRE]).split())
    cambio = True
    while cambio:
        cambio = False
        for s in SUFIJOS:
            if t.endswith(" " + s):
                t, cambio = t[: -len(s)].strip(), True
        for p in PREFIJOS:
            if t.startswith(p + " "):
                t, cambio = t[len(p) :].strip(), True
    return t


def _dentro(corta: list[str], larga: list[str]) -> bool:
    """¿``corta`` aparece en ``larga`` como palabras completas y seguidas?"""
    n = len(corta)
    return 0 < n <= len(larga) and any(larga[i : i + n] == corta for i in range(len(larga) - n + 1))


def _significativas(palabras: list[str]) -> list[str]:
    return [p for p in palabras if p not in VACIAS and len(p) >= 3]


def _filas(ej: EjecutorSeguro, nivel: str) -> list[tuple]:
    """Nombres del nivel, de mayor a menor población. Se guardan en el ejecutor: la base es de solo lectura."""
    guardadas = ej.__dict__.setdefault("_nombres_de_lugares", {})
    if nivel in guardadas:
        return guardadas[nivel]
    if nivel == "municipio":
        sql = "SELECT cvegeo, NOM_MUN AS nombre, POBTOT, NULL AS cvegeo_mun, NULL AS municipio FROM municipio ORDER BY POBTOT DESC NULLS LAST, cvegeo"
    else:
        # las filas «Localidades de una/dos viviendas» son agregados del INEGI, no lugares
        sql = (
            "SELECT l.cvegeo, l.NOM_LOC AS nombre, l.POBTOT, l.cvegeo_mun, m.NOM_MUN AS municipio "
            "FROM localidad l LEFT JOIN municipio m ON m.cvegeo = l.cvegeo_mun "
            "WHERE NOT coalesce(l.agrupada, false) ORDER BY l.POBTOT DESC NULLS LAST, l.cvegeo"
        )
    guardadas[nivel] = ej.consultar(sql, max_filas=50000).filas
    return guardadas[nivel]


def buscar_lugar(ej: EjecutorSeguro, nombre: str, nivel: str = "municipio", n: int = 8, municipio: str = "") -> dict:
    """Resuelve un nombre a ``cvegeo``. Tolera acentos, apodos y adornos, y avisa si hay ambigüedad.

    ``municipio`` (nombre o cvegeo de 5 dígitos) limita la búsqueda de localidades a ese municipio.
    """
    if nivel not in ("municipio", "localidad"):
        return {"error": "nivel debe ser 'municipio' o 'localidad'"}
    objetivo = limpiar_nombre(nombre or "")
    palabras = objetivo.split()
    if not _significativas(palabras):
        return {
            "candidatos": [],
            "aviso": "Nombre demasiado corto o genérico: escribe el nombre del municipio o de la localidad.",
        }
    filas = _filas(ej, nivel)
    solo_en: set[str] | None = None
    if nivel == "localidad" and municipio.strip():
        m = municipio.strip()
        if m.isdigit() and len(m) == 5:
            solo_en = {m}
        else:
            de_mun = buscar_lugar(ej, m, "municipio", n=3)
            fuertes = [c for c in de_mun.get("candidatos", []) if c["coincidencia"] in ("exacta", "apodo")]
            solo_en = {c["cvegeo"] for c in (fuertes or de_mun.get("candidatos", []))}
        if not solo_en:
            return {"candidatos": [], "aviso": f"No se encontró el municipio «{municipio}» para filtrar localidades."}
        filas = [f for f in filas if f[3] in solo_en]

    alias = (ALIAS if nivel == "municipio" else ALIAS_LOCALIDAD).get(objetivo)
    grupos: dict[str, list[tuple]] = {"exacta": [], "apodo": [], "parcial": []}
    sobrantes: list[tuple] = []  # el nombre cabe dentro de lo escrito («Toluca centro»): solo si no hay nada mejor
    normalizados: dict[str, list[tuple]] = {}
    for fila in filas:
        nn = normalizar(fila[1] or "")
        normalizados.setdefault(nn, []).append(fila)
        pn = nn.split()
        if nn == objetivo:
            grupos["exacta"].append(fila)
        elif alias and nn == alias:
            grupos["apodo"].append(fila)
        elif _dentro(palabras, pn):
            grupos["parcial"].append(fila)
        elif _significativas(pn) and _dentro(pn, palabras):
            sobrantes.append(fila)
    if not grupos["exacta"] and not grupos["apodo"]:
        # primero el nombre que más palabras de lo escrito cubre («Ixtapan del Oro» antes que «Oro»)
        grupos["parcial"] += sorted(sobrantes, key=lambda f: -len(normalizar(f[1] or "").split()))
    if not any(grupos.values()):
        # último recurso: errores de dedo («Nezahualcoyot», «Tlanepantla»)
        for parecido in difflib.get_close_matches(objetivo, list(normalizados), n=n, cutoff=0.82):
            grupos.setdefault("aproximada", []).extend(normalizados[parecido])

    todos = [(tipo, f) for tipo in ("exacta", "apodo", "parcial", "aproximada") for f in grupos.get(tipo, [])]
    candidatos = []
    for tipo, (cve, nom, pob, cve_mun, nom_mun) in todos[:n]:
        c = {"cvegeo": cve, "nombre": nom, "poblacion": pob, "coincidencia": tipo}
        if nivel == "localidad":
            c["cvegeo_mun"], c["municipio"] = cve_mun, nom_mun
        candidatos.append(c)
    res: dict = {"candidatos": candidatos}
    avisos = []
    if len(todos) > n:
        res["total_coincidencias"] = len(todos)
        avisos.append(
            f"Hay {len(todos)} coincidencias y solo se muestran {n}"
            + ("; usa el parámetro `municipio` para acotar." if nivel == "localidad" else ".")
        )
    if grupos["exacta"] and (grupos["apodo"] or grupos["parcial"]) and nivel == "municipio":
        oficial, otros = grupos["exacta"][0], grupos["apodo"] + grupos["parcial"]
        avisos.append(
            f"«{oficial[1]}» es el nombre oficial del municipio {oficial[0]} ({oficial[2]:,} habitantes), pero también "
            f"se le dice así a {', '.join(f'{o[1]} ({o[0]})' for o in otros[:3])}. Son municipios distintos: confirma "
            "cuál quiere el usuario o di cuál usaste."
        )
    elif len(candidatos) > 1:
        avisos.append("Hay más de un candidato; confirma cuál o dilo en la respuesta.")
    if candidatos and candidatos[0]["coincidencia"] == "aproximada":
        avisos.append("No hay coincidencia exacta: son nombres parecidos. Confirma antes de usar el cvegeo.")
    if not candidatos:
        avisos.append(
            "Sin coincidencias de localidad; revisa la ortografía o prueba con nivel 'municipio'."
            if nivel == "localidad"
            else "Sin coincidencias de municipio; revisa la ortografía o prueba con nivel 'localidad'."
        )
    if nivel == "municipio" and objetivo == "toluca":
        avisos.append("«Toluca» también es una localidad (Toluca de Lerdo); sin más contexto se usa el municipio.")
    if avisos:
        res["aviso"] = " ".join(avisos)
    return res


def describir_tabla(ej: EjecutorSeguro, tabla: str, n_filas: int = 3) -> dict:
    tabla = tabla.strip().lower()
    if tabla not in TABLAS_VISIBLES:
        return {"error": f"Tabla desconocida. Disponibles: {', '.join(TABLAS_VISIBLES)}"}
    cols = ej.columnas_de(tabla)
    base = [c for c in cols if "GEOMETRY" not in c[1]]
    descripcion = [{"columna": c[0], "tipo": "GEOMETRY" if "GEOMETRY" in c[1] else c[1]} for c in cols]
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
