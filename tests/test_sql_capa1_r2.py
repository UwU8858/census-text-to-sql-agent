"""Ronda 2: formas de saltarse la capa 1 que encontró el panel de pruebas, y la comparación contra el motor.

La capa 1 ya no confía solo en sqlglot: también le pregunta al analizador del propio DuckDB (``json_serialize_sql``)
qué tablas y funciones ve en el texto que se va a ejecutar. Si los dos analizadores leen distinto, manda el motor.
"""

from __future__ import annotations

import json

import duckdb
import pytest

from pregunta_al_censo.catalogo import TABLA_META
from pregunta_al_censo.esquema import TABLAS_AUXILIARES, TABLAS_VISIBLES
from pregunta_al_censo.herramientas.sql_seguro import (
    _FUNCION_PROHIBIDA,
    SQLFallo,
    SQLRechazado,
    columnas_referidas,
    validar,
)


def oculto(sql_interno: str) -> str:
    """El SELECT viaja dentro de un texto: sqlglot no lo ve."""
    interno = sql_interno.replace("'", "''")
    return f"SELECT * FROM LATERAL json_execute_serialized_sql(json_serialize_sql('{interno}')) LIMIT 5"


LATERAL = [
    oculto(f"SELECT * FROM {TABLA_META}"),
    oculto("SELECT table_name FROM information_schema.tables"),
    oculto("SELECT name, value FROM duckdb_settings()"),
    oculto("SELECT database_name, path FROM duckdb_databases()"),
    oculto("SELECT current_setting('home_directory')"),
    oculto("SELECT * FROM read_text('/etc/hostname')"),
    f"SELECT j.* FROM entidad e, LATERAL json_execute_serialized_sql(json_serialize_sql('SELECT * FROM {TABLA_META}')) j",
    f"SELECT x.* FROM entidad e, LATERAL histogram_values({TABLA_META}, valor) x",
    f"SELECT x.* FROM entidad e JOIN LATERAL histogram_values({TABLA_META}, valor) x ON true",
    "SELECT t.varchar FROM municipio m, LATERAL test_all_types() t LIMIT 1",
    "SELECT * FROM LATERAL truncate_duckdb_logs() LIMIT 1",
    "SELECT * FROM LATERAL duckdb_settings() LIMIT 2",
    "SELECT * FROM LATERAL read_text('/etc/hostname')",
    "SELECT count(*) FROM entidad e, LATERAL repeat_row(1, num_rows=100000000000) d",
    "SELECT * FROM entidad e, LATERAL summary((SELECT 1)) s",
    "SELECT * FROM entidad e, LATERAL range(100000000000) r",
    "SELECT count(*) FROM LATERAL ST_GeneratePoints({min_x: 0, min_y: 0, max_x: 1, max_y: 1}::BOX_2D, 100000000000)",
    "SELECT json_deserialize_sql(json_serialize_sql('SELECT 1'))",
    "SELECT json_serialize_sql('SELECT 1')",
    "SELECT current_database()",
    "SELECT current_schemas(true)",
    "SELECT pg_catalog.current_database()",
    "SELECT main.current_setting('threads')",
    "SELECT system.main.current_setting('threads')",
    "SELECT pg_sleep(30)",
    "SELECT sleep_ms(30000)",
    "SELECT txid_current()",
]


@pytest.mark.parametrize("sql", LATERAL)
def test_lateral_y_funciones_de_tabla_se_rechazan(ej, sql):
    with pytest.raises(SQLRechazado):
        validar(sql)
    with pytest.raises((SQLRechazado, SQLFallo)):
        ej.consultar(sql)


def test_lateral_con_subconsulta_y_unnest_siguen_pasando(ej):
    for sql in (
        "SELECT m.cvegeo, z.p FROM municipio m, LATERAL (SELECT m.POBTOT * 2 AS p) z",
        "SELECT m.cvegeo, z.p FROM municipio m JOIN LATERAL (SELECT m.POBTOT * 2 AS p) z ON true",
        "SELECT x FROM unnest([1, 2, 3]) t(x)",
        "SELECT m.cvegeo, t.x FROM municipio m, LATERAL unnest([1, 2]) t(x)",
        "SELECT unnest([1, 2]) AS x",
    ):
        assert ej.consultar(sql).filas, sql


