"""Arnés de evaluación con `claude -p`: se prueba con un ejecutor falso y con un `claude` de mentira en el PATH."""

from __future__ import annotations

import json
import stat
import subprocess

import pytest

from pregunta_al_censo.cli import main
from pregunta_al_censo.evaluacion import claude_cli
from pregunta_al_censo.evaluacion.claude_cli import (
    PERMITIDAS,
    agente_claude_cli,
    analizar_salida,
    comando_claude,
    config_mcp,
)

P_NUM = {"id": "X1", "pregunta": "¿Cuánto?", "tipo": "numero"}


def test_comando_solo_permite_las_herramientas_del_servidor(tmp_path):
    cmd = comando_claude("¿Cuántos?", tmp_path / "c.json", "sonnet")
    assert cmd[:3] == ["claude", "-p", "¿Cuántos?"]
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert "--strict-mcp-config" in cmd and "--mcp-config" in cmd
    assert cmd[cmd.index("--tools") + 1] == ""  # sin Bash, Read ni nada propio
    i = cmd.index("--allowedTools") + 1
    assert cmd[i : i + len(PERMITIDAS)] == PERMITIDAS
    assert all(p.startswith("mcp__censo__") for p in PERMITIDAS) and len(PERMITIDAS) == 7
    assert "--json-schema" in cmd


def test_config_mcp_apunta_al_servidor(tmp_path):
    c = config_mcp(tmp_path / "mx.duckdb")["mcpServers"]["censo"]
    assert c["args"] == ["-m", "pregunta_al_censo", "mcp"]
    assert c["env"]["PREGUNTA_AL_CENSO_DATOS"] == str(tmp_path)


def test_analizar_salida_estructurada_y_texto():
    resp = {"texto": "t", "cifras": [{"etiqueta": "a", "valor": 5, "unidad": "", "clave": ""}], "sql_final": "SELECT 1"}
    a = analizar_salida(
        json.dumps({"type": "result", "structured_output": resp, "num_turns": 3, "total_cost_usd": 0.1})
    )
    assert a["respuesta"] == resp and a["turnos"] == 3
    b = analizar_salida(json.dumps({"type": "result", "result": "Listo: " + json.dumps(resp), "is_error": False}))
    assert b["respuesta"] == resp
    c = analizar_salida(json.dumps([{"type": "system"}, {"type": "result", "result": "sin json"}]))
    assert c["respuesta"] is None


def _ejecutor(salida: dict, codigo=0):
    return lambda cmd, t: subprocess.CompletedProcess(cmd, codigo, json.dumps(salida), "")


def test_agente_convierte_la_respuesta_en_candidato(db_sintetica):
    resp = {
        "texto": "t",
        "cifras": [{"etiqueta": "a", "valor": 7, "unidad": "", "clave": ""}],
        "sql_final": "SELECT 7",
        "sin_respuesta": False,
        "motivo": "",
    }
    ag = agente_claude_cli(db_sintetica, "sonnet", _ejecutor({"structured_output": resp, "num_turns": 2}))
    r = ag(P_NUM)
    assert (
        r["candidato"] == {"tipo": "numero", "valor": 7} and r["sql"] == "SELECT 7" and r["ejecuto"] and r["pasos"] == 2
    )
    vacio = agente_claude_cli(db_sintetica, "sonnet", _ejecutor({"result": "nada"}))(P_NUM)
    assert vacio["candidato"] is None and not vacio["ejecuto"]


def test_modo_falso_da_100_por_ciento_en_ajuste(ej_real, capsys, tmp_path):
    assert main(["eval", "--modelo", "claude-cli:sonnet", "--falso", "--conjunto", "ajuste"]) == 0
    out = capsys.readouterr().out
    assert "20/20" in out and "claude-cli-sonnet-falso" in out


def test_reservadas_se_niegan_sin_final():
    with pytest.raises(SystemExit):
        main(["eval", "--modelo", "claude-cli", "--falso", "--conjunto", "reservadas"])
    with pytest.raises(SystemExit):
        main(["eval", "--modelo", "claude-cli", "--falso", "--conjunto", "todo"])


def test_claude_no_disponible_se_reporta_sin_insistir(db_sintetica, monkeypatch, capsys):
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr("pregunta_al_censo.cli._ruta_db", lambda a: db_sintetica)
    monkeypatch.setattr(
        "pregunta_al_censo.evaluacion.correr.cargar_preguntas",
        lambda: [{**P_NUM, "categoria": "A", "conjunto": "ajuste"}],
    )
    assert main(["eval", "--modelo", "claude-cli", "--conjunto", "ajuste"]) == 3
    assert "no está disponible" in capsys.readouterr().out


def test_ejecutor_real_con_claude_de_mentira(tmp_path, monkeypatch):
    falso = tmp_path / "bin" / "claude"
    falso.parent.mkdir()
    falso.write_text('#!/bin/sh\necho \'{"type":"result","structured_output":{"texto":"x"},"num_turns":1}\'\n')
    falso.chmod(falso.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{falso.parent}:/usr/bin:/bin")
    p = claude_cli.ejecutor_real(["claude", "-p", "hola"], 10)
    assert analizar_salida(p.stdout)["respuesta"] == {"texto": "x"}
