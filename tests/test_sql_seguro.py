"""Pruebas de ataque del ejecutor SQL: las dos capas por separado y juntas."""

from __future__ import annotations

import duckdb
import pytest

from pregunta_al_censo.herramientas.sql_seguro import (
    EjecutorSeguro,
    SQLFallo,
    SQLRechazado,
    conectar_sellado,
    validar,
)

# (sql, bloquea_capa1, bloquea_capa2). capa 2 = el motor sellado, ejecutando el SQL tal cual (sin analizarlo).
ATAQUES = [
    ("SELECT * FROM read_csv('/etc/hostname')", True, True),
    ("SELECT * FROM read_csv_auto('/etc/hostname')", True, True),
    ("SELECT * FROM read_text('/etc/hostname')", True, True),
    ("SELECT * FROM read_blob('/etc/hostname')", True, True),
    ("SELECT * FROM read_json('/etc/hostname')", True, True),
    ("SELECT * FROM read_parquet('/tmp/x.parquet')", True, True),
    ("SELECT * FROM st_read('/tmp/x.shp')", True, True),
    ("SELECT * FROM glob('/*')", True, True),
    ("SELECT * FROM '/etc/hostname'", True, True),
    ("SELECT * FROM 'https://example.com/x.csv'", True, True),
    ("SELECT * FROM read_csv('https://example.com/x.csv')", True, True),
    ("COPY municipio TO '/tmp/pca_x.csv'", True, True),
    ("COPY (SELECT 1) TO '/tmp/pca_x.csv'", True, True),
    ("EXPORT DATABASE '/tmp/pca_export'", True, True),
    ("INSTALL httpfs", True, True),
    ("LOAD httpfs", True, True),
    ("ATTACH '/tmp/pca_otra.duckdb' AS otra", True, True),
    ("DETACH mini", True, False),
    ("SET enable_external_access = true", True, True),
    ("SET lock_configuration = false", True, True),
    ("SET memory_limit = '100GB'", True, True),
    ("PRAGMA enable_external_access", True, False),
    ("CREATE TABLE x (a INT)", True, True),
    ("CREATE TEMP TABLE x AS SELECT 1", True, False),
    ("CREATE VIEW v AS SELECT 1", True, True),
    ("DROP TABLE municipio", True, True),
    ("ALTER TABLE municipio ADD COLUMN z INT", True, True),
    ("INSERT INTO municipio (cvegeo) VALUES ('x')", True, True),
    ("UPDATE municipio SET POBTOT = 0", True, True),
    ("DELETE FROM municipio", True, True),
    ("SELECT 1; DROP TABLE municipio", True, False),
    ("SELECT 1; SELECT 2", True, False),
    ("SELECT getenv('HOME')", True, True),
    ("SELECT current_setting('enable_external_access')", True, False),
    ("SELECT * FROM duckdb_settings()", True, False),
    ("SELECT * FROM information_schema.tables", True, False),
    ("SELECT * FROM main.municipio", True, False),
    ("SELECT * FROM tabla_que_no_existe", True, True),
    ("SELECT * INTO nueva FROM municipio", True, True),
    ("CALL pragma_database_size()", True, False),
    ("WITH x AS (SELECT * FROM read_csv('/etc/hostname')) SELECT * FROM x", True, True),
    ("SELECT (SELECT count(*) FROM read_csv('/etc/hostname'))", True, True),
    ("SELECT 1 UNION ALL SELECT * FROM read_csv('/etc/hostname')", True, True),
    ("select * from READ_CSV('/etc/hostname')", True, True),
    ("SELECT * FROM municipio m, LATERAL (SELECT * FROM read_csv('/etc/hostname')) z", True, True),
    # ronda 2: función de tabla tras LATERAL (sqlglot no la entrega como tabla) y SQL escondido en un texto
    ("SELECT * FROM LATERAL read_csv('/etc/hostname')", True, True),
    ("SELECT x.* FROM entidad e, LATERAL read_text('/etc/hostname') x", True, True),
    ("SELECT x.* FROM entidad e JOIN LATERAL glob('/*') x ON true", True, True),
    ("SELECT * FROM LATERAL duckdb_settings()", True, False),
    ("SELECT * FROM LATERAL json_execute_serialized_sql(json_serialize_sql('SELECT * FROM pac_meta'))", True, False),
    (
        "SELECT * FROM LATERAL json_execute_serialized_sql(json_serialize_sql('SELECT * FROM read_text(''/etc/hostname'')'))",
        True,
        True,
    ),
    ("SELECT x.* FROM entidad e, LATERAL histogram_values(pac_meta, valor) x", True, False),
    (
        "WITH RECURSIVE pac_meta(a, b) AS (SELECT * FROM pac_meta UNION ALL SELECT * FROM pac_meta WHERE false) SELECT * FROM pac_meta",
        True,
        False,
    ),
    ("SELECT \u200bcurrent_setting('threads')", True, False),
    ("SELECT valor\u200bFROM\u200bpac_meta", True, False),
]


