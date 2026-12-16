"""Ejecutor de SQL de solo lectura, en dos capas independientes.

Capa 1: análisis con sqlglot (una sola sentencia SELECT, solo tablas publicadas, sin funciones
        que lean archivos o red).
Capa 2: motor DuckDB sellado (base ``read_only``, ``enable_external_access=false`` y configuración
        bloqueada), con límite de tiempo, memoria y filas.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp

from ..esquema import TABLAS_AUXILIARES, TABLAS_VISIBLES

MAX_FILAS_MODELO = 200
LIMITE_POR_OMISION = 1000
TIEMPO_MAX_S = 10.0


class SQLRechazado(Exception):
    """El SQL no pasó el análisis (capa 1)."""


class SQLFallo(Exception):
    """El motor falló o excedió sus límites (capa 2)."""


# Funciones que leen archivos, red o el sistema, o que revelan configuración.
_FUNCION_PROHIBIDA = re.compile(
    r"^(read_.*|.*_scan|st_read.*|st_drivers|glob|query|query_table|sniff_.*|getenv|current_setting|"
    r"duckdb_.*|pragma_.*|parquet_.*|json_read.*|http.*|load_extension|install_extension|"
    r"write_.*|copy_.*|export_.*|which_secret|list_files|file_.*|from_.*file.*|shapefile.*|"
    r"st_write|st_readosm|st_readshp|iceberg_.*|delta_.*|excel.*|sqlite_.*|postgres_.*|mysql_.*|"
    r"checkpoint|force_checkpoint|enable_.*|disable_.*|set_.*|reset_.*)$",
    re.IGNORECASE,
)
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


def validar(sql: str, tablas_permitidas: set[str] | None = None) -> tuple[exp.Expression, set[str]]:
    """Capa 1. Devuelve (árbol, tablas usadas) o lanza ``SQLRechazado``."""
    permitidas = tablas_permitidas or _tablas_permitidas()
    if not sql or not sql.strip():
        raise SQLRechazado("SQL vacío")
    if "\x00" in sql:
        raise SQLRechazado("Carácter nulo en el SQL")
    try:
        sentencias = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SQLRechazado(f"No se pudo analizar el SQL: {str(e)[:200]}") from e
    if len(sentencias) != 1:
        raise SQLRechazado("Solo se permite una sentencia")
    arbol = sentencias[0]
    if not isinstance(arbol, (exp.Select, exp.Union, exp.Subquery, exp.With)) and not isinstance(arbol, exp.Query):
        raise SQLRechazado(f"Solo se permite SELECT (llegó {type(arbol).__name__})")
    for nodo in arbol.walk():
        if isinstance(nodo, _TIPOS_PROHIBIDOS):
            raise SQLRechazado(f"Sentencia no permitida: {type(nodo).__name__}")
        if isinstance(nodo, (exp.Into,)):
            raise SQLRechazado("SELECT ... INTO no está permitido")
        if isinstance(nodo, (exp.Anonymous, exp.Func)):
            nombre = nodo.name if isinstance(nodo, exp.Anonymous) else nodo.sql_name()
            if nombre and _FUNCION_PROHIBIDA.match(nombre):
                raise SQLRechazado(f"Función no permitida: {nombre}")
        if isinstance(nodo, exp.Placeholder) or isinstance(nodo, exp.Parameter):
            raise SQLRechazado("Parámetros no permitidos")
    ctes = {c.alias_or_name.lower() for c in arbol.find_all(exp.CTE)}
    usadas: set[str] = set()
    for t in arbol.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise SQLRechazado("Fuente de datos no permitida (función de tabla o archivo)")
        if t.args.get("db") or t.args.get("catalog"):
            raise SQLRechazado("No se permiten nombres con esquema o catálogo")
        nombre = t.name.lower()
        if nombre in ctes:
            continue
        if nombre not in permitidas:
            raise SQLRechazado(f"Tabla no permitida: {t.name}")
        usadas.add(nombre)
    return arbol, usadas


def envolver_limite(sql: str, limite: int = LIMITE_POR_OMISION) -> str:
    arbol = sqlglot.parse_one(sql, read="duckdb")
    if arbol.args.get("limit") is not None:
        return sql.rstrip().rstrip(";")
    return f"SELECT * FROM ({sql.rstrip().rstrip(';')}) AS _r LIMIT {limite}"


_SELLADAS: dict[str, duckdb.DuckDBPyConnection] = {}


def conectar_sellado(ruta_db: str | Path, memoria: str = "2GB", hilos: int = 2) -> duckdb.DuckDBPyConnection:
    """Capa 2. Conexión de solo lectura, sin red ni archivos y con la configuración bloqueada.

    DuckDB bloquea la configuración de toda la instancia, pero ``geometry_always_xy`` es de cada sesión: por eso
    se reutiliza la conexión ya sellada de esta base en este proceso (una por base).
    """
    clave = str(Path(ruta_db).resolve())
    previa = _SELLADAS.get(clave)
    if previa is not None:
        try:
            previa.sql("SELECT 1").fetchall()
            return previa
        except duckdb.Error:
            _SELLADAS.pop(clave, None)
    con = duckdb.connect(str(ruta_db), read_only=True)
    ajustes = [
        "LOAD spatial",  # antes de cerrar el acceso externo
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
    _SELLADAS[clave] = con
    return con


@dataclass
class Resultado:
    columnas: list[str]
    filas: list[tuple]
    truncado: bool = False
    tablas: set[str] = field(default_factory=set)
    sql_ejecutado: str = ""

    def como_dicts(self) -> list[dict]:
        return [dict(zip(self.columnas, f, strict=False)) for f in self.filas]


class EjecutorSeguro:
    """Ejecuta una consulta a la vez, con las dos capas y límites de tiempo."""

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

    def consultar(self, sql: str, max_filas: int = MAX_FILAS_MODELO, validar_antes: bool = True) -> Resultado:
        tablas: set[str] = set()
        if validar_antes:
            _, tablas = validar(sql, self.tablas)
        final = envolver_limite(sql)
        cur = self.con  # la misma conexión: los ajustes (p. ej. geometry_always_xy) son por sesión
        temporizador = threading.Timer(self.tiempo_max_s, self.con.interrupt)
        temporizador.start()
        try:
            rel = cur.execute(final)
            columnas = [d[0] for d in rel.description]
            filas = rel.fetchmany(max_filas + 1)
        except duckdb.InterruptException as e:
            raise SQLFallo(f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló") from e
        except duckdb.Error as e:
            raise SQLFallo(str(e)[:400]) from e
        finally:
            temporizador.cancel()
        truncado = len(filas) > max_filas
        return Resultado(columnas, [tuple(f) for f in filas[:max_filas]], truncado, tablas, final)

    def cerrar(self) -> None:
        self.con.close()
