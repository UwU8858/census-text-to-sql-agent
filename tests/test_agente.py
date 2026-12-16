"""El modo Claude se prueba con un cliente falso: ninguna prueba llama a la API de Anthropic."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pregunta_al_censo import agente
from pregunta_al_censo.agente import (
    HERRAMIENTAS,
    MODELO_POR_OMISION,
    candidato_desde_respuesta,
    costo,
    preguntar,
    prompt_sistema,
)


def bloque_uso(id_, nombre, entrada):
    return SimpleNamespace(type="tool_use", id=id_, name=nombre, input=entrada)


def respuesta(bloques, entrada=100, salida=50, cache=0):
    return SimpleNamespace(
        content=bloques,
        usage=SimpleNamespace(input_tokens=entrada, output_tokens=salida, cache_read_input_tokens=cache),
    )


class ClienteFalso:
    def __init__(self, guion):
        self.guion = list(guion)
        self.llamadas = []
        self.messages = self

    def create(self, **kw):
        self.llamadas.append(kw)
        return self.guion.pop(0)


def test_ciclo_consulta_y_responde(ej, tmp_path):
    c = ClienteFalso(
        [
            respuesta(
                [
                    bloque_uso(
                        "1",
                        "consultar_sql",
                        {"sql": "SELECT POBTOT AS respuesta FROM municipio WHERE cvegeo = '15001'", "proposito": "p"},
                    )
                ]
            ),
            respuesta(
                [
                    bloque_uso(
                        "2",
                        "responder",
                        {
                            "texto": "1,000",
                            "cifras": [{"etiqueta": "Alfa", "valor": 1000, "unidad": "personas", "clave": "15001"}],
                            "sql_final": "x",
                            "sin_respuesta": False,
                            "motivo": "",
                        },
                    )
                ],
                cache=6000,
            ),
        ]
    )
    r = preguntar("¿Cuántos habitantes tiene Alfa?", ej, cliente=c, salidas=tmp_path)
    assert r.respuesta["cifras"][0]["valor"] == 1000 and r.pasos == 2
    assert r.respuesta["fuentes"].startswith("Fuente: INEGI")  # la línea de fuentes la arma el código
    assert r.costo_usd == pytest.approx(costo(MODELO_POR_OMISION, 200, 100, 6000))
    kw = c.llamadas[0]
    assert (
        kw["model"] == "claude-opus-5-5"
        and kw["thinking"] == {"type": "adaptive"}
        and kw["output_config"] == {"effort": "medium"}
    )
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    # el resultado de la herramienta vuelve al modelo
    assert c.llamadas[1]["messages"][2]["content"][0]["type"] == "tool_result"


def test_sql_malicioso_vuelve_como_error_al_modelo(ej, tmp_path):
    c = ClienteFalso(
        [
            respuesta([bloque_uso("1", "consultar_sql", {"sql": "DROP TABLE municipio", "proposito": "x"})]),
            respuesta(
                [
                    bloque_uso(
                        "2",
                        "responder",
                        {"texto": "", "cifras": [], "sql_final": "", "sin_respuesta": True, "motivo": "m"},
                    )
                ]
            ),
        ]
    )
    r = preguntar("x", ej, cliente=c, salidas=tmp_path)
    assert "error" in c.llamadas[1]["messages"][2]["content"][0]["content"]
    assert r.respuesta["sin_respuesta"]


def test_limite_de_pasos(ej, tmp_path):
    c = ClienteFalso([respuesta([bloque_uso(str(i), "buscar_variable", {"texto": "internet"})]) for i in range(3)])
    r = preguntar("x", ej, cliente=c, salidas=tmp_path, max_pasos=3)
    assert r.respuesta is None and "límite" in r.error


def test_sin_cliente_usa_anthropic_sin_argumentos(ej, tmp_path, monkeypatch):
    import anthropic

    creados = []

    def falso(*a, **kw):
        creados.append((a, kw))
        return ClienteFalso(
            [
                respuesta(
                    [
                        bloque_uso(
                            "1",
                            "responder",
                            {"texto": "", "cifras": [], "sql_final": "", "sin_respuesta": True, "motivo": "m"},
                        )
                    ]
                )
            ]
        )

    monkeypatch.setattr(anthropic, "Anthropic", falso)
    preguntar("x", ej, salidas=tmp_path)
    assert creados == [((), {})]  # Anthropic() sin argumentos: la credencial sale del entorno


def test_herramientas_estrictas_y_sin_red_ni_archivos():
    nombres = {h["name"] for h in HERRAMIENTAS}
    assert nombres == {"buscar_variable", "buscar_lugar", "describir_tabla", "consultar_sql", "hacer_mapa", "responder"}
    assert all(h["strict"] and h["input_schema"]["additionalProperties"] is False for h in HERRAMIENTAS)


def test_prompt_incluye_reglas_y_tablas():
    p = prompt_sistema()
    assert "municipio_vecino" in p and "MÁS ALTO significa MENOS" in p and "pct_viviendas_internet" in p


def test_candidato_desde_respuesta():
    r = {
        "sin_respuesta": False,
        "cifras": [
            {"etiqueta": "a", "valor": 5, "unidad": "", "clave": "k1"},
            {"etiqueta": "b", "valor": 4, "unidad": "", "clave": "k2"},
        ],
    }
    assert candidato_desde_respuesta({"tipo": "numero"}, r) == {"tipo": "numero", "valor": 5}
    assert candidato_desde_respuesta({"tipo": "lista"}, r)["claves"] == ["k1", "k2"]
    assert candidato_desde_respuesta({"tipo": "conjunto"}, r)["claves"] == ["k1", "k2"]
    assert candidato_desde_respuesta({"tipo": "numero"}, {"sin_respuesta": True}) == {"tipo": "abstencion"}
    assert candidato_desde_respuesta({"tipo": "numero"}, None) is None


def test_el_modulo_no_crea_cliente_al_importar():
    assert not hasattr(agente, "cliente_global")
