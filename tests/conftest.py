"""Base sintética pequeña con el mismo esquema que la real (sin datos reales de nadie)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

RAIZ = Path(__file__).resolve().parents[1]
DB_REAL = RAIZ / "data" / "mx.duckdb"


def cuadro(x0: int, y0: int, lado: int = 10000) -> str:
    x1, y1 = x0 + lado, y0 + lado
    return f"POLYGON(({x0} {y0}, {x1} {y0}, {x1} {y1}, {x0} {y1}, {x0} {y0}))"


@pytest.fixture(scope="session")
def db_sintetica(tmp_path_factory) -> Path:
    ruta = tmp_path_factory.mktemp("db") / "mini.duckdb"
    con = duckdb.connect(str(ruta))
    con.sql("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    # 3 municipios en fila (el 1 y el 2 colindan; el 3 está lejos)
    cols = "cvegeo, NOM_MUN, POBTOT, POBFEM, VIVPAR_HAB, VPH_INTER, POB65_MAS, PSINDER, IM_2020, GM_2020, x0"
    filas = [
        ("'15001'", "'Alfa'", 1000, 520, 250, 100, 100, 300, 60.0, "'Muy bajo'", 2800000),
        ("'15002'", "'Beta'", 2000, 1010, 500, 50, 200, 900, 45.0, "'Alto'", 2810000),
        ("'15003'", "'Gamma'", 500, 260, 120, None, 30, None, 40.0, "'Muy alto'", 2900000),
    ]
    con.sql(
        f"CREATE TEMP TABLE m0 ({cols.replace(', x0', '')}, x0 INTEGER)".replace("cvegeo,", "cvegeo VARCHAR,")
        .replace(" NOM_MUN,", " NOM_MUN VARCHAR,")
        .replace(" POBTOT,", " POBTOT BIGINT,")
        .replace(" POBFEM,", " POBFEM BIGINT,")
        .replace(" VIVPAR_HAB,", " VIVPAR_HAB BIGINT,")
        .replace(" VPH_INTER,", " VPH_INTER BIGINT,")
        .replace(" POB65_MAS,", " POB65_MAS BIGINT,")
        .replace(" PSINDER,", " PSINDER BIGINT,")
        .replace(" IM_2020,", " IM_2020 DOUBLE,")
        .replace(" GM_2020,", " GM_2020 VARCHAR,")
    )
    for f in filas:
        con.sql("INSERT INTO m0 VALUES (" + ", ".join("NULL" if v is None else str(v) for v in f) + ")")
    con.sql("""
        CREATE TABLE municipio AS
        SELECT *, ST_SetCRS(ST_GeomFromText('POLYGON((' || x0 || ' 800000, ' || (x0 + 10000) || ' 800000, ' || (x0 + 10000) || ' 810000, '
               || x0 || ' 810000, ' || x0 || ' 800000))'), 'EPSG:6372') AS geom
        FROM m0
    """)
    con.sql("ALTER TABLE municipio DROP COLUMN x0")
    con.sql("ALTER TABLE municipio ADD COLUMN area_km2 DOUBLE; ALTER TABLE municipio ADD COLUMN geom_wgs84 GEOMETRY")
    con.sql(
        "UPDATE municipio SET area_km2 = ST_Area(ST_Transform(geom, 'EPSG:6933')) / 1e6, geom_wgs84 = ST_Transform(geom, 'EPSG:6372', 'EPSG:4326')"
    )
    con.sql("ALTER TABLE municipio ADD COLUMN P_3YMAS BIGINT; ALTER TABLE municipio ADD COLUMN P3YM_HLI BIGINT")
    con.sql(
        "CREATE TABLE municipio_vecino AS SELECT a.cvegeo, b.cvegeo AS cvegeo_vecino FROM municipio a JOIN municipio b "
        "ON a.cvegeo <> b.cvegeo AND ST_Intersects(a.geom, b.geom)"
    )
    con.sql(
        "CREATE TABLE entidad AS SELECT '15' AS cvegeo, 'Estado de México' AS NOM_ENT, sum(POBTOT) AS POBTOT FROM municipio"
    )
    con.sql("""CREATE TABLE ageb AS SELECT '1500100010001' AS cvegeo, '15001' AS cvegeo_mun, 100 AS POBTOT, 50 AS VIVPAR_HAB, 20 AS VPH_INTER,
               NULL::BIGINT AS PSINDER, 'Alto' AS GM_2020, -10.0 AS IM_2020, 1.5 AS area_km2,
               geom, ST_Transform(geom, 'EPSG:6372', 'EPSG:4326') AS geom_wgs84 FROM municipio WHERE cvegeo = '15001'""")
    con.sql(
        "CREATE TABLE localidad AS SELECT '150010001' AS cvegeo, '15001' AS cvegeo_mun, 'Alfa centro' AS NOM_LOC, 800 AS POBTOT, false AS agrupada"
    )
    con.sql("CREATE TABLE manzana AS SELECT '1500100010001001' AS cvegeo, '15001' AS cvegeo_mun, 10 AS POBTOT")
    con.sql(
        "CREATE TABLE denue_conteo AS SELECT '15001' AS cvegeo_mun, NULL::VARCHAR AS cvegeo_ageb, '621111' AS scian, '0 a 5 personas' AS estrato, 7 AS n"
    )
    con.sql("CREATE TABLE scian AS SELECT '621111' AS scian, 'Consultorios de medicina general' AS nombre")
    from pregunta_al_censo.catalogo import crear_vistas

    crear_vistas(con)  # como una base real: con sus vistas *_metricas y la huella del catálogo
    con.close()
    return ruta


@pytest.fixture()
def ej(db_sintetica):
    """Ejecutor sobre la base sintética. No cierra la conexión: es de solo lectura y se comparte (abrirla cuesta ~1 s)."""
    from pregunta_al_censo.herramientas.sql_seguro import EjecutorSeguro

    return EjecutorSeguro(db_sintetica)


@pytest.fixture(scope="session", autouse=True)
def _base_real_al_dia():
    """Si hay base real, deja sus vistas con el catálogo actual antes de que alguna prueba la abra (como hace la CLI)."""
    if DB_REAL.exists():
        from pregunta_al_censo.catalogo import asegurar_vistas

        estado, detalle = asegurar_vistas(DB_REAL)
        assert estado in ("al_dia", "actualizadas"), detalle


@pytest.fixture(scope="session")
def ej_real():
    if not DB_REAL.exists():
        pytest.skip("Falta data/mx.duckdb (corre `pregunta-al-censo datos`)")
    from pregunta_al_censo.herramientas.sql_seguro import EjecutorSeguro

    e = EjecutorSeguro(DB_REAL)
    yield e
    e.cerrar()
