"""Pruebas sobre la base real (se saltan si no existe data/mx.duckdb). Cubren las 6 trampas."""

from __future__ import annotations

import duckdb
import pytest

from pregunta_al_censo.catalogo import metricas
from pregunta_al_censo.datos.integridad import verificar


def q(ej, sql):
    return ej.consultar(sql).filas


def test_integridad(ej_real):
    fallas = [r for r in verificar(ej_real.con) if not r[1]]
    assert not fallas, fallas


def test_trampa1_niveles_mezclados(ej_real):
    # la suma de AGEB urbanas de Toluca es 869,426; el municipio tiene 910,608 (la diferencia es población rural)
    assert q(ej_real, "SELECT sum(POBTOT) FROM ageb WHERE cvegeo_mun = '15106'")[0][0] == 869426
    assert q(ej_real, "SELECT POBTOT FROM municipio WHERE cvegeo = '15106'")[0][0] == 910608
    assert q(ej_real, "SELECT count(*) FROM ageb")[0][0] == 4465
    assert q(ej_real, "SELECT count(*) FROM manzana")[0][0] == 136907


def test_trampa2_marginacion_al_reves(ej_real):
    top = [
        f[0] for f in q(ej_real, "SELECT nombre FROM municipio_metricas ORDER BY marginacion_severidad DESC LIMIT 3")
    ]
    assert top == ["Zacualpan", "Villa Victoria", "Donato Guerra"]
    assert (
        q(ej_real, "SELECT cvegeo FROM municipio ORDER BY IM_2020 ASC LIMIT 1")[0][0]
        == q(ej_real, "SELECT cvegeo FROM municipio_metricas ORDER BY marginacion_severidad DESC LIMIT 1")[0][0]
    )


def test_trampa3_area_en_proyeccion_de_areas_iguales(ej_real):
    assert q(ej_real, "SELECT sum(area_km2) FROM municipio")[0][0] == pytest.approx(22351.75, abs=0.5)
    nativa = q(ej_real, "SELECT sum(ST_Area(geom)) / 1e6 FROM municipio")[0][0]
    assert nativa < 22351 * 0.996  # la proyección nativa subestima ~0.56%


def test_trampa4_vecinos_de_toluca(ej_real):
    assert q(ej_real, "SELECT count(*) FROM municipio_vecino WHERE cvegeo = '15106'")[0][0] == 9
    touches = q(
        ej_real,
        "SELECT count(*) FROM municipio a JOIN municipio b ON a.cvegeo = '15106' AND a.cvegeo <> b.cvegeo AND ST_Touches(a.geom, b.geom)",
    )[0][0]
    assert touches < 9  # con ST_Touches faltan vecinos por los micro-solapes


def test_trampa5_ageb_en_capa_rural(ej_real):
    assert q(ej_real, "SELECT count(*), sum(POBTOT) FROM ageb WHERE capa_geometria = 'rural'") == [(145, 488431)]
    assert q(ej_real, "SELECT count(*) FROM ageb WHERE geom IS NULL")[0][0] == 0


def test_trampa6_protegidos_son_null_no_cero(ej_real):
    n_null, n_cero = q(
        ej_real, "SELECT count(*) FILTER (WHERE POB65_MAS IS NULL), count(*) FILTER (WHERE POB65_MAS = 0) FROM manzana"
    )[0]
    assert n_null > 20000 and n_cero > 0
    # el porcentaje de una manzana protegida es NULL, no 0
    assert q(ej_real, "SELECT count(*) FROM manzana_metricas WHERE pct_poblacion_65_mas IS NULL")[0][0] >= n_null


def test_todas_las_metricas_corren_en_sus_vistas(ej_real):
    for nivel in ("municipio", "localidad", "ageb", "manzana"):
        cols = {r[0] for r in ej_real.con.sql(f"DESCRIBE {nivel}_metricas").fetchall()}
        esperadas = {m["id"] for m in metricas() if nivel in m["niveles"]}
        if nivel in ("localidad", "manzana"):
            esperadas = {
                e for e in esperadas if not e.endswith("_por_10k") and e not in ("consultorios_medicos", "farmacias")
            }
        faltan = {
            e
            for e in esperadas
            if e not in cols
            and not e.startswith(("consultorios", "farmacias", "escuelas", "hospitales", "restaurantes", "tiendas"))
        }
        assert not faltan, (nivel, faltan)
        assert ej_real.consultar(f"SELECT * FROM {nivel}_metricas LIMIT 5").filas


def test_confidencialidad_denue_solo_conteos(ej_real):
    cols = {r[0].lower() for r in ej_real.con.sql("DESCRIBE denue_conteo").fetchall()}
    assert cols == {"cvegeo_mun", "cvegeo_ageb", "scian", "estrato", "n"}


def test_ejemplos_de_eval_md(ej_real):
    assert q(ej_real, "SELECT sum(n) FROM denue_conteo WHERE cvegeo_mun = '15106' AND scian LIKE '6211%'")[0][0] == 735
    assert q(
        ej_real,
        "SELECT count(*), sum(PSINDER) FROM ageb WHERE cvegeo_mun = '15106' AND GM_2020 IN ('Alto', 'Muy alto')",
    ) == [(70, 112496)]
    assert (
        q(
            ej_real,
            "SELECT count(*) FROM ageb WHERE cvegeo_mun = '15106' AND POBTOT > 0 AND 100.0 * POB65_MAS / POBTOT > 15",
        )[0][0]
        == 24
    )


def test_catalogo_variables_generado():
    from pregunta_al_censo.catalogo import cargar_variables

    v = cargar_variables()
    assert "VPH_INTER" in v and "IM_2020" in v and len(v) > 250
    assert v["POB65_MAS"]["niveles"] == ["municipio", "localidad", "ageb", "manzana"]
    _ = duckdb


def test_denominador_vph_es_vivparh_cv(ej_real):
    """INEGI define los VPH_* sobre VIVPARH_CV, no sobre VIVPAR_HAB (Toluca: 139,441 / 239,528)."""
    vista = q(ej_real, "SELECT pct_viviendas_internet FROM municipio_metricas WHERE cvegeo = '15106'")[0][0]
    assert vista == pytest.approx(100.0 * 139441 / 239528)


def test_porcentajes_vph_no_pasan_de_100(ej_real):
    ids = [m["id"] for m in metricas() if "VPH_" in m["formula"]]
    for nivel in ("municipio", "localidad", "ageb", "manzana"):
        maximos = q(ej_real, f"SELECT {', '.join(f'max({i})' for i in ids)} FROM {nivel}_metricas")[0]
        assert all(v <= 100 for v in maximos), (nivel, dict(zip(ids, maximos, strict=True)))
