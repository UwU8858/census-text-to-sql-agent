"""Construye ``data/mx.duckdb`` desde las fuentes descargadas.

Las tablas visibles para el agente son: entidad, municipio, municipio_vecino,
localidad, ageb, manzana, denue_conteo y scian (ver ``esquema.py``).
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import duckdb
import pandas as pd
import python_calamine

from ..espacial import cargar_spatial
from .descarga import DATOS

CLAVES_TEXTO = {"ENTIDAD", "NOM_ENT", "MUN", "NOM_MUN", "LOC", "NOM_LOC", "AGEB", "MZA"}
TEXTO_SIEMPRE = {"LONGITUD", "LATITUD", "ALTITUD"}  # vienen en grados-minutos-segundos
CRS_NATIVO = "EPSG:6372"  # Lambert Cónica Conforme ITRF2008, la del Marco Geoestadístico
CRS_AREAS = "EPSG:6933"  # áreas iguales: con ella el área de Edomex da 22,351.8 km2 (oficial 22,351)


def _csv(ruta: Path) -> str:
    return f"read_csv('{ruta}', all_varchar=true, quote='\"', header=true, encoding='utf-8')"


def _columnas_tipadas(con: duckdb.DuckDBPyConnection, rel: str, columnas: list[str]) -> list[str]:
    """Genera expresiones SELECT que convierten ``*`` y ``N/D`` en NULL y tipan por contenido."""
    aggs = []
    for c in columnas:
        if c in CLAVES_TEXTO:
            aggs.append(f"true AS n_{len(aggs)}, true AS e_{len(aggs)}")
            continue
        q = f'trim("{c}")'
        num = f"{q} IS NULL OR {q} IN ('*','N/D','N/A','') OR regexp_matches({q}, '^-?[0-9]+(\\.[0-9]+)?$')"
        ent = f"{q} IS NULL OR {q} IN ('*','N/D','N/A','') OR regexp_matches({q}, '^-?[0-9]+$')"
        aggs.append(f"bool_and({num}) AS n_{len(aggs)}, bool_and({ent}) AS e_{len(aggs)}")
    fila = con.sql(f"SELECT {', '.join(aggs)} FROM {rel}").fetchall()[0]
    exprs = []
    for i, c in enumerate(columnas):
        q = f'trim("{c}")'
        if c in CLAVES_TEXTO:
            exprs.append(f'"{c}"')
            continue
        limpio = f"NULLIF(NULLIF(NULLIF(NULLIF({q}, '*'), 'N/D'), 'N/A'), '')"
        if c in TEXTO_SIEMPRE or not fila[2 * i]:
            exprs.append(f'{limpio} AS "{c}"')
        elif fila[2 * i + 1]:
            exprs.append(f'TRY_CAST({limpio} AS BIGINT) AS "{c}"')
        else:
            exprs.append(f'TRY_CAST({limpio} AS DOUBLE) AS "{c}"')
    return exprs


def _hoja(ruta: Path, hoja: str) -> pd.DataFrame:
    filas = python_calamine.CalamineWorkbook.from_path(str(ruta)).get_sheet_by_name(hoja).to_python()
    cab = [str(c).strip() for c in filas[0]]
    return pd.DataFrame(filas[1:], columns=cab)


def construir(cve_ent: str = "15", datos: Path = DATOS, destino: Path | None = None, log=print) -> Path:
    crudo = datos / "crudo"
    csvd = crudo / "csv"
    csvd.mkdir(parents=True, exist_ok=True)
    for zname, pre in [(f"iter_{cve_ent}.zip", "iter"), (f"ageb_mza_{cve_ent}.zip", "ageb")]:
        with zipfile.ZipFile(crudo / zname) as z:
            for i in z.infolist():
                if i.filename.endswith(".csv") and not i.is_dir():
                    tipo = "dic" if "diccionario" in i.filename.lower() else "datos"
                    if "tam_loc" in i.filename:
                        continue
                    (csvd / f"{pre}_{tipo}.csv").write_bytes(z.read(i))
    with zipfile.ZipFile(crudo / "IMU_2020.zip") as z:
        z.extract("IMU_2020.xls", csvd)

    destino = destino or datos / "mx.duckdb"
    if destino.exists():
        destino.unlink()
    con = duckdb.connect()
    cargar_spatial(con)
    con.sql("SET geometry_always_xy = true")
    mg = crudo / f"marco_{cve_ent}"

    # ---------- censo ----------
    log("Censo (ITER y AGEB/manzana) ...")
    con.sql(f"CREATE TEMP TABLE iter_txt AS SELECT * FROM {_csv(csvd / 'iter_datos.csv')} WHERE ENTIDAD = '{cve_ent}'")
    con.sql(f"CREATE TEMP TABLE ageb_txt AS SELECT * FROM {_csv(csvd / 'ageb_datos.csv')} WHERE ENTIDAD = '{cve_ent}'")
    cols_iter = [c[0] for c in con.sql("DESCRIBE iter_txt").fetchall()]
    cols_ageb = [c[0] for c in con.sql("DESCRIBE ageb_txt").fetchall()]
    ti = _columnas_tipadas(con, "iter_txt", cols_iter)
    ta = _columnas_tipadas(con, "ageb_txt", cols_ageb)
    con.sql(f"CREATE TEMP TABLE iter AS SELECT {', '.join(ti)} FROM iter_txt")
    con.sql(f"CREATE TEMP TABLE agebmz AS SELECT {', '.join(ta)} FROM ageb_txt")

    def sin_claves(cols, quitar=()):
        return [c for c in cols if c not in CLAVES_TEXTO and c not in quitar]

    # ---------- CONAPO ----------
    log("CONAPO ...")
    imm = _hoja(crudo / "IMM_2020.xlsx", "IMM_2020")
    imm = imm[imm["CVE_ENT"].astype(str) == cve_ent].rename(columns={"PL.5000": "PL_5000"})
    imu = _hoja(csvd / "IMU_2020.xls", "IMU_2020")
    imu = imu[imu["ENT"].astype(str) == cve_ent]
    con.register("imm_df", imm)
    con.register("imu_df", imu)
    marg_m = [
        "ANALF",
        "SBASC",
        "OVSDE",
        "OVSEE",
        "OVSAE",
        "OVPT",
        "VHAC",
        "PL_5000",
        "PO2SM",
        "IM_2020",
        "GM_2020",
        "IMN_2020",
    ]
    marg_a = [
        "P6A14NAE",
        "SBASC",
        "PSDSS",
        "OVSDE",
        "OVSEE",
        "OVSAE",
        "OVPT",
        "OVSREF",
        "OVSINT",
        "OVSCEL",
        "OVHAC",
        "IM_2020",
        "GM_2020",
        "IMN_2020",
    ]
    colisiones = (set(marg_m) | set(marg_a)) & set(cols_iter + cols_ageb)
    if colisiones:
        raise ValueError(f"Columnas de CONAPO chocan con las del censo: {colisiones}")

    # ---------- geometría ----------
    log("Geometrías ...")
    enc = "open_options=['ENCODING=ISO-8859-1']"
    for capa, nom in [("ent", "g_ent"), ("mun", "g_mun"), ("a", "g_a"), ("ar", "g_ar")]:
        con.sql(
            f"CREATE TEMP TABLE {nom} AS SELECT CVEGEO AS k, geom FROM st_read('{mg / (cve_ent + capa)}.shp', {enc})"
        )

    area = f"round(ST_Area(ST_Transform(geom, '{CRS_NATIVO}', '{CRS_AREAS}')) / 1e6, 3)"
    wgs = f"ST_Transform(geom, '{CRS_NATIVO}', 'EPSG:4326')"

    # ---------- tablas finales (en memoria, luego se copian) ----------
    cm = ", ".join(f'k."{c}"' for c in sin_claves(cols_iter, TEXTO_SIEMPRE | {"TAMLOC"}))
    con.sql(f"""
        CREATE TABLE municipio AS
        SELECT k.ENTIDAD || k.MUN AS cvegeo, k.ENTIDAD AS cve_ent, k.MUN AS cve_mun, k.NOM_MUN, {cm},
               m.ANALF, m.SBASC, m.OVSDE, m.OVSEE, m.OVSAE, m.OVPT, m.VHAC, m."PL_5000", m.PO2SM,
               m.IM_2020, m.GM_2020, m.IMN_2020,
               g.geom AS geom, {area.replace("geom", "g.geom")} AS area_km2
        FROM iter k
        LEFT JOIN (SELECT CVE_MUN, ANALF, SBASC, OVSDE, OVSEE, OVSAE, OVPT, VHAC, "PL_5000", PO2SM,
                          IM_2020, GM_2020, IMN_2020 FROM imm_df) m ON m.CVE_MUN = k.ENTIDAD || k.MUN
        LEFT JOIN g_mun g ON g.k = k.ENTIDAD || k.MUN
        WHERE k.LOC = '0000' AND k.MUN <> '000'
    """)
    con.sql("ALTER TABLE municipio ADD COLUMN geom_wgs84 GEOMETRY")
    con.sql(f"UPDATE municipio SET geom_wgs84 = {wgs}")

    con.sql(f"""
        CREATE TABLE entidad AS
        SELECT k.ENTIDAD AS cvegeo, 'Estado de México' AS NOM_ENT, k.POBTOT, k.VIVPAR_HAB, k.VIVTOT,
               g.geom AS geom, {area.replace("geom", "g.geom")} AS area_km2
        FROM iter k
        LEFT JOIN g_ent g ON g.k = k.ENTIDAD
        WHERE k.MUN = '000' AND k.LOC = '0000'
    """)

    cl = ", ".join(f'k."{c}"' for c in sin_claves(cols_iter, TEXTO_SIEMPRE | {"TAMLOC"}))
    con.sql(f"""
        CREATE TABLE localidad AS
        SELECT k.ENTIDAD || k.MUN || k.LOC AS cvegeo, k.ENTIDAD || k.MUN AS cvegeo_mun, k.NOM_LOC,
               k.LONGITUD, k.LATITUD, k.ALTITUD, k.TAMLOC,
               (k.LOC IN ('9998','9999')) AS agrupada, {cl}
        FROM iter k
        WHERE k.LOC <> '0000' AND k.MUN <> '000'
    """)

    ca = ", ".join(f'k."{c}"' for c in sin_claves(cols_ageb))
    # Las claves de ageb_txt (ENTIDAD, MUN, LOC, AGEB, MZA) se toman del texto original.
    con.sql(f"""
        CREATE TABLE ageb AS
        SELECT k.ENTIDAD || k.MUN || k.LOC || k.AGEB AS cvegeo, k.ENTIDAD || k.MUN AS cvegeo_mun,
               k.ENTIDAD || k.MUN || k.LOC AS cvegeo_loc, k.NOM_MUN, k.NOM_LOC AS tipo_fila,
               {ca},
               u.P6A14NAE, u.SBASC, u.PSDSS, u.OVSDE, u.OVSEE, u.OVSAE, u.OVPT, u.OVSREF, u.OVSINT, u.OVSCEL, u.OVHAC,
               u.IM_2020, u.GM_2020, u.IMN_2020,
               coalesce(ga.geom, gr.geom) AS geom,
               CASE WHEN ga.geom IS NOT NULL THEN 'urbana' WHEN gr.geom IS NOT NULL THEN 'rural' END AS capa_geometria
        FROM agebmz k
        LEFT JOIN (SELECT CVE_AGEB, P6A14NAE, SBASC, PSDSS, OVSDE, OVSEE, OVSAE, OVPT, OVSREF, OVSINT, OVSCEL, OVHAC,
                          IM_2020, GM_2020, IMN_2020 FROM imu_df) u ON u.CVE_AGEB = k.ENTIDAD || k.MUN || k.LOC || k.AGEB
        LEFT JOIN g_a ga ON ga.k = k.ENTIDAD || k.MUN || k.LOC || k.AGEB
        LEFT JOIN g_ar gr ON ga.k IS NULL AND gr.k = k.ENTIDAD || k.MUN || k.AGEB
        WHERE k.AGEB <> '0000' AND k.MZA = '000'
    """)
    con.sql("ALTER TABLE ageb ADD COLUMN area_km2 DOUBLE; ALTER TABLE ageb ADD COLUMN geom_wgs84 GEOMETRY")
    con.sql(f"UPDATE ageb SET area_km2 = {area}, geom_wgs84 = {wgs} WHERE geom IS NOT NULL")
    con.sql("ALTER TABLE ageb DROP COLUMN tipo_fila")

    cz = ", ".join(f'k."{c}"' for c in sin_claves(cols_ageb))
    con.sql(f"""
        CREATE TABLE manzana AS
        SELECT k.ENTIDAD || k.MUN || k.LOC || k.AGEB || k.MZA AS cvegeo,
               k.ENTIDAD || k.MUN || k.LOC || k.AGEB AS cvegeo_ageb, k.ENTIDAD || k.MUN AS cvegeo_mun, {cz}
        FROM agebmz k
        WHERE k.MZA <> '000'
    """)

    # vecinos: ST_Intersects (con ST_Touches salen 3 de los 9 vecinos de Toluca por micro-solapes de ~0.4 m2)
    con.sql("""
        CREATE TABLE municipio_vecino AS
        SELECT a.cvegeo, b.cvegeo AS cvegeo_vecino
        FROM municipio a JOIN municipio b ON a.cvegeo <> b.cvegeo AND ST_Intersects(a.geom, b.geom)
    """)

    # ---------- DENUE: solo conteos ----------
    den = datos / "denue_conteos.csv"
    if den.exists():
        log("DENUE (conteos) ...")
        con.sql(f"""
            CREATE TABLE denue_conteo AS
            SELECT '{cve_ent}' || cve_mun AS cvegeo_mun,
                   CASE WHEN cve_ageb <> '' AND cve_loc <> '' THEN '{cve_ent}' || cve_mun || cve_loc || cve_ageb END AS cvegeo_ageb,
                   scian, estrato, sum(n::BIGINT)::BIGINT AS n
            FROM read_csv('{den}', all_varchar=true, header=true)
            GROUP BY ALL
        """)
        con.sql(
            f"CREATE TABLE scian AS SELECT scian, nombre FROM read_csv('{datos / 'scian.csv'}', all_varchar=true, header=true)"
        )
        con.sql(f"CREATE TABLE denue_edicion AS SELECT '{_edicion()}' AS edicion")

    # ---------- escribir el archivo final ----------
    log("Escribiendo mx.duckdb ...")
    con.sql(f"ATTACH '{destino}' AS out")
    tablas = ["entidad", "municipio", "municipio_vecino", "localidad", "ageb", "manzana"]
    if den.exists():
        tablas += ["denue_conteo", "scian", "denue_edicion"]
    for t in tablas:
        con.sql(f"CREATE TABLE out.{t} AS SELECT * FROM {t}")
    for t in ("municipio", "ageb"):
        con.sql(f"CREATE INDEX idx_{t}_geom ON out.{t} USING RTREE (geom)")
    con.sql("DETACH out")
    con.close()
    return destino


def _edicion() -> str:
    import yaml

    f = yaml.safe_load((Path(__file__).resolve().parents[1] / "fuentes.yaml").read_text(encoding="utf-8"))
    return f["inegi"]["denue"]["edicion"]
