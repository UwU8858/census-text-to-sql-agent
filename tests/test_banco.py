from __future__ import annotations

import json
from collections import Counter

import pytest

from pregunta_al_censo.evaluacion.banco import PREGUNTAS, RESPUESTAS, cargar_preguntas, cargar_respuestas
from pregunta_al_censo.evaluacion.correr import agente_oraculo, evaluar, informe_md, metricas
from pregunta_al_censo.herramientas.sql_seguro import validar


def test_estructura_del_banco():
    p = cargar_preguntas()
    assert 40 <= len(p) <= 60
    assert len({q["id"] for q in p}) == len(p)
    assert Counter(q["conjunto"] for q in p) == {"ajuste": 20, "reservadas": len(p) - 20}
    assert {q["categoria"] for q in p} == set("ABCDEFGH")
    assert "canary" in PREGUNTAS.read_text(encoding="utf-8")


def test_ajuste_estratificado_incluye_los_10_ejemplos_y_ambas_particiones_tienen_todas_las_categorias():
    p = cargar_preguntas()
    ajuste = {q["id"] for q in p if q["conjunto"] == "ajuste"}
    assert {"A01", "B01", "B02", "B03", "D01", "F01", "E01", "F02", "E02", "E03"} <= ajuste  # los 10 de EVAL.md
    assert {q["categoria"] for q in p if q["conjunto"] == "reservadas"} == set("ABCDEFGH")


def test_cada_pregunta_numerica_trae_sql_de_solo_lectura_valido():
    for q in cargar_preguntas():
        if q["tipo"] == "abstencion":
            assert q.get("motivo") and "sql" not in q
        else:
            validar(q["sql"])  # pasa la capa 1


def test_columnas_convencion():
    for q in cargar_preguntas():
        if q["tipo"] == "numero":
            assert "AS respuesta" in q["sql"], q["id"]
        elif q["tipo"] in ("lista", "conjunto"):
            assert "AS clave" in q["sql"], q["id"]
        if q["tipo"] == "lista":
            assert f"LIMIT {q['k']}" in q["sql"], q["id"]


def test_al_menos_20_por_ciento_con_doble_calculo_y_todas_las_espaciales():
    p = cargar_preguntas()
    doble = {q["id"] for q in p if q.get("doble")}
    assert len(doble) >= 0.2 * len(p)
    assert {q["id"] for q in p if q["categoria"] == "F"} <= doble


def test_respuestas_json_consistente_con_el_banco():
    if not RESPUESTAS.exists():
        pytest.skip("falta evals/respuestas.json")
    r = cargar_respuestas()
    ids = {q["id"] for q in cargar_preguntas()}
    assert set(r["respuestas"]) == ids
    assert r["meta"]["huella_base"] and r["meta"]["ediciones"]["denue"] == "11/2026"
    assert all(d["coincide"] for d in r["doble"].values())
    assert r["meta"]["n_con_doble_calculo"] == len(r["doble"]) >= 0.2 * len(ids)
    json.dumps(r)


def test_metricas_e_informe_con_datos_falsos():
    res = [
        {
            "id": "A",
            "categoria": "A",
            "correcta": True,
            "ejecuto": True,
            "tabla_correcta": True,
            "abstuvo": False,
            "debia_abstenerse": False,
            "costo_usd": 0.1,
            "tokens": 10,
            "segundos": 1,
        },
        {
            "id": "H",
            "categoria": "H",
            "correcta": False,
            "ejecuto": True,
            "tabla_correcta": True,
            "abstuvo": False,
            "debia_abstenerse": True,
            "costo_usd": 0.1,
            "tokens": 10,
            "segundos": 1,
            "detalle": "x",
        },
    ]
    m = metricas(res)
    assert m["exactitud"] == 0.5 and m["abstencion_correcta"] == "0/1" and m["costo_usd"] == pytest.approx(0.2)
    md = informe_md(
        {
            "modelo": "m",
            "conjunto": "reservadas",
            "final": False,
            "resultados": res,
            "metricas": m,
            "huella_base": None,
            "huella_referencia": "a" * 64,
            "fecha": "hoy",
        }
    )
    assert "solo puntaje agregado" in md and "Fallas" not in md  # el detalle de reservadas no se enseña


def test_oraculo_da_100_por_ciento_con_datos_reales(ej_real):
    ev = evaluar(agente_oraculo(ej_real))
    assert ev["metricas"]["exactitud"] == 1.0, [r["id"] for r in ev["resultados"] if not r["correcta"]]
    assert ev["huella_base"] == ev["huella_referencia"], (
        "la base cambió: recalcula con `pregunta-al-censo eval --recalcular`"
    )
    assert ev["metricas"]["abstencion_correcta"] == "4/4"


def test_el_oraculo_si_detecta_una_referencia_rota(ej_real):
    """Un oráculo con la trampa de ST_Touches debe fallar F02 (si no, el calificador no sirve)."""
    base = agente_oraculo(ej_real)

    def con_touches(p):
        if p["id"] != "F02":
            return base(p)
        sql = p["sql"].replace("ST_Intersects", "ST_Touches")
        r = ej_real.consultar(sql)
        return {"candidato": {"tipo": "conjunto", "claves": sorted(f[0] for f in r.filas)}, "sql": sql, "ejecuto": True}

    ev = evaluar(con_touches, preguntas=[q for q in cargar_preguntas() if q["id"] == "F02"])
    assert ev["metricas"]["exactitud"] == 0.0
