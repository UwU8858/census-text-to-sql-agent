from __future__ import annotations

import pytest

from pregunta_al_censo import cli


def test_ask_modo_sin_modelo_es_un_stub_que_lo_dice(db_sintetica, capsys):
    code = cli.main(["--db", str(db_sintetica), "ask", "una pregunta libre cualquiera"])
    out = capsys.readouterr().out
    assert code == 2 and "Modo sin modelo" in out and "claude-opus-5-5" in out


def test_ask_modo_claude_sin_credencial_da_mensaje_claro(db_sintetica, monkeypatch):
    from pregunta_al_censo import agente

    def sin_credencial(*a, **k):
        raise TypeError("Could not resolve authentication method. Expected api_key or auth_token")

    monkeypatch.setattr(agente, "preguntar", sin_credencial)
    with pytest.raises(SystemExit) as e:
        cli.main(["--db", str(db_sintetica), "ask", "hola", "--modelo", "claude-opus-5-5"])
    assert "ant auth login" in str(e.value)


def test_ask_modo_claude_no_exige_variable_de_entorno(db_sintetica, monkeypatch):
    """Con `ant auth login` no hay ANTHROPIC_API_KEY y el cliente igual se autentica."""
    from pregunta_al_censo import agente

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    llamado = {}

    def falso(pregunta, ej, **k):
        llamado["si"] = True
        raise RuntimeError("fin de la prueba")

    monkeypatch.setattr(agente, "preguntar", falso)
    with pytest.raises(RuntimeError):
        cli.main(["--db", str(db_sintetica), "ask", "hola", "--modelo", "claude-opus-5-5"])
    assert llamado["si"]


def test_ask_abstencion_del_banco(db_sintetica, capsys):
    code = cli.main(["--db", str(db_sintetica), "ask", "¿Cuál es la población de Guadalajara?"])
    assert code == 0 and "Sin respuesta" in capsys.readouterr().out


def test_sql_rechazado(db_sintetica, capsys):
    assert cli.main(["--db", str(db_sintetica), "sql", "DROP TABLE municipio"]) == 1
    assert "Rechazado" in capsys.readouterr().out


def test_sql_ok(db_sintetica, capsys):
    assert cli.main(["--db", str(db_sintetica), "sql", "SELECT count(*) AS n FROM municipio"]) == 0
    assert "3" in capsys.readouterr().out


def test_mapa(db_sintetica, tmp_path, capsys):
    out = tmp_path / "m.png"
    assert (
        cli.main(
            ["--db", str(db_sintetica), "mapa", "SELECT cvegeo, POBTOT AS pct FROM municipio", "--salida", str(out)]
        )
        == 0
    )
    assert out.exists()


def test_eval_con_modelo_aun_no_disponible(db_sintetica):
    with pytest.raises(SystemExit):
        cli.main(["--db", str(db_sintetica), "eval", "--modelo", "claude-sonnet-5-5"])


def test_sin_base_da_mensaje_claro(tmp_path):
    with pytest.raises(SystemExit) as e:
        cli.main(["--db", str(tmp_path / "no.duckdb"), "sql", "SELECT 1"])
    assert "pregunta-al-censo datos" in str(e.value)


def test_catalogo_sin_fuentes_crudas_da_mensaje_claro(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_ruta_db", lambda args: tmp_path / "mx.duckdb")
    assert cli.main(["catalogo", "--datos", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "--desde-fuentes" in err and "regenera" in err and "iter_dic.csv" in err


def test_configuracion_fija_la_version_del_codigo(monkeypatch):
    import json
    from pathlib import Path

    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/uvx" if n == "uvx" else None)
    cmd, args = cli._comando_servidor()
    assert cmd == "uvx" and f"@v{cli.__version__}" in args[1]
    mcp = json.loads((Path(__file__).resolve().parents[1] / ".mcp.json").read_text())
    assert mcp["mcpServers"]["censo"]["args"][1].endswith(f"@v{cli.__version__}")


def test_versiones_coinciden():
    import json
    import tomllib
    from pathlib import Path

    raiz = Path(__file__).resolve().parents[1]
    v = tomllib.loads((raiz / "pyproject.toml").read_text())["project"]["version"]
    assert v == cli.__version__
    assert json.loads((raiz / ".claude-plugin/plugin.json").read_text())["version"] == v
    assert json.loads((raiz / ".claude-plugin/marketplace.json").read_text())["plugins"][0]["version"] == v


# ---------- ronda de calidad: errores previsibles sin traceback ----------


def test_mapa_sin_cvegeo_da_mensaje_y_no_traceback(db_sintetica, tmp_path, capsys):
    assert (
        cli.main(
            ["--db", str(db_sintetica), "mapa", "SELECT NOM_MUN FROM municipio", "--salida", str(tmp_path / "x.png")]
        )
        == 1
    )
    assert "cvegeo" in capsys.readouterr().err
    assert cli.main(["--db", str(db_sintetica), "mapa", "SELECT '", "--salida", str(tmp_path / "x.png")]) == 1


def test_sql_con_comilla_sin_cerrar_no_truena(db_sintetica, capsys):
    assert cli.main(["--db", str(db_sintetica), "sql", 'SELECT "']) == 1
    assert "Rechazado" in capsys.readouterr().out
    assert cli.main(["--db", str(db_sintetica), "sql", "SELECT count(*) AS n FROM municipio -- comentario"]) == 0


def test_datos_de_otra_entidad_se_rechaza_sin_descargar(tmp_path, monkeypatch, capsys):
    """Antes: `datos --entidad 09` bajaba la base del Estado de México y decía «Base lista»."""
    from pregunta_al_censo.datos import base_prearmada

    def no_debe_llamarse(*a, **k):
        raise AssertionError("no debe descargar nada")

    monkeypatch.setattr(base_prearmada, "obtener_base", no_debe_llamarse)
    assert cli.main(["datos", "--entidad", "09", "--datos", str(tmp_path)]) == 2
    assert "Estado de México" in capsys.readouterr().err and list(tmp_path.iterdir()) == []


def test_configurar_sobre_json_invalido_no_truena(tmp_path, capsys):
    ruta = tmp_path / "claude_desktop_config.json"
    ruta.write_text("{esto no es json")
    assert cli.main(["configurar", "desktop", "--escribir", str(ruta)]) == 1
    assert "no es un JSON válido" in capsys.readouterr().err and ruta.read_text() == "{esto no es json"


def test_eval_recalcular_sin_fuentes_crudas_explica(db_sintetica, monkeypatch, capsys):
    from pregunta_al_censo.evaluacion import banco

    def sin_fuentes(ruta):
        raise FileNotFoundError(2, "No such file", "data/crudo/csv/iter_datos.csv")

    monkeypatch.setattr(banco, "calcular_respuestas", sin_fuentes)
    assert cli.main(["--db", str(db_sintetica), "eval", "--recalcular"]) == 1
    assert "--desde-fuentes" in capsys.readouterr().err


def test_base_danada_se_dice_en_la_cli(tmp_path):
    mala = tmp_path / "mx.duckdb"
    mala.write_bytes(b"basura" * 50)
    with pytest.raises(SystemExit) as e:
        cli.main(["--db", str(mala), "sql", "SELECT 1"])
    assert "no sirve" in str(e.value)
