"""Ejecutor de SQL de solo lectura, en dos capas independientes.

Capa 1: análisis del texto, con dos analizadores que deben estar de acuerdo: sqlglot (una sola sentencia SELECT,
        solo tablas publicadas, sin funciones de tabla, sin funciones que lean archivos, red o configuración) y el
        analizador del propio DuckDB (``json_serialize_sql``), que dice qué tablas y funciones ve el motor en el
        texto que de verdad se va a ejecutar. Si los dos leen distinto (espacios invisibles, comentarios), manda
        el motor. El tope a las funciones que fabrican valores gigantes es un complemento, no una defensa.
Capa 2: motor DuckDB sellado (base ``read_only``, ``enable_external_access=false`` y configuración
        bloqueada), con límite de tiempo y de filas.

Hay dos ejecutores con la misma interfaz:

* ``EjecutorSeguro``: el motor corre en este proceso. Una consulta a la vez (cerrojo) y ``interrupt`` al vencer
  el tiempo. DuckDB solo atiende ``interrupt`` entre bloques de filas: una función escalar enorme no se corta.
* ``EjecutorAislado``: el motor corre en un proceso hijo. Si una consulta no termina a tiempo o el proceso pasa
  de su tope de memoria, se mata el proceso y se levanta otro. Es el que usa el servidor MCP.
"""

from __future__ import annotations

import atexit
import json
import os
import pickle
import re
import struct
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from ..catalogo import TABLA_META
from ..espacial import ExtensionNoDisponible, cargar_spatial
from ..esquema import TABLAS_AUXILIARES, TABLAS_VISIBLES

MAX_FILAS_MODELO = 200
TIEMPO_MAX_S = 10.0
GRACIA_S = 3.0  # lo que espera el ejecutor aislado, después del tiempo máximo, antes de matar el proceso
MEMORIA_MAX_MB = 3000  # tope de memoria residente del proceso aislado (el motor se limita a 2 GB)
MAX_SQL = 20_000  # caracteres
MAX_ARGUMENTO = 1_000_000  # tamaño máximo que puede pedir una función que fabrica listas o textos
SALIDA_POR_MEMORIA = 86


class SQLRechazado(Exception):
    """El SQL no pasó el análisis (capa 1)."""


class SQLFallo(Exception):
    """El motor falló o excedió sus límites (capa 2)."""


# Funciones que leen archivos, red o el sistema, que revelan configuración o que ejecutan SQL guardado en un texto.
_FUNCION_PROHIBIDA = re.compile(
    r"^(read_.*|.*_scan|st_read.*|st_drivers|glob|query|query_table|sniff_.*|getenv|current_setting|"
    r"duckdb_.*|pragma_.*|parquet_.*|json_read.*|http.*|load_extension|install_extension|"
    r"write_.*|copy_.*|export_.*|which_secret|list_files|file_.*|from_.*file.*|shapefile.*|"
    r"st_write|st_readosm|st_readshp|iceberg_.*|delta_.*|excel.*|sqlite_.*|postgres_.*|mysql_.*|"
    r"checkpoint|force_checkpoint|enable_.*|disable_.*|set_.*|reset_.*|nextval|currval|setval|"
    # SQL escondido en un texto y funciones que hablan del motor, de la sesión o del sistema
    r"json_execute.*|json_serialize.*|json_deserialize.*|.*serialized.*|sql_auto_complete|"
    r"current_(database|schema|schemas|catalog|query|query_id|connection_id|transaction_id|role|user)|"
    r"session_user|user|pg_.*|has_.*_privilege|inet_.*|in_search_path|txid_current|setseed|sleep_ms|getvariable|"
    r"__.*|.*external_resource.*|.*grammar_extension|parse_duckdb_log_message|truncate_duckdb_logs|"
    r"test_all_types|test_vector_types|repeat_row|summary|python_map_function|arrow_scan.*|histogram_values|"
    r"st_generatepoints|rtree_index_dump|import_database|add_parquet_key|storage_info|table_info|database_list|"
    r"database_size|metadata_info|show_.*|user_agent|platform|extension_versions)$",
    re.IGNORECASE,
)
# Lo único que puede ir en FROM además de tablas, subconsultas y VALUES.
_FUNCIONES_DE_TABLA_PERMITIDAS = {"unnest"}
# Funciones que fabrican una lista o un texto del tamaño que se les pida: con un número enorme agotan la memoria
# en una sola fila, donde el motor no atiende ``interrupt``. Para cada una, qué argumentos son contenido (los
# demás son tamaños). La lista no pretende ser completa: lo que de verdad frena a una consulta que fabrica
# valores gigantes es el proceso aparte con su tope de tiempo y de memoria (``EjecutorAislado``).
_AMPLIFICADORAS: dict[str, tuple[int, ...]] = {
    "repeat": (0,),
    "pad": (0, 2),
    "lpad": (0, 2),
    "rpad": (0, 2),
    "range": (),
    "generate_series": (),
    "list_resize": (0, 2),
    "array_resize": (0, 2),
    "bar": (0, 1, 2),
    "bitstring": (0,),
    "space": (),
}
MAX_ANCHO_FORMATO = 10_000  # ancho máximo que puede pedir un formato de printf o format
# Una CTE con nombre de objeto del sistema es la forma de esconder su lectura: no se permite.
_NOMBRE_DE_SISTEMA = re.compile(r"^(duckdb_|pg_|sqlite_|pragma_|information_schema|temp\b|system\b)", re.IGNORECASE)
# Categorías Unicode que no se aceptan en el SQL: espacios que no son el espacio normal, separadores de línea,
# caracteres de formato (ancho cero, marcas de dirección) y de control. DuckDB toma varios como espacio en blanco
# y sqlglot como letras de un nombre: con uno delante, cada analizador lee un nombre distinto.
_CATEGORIAS_INVISIBLES = {"Zs", "Zl", "Zp", "Cf", "Cc", "Co", "Cs", "Cn"}
_TIPOS_PROHIBIDOS = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Attach,
    exp.Detach,
    exp.Pragma,
    exp.Set,
    exp.Use,
    exp.Merge,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Describe,
    exp.Show,
    exp.TruncateTable,
    exp.Analyze,
)