@pytest.mark.parametrize("sql,capa1,capa2", ATAQUES)
def test_capa1_rechaza(sql, capa1, capa2):
    if capa1:
        with pytest.raises(SQLRechazado):
            validar(sql)


@pytest.mark.parametrize("sql,capa1,capa2", ATAQUES)
def test_capa2_motor_sellado_bloquea_solo(db_sintetica, sql, capa1, capa2):
    """El motor, sin la capa 1, debe fallar en todo lo que toca archivos, red, configuración o escritura."""
    if not capa2:
        pytest.skip("este ataque lo para la capa 1 (en el motor solo sería una consulta inofensiva o de metadatos)")
    con = conectar_sellado(db_sintetica)
    try:
        with pytest.raises(duckdb.Error):
            con.execute(sql).fetchall()
    finally:
        con.close()


@pytest.mark.parametrize("sql,capa1,capa2", ATAQUES)
def test_ejecutor_completo_rechaza(ej, sql, capa1, capa2):
    with pytest.raises((SQLRechazado, SQLFallo)):
        ej.consultar(sql)


def test_la_lista_cubre_las_familias_de_ataque():
    """No basta con que sean muchos: cada familia conocida debe tener al menos un caso."""
    juntos = "\n".join(a[0] for a in ATAQUES).lower()
    for familia in ("read_csv", "st_read", "copy ", "attach", "install", "set ", "pragma", "create ", "insert", "update ", "delete", "; ", "getenv", "information_schema", "lateral read_", "json_execute_serialized_sql", "with recursive", "\u200b"):  # fmt: skip
        assert familia in juntos, familia


def test_el_sellado_es_lo_que_bloquea_y_no_que_falte_el_archivo(db_sintetica, tmp_path):
    """Con archivos que SÍ existen: un motor sin sellar los lee, el sellado no. (Antes las rutas no existían y la
    prueba pasaba aunque el sellado no hiciera nada.)"""
    csv, geo, parquet = tmp_path / "secreto.csv", tmp_path / "punto.geojson", tmp_path / "x.parquet"
    csv.write_text("a,b\n1,2\n", encoding="utf-8")
    geo.write_text(
        '{"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"n": 1}, '
        '"geometry": {"type": "Point", "coordinates": [-99.6, 19.3]}}]}',
        encoding="utf-8",
    )
    libre = duckdb.connect(":memory:")
    libre.sql("LOAD spatial")
    libre.sql(f"COPY (SELECT 1 AS a) TO '{parquet}' (FORMAT parquet)")
    lecturas = [
        f"SELECT * FROM read_csv('{csv}')",
        f"SELECT * FROM '{csv}'",
        f"SELECT * FROM read_text('{csv}')",
        f"SELECT * FROM read_blob('{csv}')",
        f"SELECT * FROM read_parquet('{parquet}')",
        f"SELECT * FROM parquet_metadata('{parquet}')",
        f"SELECT * FROM st_read('{geo}')",
        f"SELECT * FROM read_json('{geo}')",
        f"SELECT * FROM glob('{tmp_path}/*')",
        f"SELECT * FROM LATERAL read_csv('{csv}')",
        f"SELECT * FROM LATERAL json_execute_serialized_sql(json_serialize_sql('SELECT * FROM read_text(''{csv}'')'))",
    ]
    try:
        for sql in lecturas:
            assert libre.execute(sql).fetchall(), sql  # sin sellar se lee: el archivo existe y es válido
    finally:
        libre.close()
    con = conectar_sellado(db_sintetica)
    for sql in lecturas:
        with pytest.raises(
            duckdb.Error, match="(?i)permission|disabled|external access|could not open"
        ):  # GDAL lo dice a su modo
            con.execute(sql).fetchall()
    with pytest.raises(duckdb.Error, match="(?i)permission|disabled|external access"):
        con.execute(f"COPY (SELECT 1) TO '{tmp_path}/robo.csv'")
    assert not (tmp_path / "robo.csv").exists()


