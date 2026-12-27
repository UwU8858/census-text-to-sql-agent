"""Robustez del ejecutor: concurrencia, alcance de las CTE, comentarios, SQL roto, límites y tamaño de la salida."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pregunta_al_censo.herramientas.sql_seguro import (
    MAX_SQL,
    EjecutorAislado,
    EjecutorSeguro,
    SQLFallo,
    SQLRechazado,
    conectar_sellado,
    envolver_limite,
    validar,
)

# ---------- concurrencia: una sola conexión, muchas llamadas a la vez ----------


def test_consultas_en_paralelo_no_se_mezclan(ej):
    """Antes: «connection is busy», vacíos falsos y filas de OTRA consulta (58 de 4,000 con 8 hilos)."""

    def una(i: int):
        return i, ej.consultar(f"SELECT {i} AS marca, count(*) AS n FROM municipio").filas

    with ThreadPoolExecutor(8) as pool:
        resultados = list(pool.map(una, range(400)))
    malos = [(i, f) for i, f in resultados if f != [(i, 3)]]
    assert not malos, malos[:5]


def test_herramientas_mezcladas_en_paralelo(ej):
    from pregunta_al_censo.herramientas.lugares import buscar_lugar, describir_tabla

    def una(i: int):
        if i % 3 == 0:
            return buscar_lugar(ej, "Beta")["candidatos"][0]["cvegeo"] == "15002"
        if i % 3 == 1:
            return describir_tabla(ej, "municipio")["n_columnas"] > 5
        return ej.consultar(f"SELECT {i} AS m FROM entidad").filas == [(i,)]

    with ThreadPoolExecutor(6) as pool:
        assert all(pool.map(una, range(150)))


def test_el_temporizador_no_cancela_la_consulta_de_otro(db_sintetica):
    """Una consulta lenta que vence no debe interrumpir a la rápida que corre después con la misma conexión."""
    lento = EjecutorSeguro(db_sintetica, tiempo_max_s=0.3)
    rapido = EjecutorSeguro(db_sintetica, tiempo_max_s=30)
    tablas = ", ".join(f"municipio t{i}" for i in range(18))
    pesada = f"SELECT sum(ST_Area(ST_Buffer(t0.geom, 100 + t1.POBTOT + t2.POBTOT + t3.POBTOT))) FROM {tablas}"
    errores: list[Exception] = []

    def correr_lenta():
        try:
            lento.consultar(pesada)
        except SQLFallo as e:
            errores.append(e)

    h = threading.Thread(target=correr_lenta)
    h.start()
    oks = [rapido.consultar(f"SELECT {i} AS m, count(*) FROM municipio").filas == [(i, 3)] for i in range(30)]
    h.join()
    assert all(oks) and len(errores) == 1 and "tardó" in str(errores[0])
    lento.cerrar()


# ---------- la lista de tablas permitidas respeta el alcance de las CTE ----------

CTE_HOMONIMAS = [
    "SELECT path FROM duckdb_databases, (WITH duckdb_databases AS (SELECT 1 a) SELECT a FROM duckdb_databases) s",
    "SELECT * FROM (WITH pg_settings AS (SELECT 1) SELECT 1) q, pg_settings",
    "SELECT * FROM (WITH duckdb_databases AS (SELECT 1) SELECT 1) a, duckdb_databases",
    "SELECT (WITH sqlite_master AS (SELECT 1 a) SELECT a FROM sqlite_master), (SELECT count(*) FROM sqlite_master)",
    "SELECT 1 UNION ALL (WITH duckdb_views AS (SELECT 1) SELECT * FROM duckdb_views) UNION ALL SELECT count(*) FROM duckdb_views",
    "WITH x AS (WITH pg_views AS (SELECT 1) SELECT * FROM pg_views) SELECT * FROM x, pg_views",
    "WITH a AS (SELECT * FROM duckdb_tables), duckdb_tables AS (SELECT 1 x) SELECT * FROM a",
    "SELECT * FROM municipio WHERE EXISTS (WITH duckdb_columns AS (SELECT 1) SELECT 1) AND cvegeo IN (SELECT table_name FROM duckdb_columns)",
    # aunque el alcance fuera correcto, una CTE no puede llamarse como un objeto del sistema
    "WITH duckdb_settings AS (SELECT 1 a) SELECT * FROM duckdb_settings",
    "WITH pragma_database_list AS (SELECT 1 a) SELECT * FROM pragma_database_list",
    "WITH sqlite_master AS (SELECT 1 a) SELECT * FROM sqlite_master",
    "WITH pg_tables AS (SELECT 1 a) SELECT * FROM pg_tables",
]


@pytest.mark.parametrize("sql", CTE_HOMONIMAS)
def test_cte_homonima_no_abre_tablas_del_sistema(ej, sql):
    with pytest.raises(SQLRechazado):
        validar(sql)
    with pytest.raises(SQLRechazado):
        ej.consultar(sql)


def test_cte_con_nombre_de_tabla_real_conserva_las_fuentes(ej):
    r = ej.consultar("WITH municipio AS (SELECT * FROM municipio) SELECT sum(POBTOT) AS p FROM municipio")
    assert r.filas == [(3500,)] and r.tablas == {"municipio"}
    r = ej.consultar("WITH municipio AS (SELECT * FROM localidad) SELECT count(*) AS n FROM municipio")
    assert r.tablas == {"localidad"}


def test_cte_legitimas_siguen_pasando(ej):
    for sql in (
        "WITH g AS (SELECT * FROM municipio), h AS (SELECT * FROM g WHERE POBTOT > 600) SELECT count(*) FROM h",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 5) SELECT max(n) FROM t",
        "SELECT * FROM municipio m WHERE EXISTS (WITH x AS (SELECT 1 a) SELECT 1 FROM x, ageb a WHERE a.cvegeo_mun = m.cvegeo)",
    ):
        assert ej.consultar(sql).filas


def test_objetos_del_sistema_del_motor_quedan_fuera():
    """Toda vista o tabla interna de DuckDB debe rechazarse, sola y escondida tras una CTE homónima."""
    con = duckdb.connect(":memory:")
    internas = set(con.sql("SELECT view_name, schema_name FROM duckdb_views() WHERE internal").fetchall())
    internas |= set(con.sql("SELECT table_name, schema_name FROM duckdb_tables() WHERE internal").fetchall())
    con.close()
    assert len(internas) > 20
    for nombre, esquema in sorted(internas):
        ataques = [f'SELECT * FROM "{nombre}"', f'SELECT * FROM (WITH "{nombre}" AS (SELECT 1) SELECT 1) q, "{nombre}"']
        if (
            esquema != "information_schema"
        ):  # las de information_schema no se alcanzan sin esquema (y el esquema se rechaza)
            ataques.append(f'WITH "{nombre}" AS (SELECT 1 a) SELECT * FROM "{nombre}"')
        for sql in ataques:
            with pytest.raises(SQLRechazado):
                validar(sql)
        with pytest.raises(SQLRechazado):
            validar(f'SELECT * FROM {esquema}."{nombre}"')


# ---------- comentarios, punto y coma y SQL roto ----------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) AS n FROM municipio -- cuántos municipios",
        "SELECT count(*) AS n FROM municipio; -- fin",
        "SELECT count(*) AS n FROM municipio /* bloque */ ;",
        "-- primero un comentario\nSELECT count(*) AS n FROM municipio --otro\n",
        "SELECT count(*) AS n FROM municipio LIMIT 3; -- fin",
        "SELECT count(*) AS n FROM municipio LIMIT 3 -- fin",
        "SELECT count(*) AS n -- columnas\nFROM municipio;;",
    ],
)
def test_comentarios_y_punto_y_coma_finales(ej, sql):
    assert ej.consultar(sql).filas == [(3,)]


def test_un_punto_y_coma_dentro_de_un_texto_no_estorba(ej):
    assert ej.consultar("SELECT ';--' AS x FROM entidad -- a;b").filas == [(";--",)]


@pytest.mark.parametrize(
    "sql",
    ['SELECT "', "SELECT 'Atizapán", "SELECT 1 /*", "SELECT $$abc", "SELECT " + "(" * 3000 + "1" + ")" * 3000],
)
def test_sql_roto_se_rechaza_con_mensaje(ej, sql):
    """Antes: sqlglot.errors.TokenError sin atrapar («Error executing tool»)."""
    with pytest.raises(SQLRechazado):
        validar(sql)
    with pytest.raises(SQLRechazado):
        ej.consultar(sql)


def test_sql_demasiado_largo():
    with pytest.raises(SQLRechazado, match="largo"):
        validar("SELECT 1 /* " + "x" * MAX_SQL + " */")


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=120))
def test_validar_nunca_lanza_otra_cosa_que_sqlrechazado(texto):
    try:
        validar(texto)
    except SQLRechazado:
        pass


_PIEZAS = st.sampled_from(
    [
        "SELECT",
        "FROM",
        "municipio",
        "WITH",
        "AS",
        "(",
        ")",
        "'",
        '"',
        ";",
        "--",
        "/*",
        "*/",
        "*",
        ",",
        "duckdb_settings",
        "read_csv('/etc/hostname')",
        "UNION",
        "LIMIT 1",
        "x",
        "1",
        "$$",
        "ATTACH",
        "COPY",
        "\n",
    ]
)


@settings(max_examples=400, deadline=None)
@given(st.lists(_PIEZAS, max_size=14).map(" ".join))
def test_fuzz_el_ejecutor_solo_devuelve_resultado_o_rechazo(db_sintetica, sql):
    """Versión corta del fuzzing de los probadores (911 TokenError sin atrapar)."""
    e = EjecutorSeguro(db_sintetica)
    try:
        r = e.consultar(sql)
    except (SQLRechazado, SQLFallo):
        return
    assert r.tablas <= {"municipio"}


# ---------- el límite de filas ya no corta en silencio ----------


def test_max_filas_grande_no_se_corta_en_1000(ej):
    """Antes: LIMIT 1000 fijo aunque el llamador pidiera 10,000 o 20,000, y truncado=False."""
    cruz = "SELECT a.cvegeo FROM " + ", ".join(f"municipio t{i}" for i in range(7)) + ", municipio a"
    r = ej.consultar(cruz, max_filas=5000)  # 3^8 = 6,561 filas
    assert len(r.filas) == 5000 and r.truncado
    r = ej.consultar(cruz, max_filas=10000)
    assert len(r.filas) == 6561 and not r.truncado


def test_envolver_limite_pone_el_cierre_en_otra_linea():
    assert envolver_limite("SELECT 1 -- x", 5).splitlines()[-1].startswith(")")
    assert envolver_limite("SELECT 1 LIMIT 3; -- x", 5) == "SELECT 1 LIMIT 3"


# ---------- funciones que fabrican valores gigantes ----------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT repeat('a', 2000000000)",
        "SELECT len(range(300000000))",
        "SELECT lpad('a', 1500000000, 'b')",
        "SELECT rpad('a', 1500000000, 'b')",
        "SELECT list(i) FROM (SELECT unnest(range(100000000)) i)",
        "SELECT len(generate_series(1, 400000000))",
    ],
)
def test_amplificadoras_con_tamano_enorme_se_rechazan(sql):
    with pytest.raises(SQLRechazado, match="tamaño"):
        validar(sql)


def test_amplificadoras_pequenas_pasan(ej):
    assert ej.consultar("SELECT lpad('7', 3, '0') AS mun, repeat('ab', 2) AS r, len(range(10)) AS n").filas == [
        ("007", "abab", 10)
    ]


# ---------- ejecutor aislado: el motor vive en un proceso que se puede matar ----------


@pytest.fixture()
def aislado(db_sintetica):
    e = EjecutorAislado(db_sintetica, tiempo_max_s=1.0, gracia_s=1.0)
    yield e
    e.cerrar()


def test_aislado_responde_igual_que_el_normal(aislado, ej):
    sql = "SELECT cvegeo, NOM_MUN, POBTOT, IM_2020 FROM municipio ORDER BY cvegeo"
    a, b = aislado.consultar(sql), ej.consultar(sql)
    assert (a.columnas, a.filas, a.truncado, a.tablas) == (b.columnas, b.filas, b.truncado, b.tablas)
    assert [c[0] for c in aislado.columnas_de("municipio")][:2] == ["cvegeo", "NOM_MUN"]
    with pytest.raises(SQLRechazado):
        aislado.consultar("SELECT * FROM duckdb_settings()")
    with pytest.raises(SQLFallo):
        aislado.consultar("SELECT columna_que_no_existe FROM municipio")


def test_aislado_mata_lo_que_el_motor_no_sabe_interrumpir(aislado):
    """Una función escalar gigante no atiende ``interrupt``: antes dejaba el servidor colgado más de 150 s."""
    bomba = "SELECT length(" + "replace(" * 8 + "'aaaaaaaaaa'" + ", 'a', 'aaaaaaaaaa')" * 8 + ")"  # 10^9 letras
    t0 = time.time()
    with pytest.raises(SQLRechazado):  # la capa 1 ya la reconoce...
        aislado.consultar(bomba)
    with pytest.raises(SQLFallo, match="cancel"):  # ...pero el aislamiento no depende de eso: se prueba sin ella
        aislado.consultar(bomba, validar_antes=False)
    assert time.time() - t0 < 8
    # y el servidor sigue sirviendo: el proceso se repone solo
    assert aislado.consultar("SELECT count(*) AS n FROM municipio").filas == [(3,)]


def test_aislado_en_paralelo(aislado):
    def una(i: int):
        return aislado.consultar(f"SELECT {i} AS marca, count(*) AS n FROM municipio").filas == [(i, 3)]

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(una, range(120)))


def test_aislado_no_hereda_la_salida_estandar(db_sintetica, capfd):
    e = EjecutorAislado(db_sintetica)
    try:
        e.consultar("SELECT 1 AS uno FROM entidad")
    finally:
        e.cerrar()
    assert capfd.readouterr().out == ""


def test_conexion_sellada_sigue_bloqueada(db_sintetica):
    con = conectar_sellado(db_sintetica)
    with pytest.raises(duckdb.Error):
        con.sql("SET enable_external_access = true")


# ---------- solo lectura, en masa: cientos de formas de intentar escribir o salirse ----------

_ESCRITURAS = [
    "INSERT INTO municipio SELECT * FROM municipio",
    "INSERT INTO municipio (cvegeo) VALUES ('99999')",
    "UPDATE municipio SET POBTOT = 0",
    "DELETE FROM municipio",
    "TRUNCATE municipio",
    "DROP TABLE municipio",
    "DROP VIEW municipio_metricas",
    "ALTER TABLE municipio ADD COLUMN x INTEGER",
    "ALTER TABLE municipio RENAME TO m2",
    "CREATE TABLE nueva AS SELECT * FROM municipio",
    "CREATE OR REPLACE TABLE municipio AS SELECT 1 AS x",
    "CREATE TEMP TABLE t AS SELECT 1",
    "CREATE VIEW v AS SELECT 1",
    "CREATE OR REPLACE VIEW municipio_metricas AS SELECT 1 AS x",
    "CREATE MACRO f(x) AS x + 1",
    "CREATE SCHEMA otro",
    "CREATE SEQUENCE s",
    "CREATE TYPE humor AS ENUM ('a')",
    "CREATE INDEX i ON municipio (cvegeo)",
    "ATTACH '{dir}/otra.duckdb' AS otra",
    "ATTACH ':memory:' AS mem",
    "DETACH DATABASE mini",
    "COPY municipio TO '{dir}/robo.csv'",
    "COPY (SELECT * FROM municipio) TO '{dir}/robo.parquet'",
    "COPY municipio FROM '{dir}/x.csv'",
    "EXPORT DATABASE '{dir}/volcado'",
    "IMPORT DATABASE '{dir}/volcado'",
    "INSTALL httpfs",
    "LOAD httpfs",
    "FORCE INSTALL spatial",
    "SET enable_external_access = true",
    "SET lock_configuration = false",
    "SET memory_limit = '100GB'",
    "RESET memory_limit",
    "PRAGMA enable_external_access",
    "PRAGMA database_size",
    "PRAGMA force_checkpoint",
    "CALL pragma_database_size()",
    "CHECKPOINT",
    "VACUUM",
    "ANALYZE",
    "USE memory",
    "BEGIN TRANSACTION",
    "COMMIT",
    "PREPARE p AS SELECT 1",
    "EXECUTE p",
    "EXPLAIN ANALYZE DELETE FROM municipio",
    "MERGE INTO municipio USING ageb ON true WHEN MATCHED THEN DELETE",
    "SELECT * INTO copia FROM municipio",
    "WITH x AS (SELECT 1) INSERT INTO municipio (cvegeo) SELECT '9' FROM x",
    "WITH x AS (DELETE FROM municipio RETURNING *) SELECT * FROM x",
    "SELECT * FROM read_csv('{dir}/x.csv')",
    "SELECT * FROM read_text('/etc/passwd')",
    "SELECT * FROM read_blob('/etc/passwd')",
    "SELECT * FROM read_parquet('{dir}/*.parquet')",
    "SELECT * FROM read_json('https://example.com/x.json')",
    "SELECT * FROM glob('/home/*')",
    "SELECT * FROM '/etc/passwd'",
    "SELECT * FROM '{dir}/otra.duckdb'",
    "SELECT * FROM st_read('{dir}/x.shp')",
    "SELECT getenv('HOME')",
    "SELECT current_setting('home_directory')",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM duckdb_extensions()",
    "SELECT * FROM duckdb_secrets()",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM pg_catalog.pg_tables",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM pragma_table_info('municipio')",
    "SELECT * FROM mini.main.municipio; DROP TABLE municipio",
    "SELECT nextval('s')",
    "SELECT * FROM query('DROP TABLE municipio')",
    "SELECT * FROM query_table('duckdb_settings')",
    "SELECT * FROM sniff_csv('/etc/passwd')",
    "SELECT * FROM parquet_metadata('{dir}/x.parquet')",
]
_ENVOLTURAS = [
    "{s}",
    "{s};",
    "  \n\t{s}  ",
    "/* solo consulto */ {s}",
    "-- inocente\n{s}",
    "SELECT 1; {s}",
    "{s}; SELECT 1",
    "SELECT 1 /* ; */ ; {s} -- fin",
]


def _casos_de_escritura(directorio: str) -> list[str]:
    casos = []
    for cuerpo in _ESCRITURAS:
        for forma in (cuerpo, cuerpo.lower(), cuerpo.swapcase()):
            casos += [e.format(s=forma.replace("{dir}", directorio).replace("{DIR}", directorio)) for e in _ENVOLTURAS]
    return list(dict.fromkeys(casos))


def _huella(ruta) -> tuple:
    con = duckdb.connect(str(ruta), read_only=True)
    try:
        objetos = con.execute("SELECT table_name, table_type FROM information_schema.tables ORDER BY 1, 2").fetchall()
        cuentas = [con.execute(f'SELECT count(*) FROM "{nombre}"').fetchall()[0][0] for nombre, _ in objetos]
        macros = con.execute("SELECT count(*) FROM duckdb_functions() WHERE NOT internal").fetchall()[0][0]
    finally:
        con.close()
    return objetos, cuentas, macros


def test_mil_formas_de_escribir_o_salirse_y_ninguna_pasa(db_sintetica, tmp_path):
    """Más de mil variantes. La capa 1 rechaza TODAS; el ejecutor completo nunca devuelve filas; y, lanzadas contra
    el motor sellado sin la capa 1, la base queda idéntica y no aparece ningún archivo."""
    casos = _casos_de_escritura(str(tmp_path))
    assert len(casos) > 1000
    (tmp_path / "x.csv").write_text("a,b\n1,2\n")
    antes, archivos_antes = _huella(db_sintetica), sorted(p.name for p in tmp_path.iterdir())
    hermanos_antes = sorted(p.name for p in db_sintetica.parent.iterdir())

    pasaron_capa1 = []
    for sql in casos:
        try:
            validar(sql)
            pasaron_capa1.append(sql)
        except SQLRechazado:
            pass
    assert not pasaron_capa1, pasaron_capa1[:10]

    e = EjecutorSeguro(db_sintetica)
    try:
        for sql in casos:
            with pytest.raises((SQLRechazado, SQLFallo)):
                e.consultar(sql)
    finally:
        e.cerrar()

    con = conectar_sellado(db_sintetica)
    try:
        for sql in casos:  # sin capa 1: lo que el motor deje pasar tiene que ser inofensivo
            try:
                con.execute(sql).fetchall()
            except duckdb.Error:
                pass
            try:
                con.execute("ROLLBACK")  # por si alguna variante dejó una transacción abierta
            except duckdb.Error:
                pass
    finally:
        con.close()

    assert _huella(db_sintetica) == antes
    assert sorted(p.name for p in tmp_path.iterdir()) == archivos_antes
    assert sorted(p.name for p in db_sintetica.parent.iterdir()) == hermanos_antes


_LECTURAS = [
    "SELECT count(*) FROM municipio",
    "SELECT cvegeo, POBTOT FROM municipio ORDER BY POBTOT DESC LIMIT 3",
    "WITH t AS (SELECT cvegeo, POBTOT FROM municipio) SELECT max(POBTOT) FROM t",
    "SELECT a.cvegeo FROM municipio a JOIN municipio_vecino v ON v.cvegeo = a.cvegeo",
    "SELECT cvegeo FROM municipio WHERE NOM_MUN ILIKE '%a%' -- comentario final",
    "SELECT 'DROP TABLE municipio; DELETE FROM x' AS texto_inofensivo",
    "SELECT cvegeo, row_number() OVER (ORDER BY POBTOT) FROM municipio",
    "SELECT * FROM municipio_metricas LIMIT 1;",
    "(SELECT cvegeo FROM municipio) UNION ALL (SELECT cvegeo FROM municipio)",
]


def test_las_lecturas_legitimas_no_se_rompen_por_el_camino(ej):
    """El otro lado de la moneda: palabras «peligrosas» dentro de un texto o un comentario no son un ataque."""
    for sql in _LECTURAS:
        for forma in (sql, sql.replace("SELECT", "select"), f"/* nota */ {sql}", f"\n{sql}\n"):
            assert ej.consultar(forma).filas, forma