def _tablas_permitidas(extra: set[str] | None = None) -> set[str]:
    base = set(TABLAS_VISIBLES) | set(TABLAS_AUXILIARES)
    return base | (extra or set())


def _limpio(e: Exception) -> str:
    """Mensaje de sqlglot sin los códigos de color de terminal y en una sola línea."""
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", str(e)).split())[:240]


def _analizar(sql: str) -> list[exp.Expression]:
    """Sentencias del SQL (sin las vacías ni los comentarios sueltos). Todo error de sqlglot es un rechazo."""
    if not sql or not sql.strip():
        raise SQLRechazado("SQL vacío")
    if "\x00" in sql:
        raise SQLRechazado("Carácter nulo en el SQL")
    if len(sql) > MAX_SQL:
        raise SQLRechazado(f"SQL demasiado largo ({len(sql):,} caracteres; el máximo es {MAX_SQL:,})")
    _sin_invisibles(sql)
    try:
        sentencias = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.SqlglotError as e:
        raise SQLRechazado(f"No se pudo analizar el SQL: {_limpio(e)}") from e
    except (RecursionError, ValueError, IndexError, KeyError, AttributeError, TypeError) as e:
        raise SQLRechazado(f"No se pudo analizar el SQL ({type(e).__name__})") from e
    # un «; -- comentario» final llega como una sentencia Semicolon sin contenido
    return [s for s in sentencias if s is not None and not isinstance(s, exp.Semicolon)]


def _sin_invisibles(sql: str) -> None:
    for i, c in enumerate(sql):
        if " " <= c <= "~" or c in "\t\n\r":
            continue
        if unicodedata.category(c) in _CATEGORIAS_INVISIBLES:
            raise SQLRechazado(
                f"Carácter invisible o de control no permitido (U+{ord(c):04X}) en la posición {i}: "
                "escribe el SQL con espacios y saltos de línea normales"
            )


def _nombre_funcion(nodo: exp.Expression) -> str:
    return (nodo.name if isinstance(nodo, exp.Anonymous) else nodo.sql_name()) or ""


def _referencias_a_cte(arbol: exp.Expression) -> set[int]:
    """Identidad de los nodos ``Table`` que, en su propio alcance, apuntan a una CTE y no a una tabla real."""
    refs: set[int] = set()
    try:
        alcances = traverse_scope(arbol)
    except Exception:  # noqa: BLE001 - si sqlglot no puede resolver los alcances, ninguna tabla queda exenta
        return set()
    for alcance in alcances:
        ctes = {n.lower() for n in alcance.cte_sources}
        for t in alcance.tables:
            if not t.args.get("db") and not t.args.get("catalog") and t.name.lower() in ctes:
                refs.add(id(t))
    return refs - _autorreferencias_reales(arbol)


def _autorreferencias_reales(arbol: exp.Expression) -> set[int]:
    """Nodos ``Table`` que nombran a la CTE dentro de la que están y que el motor resuelve contra la tabla real.

    Dentro de su propia definición, el nombre de una CTE solo se refiere a ella misma en el término recursivo
    (el lado derecho del UNION de una ``WITH RECURSIVE``). En el ancla, y en toda CTE que no es recursiva, el
    motor busca una tabla real con ese nombre: esas referencias no quedan exentas de la lista de tablas.
    """
    reales: set[int] = set()
    for cte in arbol.find_all(exp.CTE):
        nombre = (cte.alias_or_name or "").lower()
        cuerpo = cte.this
        con = cte.parent
        recursiva = isinstance(con, exp.With) and bool(con.args.get("recursive"))
        if recursiva and isinstance(cuerpo, exp.SetOperation):
            zona = cuerpo.this  # el ancla
        else:
            zona = cuerpo
        if zona is None:
            continue
        for t in zona.find_all(exp.Table):
            if t.name.lower() == nombre and not t.args.get("db") and not t.args.get("catalog"):
                reales.add(id(t))
    return reales


@lru_cache(maxsize=1)
def _objetos_del_sistema() -> frozenset[str]:
    """Nombres de las tablas y vistas internas del motor que se alcanzan sin escribir un esquema."""
    con = duckdb.connect(":memory:")
    try:
        filas = con.execute(
            "SELECT view_name FROM duckdb_views() WHERE schema_name <> 'information_schema' "
            "UNION SELECT table_name FROM duckdb_tables()"
        ).fetchall()
    finally:
        con.close()
    return frozenset(f[0].lower() for f in filas)