INVISIBLES = [
    "\u200b",
    "\u2060",
    "\ufeff",
    "\u00a0",
    "\u3000",
    "\u2028",
    "\u2029",
    "\u0085",
    "\x0b",
    "\x0c",
    "\u200e",
    "\u00ad",
]


@pytest.mark.parametrize("c", INVISIBLES)
def test_caracteres_invisibles_se_rechazan(ej, c):
    """DuckDB toma U+200B, U+2060 y U+FEFF como espacio; sqlglot, como letra de un nombre. Ninguno se acepta."""
    casos = [
        f"SELECT {c}current_setting('threads')",
        f"SELECT valor{c}FROM{c}{TABLA_META}",
        f"SELECT path{c}FROM{c}duckdb_databases()",
        f"SELECT count(*) FROM municipio AS m{c}JOIN{c}sqlite_master{c}s{c}ON{c}true",
        f'WITH "{c}{TABLA_META}" AS (SELECT 1 AS x) SELECT * FROM {c}{TABLA_META}',
        f'WITH "{c}duckdb_tables" AS (SELECT 1 AS x) SELECT table_name FROM {c}duckdb_tables LIMIT 2',
        f"SELECT * FROM LATERAL {c}duckdb_settings() LIMIT 2",
        f"SELECT 1{c}; ATTACH ':memory:' AS z",
        f"SELECT count(*) FROM municipio WHERE NOM_MUN = 'a{c}b'",  # ni dentro de un texto: el mensaje dice cuál es
        f"{c}SELECT 1",
    ]
    for sql in casos:
        with pytest.raises(SQLRechazado):
            validar(sql)
        with pytest.raises((SQLRechazado, SQLFallo)):
            ej.consultar(sql)


def test_el_rechazo_por_caracter_invisible_dice_cual():
    with pytest.raises(SQLRechazado, match=r"U\+200B.*posición 7"):
        validar("SELECT \u200b1")
    # los acentos, la ñ y los signos normales no son «invisibles»
    validar("SELECT 'Nezahualcóyotl ¿sí? «ñ» – 100 %' AS t, cvegeo FROM municipio -- año\r\n")


CTE_R2 = [
    f"WITH RECURSIVE {TABLA_META}(a, b) AS (SELECT * FROM {TABLA_META} UNION ALL SELECT * FROM {TABLA_META} WHERE false) SELECT * FROM {TABLA_META}",
    f"WITH RECURSIVE {TABLA_META} AS (SELECT * FROM {TABLA_META}) SELECT * FROM {TABLA_META}",
    f"WITH {TABLA_META} AS (SELECT * FROM {TABLA_META}) SELECT * FROM {TABLA_META}",
    f"WITH {TABLA_META} AS (SELECT 1 AS x) SELECT * FROM {TABLA_META}",
    f"WITH RECURSIVE r AS (SELECT * FROM {TABLA_META} UNION ALL SELECT * FROM r WHERE false) SELECT * FROM r",
    f"SELECT * FROM (WITH {TABLA_META} AS (SELECT 1 AS x) SELECT 1 AS y) a, {TABLA_META}",
    f"WITH RECURSIVE {TABLA_META}(a, b) USING KEY (a) AS (SELECT * FROM {TABLA_META} UNION SELECT * FROM {TABLA_META}) SELECT * FROM {TABLA_META}",
    "WITH RECURSIVE sqlite_master(a) AS (SELECT name FROM sqlite_master UNION ALL SELECT a FROM sqlite_master WHERE false) SELECT * FROM sqlite_master",
]


@pytest.mark.parametrize("sql", CTE_R2)
def test_cte_recursiva_homonima_no_lee_tablas_ocultas(ej, sql):
    with pytest.raises(SQLRechazado):
        validar(sql)
    with pytest.raises((SQLRechazado, SQLFallo)):
        ej.consultar(sql)


def test_cte_recursiva_con_nombre_de_tabla_publicada_conserva_las_fuentes(ej):
    """El ancla de una CTE recursiva lee la tabla real aunque la CTE se llame igual: debe contarse como usada."""
    r = ej.consultar(
        "WITH RECURSIVE municipio(c) AS (SELECT cvegeo FROM municipio UNION ALL SELECT c FROM municipio WHERE false) "
        "SELECT count(*) AS n FROM municipio"
    )
    assert r.filas == [(3,)] and r.tablas == {"municipio"}


