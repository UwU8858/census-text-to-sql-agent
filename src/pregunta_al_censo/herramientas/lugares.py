"""buscar_lugar y describir_tabla: herramientas de consulta para el agente."""

from __future__ import annotations

import difflib

from ..catalogo import normalizar
from ..esquema import TABLAS_VISIBLES
from .sql_seguro import EjecutorSeguro

# Apodo -> nombre oficial (ya normalizado). Solo apodos que NO son el nombre oficial de otro municipio:
# «Atizapán» es el municipio 15012 y no puede ser apodo de Atizapán de Zaragoza (15013).
# Las cabeceras municipales («Ciudad López Mateos», «Los Reyes Acaquilpan», «Texcoco de Mora») no se listan
# aquí: salen de la tabla de localidades (la cabecera es la localidad 0001 de cada municipio).
ALIAS = {
    "neza": "nezahualcoyotl",
    "netza": "nezahualcoyotl",
    "ciudad neza": "nezahualcoyotl",
    "ciudad nezahualcoyotl": "nezahualcoyotl",
    "ecatepec": "ecatepec de morelos",
    "naucalpan": "naucalpan de juarez",
    "tlalnepantla": "tlalnepantla de baz",
    "tlalne": "tlalnepantla de baz",
    "coacalco": "coacalco de berriozabal",
    "valle de chalco": "valle de chalco solidaridad",
    "izcalli": "cuautitlan izcalli",
    "toluca de lerdo": "toluca",
    "los reyes": "la paz",
    "los reyes la paz": "la paz",
    "huixqui": "huixquilucan",
    "chimal": "chimalhuacan",
}
ALIAS_LOCALIDAD = {
    "neza": "ciudad nezahualcoyotl",
    "netza": "ciudad nezahualcoyotl",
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
SUFIJOS = (
    "estado de mexico",
    "edo de mexico",
    "estado de mex",
    "edo de mex",
    "edo mexico",
    "edo mex",
    "edomex",
    "mexico",
    "mex",
)
VACIAS = {"de", "del", "la", "las", "los", "el", "y", "a", "en", "al"}
MAX_NOMBRE = 120
# Lo que nombra al estado entero (no a un lugar dentro de él).
EL_ESTADO = {"mexico", "mex", "estado de mexico", "edo de mexico", "edo mexico", "edo mex", "edomex", "edo de mex"}
# Los otros estados, como la gente los escribe (normalizado -> nombre para el aviso). La base solo trae el
# Estado de México: si lo escrito nombra otro estado, se dice.
OTROS_ESTADOS = {
    "ciudad de mexico": "Ciudad de México",
    "ciudad mexico": "Ciudad de México",
    "cdmx": "Ciudad de México",
    "distrito federal": "Ciudad de México",
    "mexico df": "Ciudad de México",
    "df": "Ciudad de México",
    "d f": "Ciudad de México",
    **{
        normalizar(e): e
        for e in (
            "Aguascalientes, Baja California, Baja California Sur, Campeche, Chiapas, Chihuahua, Coahuila, Colima, "
            "Durango, Guanajuato, Guerrero, Hidalgo, Jalisco, Michoacán, Morelos, Nayarit, Nuevo León, Oaxaca, "
            "Puebla, Querétaro, Quintana Roo, San Luis Potosí, Sinaloa, Sonora, Tabasco, Tamaulipas, Tlaxcala, "
            "Veracruz, Yucatán, Zacatecas"
        ).split(", ")
    },
}
COBERTURA = "La base solo cubre el Estado de México (sus 125 municipios)"
SIMILITUD_MINIMA = 0.82


def _base(nombre: str) -> str:
    """Normaliza y expande abreviaturas, sin quitar nada."""
    return " ".join(ABREVIATURAS.get(p, p) for p in normalizar(nombre[:MAX_NOMBRE]).split())


def _recortar(t: str) -> str:
    cambio = True
    while cambio:
        cambio = False
        for s in SUFIJOS:  # del más largo al más corto: «edo de mex» antes que «mex»
            if t.endswith(" " + s):
                t, cambio = t[: -len(s)].strip(), True
                break
        for p in PREFIJOS:
            if t.startswith(p + " "):
                t, cambio = t[len(p) :].strip(), True
    return t


def limpiar_nombre(nombre: str) -> str:
    """Normaliza y quita lo que la gente agrega alrededor del nombre («municipio de…», «…, Estado de México»)."""
    return _recortar(_base(nombre))


def _dentro(corta: list[str], larga: list[str]) -> bool:
    """¿``corta`` aparece en ``larga`` como palabras completas y seguidas?"""
    n = len(corta)
    return 0 < n <= len(larga) and any(larga[i : i + n] == corta for i in range(len(larga) - n + 1))


def _significativas(palabras: list[str]) -> list[str]:
    return [p for p in palabras if p not in VACIAS and len(p) >= 3]


def _distancia(a: str, b: str, tope: int) -> int:
    """Teclas de diferencia entre dos textos (borrar, agregar, cambiar o intercambiar dos letras vecinas).

    Devuelve ``tope + 1`` en cuanto se sabe que la diferencia es mayor que ``tope``.
    """
    if abs(len(a) - len(b)) > tope:
        return tope + 1
    antes: list[int] = []
    fila = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        antes2, antes, fila = antes, fila, [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            costo = antes[j - 1] + (ca != cb)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                costo = min(costo, antes2[j - 2] + 1)
            fila[j] = min(antes[j] + 1, fila[j - 1] + 1, costo)
        if min(fila) > tope:
            return tope + 1
    return fila[-1]


def _parecidos(objetivo: str, nombres: list[str]) -> list[tuple[float, str]]:
    """Nombres que podrían ser ``objetivo`` mal tecleado, del más al menos parecido."""
    if len(objetivo) < 5:
        return []
    teclas = 1 if len(objetivo) < 9 else 2
    hallados = []
    for nombre in nombres:
        if abs(len(nombre) - len(objetivo)) > 3:
            continue
        m = difflib.SequenceMatcher(None, objetivo, nombre, autojunk=False)
        if m.real_quick_ratio() < 0.7 or m.quick_ratio() < 0.7:
            continue
        similitud = m.ratio()
        d = _distancia(objetivo, nombre, teclas)
        if similitud >= SIMILITUD_MINIMA or d <= teclas:
            hallados.append((max(similitud, 1 - d / (len(objetivo) + 1)) if d <= teclas else similitud, nombre))
    return sorted(hallados, key=lambda h: -h[0])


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


def _cabeceras(ej: EjecutorSeguro) -> dict[str, str]:
    """Nombre de cada cabecera municipal (normalizado) -> cvegeo de su municipio. La cabecera es la localidad 0001."""
    guardadas = ej.__dict__.setdefault("_nombres_de_lugares", {})
    if "cabeceras" not in guardadas:
        guardadas["cabeceras"] = {
            normalizar(f[1] or ""): f[3] for f in _filas(ej, "localidad") if f[0].endswith("0001") and f[3] and f[1]
        }
    return guardadas["cabeceras"]


def _coincidencias(filas: list[tuple], objetivo: str, apodos: dict[str, set[str]], cabeceras: dict[str, str]) -> dict:
    """Clasifica las filas contra ``objetivo``. ``apodos``: texto -> nombres oficiales normalizados."""
    palabras = objetivo.split()
    oficiales_del_apodo = apodos.get(objetivo, set())
    cabecera_de = cabeceras.get(objetivo)
    g: dict[str, list[tuple]] = {"exacta": [], "apodo": [], "parcial": [], "sobrante": [], "aproximada": []}
    normalizados: dict[str, list[tuple]] = {}
    for fila in filas:
        nn = normalizar(fila[1] or "")
        normalizados.setdefault(nn, []).append(fila)
        pn = nn.split()
        if nn == objetivo:
            g["exacta"].append(fila)
        elif nn in oficiales_del_apodo or (cabecera_de and fila[0] == cabecera_de):
            g["apodo"].append(fila)
        elif not _significativas(palabras):
            continue  # nombre muy corto («La Y»): solo vale la coincidencia exacta
        elif _dentro(palabras, pn):
            g["parcial"].append(fila)
        elif _significativas(pn) and _dentro(pn, palabras):
            g["sobrante"].append(fila)  # el nombre cabe dentro de lo escrito («Toluca centro»)
    if g["exacta"] or g["apodo"] or g["parcial"] or not _significativas(palabras):
        g["sobrante"] = []
        return g
    # «Santiago Tianguistenco»: parte del nombre de la cabecera («Santiago Tianguistenco de Galeana») de un
    # municipio que ya salió por su nombre corto. Es ese municipio, sin palabras de más.
    claves_sobrantes = {f[0] for f in g["sobrante"]}
    de_cabecera = {c for nombre, c in cabeceras.items() if c in claves_sobrantes and _dentro(palabras, nombre.split())}
    if de_cabecera:
        g["apodo"] = [f for f in g["sobrante"] if f[0] in de_cabecera]
        g["sobrante"] = []
        return g
    # Nada firme: puede ser un error de dedo («ecatepc de morelos») o un nombre con palabras de más («Toluca
    # centro»). Se comparan los dos caminos; antes ganaba siempre el segundo y «ecatepc de morelos» era Morelos.
    # primero el nombre que más palabras de lo escrito cubre («Ixtapan del Oro» antes que «Oro»)
    g["sobrante"].sort(key=lambda f: -len(normalizar(f[1] or "").split()))
    destinos: dict[str, set[str]] = {n: {n} for n in normalizados}
    for texto, oficiales in apodos.items():
        destinos.setdefault(texto, set()).update(oficiales)
    por_clave = {f[0]: f for f in filas}
    vistos: set[str] = set()
    for _similitud, parecido in _parecidos(objetivo, [*destinos, *cabeceras]):
        hallados = [f for o in sorted(destinos.get(parecido, ())) for f in normalizados.get(o, [])]
        if parecido in cabeceras and cabeceras[parecido] in por_clave:
            hallados.append(por_clave[cabeceras[parecido]])
        for f in hallados:
            if f[0] not in vistos:
                vistos.add(f[0])
                g["aproximada"].append(f)
    return g


def _otro_estado_al_final(base: str) -> tuple[str, str]:
    """Si lo escrito termina con el nombre de otro estado, devuelve (lo de antes, nombre del estado)."""
    for clave in sorted(OTROS_ESTADOS, key=len, reverse=True):
        if base == clave:
            return "", OTROS_ESTADOS[clave]
        if base.endswith(" " + clave):
            return base[: -len(clave)].strip(), OTROS_ESTADOS[clave]
    return base, ""


def buscar_lugar(ej: EjecutorSeguro, nombre: str, nivel: str = "municipio", n: int = 8, municipio: str = "") -> dict:
    """Resuelve un nombre a ``cvegeo``. Tolera acentos, apodos, cabeceras, adornos y errores de dedo, y avisa
    si hay ambigüedad, si sobran palabras o si lo escrito nombra otro estado.

    ``municipio`` (nombre o cvegeo de 5 dígitos) limita la búsqueda de localidades a ese municipio.
    """
    if nivel not in ("municipio", "localidad"):
        return {"error": "nivel debe ser 'municipio' o 'localidad'"}
    base = _base(nombre or "")
    if base in EL_ESTADO:
        return {
            "candidatos": [],
            "aviso": "«México» aquí es el estado completo, no un lugar dentro de él: la base trae sus 125 municipios "
            "y sus localidades. Escribe el nombre del municipio o de la localidad; para todo el estado, consulta "
            "la tabla `municipio` sin filtrar.",
        }
    objetivo = _recortar(base)
    filas = _filas(ej, nivel)
    if base.isdigit() and len(base) == (5 if nivel == "municipio" else 9):  # ya es una clave
        fila = next((f for f in filas if f[0] == base), None)
        if fila is None:
            return {"candidatos": [], "aviso": f"No existe la clave {base} en el nivel {nivel}. {COBERTURA}."}
        c = {"cvegeo": fila[0], "nombre": fila[1], "poblacion": fila[2], "coincidencia": "clave"}
        if nivel == "localidad":
            c["cvegeo_mun"], c["municipio"] = fila[3], fila[4]
        return {"candidatos": [c]}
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

    apodos: dict[str, set[str]] = {}
    for texto, oficial in (ALIAS if nivel == "municipio" else ALIAS_LOCALIDAD).items():
        apodos.setdefault(texto, set()).add(oficial)
    cabeceras = _cabeceras(ej) if nivel == "municipio" else {}

    grupos = _coincidencias(filas, objetivo, apodos, cabeceras)
    otro_estado = ""
    if not (grupos["exacta"] or grupos["apodo"] or grupos["parcial"] or grupos["aproximada"]):
        # «Toluca, Jalisco», «Metepec Hidalgo», «Ciudad de México»: se busca lo de antes y se avisa del estado.
        # Solo si el nombre completo no es un lugar de aquí («Ecatepec de Morelos», «Villa Guerrero») ni se
        # parece a uno («ecatepc de morelos»).
        cabeza, otro_estado = _otro_estado_al_final(base)
        if otro_estado:
            objetivo = _recortar(cabeza)
            if not objetivo:
                return {
                    "candidatos": [],
                    "aviso": f"«{otro_estado}» es otra entidad. {COBERTURA}: de {otro_estado} no hay datos.",
                }
            grupos = _coincidencias(filas, objetivo, apodos, cabeceras)
    palabras = objetivo.split()
    if not _significativas(palabras) and not grupos["exacta"] and not grupos["apodo"]:
        return {
            "candidatos": [],
            "aviso": "Nombre demasiado corto o genérico: escribe el nombre del municipio o de la localidad.",
        }

    # Un error de dedo en el nombre completo pesa más que un nombre corto que cabe dentro de lo escrito.
    orden = ("exacta", "apodo", "parcial", "aproximada", "sobrante")
    todos, claves_vistas = [], set()
    for tipo in orden:
        for f in grupos[tipo]:
            if f[0] not in claves_vistas:
                claves_vistas.add(f[0])
                todos.append(("parcial" if tipo == "sobrante" else tipo, f))
    candidatos = []
    for tipo, (cve, nom, pob, cve_mun, nom_mun) in todos[:n]:
        c = {"cvegeo": cve, "nombre": nom, "poblacion": pob, "coincidencia": tipo}
        if nivel == "localidad":
            c["cvegeo_mun"], c["municipio"] = cve_mun, nom_mun
        candidatos.append(c)
    res: dict = {"candidatos": candidatos}
    avisos = []
    if otro_estado:
        avisos.append(
            f"Lo escrito nombra a {otro_estado}, que es otra entidad. {COBERTURA}: "
            + (
                f"se muestra el lugar de ese nombre en el Estado de México; si el usuario se refiere al de "
                f"{otro_estado}, no hay datos y hay que decirlo."
                if candidatos
                else f"de {otro_estado} no hay datos."
            )
        )
    elif objetivo in OTROS_ESTADOS and candidatos:
        avisos.append(
            f"«{OTROS_ESTADOS[objetivo]}» también es el nombre de otro estado, del que no hay datos: lo que se "
            "muestra son lugares del Estado de México. Confirma a cuál se refiere el usuario."
        )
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
    elif grupos["sobrante"] and candidatos:
        usado = normalizar(grupos["sobrante"][0][1] or "")
        resto = objetivo
        for trozo in (f" {usado} ", f"{usado} ", f" {usado}", usado):
            if trozo in f" {objetivo} ":
                resto = f" {objetivo} ".replace(f" {usado} ", " | ", 1)
                break
        sobra = [" ".join(t.split()) for t in resto.split("|")]
        sobra = [t for t in sobra if _significativas(t.split())]
        if sobra:
            avisos.append(
                f"Solo «{grupos['sobrante'][0][1]}» coincide con lo escrito; no se reconoció "
                f"{' ni '.join(f'«{t}»' for t in sobra)}. La base no tiene colonias, zonas ni regiones: el dato "
                "sería de todo el lugar que se muestra. Confirma que sea el que quiere el usuario."
            )
    if not candidatos:
        avisos.append(
            (
                "Sin coincidencias de localidad; revisa la ortografía o prueba con nivel 'municipio'."
                if nivel == "localidad"
                else "Sin coincidencias de municipio; revisa la ortografía o prueba con nivel 'localidad'."
            )
            + (f" {COBERTURA}: los lugares de otras entidades no están." if not otro_estado else "")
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