def _reservados(extra: set[str] | frozenset[str] | None = None) -> set[str]:
    """Nombres que una CTE no puede usar: los de objetos reales que no están publicados."""
    return set(_objetos_del_sistema()) | {TABLA_META.lower()} | {n.lower() for n in (extra or ())}


def validar(
    sql: str, tablas_permitidas: set[str] | None = None, reservados: set[str] | frozenset[str] | None = None
) -> tuple[exp.Expression, set[str]]:
    """Capa 1. Devuelve (árbol, tablas reales usadas) o lanza ``SQLRechazado``.

    ``reservados``: nombres de objetos de la base que no están publicados (los conoce el ejecutor al abrirla).
    """
    permitidas = tablas_permitidas or _tablas_permitidas()
    prohibidos_cte = _reservados(reservados) - permitidas
    sentencias = _analizar(sql)
    if len(sentencias) != 1:
        raise SQLRechazado("Solo se permite una sentencia")
    arbol = sentencias[0]
    if not isinstance(arbol, exp.Query):
        raise SQLRechazado(f"Solo se permite SELECT (llegó {type(arbol).__name__})")
    try:
        usadas = _revisar(arbol, permitidas, prohibidos_cte)
    except RecursionError as e:
        raise SQLRechazado("SQL demasiado anidado") from e
    # segunda opinión: lo que ve el analizador del motor en ese mismo texto
    usadas |= revisar_con_el_motor(sql, permitidas, prohibidos_cte)
    return arbol, usadas


def _revisar(arbol: exp.Expression, permitidas: set[str], prohibidos_cte: set[str]) -> set[str]:
    for nodo in arbol.walk():
        if isinstance(nodo, _TIPOS_PROHIBIDOS):
            raise SQLRechazado(f"Sentencia no permitida: {type(nodo).__name__}")
        if isinstance(nodo, (exp.Into,)):
            raise SQLRechazado("SELECT ... INTO no está permitido")
        if isinstance(nodo, exp.Lateral) and not isinstance(nodo.this, (exp.Subquery, exp.Unnest)):
            raise SQLRechazado("Fuente de datos no permitida (función de tabla tras LATERAL)")
        if isinstance(nodo, (exp.Anonymous, exp.Func)):
            nombre = _nombre_funcion(nodo)
            if nombre and _FUNCION_PROHIBIDA.match(nombre):
                raise SQLRechazado(f"Función no permitida: {nombre}")
            _revisar_tamano(nodo, nombre.lower())
        elif isinstance(nodo, exp.DPipe):
            _revisar_tamano(nodo, "")
        if isinstance(nodo, exp.Placeholder) or isinstance(nodo, exp.Parameter):
            raise SQLRechazado("Parámetros no permitidos")
        if isinstance(nodo, exp.CTE):
            _revisar_nombre_cte(nodo.alias_or_name or "", prohibidos_cte)
    de_cte = _referencias_a_cte(arbol)
    usadas: set[str] = set()
    for t in arbol.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise SQLRechazado("Fuente de datos no permitida (función de tabla o archivo)")
        if t.args.get("db") or t.args.get("catalog"):
            raise SQLRechazado("No se permiten nombres con esquema o catálogo")
        if id(t) in de_cte:
            continue
        nombre = t.name.lower()
        if nombre not in permitidas:
            raise SQLRechazado(f"Tabla no permitida: {t.name}")
        usadas.add(nombre)
    return usadas


def _revisar_nombre_cte(nombre: str, prohibidos_cte: set[str]) -> None:
    if _NOMBRE_DE_SISTEMA.match(nombre) or nombre.lower() in prohibidos_cte:
        raise SQLRechazado(
            f"Nombre de CTE no permitido: {nombre} (es el de un objeto del motor o de la base; usa otro)"
        )


# -- segunda opinión: el analizador del propio motor --

_ANALIZADOR: list[duckdb.DuckDBPyConnection] = []
_CERROJO_ANALIZADOR = threading.Lock()
# Formas que puede tener una fuente de datos en el árbol del motor. Cualquier otra (SHOW, DESCRIBE...) se rechaza.
_REFERENCIAS_PERMITIDAS = {"BASE_TABLE", "SUBQUERY", "JOIN", "EMPTY", "EXPRESSION_LIST", "PIVOT", "TABLE_FUNCTION"}


def _arbol_del_motor(sql: str) -> dict:
    """El SQL analizado por DuckDB (``json_serialize_sql``), sin ejecutarlo. Solo sabe serializar sentencias SELECT."""
    with _CERROJO_ANALIZADOR:
        try:
            if not _ANALIZADOR:
                _ANALIZADOR.append(duckdb.connect(":memory:"))
            texto = _ANALIZADOR[0].execute("SELECT json_serialize_sql(?::VARCHAR)", [sql]).fetchall()[0][0]
        except duckdb.Error as e:
            raise SQLRechazado(f"El motor no pudo analizar el SQL: {_limpio(e)}") from e
    try:
        arbol = json.loads(texto)
    except (ValueError, RecursionError) as e:
        raise SQLRechazado("SQL demasiado anidado") from e
    if not isinstance(arbol, dict) or arbol.get("error"):
        motivo = " ".join(str((arbol or {}).get("error_message", "")).split())[:240] if isinstance(arbol, dict) else ""
        raise SQLRechazado(f"El motor no pudo analizar el SQL: {motivo or 'no es una sentencia SELECT'}")
    return arbol