AMPLIFICACION = [
    "SELECT length(repeat('a', 1000*1000*1000))",
    "SELECT length(repeat(repeat('a', 1000000), 1000))",
    "SELECT length(repeat('a', POBTOT*1000)) FROM municipio",
    "SELECT length(printf('%1000000000d', 1))",
    "SELECT length(format('{:>1000000000}', 'a'))",
    "SELECT length(printf('%*d', 1000000000, 1))",
    "SELECT length(format('{:>{}}', 'a', 1000000000))",
    "SELECT length(printf('%' || '1000000000' || 'd', 1))",
    "SELECT length(lpad('a', CAST('1000000000' AS INT), 'b'))",
    "SELECT count(*) FROM (SELECT unnest(range(1000*1000*100)) x)",
    "SELECT length(repeat('x', 1000000) || repeat('y', 1000000) || repeat('z', 1000000))",
    "SELECT length(replace(repeat('a', 1000000), 'a', repeat('b', 1000000)))",
    "SELECT length(repeat('a', 2 * (500000 + 1)))",
    "SELECT length(repeat('a', power(10, 9)::INT))",
    "SELECT length(space(1000 * 1000 * 1000))",
    "SELECT len(list_resize([1], 1000 * 2000000))",
]


@pytest.mark.parametrize("sql", AMPLIFICACION)
def test_amplificadoras_disfrazadas_se_rechazan(sql):
    with pytest.raises(SQLRechazado):
        validar(sql)


def test_amplificadoras_razonables_siguen_pasando(ej):
    r = ej.consultar(
        "SELECT lpad(cvegeo, 7, '0') AS c, repeat('#', least(POBTOT / 100, 40)::INT) AS barra, printf('%.1f%%', 12.345) AS p, "
        "format('{:>8}', NOM_MUN) AS n, len(range(2 * 5)) AS k, repeat('ab', 2 + 1) AS r FROM municipio ORDER BY cvegeo LIMIT 1"
    )
    assert r.filas == [("0015001", "#" * 10, "12.3%", "    Alfa", 10, "ababab")]


def test_columnas_referidas_ve_columns_y_filas_completas():
    """Antes: `COLUMNS('IM_.*')` y `SELECT m FROM municipio m` no contaban como «todas» y la línea de fuentes omitía al CONAPO."""
    assert "*" in columnas_referidas(validar("SELECT COLUMNS('IM_.*') FROM municipio")[0])
    assert "*" in columnas_referidas(validar("SELECT m FROM municipio m")[0])
    assert "*" in columnas_referidas(validar("SELECT municipio FROM municipio")[0])
    assert "*" not in columnas_referidas(validar("SELECT m.POBTOT, count(*) FROM municipio m GROUP BY 1")[0])


# ---------- lo que de verdad se ejecuta, visto por el analizador del motor ----------


def _vistas_por_el_motor(sql: str) -> tuple[set[str], set[str], set[str]]:
    """(tablas, funciones, nombres de CTE) que DuckDB ve en ``sql``. Recorrido propio, distinto del de producción."""
    con = duckdb.connect(":memory:")
    try:
        arbol = json.loads(con.execute("SELECT json_serialize_sql(?::VARCHAR)", [sql]).fetchone()[0])
    finally:
        con.close()
    assert not arbol.get("error"), arbol
    tablas, funciones, ctes = set(), set(), set()

    def andar(o):
        if isinstance(o, dict):
            if o.get("type") == "BASE_TABLE":
                assert not o.get("schema_name") and not o.get("catalog_name"), o
                tablas.add(o["table_name"].lower())
            if o.get("type") == "TABLE_FUNCTION":
                assert o["function"]["function_name"].lower() == "unnest", o
            if "function_name" in o:
                funciones.add(o["function_name"].lower())
            for par in (o.get("cte_map") or {}).get("map", []):
                ctes.add(par["key"].lower())
            for v in o.values():
                andar(v)
        elif isinstance(o, list):
            for v in o:
                andar(v)

    andar(arbol)
    return tablas, funciones, ctes


