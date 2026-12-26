from __future__ import annotations

import sqlglot

from pregunta_al_censo import catalogo
from pregunta_al_censo.catalogo import (
    DENUE_CATEGORIAS,
    buscar,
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


def test_vistas_limpias_en_base_sintetica(ej):
    """La base sintética tiene pocas columnas: cada vista trae solo las métricas cuyas columnas existen."""
    cols = {c for c, _ in ej.columnas_de("municipio_metricas")}
    assert {"cvegeo", "nombre", "poblacion_total", "pct_mujeres", "indice_marginacion", "consultorios_medicos"} <= cols
    assert "pct_viviendas_celular" not in cols  # VPH_CEL no existe en la mini base: la métrica se omite, no se inventa
    assert ej.consultar("SELECT consultorios_medicos FROM municipio_metricas WHERE cvegeo = '15001'").filas == [(7,)]
    assert {"cvegeo_mun", "agrupada"} <= {c for c, _ in ej.columnas_de("localidad_metricas")}


def test_las_categorias_del_denue_usan_clases_exactas():
    """Antes: «farmacias» = prefijo 4641 (con ópticas y naturistas) y «abarrotes» = 4611 (con carnicerías y fruterías)."""
    c = {k: v[0] for k, v in DENUE_CATEGORIAS.items()}
    assert c["farmacias"] == "scian IN ('464111', '464112')"
    assert c["tiendas_abarrotes"] == "scian = '461110'"
    assert c["primarias"] == "scian IN ('611121', '611122')" and "preescolares" in c and "secundarias" in c
    m = {x["id"]: x for x in metricas()}
    assert "privados y públicos" in m["consultorios_medicos"]["nombre"]
    assert "sector privado" not in m["consultorios_medicos"]["nombre"]
    assert buscar("primarias")[0]["id"].startswith("primarias")
    assert buscar("kínder")[0]["id"].startswith("preescolares")


def test_huella_del_catalogo_detecta_vistas_viejas(tmp_path):
    """Una base bajada con una versión anterior conserva sus vistas viejas: hay que notarlo y rehacerlas."""
    import duckdb

    ruta = tmp_path / "vieja.duckdb"
    con = duckdb.connect(str(ruta))
    con.sql("CREATE TABLE municipio AS SELECT '15001' AS cvegeo, 'Alfa' AS NOM_MUN, 10 AS POBTOT, 6 AS POBFEM")
    con.sql(
        "CREATE VIEW municipio_metricas AS SELECT cvegeo, 999.0 AS pct_mujeres FROM municipio"
    )  # vista vieja y mala
    assert not catalogo.vistas_al_dia(con)
    con.close()
    assert catalogo.asegurar_vistas(ruta)[0] == "actualizadas"
    con = duckdb.connect(str(ruta), read_only=True)
    assert catalogo.vistas_al_dia(con)
    assert con.sql("SELECT pct_mujeres FROM municipio_metricas").fetchall() == [(60.0,)]
    con.close()
    assert catalogo.asegurar_vistas(ruta) == ("al_dia", "")  # la segunda vez no toca nada
    (tmp_path / "basura.duckdb").write_bytes(b"esto no es una base")
    assert catalogo.asegurar_vistas(tmp_path / "basura.duckdb")[0] == "danada"
    duckdb.connect(str(tmp_path / "vacia.duckdb")).close()
    assert catalogo.asegurar_vistas(tmp_path / "vacia.duckdb")[0] == "danada"


def test_busqueda_ignora_palabras_vacias_y_entiende_la_negacion():
    """Antes: «sin internet» devolvía primero «sin servicios de salud» y «sin escolaridad»."""
    r = buscar("sin internet", 3)
    assert (
        r[0]["id"] == "pct_viviendas_internet" and "100 - pct_viviendas_internet" in r[0]["si_preguntan_por_los_que_no"]
    )
    assert buscar("sin agua", 3)[0]["id"] == "pct_viviendas_agua_entubada"
    assert buscar("sin luz", 3)[0]["id"] == "pct_viviendas_electricidad"
    assert buscar("sin seguro médico", 3)[0]["id"] == "pct_sin_servicios_salud"
    assert "si_preguntan_por_los_que_no" not in buscar("sin escolaridad", 3)[0]
    assert buscar("sin") == [] and buscar("de la") == []


def test_busqueda_con_palabras_de_la_calle():
    esperado = {
        "carro": "pct_viviendas_auto",
        "coche": "pct_viviendas_auto",
        "baño": "pct_viviendas_sanitario",
        "viejitos": "pct_poblacion_65_mas",
        "ancianos": "pct_poblacion_65_mas",
        "desempleados": "pct_desocupados",
        "trabajo": "pct_pea",
        "habitantes": "poblacion_total",
        "analfabetismo": "pct_analfabetas",
        "farmacias": "farmacias",
        "tienditas": "tiendas_abarrotes",
        "hospitales": "hospitales",
        "densidad de población": "densidad_hab_km2",
        "jefas de hogar": "pct_hogares_jefatura_femenina",
        "lengua indígena": "pct_poblacion_indigena",
        "piso de tierra": "pct_viviendas_piso_tierra",
        "casas vacías": "pct_viviendas_deshabitadas",
        "escolaridad promedio": "escolaridad_promedio",
        "población total": "poblacion_total",
    }
    fallos = {
        t: [r["id"] for r in buscar(t, 3)] for t, id_ in esperado.items() if id_ not in [r["id"] for r in buscar(t, 3)]
    }
    assert not fallos, fallos


def test_avisos_de_lo_que_no_existe():
    assert "CONEVAL" in " ".join(catalogo.avisos_busqueda("pobreza en Toluca"))
    assert "PO2SM" in " ".join(catalogo.avisos_busqueda("salario promedio"))
    assert "2020" in " ".join(catalogo.avisos_busqueda("población en 2024"))
    assert catalogo.avisos_busqueda("viviendas con internet") == []
    assert {r["id"] for r in buscar("pobreza", 5)} & {"grado_marginacion", "marginacion_severidad"}
    assert "promedio_hijos_nacidos_vivos" not in [r["id"] for r in buscar("salario promedio", 5)]


def test_porcentajes_vph_dividen_entre_vivparh_cv():
    vph = [m for m in metricas() if "VPH_" in m["formula"]]
    assert len(vph) == 13
    for m in vph:
        assert "NULLIF(VIVPARH_CV, 0)" in m["formula"], m["id"]