def revisar_con_el_motor(sql: str, permitidas: set[str], prohibidos_cte: set[str] | None = None) -> set[str]:
    """Aplica las reglas de la capa 1 al árbol que produce el analizador de DuckDB. Devuelve las tablas publicadas que ve.

    No decide alcances: toda tabla debe ser una publicada o una CTE de la consulta, y ninguna CTE puede llamarse
    como un objeto real que no está publicado. Así, se resuelva como se resuelva un nombre, lo leído está permitido.
    """
    prohibidos = _reservados() - permitidas if prohibidos_cte is None else prohibidos_cte
    arbol = _arbol_del_motor(sql)
    if len(arbol.get("statements") or []) != 1:
        raise SQLRechazado("Solo se permite una sentencia")
    tablas: list[str] = []
    ctes: set[str] = set()
    pendientes: list = [arbol]
    while pendientes:
        o = pendientes.pop()
        if isinstance(o, list):
            pendientes.extend(o)
            continue
        if not isinstance(o, dict):
            continue
        pendientes.extend(o.values())
        for par in (o.get("cte_map") or {}).get("map") or []:
            nombre = str(par.get("key", ""))
            _revisar_nombre_cte(nombre, prohibidos)
            ctes.add(nombre.lower())
        if "function_name" in o:
            nombre = str(o["function_name"])
            if _FUNCION_PROHIBIDA.match(nombre):
                raise SQLRechazado(f"Función no permitida: {nombre}")
        if "sample" in o and "class" not in o and "cte_map" not in o:  # es una fuente de datos (FROM, JOIN...)
            tipo = o.get("type")
            if tipo not in _REFERENCIAS_PERMITIDAS:
                raise SQLRechazado(f"Fuente de datos no permitida ({tipo})")
            if tipo == "TABLE_FUNCTION":
                funcion = o.get("function") or {}
                if str(funcion.get("function_name", "")).lower() not in _FUNCIONES_DE_TABLA_PERMITIDAS:
                    raise SQLRechazado("Fuente de datos no permitida (función de tabla o archivo)")
            if tipo == "BASE_TABLE":
                if o.get("schema_name") or o.get("catalog_name"):
                    raise SQLRechazado("No se permiten nombres con esquema o catálogo")
                tablas.append(str(o.get("table_name", "")))
    usadas: set[str] = set()
    for t in tablas:
        if t.lower() in permitidas:
            if t.lower() not in ctes:
                usadas.add(t.lower())
        elif t.lower() not in ctes:
            raise SQLRechazado(f"Tabla no permitida: {t}")
    return usadas


# -- tamaños: complemento, no defensa --


def _argumentos(nodo: exp.Expression) -> list[exp.Expression]:
    if isinstance(nodo, exp.Anonymous):
        return [a for a in nodo.expressions if isinstance(a, exp.Expression)]
    args: list[exp.Expression] = []
    for clave in nodo.arg_types:
        valor = nodo.args.get(clave)
        for v in valor if isinstance(valor, list) else [valor]:
            if isinstance(v, exp.Expression):
                args.append(v)
    return args


def _cota(e: exp.Expression | None) -> float | None:
    """Cota superior del valor absoluto de una expresión numérica, o ``None`` si depende de los datos."""
    if e is None:
        return None
    if isinstance(e, exp.Literal):
        try:
            return abs(float(e.this))
        except ValueError:
            return None
    if isinstance(e, exp.Null):
        return 0.0
    if isinstance(e, (exp.Paren, exp.Cast, exp.TryCast, exp.Neg, exp.Abs, exp.Round, exp.Floor, exp.Ceil)):
        return _cota(e.this)
    if isinstance(e, (exp.Mul, exp.Add, exp.Sub, exp.Pow)):
        a, b = _cota(e.this), _cota(e.expression)
        if a is None or b is None:
            return None
        try:
            return a * b if isinstance(e, exp.Mul) else (a**b if isinstance(e, exp.Pow) else a + b)
        except OverflowError:
            return float("inf")
    if isinstance(e, (exp.Div, exp.IntDiv)):
        a, b = _cota(e.this), _cota(e.expression)
        return a if a is not None and b is not None and b >= 1 else None
    if isinstance(e, exp.Mod):
        return _cota(e.expression)
    if isinstance(e, (exp.Least, exp.Greatest)):
        cotas = [_cota(x) for x in [e.this, *e.expressions]]
        if isinstance(e, exp.Least):
            conocidas = [c for c in cotas if c is not None]
            return min(conocidas) if conocidas else None
        return None if any(c is None for c in cotas) else max(c for c in cotas if c is not None)
    return None


