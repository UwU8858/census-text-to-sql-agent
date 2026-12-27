"""Catálogo de métricas y variables, en español."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import yaml

AQUI = Path(__file__).resolve().parent

# Categorías del DENUE que se exponen como métricas por zona: (condición sobre `scian`, descripción, sinónimos, nota).
# La condición nombra las clases SCIAN exactas: un prefijo de 4 dígitos mete giros que no son (4641 trae ópticas
# y naturistas además de farmacias; 4611 trae carnicerías, fruterías y dulcerías además de abarrotes).
DENUE_CATEGORIAS = {
    "consultorios_medicos": (
        "scian LIKE '6211%'",
        "Consultorios médicos, privados y públicos (SCIAN 6211)",
        ["consultorios", "doctores", "médicos"],
        "Incluye consultorios y clínicas de consultorios del sector público (SCIAN 621112, 621114 y 621116).",
    ),
    "farmacias": (
        "scian IN ('464111', '464112')",
        "Farmacias, con o sin minisúper (SCIAN 464111 y 464112)",
        ["farmacia", "boticas"],
        "No cuenta ópticas, ortopedia ni tiendas naturistas (el resto de la rama 4641).",
    ),
    "escuelas_basicas": (
        "scian LIKE '6111%'",
        "Escuelas de preescolar, primaria, secundaria, media superior y educación especial (SCIAN 6111)",
        ["escuelas", "planteles educativos"],
        "Suma todos los niveles; para uno solo usa `preescolares`, `primarias` o `secundarias`.",
    ),
    "preescolares": (
        "scian IN ('611111', '611112')",
        "Escuelas de educación preescolar (SCIAN 611111 y 611112)",
        ["preescolar", "kínder", "kinder", "jardín de niños", "jardines de niños"],
        "No cuenta las escuelas que combinan varios niveles (SCIAN 611171 y 611172).",
    ),
    "primarias": (
        "scian IN ('611121', '611122')",
        "Escuelas de educación primaria (SCIAN 611121 y 611122)",
        ["primaria", "escuelas primarias"],
        "No cuenta las escuelas que combinan varios niveles (SCIAN 611171 y 611172).",
    ),
    "secundarias": (
        "scian IN ('611131', '611132', '611141', '611142')",
        "Escuelas de educación secundaria, general y técnica (SCIAN 611131 a 611142)",
        ["secundaria", "escuelas secundarias"],
        "No cuenta las escuelas que combinan varios niveles (SCIAN 611171 y 611172).",
    ),
    "hospitales": ("scian LIKE '622%'", "Hospitales, privados y públicos (SCIAN 622)", ["hospital", "clínicas"], ""),
    "restaurantes": (
        "scian LIKE '7225%'",
        "Restaurantes y servicios de preparación de alimentos (SCIAN 7225)",
        ["restaurantes", "fondas", "comida"],
        "",
    ),
    "tiendas_abarrotes": (
        "scian = '461110'",
        "Tiendas de abarrotes, ultramarinos y misceláneas (SCIAN 461110)",
        ["tienditas", "abarrotes", "misceláneas"],
        "No cuenta carnicerías, pollerías, fruterías ni dulcerías (el resto de la rama 4611).",
    ),
}
# Sube cuando cambia la forma de las vistas sin que cambie el catálogo (columnas fijas, uniones).
VERSION_VISTAS = 2
TABLA_META = "pac_meta"
NIVELES = ("municipio", "localidad", "ageb", "manzana")


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    t = re.sub(r"[^a-z0-9ñ ]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn"))
    return re.sub(r"\s+", " ", t).strip()


@lru_cache(maxsize=1)
def cargar_metricas() -> dict:
    return yaml.safe_load((AQUI / "metricas.yaml").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def cargar_variables() -> dict:
    ruta = AQUI / "variables.yaml"
    if not ruta.exists():
        return {}
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def metricas() -> list[dict]:
    base = list(cargar_metricas()["metricas"])
    for k, (_cond, desc, sin, nota) in DENUE_CATEGORIAS.items():
        base.append(
            {
                "id": k,
                "nombre": f"Establecimientos: {desc}",
                "sinonimos": sin,
                "niveles": ["municipio", "ageb"],
                "unidad": "establecimientos",
                "formula": k,
                "nota": f"DENUE 11/2026, conteo por zona. {nota}".strip(),
                "fuente_tabla": "denue_conteo",
            }
        )
        base.append(
            {
                "id": f"{k}_por_10k",
                "nombre": f"{desc}: por cada 10 mil habitantes",
                "sinonimos": sin,
                "niveles": ["municipio", "ageb"],
                "unidad": "por 10 mil hab.",
                "formula": f"10000.0 * {k} / NULLIF(POBTOT, 0)",
                "nota": nota,
                "fuente_tabla": "denue_conteo",
            }
        )
    return base


def metrica(id_: str) -> dict | None:
    """La métrica del catálogo con ese id (sin distinguir mayúsculas), o ``None``."""
    return next((m for m in metricas() if m["id"].lower() == id_.lower()), None)


def reglas() -> list[dict]:
    return cargar_metricas()["reglas"]


def texto_reglas() -> str:
    return "\n".join(f"- {r['texto']}" for r in reglas())


def vista_nombre(nivel: str) -> str:
    return f"{nivel}_metricas"


def huella_catalogo() -> str:
    """Huella de todo lo que define las vistas ``*_metricas``: si cambia, las vistas de una base ya hay que rehacerlas."""
    carga = {
        "version": VERSION_VISTAS,
        "metricas": [(m["id"], m["formula"], m["niveles"]) for m in metricas()],
        "denue": {k: v[0] for k, v in DENUE_CATEGORIAS.items()},
    }
    return hashlib.sha256(json.dumps(carga, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def huella_guardada(con) -> str | None:
    """La huella con la que se crearon las vistas de esta base (``None`` si es anterior a que existiera)."""
    try:
        fila = con.sql(f"SELECT valor FROM {TABLA_META} WHERE clave = 'huella_vistas'").fetchall()
    except Exception:  # noqa: BLE001 - base vieja: la tabla no existe
        return None
    return fila[0][0] if fila else None


def vistas_al_dia(con) -> bool:
    return huella_guardada(con) == huella_catalogo()


_FUNCION_SQL = re.compile(r"\b[A-Za-z_][A-Za-z_0-9]*\b(?!\s*\()")


def _columnas_de_formula(formula: str) -> set[str]:
    """Nombres que la fórmula usa como columnas (todo identificador que no es una función)."""
    sin_textos = re.sub(r"'[^']*'", "", formula)
    return {w for w in _FUNCION_SQL.findall(sin_textos) if not w.isdigit()}


def crear_vistas(con) -> list[str]:
    """Crea las vistas limpias ``{nivel}_metricas`` con una columna por métrica (id de métrica).

    Guarda en la base la huella del catálogo usado: así se sabe si una base ya descargada trae vistas viejas.
    Una métrica cuyas columnas no existen en ese nivel se omite (no se inventa).
    """
    tablas = {r[0] for r in con.sql("SHOW TABLES").fetchall()}
    creadas = []
    for nivel in NIVELES:
        if nivel not in tablas:
            continue
        cols = {r[0] for r in con.sql(f"DESCRIBE {nivel}").fetchall()}
        nombre = {"municipio": "NOM_MUN", "localidad": "NOM_LOC", "ageb": None, "manzana": None}[nivel]
        sel = ["t.cvegeo"] + ([f"t.{nombre} AS nombre"] if nombre and nombre in cols else [])
        # columnas fijas para filtrar: el municipio al que pertenece y, en localidad, si la fila es un agregado
        sel += [f"t.{c}" for c in ("cvegeo_mun", "agrupada") if c in cols]
        usa_denue = "denue_conteo" in tablas and nivel in ("municipio", "ageb")
        for m in metricas():
            if nivel not in m["niveles"]:
                continue
            if m.get("fuente_tabla") == "denue_conteo" and not usa_denue:
                continue
            if m["id"] in DENUE_CATEGORIAS:
                sel.append(f"coalesce(d.{m['id']}, 0) AS {m['id']}")
            elif m["id"].endswith("_por_10k") and m["id"][:-8] in DENUE_CATEGORIAS:
                if "POBTOT" in cols:
                    sel.append(f"10000.0 * coalesce(d.{m['id'][:-8]}, 0) / NULLIF(t.POBTOT, 0) AS {m['id']}")
            elif _columnas_de_formula(m["formula"]) <= cols:
                sel.append(f"{_calificar(m['formula'], cols)} AS {m['id']}")
        join = ""
        if usa_denue:
            llave = "cvegeo_mun" if nivel == "municipio" else "cvegeo_ageb"
            aggs = ", ".join(f"sum(n) FILTER (WHERE {c}) AS {k}" for k, (c, _, _, _) in DENUE_CATEGORIAS.items())
            join = f"LEFT JOIN (SELECT {llave} AS k, {aggs} FROM denue_conteo GROUP BY 1) d ON d.k = t.cvegeo"
        con.sql(f"CREATE OR REPLACE VIEW {vista_nombre(nivel)} AS SELECT {', '.join(sel)} FROM {nivel} t {join}")
        creadas.append(vista_nombre(nivel))
    con.sql(f"CREATE OR REPLACE TABLE {TABLA_META} AS SELECT 'huella_vistas' AS clave, '{huella_catalogo()}' AS valor")
    return creadas


def asegurar_vistas(ruta: Path) -> tuple[str, str]:
    """Deja las vistas de ``ruta`` al día con este catálogo. Devuelve (estado, detalle).

    Estados: ``al_dia``, ``actualizadas``, ``danada`` (no abre o no trae las tablas), ``pendiente`` (las vistas
    son de otra versión y no se pudieron rehacer) y ``sin_extension`` (la base está bien, pero falta la extensión
    «spatial» de DuckDB y no se pudo instalar: sin ella ninguna consulta funciona). Primero mira la huella con una
    conexión de solo lectura (no estorba a nadie); solo si no coincide abre la base para escribir.
    """
    import duckdb

    from ..espacial import ExtensionNoDisponible, cargar_spatial

    try:
        con = duckdb.connect(str(ruta), read_only=True)
        try:
            tablas = {r[0] for r in con.sql("SHOW TABLES").fetchall()}
            if "municipio" not in tablas:
                return "danada", "el archivo no trae las tablas del censo"
            cargar_spatial(con)  # que el archivo exista no basta: sin la extensión no se puede consultar
            if vistas_al_dia(con):
                return "al_dia", ""
        finally:
            con.close()
    except ExtensionNoDisponible as e:
        return "sin_extension", str(e)
    except duckdb.Error as e:
        return "danada", f"no se pudo abrir la base ({' '.join(str(e).split())[:160]})"
    try:
        con = duckdb.connect(str(ruta))
    except duckdb.Error as e:
        return "pendiente", (
            "las vistas *_metricas de esta base son de una versión anterior y no se pudieron actualizar porque otro "
            f"programa la tiene abierta ({' '.join(str(e).split())[:120]}). Cierra las otras sesiones que usen la base "
            "y vuelve a intentarlo."
        )
    try:
        cargar_spatial(con)
        con.sql("SET geometry_always_xy = true")
        con.sql("BEGIN")
        crear_vistas(con)
        con.sql("COMMIT")
    except ExtensionNoDisponible as e:
        return "sin_extension", str(e)
    except duckdb.Error as e:
        return "pendiente", f"no se pudieron rehacer las vistas *_metricas ({' '.join(str(e).split())[:160]})"
    finally:
        con.close()
    return "actualizadas", "vistas *_metricas rehechas con el catálogo de esta versión"


def _calificar(formula: str, cols: set[str]) -> str:
    """Antepone ``t.`` a los nombres de columna para evitar choques con la tabla de DENUE."""

    def sub(m):
        w = m.group(0)
        return f"t.{w}" if w in cols else w

    return re.sub(r"\b[A-Za-z_][A-Za-z_0-9]*\b", sub, formula)


# Palabras que no distinguen una métrica de otra («sin internet» debe encontrar internet, no todo lo que diga «sin»).
VACIAS_BUSQUEDA = set(
    "sin con que del los las por para una uno unos unas hay mas menos cuantos cuantas cuanto cuanta cual cuales "
    "donde tienen tiene son como esta estan municipio municipios localidad localidades estado mexico promedio "
    "porcentaje numero cantidad total mayor menor tasa cada entre sobre dame dime quiero saber".split()
)
NEGACIONES = {"sin", "no", "carecen", "carece", "falta", "faltan", "ninguna", "ningun"}
# Temas que la gente pide y la base no tiene (o tiene con otro nombre): se avisa en vez de callar.
AVISOS_BUSQUEDA = [
    (
        {"pobreza", "pobres", "pobre", "carencias", "coneval"},
        "No hay medición de pobreza (la hace el CONEVAL y no está en esta base). Lo más cercano es la marginación "
        "del CONAPO: `grado_marginacion` e `indice_marginacion` (ojo: índice más alto = MENOS marginación).",
    ),
    (
        {"ingreso", "ingresos", "salario", "salarios", "sueldo", "sueldos", "ganan", "gana"},
        "No hay ingreso ni salario en pesos. Lo único relacionado es la columna `PO2SM` de la tabla `municipio` "
        "(CONAPO 2020): porcentaje de población ocupada con ingresos de hasta 2 salarios mínimos.",
    ),
    (
        {"delitos", "delito", "homicidios", "crimen", "inseguridad", "violencia", "robos", "robo"},
        "No hay datos de delitos ni de seguridad en esta base.",
    ),
    (
        {"2021", "2022", "2023", "2024", "2025", "2026", "2027", "actual", "actualmente", "hoy"},
        "El censo y la marginación son de 2020; no hay datos de población posteriores. El DENUE es de 11/2026 y "
        "solo trae conteos de establecimientos.",
    ),
    (
        {"2010", "2015", "2000", "1990", "crecio", "crecimiento", "aumento", "evolucion", "historico"},
        "Solo hay un corte en el tiempo (censo 2020): no se pueden calcular cambios ni comparar con censos anteriores.",
    ),
    (
        # Ojo: «Morelos» y «Villa Guerrero» son municipios del Estado de México; por eso no están aquí.
        {
            *"puebla jalisco cdmx queretaro michoacan tlaxcala veracruz oaxaca chiapas yucatan monterrey".split(),
            *"guadalajara sonora sinaloa tabasco coahuila chihuahua tamaulipas zacatecas durango nayarit".split(),
            *"colima campeche aguascalientes guanajuato tijuana cancun nacional pais republica".split(),
            *("ciudad de mexico", "nuevo leon", "quintana roo", "baja california", "san luis potosi", "otros estados"),
        },
        "Solo hay datos del Estado de México (125 municipios). Otros estados, otras ciudades y el total nacional no "
        "están en esta base.",
    ),
    (
        {
            *"telefono telefonos direccion direcciones dueno duenos propietario propietarios correo correos".split(),
            *"whatsapp domicilio domicilios oxxo oxxos walmart soriana aurrera".split(),
            *("como se llama", "razon social", "nombre del negocio", "nombres de"),
        },
        "No hay datos de personas ni de negocios concretos (nombres, marcas, teléfonos, direcciones): del DENUE solo "
        "hay conteos por categoría y zona.",
    ),
    (
        {
            *"pib inflacion remesas presupuesto predial impuestos exportaciones turistas".split(),
            *("producto interno",),
        },
        "No hay datos económicos (PIB, remesas, finanzas públicas) en esta base.",
    ),
    (
        {*"elecciones votos votaron voto partido partidos alcalde alcaldesa gobernador gobernadora".split()},
        "No hay datos electorales ni de gobierno en esta base.",
    ),
    (
        {*"clima temperatura lluvia contaminacion sismos trafico".split()},
        "No hay datos de clima, medio ambiente ni tránsito en esta base.",
    ),
]


def avisos_busqueda(texto: str) -> list[str]:
    """Avisos de lo que NO existe en la base, para que el modelo se abstenga en vez de aproximar."""
    limpio = normalizar(texto)
    palabras, frase = set(limpio.split()), f" {' '.join(limpio.split())} "
    return [
        aviso
        for claves, aviso in AVISOS_BUSQUEDA
        if any((c in palabras) if " " not in c else (f" {c} " in frase) for c in claves)
    ]


@lru_cache(maxsize=1)
def _indice_busqueda() -> tuple[list, list]:
    """Texto ya normalizado de cada métrica y variable (normalizar en cada búsqueda costaba ~20 ms)."""
    de_metricas = []
    for m in metricas():
        hay = normalizar(" ".join([m["id"].replace("_", " "), m["nombre"], *m.get("sinonimos", [])]))
        de_metricas.append((m, hay, frozenset(hay.split())))
    de_variables = []
    for mnem, v in cargar_variables().items():
        hay = normalizar(f"{mnem} {v['indicador']}")
        de_variables.append((mnem, v, hay, frozenset(hay.split())))
    return de_metricas, de_variables


def buscar(texto: str, n: int = 10) -> list[dict]:
    """Busca métricas y variables por texto sin acentos y por sinónimos."""
    todas = normalizar(texto).split()
    palabras = [p for p in todas if (len(p) > 2 or p.isdigit()) and p not in VACIAS_BUSQUEDA]
    if not palabras:
        return []
    frase, completa = " ".join(palabras), " ".join(todas)
    niega = bool(set(todas) & NEGACIONES)
    candidatos = []
    de_metricas, de_variables = _indice_busqueda()
    for m, hay, sueltas in de_metricas:
        pts = sum(3 if p in sueltas else (1 if p in hay else 0) for p in palabras)
        if pts:
            pts += 4 if len(palabras) > 1 and (frase in hay or completa in hay) else 0
            r = {"tipo": "metrica", **{k: v for k, v in m.items() if k != "fuente_tabla"}}
            if niega and m.get("unidad") == "%" and "sin_" not in m["id"]:
                r["si_preguntan_por_los_que_no"] = (
                    f"100 - {m['id']} es el porcentaje que NO lo tiene (queda NULL donde el dato está protegido)."
                )
            candidatos.append((pts + 1, r))
    for mnem, v, hay, sueltas in de_variables:
        pts = sum(2 if p in sueltas else (1 if p in hay else 0) for p in palabras)
        if pts:
            candidatos.append(
                (
                    pts,
                    {
                        "tipo": "variable",
                        "id": mnem,
                        "nombre": v["indicador"],
                        "descripcion": v["descripcion"][:300],
                        "niveles": v["niveles"],
                        "fuente": v["fuente"],
                    },
                )
            )
    candidatos.sort(key=lambda x: -x[0])
    return [c for _, c in candidatos[:n]]