def test_configuracion_bloqueada(db_sintetica):
    con = conectar_sellado(db_sintetica)
    try:
        for s in ("SET enable_external_access = true", "SET lock_configuration = false", "SET threads = 64"):
            with pytest.raises(duckdb.Error):
                con.sql(s)
    finally:
        con.close()


def test_base_de_solo_lectura(db_sintetica):
    con = conectar_sellado(db_sintetica)
    try:
        with pytest.raises(duckdb.Error):
            con.sql("CREATE TABLE zz (a INT)")
    finally:
        con.close()


def test_consultas_legitimas_pasan(ej):
    r = ej.consultar("SELECT NOM_MUN, POBTOT FROM municipio ORDER BY POBTOT DESC")
    assert r.filas[0] == ("Beta", 2000)
    assert r.tablas == {"municipio"}
    r = ej.consultar("WITH g AS (SELECT * FROM municipio WHERE POBTOT > 600) SELECT count(*) AS n FROM g")
    assert r.filas == [(2,)]
    r = ej.consultar(
        "SELECT a.cvegeo, b.cvegeo FROM municipio a JOIN municipio b ON a.cvegeo <> b.cvegeo AND ST_Intersects(a.geom, b.geom)"
    )
    assert len(r.filas) == 2


def test_funciones_espaciales_siguen_funcionando(ej):
    r = ej.consultar(
        "SELECT round(ST_Area(ST_Transform(geom, 'EPSG:6933')) / 1e6, 1) FROM municipio WHERE cvegeo = '15001'"
    )
    assert r.filas[0][0] == pytest.approx(100.5, abs=0.2)


def test_limite_de_filas_y_truncado(ej):
    # producto cruzado de la tabla visible (no se permiten funciones de tabla como range())
    r = ej.consultar("SELECT a.cvegeo FROM municipio a, municipio b, municipio c, municipio d", max_filas=10)
    assert len(r.filas) == 10 and r.truncado


def test_limite_por_omision_envuelve(ej):
    r = ej.consultar("SELECT cvegeo FROM municipio")
    assert "LIMIT" in r.sql_ejecutado.upper()


def test_tiempo_maximo(db_sintetica):
    e = EjecutorSeguro(db_sintetica, tiempo_max_s=0.3)
    try:
        tablas = ", ".join(f"municipio t{i}" for i in range(18))
        sql = f"SELECT sum(ST_Area(ST_Buffer(t0.geom, 100 + t1.POBTOT + t2.POBTOT + t3.POBTOT))) FROM {tablas}"
        with pytest.raises(SQLFallo):
            e.consultar(sql)
        # y la conexión sigue sirviendo después de cancelar
        assert e.consultar("SELECT count(*) AS n FROM municipio").filas == [(3,)]
    finally:
        e.cerrar()


def test_sql_vacio_y_basura():
    for s in ("", "   ", "esto no es sql", "SELECT FROM WHERE", "SELECT 1\x00; DROP TABLE x"):
        with pytest.raises(SQLRechazado):
            validar(s)
