"""Segunda referencia independiente (pandas y GeoPandas, sin SQL ni la base DuckDB).

Lee directamente los CSV y shapefiles de ``data/crudo``. Si una respuesta de aquí no coincide con la del SQL,
la pregunta no entra al banco hasta resolverlo.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import pandas as pd

from ..datos.descarga import DATOS


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.strip(), errors="coerce")  # '*', 'N/D' -> NaN


@lru_cache(maxsize=1)
def _censo(datos: Path = DATOS):
    csv = datos / "crudo" / "csv"
    it = pd.read_csv(csv / "iter_datos.csv", dtype=str, encoding="utf-8-sig", quotechar='"')
    ag = pd.read_csv(csv / "ageb_datos.csv", dtype=str, encoding="utf-8-sig", quotechar='"')
    mun = it[(it["LOC"] == "0000") & (it["MUN"] != "000")].copy()
    mun["cvegeo"] = mun["ENTIDAD"] + mun["MUN"]
    a = ag[(ag["AGEB"] != "0000") & (ag["MZA"] == "000")].copy()
    a["cvegeo"] = a["ENTIDAD"] + a["MUN"] + a["LOC"] + a["AGEB"]
    a["cvegeo_mun"] = a["ENTIDAD"] + a["MUN"]
    return mun.set_index("cvegeo"), a.set_index("cvegeo")


@lru_cache(maxsize=1)
def _geo(datos: Path = DATOS):
    mg = datos / "crudo" / "marco_15"
    mun = gpd.read_file(mg / "15mun.shp", encoding="ISO-8859-1").set_index("CVEGEO")
    mun["area_km2"] = mun.to_crs(6933).area / 1e6
    a = gpd.read_file(mg / "15a.shp", encoding="ISO-8859-1").set_index("CVEGEO")
    ar = gpd.read_file(mg / "15ar.shp", encoding="ISO-8859-1")
    ar["k"] = ar["CVE_ENT"] + ar["CVE_MUN"] + ar["CVE_AGEB"]
    return mun, a, ar.set_index("k")


@lru_cache(maxsize=1)
def _denue(datos: Path = DATOS):
    d = pd.read_csv(datos / "denue_conteos.csv", dtype={"cve_mun": str, "cve_loc": str, "cve_ageb": str, "scian": str})
    d["cvegeo_mun"] = "15" + d["cve_mun"]
    return d


def _lista(serie: pd.Series, k: int, asc: bool = False) -> dict:
    s = serie.dropna().sort_values(ascending=asc, kind="mergesort")
    top = s.iloc[:k]
    ext = s.iloc[: k + 10]
    return {
        "tipo": "lista",
        "claves": list(top.index),
        "valores": [float(v) for v in top],
        "extendido_claves": list(ext.index),
        "extendido_valores": [float(v) for v in ext],
    }


def _vecinos(cve: str) -> list[str]:
    mun, _, _ = _geo()
    g = mun.geometry
    return sorted(c for c in mun.index if c != cve and g[c].intersects(g[cve]))


def calcular(qid: str) -> dict | None:
    """Respuesta por pandas/GeoPandas para la pregunta ``qid``; None si no hay segunda referencia."""
    mun, ag = _censo()
    gm, ga, gr = _geo()
    pob = _num(mun["POBTOT"])
    if qid == "A01":
        return {"tipo": "numero", "valor": float(pob["15033"])}
    if qid == "A05":
        return {"tipo": "numero", "valor": float(gm.loc["15106", "area_km2"])}
    if qid == "A07":
        return {"tipo": "numero", "valor": float(_num(ag["POBTOT"])["1510600010379"])}
    if qid == "B01":
        return _lista(100.0 * _num(mun["VPH_INTER"]) / _num(mun["VIVPARH_CV"]).where(lambda s: s != 0), 5, asc=True)
    if qid == "B04":
        return _lista(pob, 5)
    if qid == "C01":
        return {
            "tipo": "numero",
            "valor": float(100.0 * _num(mun["VPH_INTER"])["15106"] / _num(mun["VIVPARH_CV"])["15106"]),
        }
    if qid == "D02":
        return {"tipo": "numero", "valor": float((pob > 500000).sum())}
    if qid == "E01":
        d = _denue()
        return {
            "tipo": "numero",
            "valor": float(d[(d["cvegeo_mun"] == "15106") & d["scian"].str.startswith("6211")]["n"].sum()),
        }
    if qid == "E03":
        sel = ag[(ag["cvegeo_mun"] == "15106")]
        # Grado de marginación urbana por AGEB (CONAPO), leído del XLS original
        import python_calamine as pc

        filas = (
            pc.CalamineWorkbook.from_path(str(DATOS / "crudo" / "csv" / "IMU_2020.xls"))
            .get_sheet_by_name("IMU_2020")
            .to_python()
        )
        imu = pd.DataFrame(filas[1:], columns=[str(c).strip() for c in filas[0]]).set_index("CVE_AGEB")
        altos = imu[(imu["GM_2020"].isin(["Alto", "Muy alto"]))].index
        sel = sel[sel.index.isin(altos)]
        return {"tipo": "numero", "valor": float(_num(sel["PSINDER"]).sum())}
    if qid == "E04":
        d = _denue()
        return {
            "tipo": "numero",
            "valor": float(d[(d["cvegeo_mun"] == "15054") & d["scian"].isin(["464111", "464112"])]["n"].sum()),
        }
    if qid == "F01":
        return _lista(pob / gm["area_km2"], 5)
    if qid == "F02":
        return {"tipo": "conjunto", "claves": _vecinos("15106")}
    if qid == "F03":
        c = mun.index[mun["NOM_MUN"] == "Ixtapaluca"][0]
        return {"tipo": "numero", "valor": float(gm.loc[c, "area_km2"])}
    if qid == "F04":
        g = gm.geometry
        return {"tipo": "numero", "valor": float(g["15106"].centroid.distance(g["15054"].centroid) / 1000.0)}
    if qid == "F05":
        c = mun.index[mun["NOM_MUN"] == "Nezahualcóyotl"][0]
        return {"tipo": "conjunto", "claves": _vecinos(c)}
    if qid == "F06":
        cuenta = pd.Series({c: len(_vecinos(c)) for c in gm.index})
        return _lista(cuenta.astype(float), 1)
    if qid == "F07":
        sel = ag[ag["cvegeo_mun"] == "15106"]
        area = {}
        for cve in sel.index:
            g = ga.geometry.get(cve)
            if g is None:
                g = gr.geometry.get(cve[:5] + cve[9:])
            area[cve] = gpd.GeoSeries([g], crs=ga.crs).to_crs(6933).area.iloc[0] / 1e6
        dens = _num(sel["POBTOT"]) / pd.Series(area)
        return _lista(dens, 3)
    return None
