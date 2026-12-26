"""Ejecutor de SQL de solo lectura, en dos capas independientes.

Capa 1: análisis con sqlglot (una sola sentencia SELECT, solo tablas publicadas, sin funciones
        que lean archivos o red, sin funciones que fabriquen valores gigantes).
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
import os
import pickle
import re
import struct
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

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


# Funciones que leen archivos, red o el sistema, o que revelan configuración.
_FUNCION_PROHIBIDA = re.compile(
    r"^(read_.*|.*_scan|st_read.*|st_drivers|glob|query|query_table|sniff_.*|getenv|current_setting|"
    r"duckdb_.*|pragma_.*|parquet_.*|json_read.*|http.*|load_extension|install_extension|"
    r"write_.*|copy_.*|export_.*|which_secret|list_files|file_.*|from_.*file.*|shapefile.*|"
    r"st_write|st_readosm|st_readshp|iceberg_.*|delta_.*|excel.*|sqlite_.*|postgres_.*|mysql_.*|"
    r"checkpoint|force_checkpoint|enable_.*|disable_.*|set_.*|reset_.*|nextval|currval|setval)$",
    re.IGNORECASE,
)
# Funciones que fabrican una lista o un texto del tamaño que se les pida: con un número enorme agotan la memoria
# en una sola fila, donde el motor no atiende ``interrupt``.
_AMPLIFICADORAS = {
    "repeat",
    "pad",
    "lpad",
    "rpad",
    "range",
    "generate_series",
    "list_resize",
    "array_resize",
    "bar",
    "bitstring",
    "space",
}
# Una CTE con nombre de objeto del sistema es la forma de esconder su lectura: no se permite.
_NOMBRE_DE_SISTEMA = re.compile(r"^(duckdb_|pg_|sqlite_|pragma_|information_schema|temp\b|system\b)", re.IGNORECASE)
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
    try:
        sentencias = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.SqlglotError as e:
        raise SQLRechazado(f"No se pudo analizar el SQL: {_limpio(e)}") from e
    except (RecursionError, ValueError, IndexError, KeyError, AttributeError, TypeError) as e:
        raise SQLRechazado(f"No se pudo analizar el SQL ({type(e).__name__})") from e
    # un «; -- comentario» final llega como una sentencia Semicolon sin contenido
    return [s for s in sentencias if s is not None and not isinstance(s, exp.Semicolon)]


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
    return refs


def validar(sql: str, tablas_permitidas: set[str] | None = None) -> tuple[exp.Expression, set[str]]:
    """Capa 1. Devuelve (árbol, tablas reales usadas) o lanza ``SQLRechazado``."""
    permitidas = tablas_permitidas or _tablas_permitidas()
    sentencias = _analizar(sql)
    if len(sentencias) != 1:
        raise SQLRechazado("Solo se permite una sentencia")
    arbol = sentencias[0]
    if not isinstance(arbol, exp.Query):
        raise SQLRechazado(f"Solo se permite SELECT (llegó {type(arbol).__name__})")
    try:
        return arbol, _revisar(arbol, permitidas)
    except RecursionError as e:
        raise SQLRechazado("SQL demasiado anidado") from e


def _revisar(arbol: exp.Expression, permitidas: set[str]) -> set[str]:
    for nodo in arbol.walk():
        if isinstance(nodo, _TIPOS_PROHIBIDOS):
            raise SQLRechazado(f"Sentencia no permitida: {type(nodo).__name__}")
        if isinstance(nodo, (exp.Into,)):
            raise SQLRechazado("SELECT ... INTO no está permitido")
        if isinstance(nodo, (exp.Anonymous, exp.Func)):
            nombre = _nombre_funcion(nodo)
            if nombre and _FUNCION_PROHIBIDA.match(nombre):
                raise SQLRechazado(f"Función no permitida: {nombre}")
            if nombre.lower() in _AMPLIFICADORAS:
                _revisar_tamano(nodo, nombre)
        if isinstance(nodo, exp.Placeholder) or isinstance(nodo, exp.Parameter):
            raise SQLRechazado("Parámetros no permitidos")
        if isinstance(nodo, exp.CTE) and _NOMBRE_DE_SISTEMA.match(nodo.alias_or_name or ""):
            raise SQLRechazado(f"Nombre de CTE no permitido: {nodo.alias_or_name}")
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


def _revisar_tamano(nodo: exp.Expression, nombre: str) -> None:
    for lit in nodo.find_all(exp.Literal):
        if not lit.is_number:
            continue
        try:
            valor = abs(float(lit.this))
        except ValueError:
            continue
        if valor > MAX_ARGUMENTO:
            raise SQLRechazado(
                f"`{nombre.lower()}` con un tamaño de {lit.this}: el máximo permitido es {MAX_ARGUMENTO:,}"
            )


def columnas_referidas(arbol: exp.Expression) -> set[str]:
    """Columnas que nombra la consulta, en minúsculas; ``"*"`` si pide todas (``count(*)`` no cuenta)."""
    cols = {c.name.lower() for c in arbol.find_all(exp.Column) if c.name}
    if any(not isinstance(e.parent, exp.Count) for e in arbol.find_all(exp.Star)):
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
    with _CERROJO_GLOBAL:
        _SELLADAS[clave] = con
    return con


@dataclass
class Resultado:
    columnas: list[str]
    filas: list[tuple]
    truncado: bool = False
    tablas: set[str] = field(default_factory=set)
    sql_ejecutado: str = ""
    columnas_sql: set[str] | None = None  # columnas que nombra el SQL ("*" = todas); None = no se sabe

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

    def consultar(self, sql: str, max_filas: int = MAX_FILAS_MODELO, validar_antes: bool = True) -> Resultado:
        tablas: set[str] = set()
        columnas: set[str] | None = None
        if validar_antes:
            arbol, tablas = validar(sql, self.tablas)
            columnas = columnas_referidas(arbol)
        r = self._ejecutar(envolver_limite(sql, max_filas + 1), max_filas, tablas)
        r.columnas_sql = columnas
        return r

    def columnas_de(self, tabla: str) -> list[tuple[str, str]]:
        """(columna, tipo) de una tabla publicada. Uso interno: el nombre se valida contra la lista permitida."""
        if tabla.lower() not in self.tablas:
            raise SQLRechazado(f"Tabla no permitida: {tabla}")
        r = self._ejecutar(f'SELECT column_name, column_type FROM (DESCRIBE "{tabla.lower()}")', 5000, set())
        return [(f[0], str(f[1])) for f in r.filas]

    def _ejecutar(self, final: str, max_filas: int, tablas: set[str]) -> Resultado:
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
        try:
            rel = self.con.execute(final)
            columnas = [d[0] for d in rel.description]
            filas = rel.fetchmany(max_filas + 1)
        except duckdb.InterruptException as e:
            raise SQLFallo(f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló") from e
        except duckdb.Error as e:
            if vencio.is_set():
                raise SQLFallo(f"La consulta tardó más de {self.tiempo_max_s:.0f} s y se canceló") from e
            raise SQLFallo(str(e)[:400]) from e
        finally:
            with guarda:
                vigente[0] = False
            temporizador.cancel()
            self._cerrojo.release()
        truncado = len(filas) > max_filas
        return Resultado(columnas, [tuple(f) for f in filas[:max_filas]], truncado, tablas, final)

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

    def consultar(self, sql: str, max_filas: int = MAX_FILAS_MODELO, validar_antes: bool = True) -> Resultado:
        if validar_antes:
            validar(sql, self.tablas)  # rechazo inmediato, sin ir al hijo
        return self._pedir({"op": "consultar", "sql": sql, "max_filas": max_filas, "validar": validar_antes})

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
