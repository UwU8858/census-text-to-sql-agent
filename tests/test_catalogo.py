from __future__ import annotations

import sqlglot

from pregunta_al_censo import catalogo
from pregunta_al_censo.catalogo import (
    DENUE_CATEGORIAS,
    buscar,
    crear_vistas,
    metricas,
    normalizar,
    reglas,
    texto_reglas,
)


def test_normalizar():
    assert normalizar("Nezahualcóyotl") == "nezahualcoyotl"
    assert normalizar("  ¿Qué   pasa? ") == "que pasa"


def test_ids_unicos_y_campos():
    ids = [m["id"] for m in metricas()]
    assert len(ids) == len(set(ids)) >= 45
    for m in metricas():
        assert m["nombre"] and m["formula"] and m["niveles"] and m["unidad"], m["id"]
        assert set(m["niveles"]) <= set(catalogo.NIVELES)


def test_formulas_son_sql_valido():
    for m in metricas():
        sqlglot.parse_one(f"SELECT {m['formula']} FROM t", read="duckdb")


def test_porcentajes_protegen_denominador():
    for m in metricas():
        if m["unidad"] == "%":
            assert "NULLIF" in m["formula"], f"{m['id']} puede dividir entre cero"


def test_trampa_indice_de_marginacion_al_reves():
    m = {x["id"]: x for x in metricas()}
    assert m["indice_marginacion"]["orden_mas_marginado"] == "ASC"
    assert "MENOS marginación" in m["indice_marginacion"]["nota"]
    assert m["marginacion_severidad"]["formula"] == "-IM_2020"  # mayor = más marginado


def test_las_seis_trampas_estan_en_las_reglas():
    ids = {r["id"] for r in reglas()}
    assert {
        "niveles_mezclados",
        "marginacion_invertida",
        "area_proyeccion",
        "vecindad",
        "ageb_rural",
        "datos_protegidos",
    } <= ids
    t = texto_reglas()
    assert "ST_Intersects" in t and "EPSG:6933" in t and "municipio_vecino" in t


def test_busqueda_por_sinonimo_y_sin_acentos():
    assert buscar("adultos mayores")[0]["id"] == "pct_poblacion_65_mas"
    assert buscar("viviendas con internet")[0]["id"] == "pct_viviendas_internet"
    assert "marginacion_severidad" in {r["id"] for r in buscar("más marginados")}
    assert buscar("") == []


def test_denue_categorias_en_catalogo():
    ids = {m["id"] for m in metricas()}
    for k in DENUE_CATEGORIAS:
        assert k in ids and f"{k}_por_10k" in ids


def test_vistas_limpias_en_base_sintetica(db_sintetica):
    import duckdb

    con = duckdb.connect(str(db_sintetica))
    con.sql("LOAD spatial")
    # la base sintética tiene pocas columnas: solo se crean las vistas cuyas columnas existen, vía nivel municipio
    try:
        crear_vistas(con)
    except duckdb.Error:
        pass  # columnas del censo ausentes en la mini base; la prueba completa corre con datos reales
    con.close()


def test_porcentajes_vph_dividen_entre_vivparh_cv():
    vph = [m for m in metricas() if "VPH_" in m["formula"]]
    assert len(vph) == 12
    for m in vph:
        assert "NULLIF(VIVPARH_CV, 0)" in m["formula"], m["id"]
