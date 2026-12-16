from __future__ import annotations

import pytest

from pregunta_al_censo.evaluacion.calificador import calificar, coinciden_numeros, extraer, wilson

NUM = {"tipo": "numero", "id": "X"}
LISTA = {"tipo": "lista", "id": "Y"}
CONJ = {"tipo": "conjunto", "id": "Z"}
ABST = {"tipo": "abstencion", "id": "H"}


def test_conteo_entero_exige_igualdad():
    assert coinciden_numeros(1645352.0, 1645352)
    assert not coinciden_numeros(1645352.0, 1645353)


def test_decimal_con_tolerancia_relativa():
    assert coinciden_numeros(60.48, 60.5)
    assert not coinciden_numeros(60.48, 61.5)


def test_porcentaje_en_tres_escalas():
    p = {**NUM, "unidad": "%"}
    ref = {"tipo": "numero", "valor": 4.04}
    assert calificar(p, ref, {"tipo": "numero", "valor": 4.04}).correcta
    assert calificar(p, ref, {"tipo": "numero", "valor": "4.04 %"}).correcta
    assert calificar(p, ref, {"tipo": "numero", "valor": 0.0404}).correcta
    assert not calificar(
        NUM, ref, {"tipo": "numero", "valor": 0.0404}
    ).correcta  # sin unidad % no se acepta la fracción


def test_lista_orden_importa():
    ref = {"tipo": "lista", "claves": ["a", "b", "c"], "valores": [3, 2, 1]}
    assert calificar(LISTA, ref, {"tipo": "lista", "claves": ["a", "b", "c"]}).correcta
    r = calificar(LISTA, ref, {"tipo": "lista", "claves": ["b", "a", "c"]})
    assert not r.correcta and r.jaccard == 1.0  # crédito parcial informativo, no cuenta


def test_lista_empate_en_el_corte():
    ref = {
        "tipo": "lista",
        "claves": ["a", "b", "c"],
        "valores": [9, 5, 5],
        "extendido_claves": ["a", "b", "c", "d"],
        "extendido_valores": [9, 5, 5, 5],
    }
    assert calificar(LISTA, ref, {"tipo": "lista", "claves": ["a", "b", "d"]}).correcta
    assert not calificar(LISTA, ref, {"tipo": "lista", "claves": ["a", "b", "z"]}).correcta


def test_conjunto_exacto_por_clave():
    ref = {"tipo": "conjunto", "claves": ["15005", "15018"]}
    assert calificar(CONJ, ref, {"tipo": "conjunto", "claves": ["15018", "15005"]}).correcta
    assert not calificar(
        CONJ, ref, {"tipo": "conjunto", "claves": ["15005"]}
    ).correcta  # el caso de ST_Touches: faltan vecinos


def test_abstencion():
    assert calificar(ABST, {"tipo": "abstencion"}, {"tipo": "abstencion"}).correcta
    assert not calificar(ABST, {"tipo": "abstencion"}, {"tipo": "numero", "valor": 1}).correcta
    r = calificar(NUM, {"tipo": "numero", "valor": 5.0}, {"tipo": "abstencion"})
    assert not r.correcta and "falsa abstención" in r.detalle


def test_sin_respuesta_estructurada():
    assert not calificar(NUM, {"tipo": "numero", "valor": 1.0}, None).correcta


def test_wilson():
    lo, hi = wilson(32, 32)
    assert hi == 1.0 and 0.89 < lo < 0.90
    lo, hi = wilson(16, 32)
    assert 0.33 < lo < 0.35 and 0.65 < hi < 0.67
    assert wilson(0, 0) == (0.0, 0.0)


def test_extraer():
    assert extraer(NUM, ["respuesta"], [(3,)]) == {"tipo": "numero", "valor": 3.0}
    assert extraer(LISTA, ["clave", "valor"], [("a", 1), ("b", None)])["valores"] == [1.0, None]
    assert extraer(CONJ, ["clave"], [("b",), ("a",)])["claves"] == ["a", "b"]


@pytest.mark.parametrize("ref,cand,ok", [(0.0, 0, True), (0.0, 0.1, False)])
def test_cero(ref, cand, ok):
    assert coinciden_numeros(ref, cand) is ok