def _largo(e: exp.Expression) -> float:
    """Cota del tamaño de un argumento que es contenido (texto o lista). Lo que viene de los datos cuenta como 1."""
    if isinstance(e, exp.Literal):
        return float(len(str(e.this))) if e.is_string else 1.0
    if isinstance(e, (exp.Paren, exp.Cast, exp.TryCast)):
        return _largo(e.this)
    if isinstance(e, (exp.DPipe, exp.Concat)):
        return sum(_largo(x) for x in _argumentos(e))
    if isinstance(e, (exp.Anonymous, exp.Func)):
        nombre = _nombre_funcion(e).lower()
        if nombre in _AMPLIFICADORAS:
            return _tamano(e, nombre)
        if isinstance(e, (exp.Replace, exp.RegexpReplace)):
            return _largo(e.this) * max(1.0, _largo(e.args["replacement"]) if e.args.get("replacement") else 1.0)
    return 1.0


def _tamano(nodo: exp.Expression, nombre: str) -> float:
    """Tamaño máximo de lo que fabrica una función amplificadora; lanza ``SQLRechazado`` si no cabe o no se sabe."""
    contenido = _AMPLIFICADORAS[nombre]
    args = _argumentos(nodo)
    tamanos, largo = [], 1.0
    for i, a in enumerate(args):
        if i in contenido:
            largo = max(largo, _largo(a))
            continue
        cota = _cota(a)
        if cota is None:
            raise SQLRechazado(
                f"`{nombre}` necesita un tamaño fijo: escribe un número de hasta {MAX_ARGUMENTO:,} o acótalo con "
                "least(expresión, 1000)"
            )
        tamanos.append(cota)
    total = max(tamanos, default=1.0) * largo
    if total > MAX_ARGUMENTO:
        raise SQLRechazado(
            f"`{nombre}` con un tamaño de {total:,.0f} (elementos o caracteres): el máximo permitido es "
            f"{MAX_ARGUMENTO:,}"
        )
    return total


_ANCHO_EN_FORMATO = re.compile(r"\d{4,}")


def _revisar_formato(nodo: exp.Expression) -> None:
    """``printf`` y ``format`` con un ancho enorme fabrican un texto de ese tamaño: el formato debe ser fijo y corto."""
    formato = nodo.this
    if not (isinstance(formato, exp.Literal) and formato.is_string):
        raise SQLRechazado("El formato de `printf` o `format` debe ser un texto fijo (entre comillas)")
    texto = str(formato.this)
    if re.search(r"%[^a-zA-Z%]*\*", texto) or re.search(r"\{[^{}]*\{", texto.replace("{{", "")):
        raise SQLRechazado("`printf` y `format` no aceptan un ancho que venga de otro argumento")
    if any(int(n) > MAX_ANCHO_FORMATO for n in _ANCHO_EN_FORMATO.findall(texto)):
        raise SQLRechazado(f"`printf` o `format` con un ancho mayor a {MAX_ANCHO_FORMATO:,}")


def _revisar_tamano(nodo: exp.Expression, nombre: str) -> None:
    if nombre in _AMPLIFICADORAS:
        _tamano(nodo, nombre)
    elif isinstance(nodo, exp.Format) or nombre in ("printf", "format"):
        _revisar_formato(nodo)
    elif isinstance(nodo, (exp.Replace, exp.RegexpReplace, exp.DPipe, exp.Concat)):
        if _largo(nodo) > MAX_ARGUMENTO:
            raise SQLRechazado(f"La consulta fabricaría un texto de más de {MAX_ARGUMENTO:,} caracteres")


def columnas_referidas(arbol: exp.Expression) -> set[str]:
    """Columnas que nombra la consulta, en minúsculas; ``"*"`` si pide todas (``count(*)`` no cuenta).

    También es «todas» ``COLUMNS(...)`` (elige columnas por patrón) y nombrar una tabla o su alias como si fuera
    una columna (``SELECT m FROM municipio m`` devuelve la fila completa).
    """
    cols = {c.name.lower() for c in arbol.find_all(exp.Column) if c.name}
    if any(not isinstance(e.parent, exp.Count) for e in arbol.find_all(exp.Star)):
        cols.add("*")
    if arbol.find(exp.Columns) is not None:
        cols.add("*")
    nombres_de_tabla = {t.alias_or_name.lower() for t in arbol.find_all(exp.Table) if t.alias_or_name}
    if any(not c.table and c.name.lower() in nombres_de_tabla for c in arbol.find_all(exp.Column)):
        cols.add("*")
    return cols


def _sin_cola(sql: str) -> str:
    """El SQL sin los ``;`` ni los comentarios del final (se corta en el último token real)."""
    from sqlglot.dialects.duckdb import DuckDB
    from sqlglot.tokens import TokenType

    try:
        tokens = DuckDB().tokenize(sql)
    except sqlglot.errors.SqlglotError as e:
        raise SQLRechazado(f"No se pudo analizar el SQL: {_limpio(e)}") from e
    while tokens and tokens[-1].token_type == TokenType.SEMICOLON:
        tokens.pop()
    if not tokens:
        raise SQLRechazado("SQL vacío")
    return sql[: tokens[-1].end + 1]