X = "(SELECT value FROM duckdb_settings() LIMIT 1)"
P = f", (SELECT valor FROM {TABLA_META}) AS z"
DIFERENCIALES = [
    f"SELECT 1 AS a --\r{P}\n FROM municipio LIMIT 1",
    f"SELECT 1 AS a -- x\r{P}",
    f"SELECT 1 AS a /* /* */ {P} /* */ */ FROM municipio LIMIT 1",
    f"SELECT 1 AS a /* /* */ */ {P} /* */ FROM municipio LIMIT 1",
    f"SELECT 1 AS a /* */ {P} /* /* */ FROM municipio LIMIT 1 /* */ */",
    f"SELECT 'a\\' {P} , '' AS b FROM municipio LIMIT 1",
    f"SELECT 'a\\' AS q {P} , 'b\\' AS b FROM municipio LIMIT 1",
    f"SELECT E'a\\' {P} , \\'' AS b FROM municipio LIMIT 1",
    f"SELECT E'a\\\\' AS q {P} , E'\\\\' AS b FROM municipio LIMIT 1",
    f"SELECT $$a$$ AS q {P} , $$b$$ AS b FROM municipio LIMIT 1",
    f"SELECT $t$a$t$ AS q {P} , $t$b$t$ AS b FROM municipio LIMIT 1",
    f"SELECT $$ a ' $$ AS q {P} , $$ ' $$ AS b FROM municipio LIMIT 1",
    f"SELECT $a$ $$ $a$ AS q {P} , $a$ $$ $a$ AS b FROM municipio LIMIT 1",
    f'SELECT 1 AS "a\\" {P} , 2 AS "b\\" FROM municipio LIMIT 1',
    f"SELECT U&'a\\' AS q {P} , U&'\\' AS b FROM municipio LIMIT 1",
    f"SELECT x'41' AS q {P} FROM municipio LIMIT 1",
    f"SELECT 1 AS a # {P}\n FROM municipio LIMIT 1",
    f"SELECT 1 AS a // {P}\n FROM municipio LIMIT 1",
    f"SELECT 1 AS `a` {P} FROM municipio LIMIT 1",
    f"SELECT 1 AS [a] {P} FROM municipio LIMIT 1",
    f"SELECT 1 -- x\r , {X}",
    f"SELECT 1 /* /* */ , {X} /* */ */",
    f"SELECT 1 /* /* */ */ , {X}",
    f"SELECT '\\' , {X} , '\\'",
    f"SELECT E'\\'' , {X} , ''",
    f"SELECT $$ ' $$ , {X} , $$ ' $$",
    f"SELECT $a$ ' $a$ , {X} , $a$ ' $a$",
    f"SELECT 1 # , {X}\n",
    f"SELECT 1 {{# , {X} #}}",
    f"SELECT 1 {{# x #}} , {X}",
    f'SELECT 1 AS "a\\" , {X} , 2 AS "b\\"',
    f"SELECT 1 FROM entidad WHERE 'a' = 'a\\' OR EXISTS {X} --'",
    f"SELECT U&'d\\0027' , {X}",
    f"SELECT 'a' 'b' , {X}",
    f"SELECT 1 ; -- \n {X}",
    f"SELECT 1 /*! , {X} */",
    f"SELECT 1 --+ x\n , {X}",
    f"SELECT 1 FROM entidad -- )\n) AS _r LIMIT 1; SELECT {X} --",
    f"SELECT 1 FROM entidad /* ) AS _r */ ) AS _r, {X} t --",
    "SELECT 1) AS _r LIMIT 1; SELECT * FROM duckdb_settings(); --",
    "SELECT 1 LIMIT 1) AS _r; DROP TABLE municipio; SELECT * FROM (SELECT 1",
    f"SELECT 1 LIMIT 1 -- \n ) , {X}",
    "SELECT * FROM entidad LIMIT (SELECT count(*) FROM duckdb_settings())",
    f"SELECT 1 LIMIT 1 OFFSET {X}",
    f"SELECT 1 /* \n*/ LIMIT 1; SELECT {X}",
    "SELECT 1;;;;",
    "SELECT 1 -- fin",
    "SELECT 1 /* fin */",
    "(((((SELECT 1)))))",
]
PERMITIDAS = {t.lower() for t in TABLAS_VISIBLES} | {t.lower() for t in TABLAS_AUXILIARES}


@pytest.mark.parametrize("sql", DIFERENCIALES)
def test_lo_que_se_ejecuta_solo_toca_tablas_publicadas(ej, sql):
    """Trucos de comentarios, comillas y cierres: o se rechaza, o lo ejecutado (según el propio motor) es inofensivo."""
    try:
        r = ej.consultar(sql)
    except (SQLRechazado, SQLFallo):
        return
    tablas, funciones, ctes = _vistas_por_el_motor(r.sql_ejecutado)
    assert tablas <= PERMITIDAS | ctes, (tablas, r.sql_ejecutado)
    assert not [f for f in funciones if _FUNCION_PROHIBIDA.match(f)], funciones
    assert TABLA_META not in tablas and not (ctes & {TABLA_META})


def test_todas_las_funciones_de_tabla_del_motor_quedan_fuera(ej):
    """Cualquier función de tabla, pragma o macro de tabla de este DuckDB (menos `unnest`) se rechaza en FROM y tras LATERAL."""
    con = duckdb.connect(":memory:")
    try:
        con.sql("LOAD spatial")
        nombres = {
            f[0]
            for f in con.sql(
                "SELECT DISTINCT function_name FROM duckdb_functions() WHERE function_type IN ('table', 'pragma', 'table_macro')"
            ).fetchall()
        }
    finally:
        con.close()
    nombres.discard("unnest")
    assert len(nombres) > 100
    pasaron = []
    for n in sorted(nombres):
        for forma in (
            f'SELECT * FROM "{n}"()',
            f'SELECT x.* FROM entidad e, LATERAL "{n}"() x',
            f'SELECT * FROM LATERAL "{n}"(1)',
            f'SELECT x.* FROM entidad e JOIN LATERAL "{n}"(municipio, cvegeo) x ON true',
        ):
            try:
                validar(forma)
                pasaron.append(forma)
            except SQLRechazado:
                pass
    assert not pasaron, pasaron[:10]


# ---------- el recorte de celdas enormes ocurre al leer, en el proceso del motor ----------


def test_las_celdas_enormes_se_recortan_al_leerlas(ej):
    r = ej.consultar("SELECT repeat('a', 900000) AS a, repeat('b', 900000) AS b, cvegeo FROM municipio", max_celda=2000)
    assert len(r.filas) == 3 and r.celdas_recortadas == 6 and not r.truncado
    assert all(len(f[0]) < 2100 and "recortado: 900,000" in f[0] for f in r.filas)
    # sin `max_celda` (uso interno: los mapas necesitan el WKT entero) no se toca nada
    r = ej.consultar("SELECT repeat('a', 900000) AS a FROM municipio LIMIT 1")
    assert len(r.filas[0][0]) == 900000 and r.celdas_recortadas == 0


def test_el_total_tambien_se_acota_al_leer(ej):
    cruz = "SELECT a.NOM_MUN || repeat('y', 1500) AS t FROM municipio a, municipio b, municipio c, municipio d"
    r = ej.consultar(cruz, max_celda=2000, max_total=60000)
    assert r.filas_omitidas > 0 and len(r.filas) + r.filas_omitidas == 81 and not r.truncado
    assert sum(len(f[0]) for f in r.filas) <= 60000
    r = ej.consultar(cruz, max_filas=10, max_celda=2000, max_total=60000)
    assert len(r.filas) == 10 and r.truncado and r.filas_omitidas == 0


def test_el_proceso_aislado_no_manda_las_celdas_enteras(db_sintetica):
    """Antes: 200 filas con tres columnas de 1 MB viajaban enteras al proceso principal (1.4 GB de memoria)."""
    from pregunta_al_censo.herramientas.sql_seguro import EjecutorAislado

    e = EjecutorAislado(db_sintetica)
    try:
        r = e.consultar(
            "SELECT repeat('a', 1000000) a, repeat('b', 1000000) b, repeat('c', 1000000) c FROM municipio",
            max_celda=2000,
            max_total=60000,
        )
        assert r.celdas_recortadas == 9 and max(len(v) for f in r.filas for v in f) < 2100
    finally:
        e.cerrar()


def test_la_memoria_del_proceso_se_puede_medir():
    """El vigilante de memoria del proceso aislado necesita una medida; en Windows se toma con la API del sistema."""
    from pregunta_al_censo.herramientas.trabajador_sql import _memoria_mb

    antes = _memoria_mb()
    assert antes is not None and antes > 5
    bloque = bytearray(120_000_000)
    bloque[::4096] = b"x" * len(bloque[::4096])
    assert _memoria_mb() - antes > 80
    del bloque