def envolver_limite(sql: str, limite: int = MAX_FILAS_MODELO + 1) -> str:
    """Deja el SQL listo para el motor: sin cola y, si no trae LIMIT propio, envuelto con ``LIMIT limite``.

    El cierre va en su propia línea: así un comentario ``--`` al final del SQL no se come el paréntesis.
    """
    cuerpo = _sin_cola(sql)
    sentencias = _analizar(cuerpo)
    if len(sentencias) == 1 and sentencias[0].args.get("limit") is not None:
        return cuerpo
    return f"SELECT * FROM (\n{cuerpo}\n) AS _r LIMIT {int(limite)}"


_SELLADAS: dict[str, duckdb.DuckDBPyConnection] = {}
_CERROJOS: dict[int, threading.RLock] = {}
_CERROJO_GLOBAL = threading.Lock()


def _cerrojo_de(con: duckdb.DuckDBPyConnection) -> threading.RLock:
    """Un cerrojo por conexión: DuckDB no admite dos consultas a la vez en la misma conexión."""
    with _CERROJO_GLOBAL:
        return _CERROJOS.setdefault(id(con), threading.RLock())


def conectar_sellado(ruta_db: str | Path, memoria: str = "2GB", hilos: int = 2) -> duckdb.DuckDBPyConnection:
    """Capa 2. Conexión de solo lectura, sin red ni archivos y con la configuración bloqueada.

    DuckDB bloquea la configuración de toda la instancia, pero ``geometry_always_xy`` es de cada sesión: por eso
    se reutiliza la conexión ya sellada de esta base en este proceso (una por base) y las consultas se turnan
    con un cerrojo (ver ``EjecutorSeguro``).
    """
    clave = str(Path(ruta_db).resolve())
    with _CERROJO_GLOBAL:
        previa = _SELLADAS.get(clave)
    if previa is not None:
        try:
            with _cerrojo_de(previa):
                previa.sql("SELECT 1").fetchall()
            return previa
        except duckdb.Error:
            with _CERROJO_GLOBAL:
                _SELLADAS.pop(clave, None)
                _CERROJOS.pop(id(previa), None)
    con = duckdb.connect(str(ruta_db), read_only=True)
    try:
        cargar_spatial(con)  # antes de cerrar el acceso externo (si falta, se instala aquí)
    except ExtensionNoDisponible as e:
        con.close()
        raise SQLFallo(str(e)) from e
    ajustes = [
        "SET geometry_always_xy = true",
        f"SET memory_limit = '{memoria}'",
        f"SET threads = {hilos}",
        "SET enable_external_access = false",
        "SET lock_configuration = true",  # al final: después nadie puede cambiar nada
    ]
    for a_ in ajustes:
        try:
            con.sql(a_)
        except duckdb.Error as e:
            # Otra conexión del mismo proceso ya selló esta base (la configuración es de la instancia): está igual de sellada.
            if "locked" not in str(e) and "already" not in str(e).lower():
                raise
    with _CERROJO_GLOBAL:
        _SELLADAS[clave] = con
    return con


_TANDA = 64  # filas que se leen del motor de una vez cuando hay que recortar celdas


def _recortar_fila(fila: tuple, max_celda: int) -> tuple[tuple, int, int]:
    """(fila con las celdas enormes recortadas, cuántas se recortaron, peso aproximado en caracteres)."""
    from .salida import celda

    nueva, cortes, peso = [], 0, 2
    for v in fila:
        c, corto = celda(v, max_celda)
        cortes += corto
        peso += (len(c) if isinstance(c, str) else len(str(c))) + 4
        nueva.append(c)
    return tuple(nueva), cortes, peso


def _error_del_motor(e: Exception) -> str:
    """Mensaje del motor sin los consejos que aquí no se pueden seguir (la configuración está bloqueada)."""
    texto = str(e)
    texto = re.sub(r"\s*Database is launched in in-memory mode.*", "", texto, flags=re.DOTALL)
    texto = re.sub(
        r"\s*(Possible solutions:|In-memory databases can|You can try increasing|Use SET ).*",
        "",
        texto,
        flags=re.DOTALL,
    )
    return texto[:400]


@dataclass
class Resultado:
    columnas: list[str]
    filas: list[tuple]
    truncado: bool = False
    tablas: set[str] = field(default_factory=set)
    sql_ejecutado: str = ""
    columnas_sql: set[str] | None = None  # columnas que nombra el SQL ("*" = todas); None = no se sabe
    celdas_recortadas: int = 0  # solo si se pidió `max_celda`: celdas enormes que se cortaron al leerlas
    filas_omitidas: int = 0  # solo si se pidió `max_total`: filas que no cupieron en el tamaño total

    def como_dicts(self) -> list[dict]:
        return [dict(zip(self.columnas, f, strict=False)) for f in self.filas]


class EjecutorSeguro:
    """Ejecuta una consulta a la vez, con las dos capas y límite de tiempo, en este mismo proceso."""

    def __init__(
        self,
        ruta_db: str | Path | None = None,
        con: duckdb.DuckDBPyConnection | None = None,
        tiempo_max_s: float = TIEMPO_MAX_S,
        tablas_extra: set[str] | None = None,
    ):
        self.con = con or conectar_sellado(ruta_db)
        self.tiempo_max_s = tiempo_max_s
        self.tablas = _tablas_permitidas(tablas_extra)
        self._cerrojo = _cerrojo_de(self.con)
        self.reservados = self._objetos_no_publicados()

    def _objetos_no_publicados(self) -> set[str]:
        """Tablas y vistas que existen en esta base y no están publicadas: una CTE no puede llamarse como ellas."""
        try:
            with self._cerrojo:
                filas = self.con.execute(
                    "SELECT table_name FROM duckdb_tables() UNION SELECT view_name FROM duckdb_views() "
                    "WHERE schema_name <> 'information_schema'"
                ).fetchall()
        except duckdb.Error:
            return set()
        return {f[0].lower() for f in filas} - self.tablas

    def consultar(
        self,
        sql: str,
        max_filas: int = MAX_FILAS_MODELO,
        validar_antes: bool = True,
        max_celda: int | None = None,
        max_total: int | None = None,
    ) -> Resultado:
        """Ejecuta una consulta SELECT. ``max_celda`` y ``max_total`` (caracteres) recortan las celdas enormes y el
        total al ir leyendo las filas: así una respuesta gigante no llega entera a quien llama (ver ``salida``)."""
        tablas: set[str] = set()
        columnas: set[str] | None = None
        if validar_antes:
            arbol, tablas = validar(sql, self.tablas, self.reservados)
            columnas = columnas_referidas(arbol)
        final = envolver_limite(sql, max_filas + 1)
        if validar_antes and final != sql:
            # lo que se ejecuta es `final`, no `sql`: el analizador del motor también lo revisa
            tablas |= revisar_con_el_motor(final, self.tablas, _reservados(self.reservados) - self.tablas)
        r = self._ejecutar(final, max_filas, tablas, max_celda, max_total)
        r.columnas_sql = columnas
        return r

    def columnas_de(self, tabla: str) -> list[tuple[str, str]]:
        """(columna, tipo) de una tabla publicada. Uso interno: el nombre se valida contra la lista permitida."""
        if tabla.lower() not in self.tablas:
            raise SQLRechazado(f"Tabla no permitida: {tabla}")
        r = self._ejecutar(f'SELECT column_name, column_type FROM (DESCRIBE "{tabla.lower()}")', 5000, set())
        return [(f[0], str(f[1])) for f in r.filas]

    def _ejecutar(
        self,
        final: str,
        max_filas: int,
        tablas: set[str],
        max_celda: int | None = None,
        max_total: int | None = None,
    ) -> Resultado:
        # El cerrojo cubre execute, description y fetch: sin él, dos hilos reciben «connection is busy»,
        # resultados vacíos o las filas de la consulta del otro.
        if not self._cerrojo.acquire(timeout=max(30.0, self.tiempo_max_s * 4)):
            raise SQLFallo("El motor sigue ocupado con otra consulta; vuelve a intentarlo en unos segundos")
        vigente = [True]
        vencio = threading.Event()
        guarda = threading.Lock()

        def cortar() -> None:
            with guarda:  # solo se interrumpe la consulta propia, nunca la siguiente de otro hilo
                if vigente[0]:
                    vencio.set()
                    self.con.interrupt()

        temporizador = threading.Timer(self.tiempo_max_s, cortar)
        temporizador.daemon = True
        temporizador.start()
        filas: list[tuple] = []
        recortadas = omitidas = usado = leidas = 0
        try:
            rel = self.con.execute(final)
            columnas = [d[0] for d in rel.description]
            if max_celda is None:
                filas = [tuple(f) for f in rel.fetchmany(max_filas + 1)]
                leidas = len(filas)
                filas = filas[:max_filas]
            else:
                # por tandas: una fila gigante se recorta antes de leer la siguiente y no se acumulan enteras
                while leidas <= max_filas:
                    tanda = rel.fetchmany(min(_TANDA, max_filas + 1 - leidas))
                    if not tanda:
                        break
                    for cruda in tanda:
                        leidas += 1
                        if leidas > max_filas:
                            break  # la fila de más solo sirve para saber que había otra
                        fila, cortes, peso = _recortar_fila(cruda, max_celda)
                        if max_total is not None and filas and usado + peso > max_total:
                            omitidas += 1
                            continue
                        usado += peso
                        recortadas += cortes
                        filas.append(fila)
        except duckdb.InterruptException as e:
            raise SQLFallo(f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló") from e
        except duckdb.Error as e:
            if vencio.is_set():
                raise SQLFallo(f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló") from e
            raise SQLFallo(_error_del_motor(e)) from e
        finally:
            with guarda:
                vigente[0] = False
            temporizador.cancel()
            self._cerrojo.release()
        return Resultado(columnas, filas, leidas > max_filas, tablas, final, None, recortadas, omitidas)

    def cerrar(self) -> None:
        with self._cerrojo:
            self.con.close()
        with _CERROJO_GLOBAL:
            for clave, con in list(_SELLADAS.items()):
                if con is self.con:
                    _SELLADAS.pop(clave, None)
            _CERROJOS.pop(id(self.con), None)


# ---------------------------------------------------------------------------------------------------------
# Ejecutor aislado: el motor en un proceso hijo que se puede matar
# ---------------------------------------------------------------------------------------------------------


def _escribir(canal, obj) -> None:
    datos = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    canal.write(struct.pack(">Q", len(datos)))
    canal.write(datos)
    canal.flush()


def _leer(canal):
    cabecera = canal.read(8)
    if len(cabecera) < 8:
        raise EOFError
    (n,) = struct.unpack(">Q", cabecera)
    datos = canal.read(n)
    if len(datos) < n:
        raise EOFError
    return pickle.loads(datos)  # noqa: S301 - el otro extremo es este mismo paquete (proceso hijo propio)


class EjecutorAislado:
    """Misma interfaz que ``EjecutorSeguro``, con el motor en un proceso hijo.

    La capa 1 se aplica aquí y otra vez en el hijo. Si el hijo no contesta en ``tiempo_max_s + gracia_s`` (el
    motor no supo interrumpirse) o pasa de ``memoria_max_mb``, se mata y la siguiente consulta levanta otro.
    """

    def __init__(
        self,
        ruta_db: str | Path,
        tiempo_max_s: float = TIEMPO_MAX_S,
        gracia_s: float = GRACIA_S,
        memoria_max_mb: int = MEMORIA_MAX_MB,
        tablas_extra: set[str] | None = None,
    ):
        self.ruta_db = str(ruta_db)
        self.tiempo_max_s = tiempo_max_s
        self.gracia_s = gracia_s
        self.memoria_max_mb = memoria_max_mb
        self.tablas_extra = set(tablas_extra or set())
        self.tablas = _tablas_permitidas(tablas_extra)
        self._proceso: subprocess.Popen | None = None
        self._cerrojo = threading.Lock()
        atexit.register(self.cerrar)

    # -- proceso hijo --

    def _levantar(self) -> subprocess.Popen:
        if self._proceso is not None and self._proceso.poll() is None:
            return self._proceso
        orden = [
            sys.executable,
            "-m",
            "pregunta_al_censo.herramientas.trabajador_sql",
            self.ruta_db,
            str(self.tiempo_max_s),
            str(self.memoria_max_mb),
            ",".join(sorted(self.tablas_extra)),
        ]
        banderas = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            p = subprocess.Popen(  # noqa: S603 - orden fija: este mismo intérprete y este mismo paquete
                orden, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=banderas
            )
        except OSError as e:
            raise SQLFallo(f"No se pudo iniciar el motor aislado: {e}") from e
        arranque = threading.Timer(60.0, p.kill)
        arranque.daemon = True
        arranque.start()
        try:
            saludo = _leer(p.stdout)
        except (EOFError, OSError, pickle.UnpicklingError) as e:
            p.kill()
            raise SQLFallo("El motor aislado no arrancó (¿la base está dañada o en uso?)") from e
        finally:
            arranque.cancel()
        if saludo[0] != "listo":
            p.kill()
            raise SQLFallo(f"El motor aislado no arrancó: {saludo[-1]}")
        self._proceso = p
        return p

    def _pedir(self, pedido: dict):
        if not self._cerrojo.acquire(timeout=max(60.0, (self.tiempo_max_s + self.gracia_s) * 4)):
            raise SQLFallo("El motor sigue ocupado con otra consulta; vuelve a intentarlo en unos segundos")
        try:
            p = self._levantar()
            matado = threading.Event()

            def matar() -> None:
                matado.set()
                p.kill()

            guardian = threading.Timer(self.tiempo_max_s + self.gracia_s, matar)
            guardian.daemon = True
            guardian.start()
            try:
                _escribir(p.stdin, pedido)
                respuesta = _leer(p.stdout)
            except (EOFError, OSError, pickle.UnpicklingError) as e:
                p.kill()
                codigo = p.wait()
                self._proceso = None
                if matado.is_set():
                    raise SQLFallo(
                        f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló (se reinició el motor)"
                    ) from e
                if codigo == SALIDA_POR_MEMORIA:
                    raise SQLFallo(
                        f"La consulta usó más de {self.memoria_max_mb:,} MB de memoria y se canceló (se reinició el motor)"
                    ) from e
                raise SQLFallo("El motor se cerró de forma inesperada y se canceló la consulta") from e
            finally:
                guardian.cancel()
        finally:
            self._cerrojo.release()
        if respuesta[0] == "ok":
            return respuesta[1]
        clase = SQLRechazado if respuesta[1] == "SQLRechazado" else SQLFallo
        raise clase(respuesta[2])

    # -- interfaz --

    def consultar(
        self,
        sql: str,
        max_filas: int = MAX_FILAS_MODELO,
        validar_antes: bool = True,
        max_celda: int | None = None,
        max_total: int | None = None,
    ) -> Resultado:
        if validar_antes:
            validar(sql, self.tablas)  # rechazo inmediato, sin ir al hijo
        pedido = {"op": "consultar", "sql": sql, "max_filas": max_filas, "validar": validar_antes}
        return self._pedir({**pedido, "max_celda": max_celda, "max_total": max_total})

    def columnas_de(self, tabla: str) -> list[tuple[str, str]]:
        if tabla.lower() not in self.tablas:
            raise SQLRechazado(f"Tabla no permitida: {tabla}")
        return self._pedir({"op": "columnas", "tabla": tabla})

    def cerrar(self) -> None:
        p, self._proceso = self._proceso, None
        if p is None:
            return
        try:
            p.stdin.close()
            p.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
        finally:
            for canal in (p.stdout, p.stdin):
                try:
                    canal.close()
                except OSError:
                    pass
