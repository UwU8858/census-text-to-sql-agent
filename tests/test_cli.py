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


# ---------- ronda 2: rutas que no se pueden escribir, carpetas, versión y límites ----------


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0 and cli.__version__ in capsys.readouterr().out


def test_mapa_con_carpeta_como_salida_escribe_dentro(db_sintetica, tmp_path, capsys):
    """Antes: `--salida carpeta/` creaba `carpeta.png` al lado y avisaba la ruta de la carpeta."""
    carpeta = tmp_path / "salida"
    carpeta.mkdir()
    sql = "SELECT cvegeo, POBTOT AS pct FROM municipio"
    assert cli.main(["--db", str(db_sintetica), "mapa", sql, "--salida", f"{carpeta}/"]) == 0
    assert (carpeta / "mapa.png").exists() and not (tmp_path / "salida.png").exists()
    assert str(carpeta / "mapa.png") in capsys.readouterr().out


def test_mapa_en_ruta_que_no_se_puede_escribir_lo_explica(db_sintetica, capsys):
    sql = "SELECT cvegeo, POBTOT AS pct FROM municipio"
    for salida in ("/proc/no/se/puede.png", "/proc/no/se/puede.html"):
        assert cli.main(["--db", str(db_sintetica), "mapa", sql, "--salida", salida]) == 1
        assert "No se pudo" in capsys.readouterr().err


def test_datos_en_carpeta_que_no_se_puede_escribir_lo_explica(monkeypatch, capsys):
    from pregunta_al_censo.datos import base_prearmada

    def sin_permiso(datos, log=print, **k):
        (datos / "x").parent.mkdir(parents=True, exist_ok=True)  # lo primero que hace la descarga real

    monkeypatch.setattr(base_prearmada, "obtener_base", sin_permiso)
    assert cli.main(["datos", "--entidad", "15", "--datos", "/proc/no/se/puede"]) == 1
    assert "/proc/no/se/puede" in capsys.readouterr().err


def test_configurar_en_ruta_que_no_se_puede_escribir_lo_explica(capsys):
    assert cli.main(["configurar", "desktop", "--escribir", "/proc/no/x.json"]) == 1
    assert "No se pudo escribir" in capsys.readouterr().err


def test_verificar_con_un_archivo_que_no_es_duckdb_lo_explica(tmp_path, capsys):
    mala = tmp_path / "x.txt"
    mala.write_text("hola\n")
    assert cli.main(["--db", str(mala), "verificar"]) == 1
    assert "no se pudo abrir" in capsys.readouterr().err


def test_eval_solo_con_una_pregunta_que_no_existe_lo_dice(db_sintetica):
    """Antes respondía «Las reservadas exigen --final», que no era el problema."""
    with pytest.raises(SystemExit) as e:
        cli.main(["--db", str(db_sintetica), "eval", "--solo", "ZZ99", "--modelo", "claude-cli", "--falso"])
    assert "No existe la pregunta ZZ99" in str(e.value)


def test_sql_y_mapa_corren_en_el_proceso_que_se_puede_matar(db_sintetica):
    """El límite de tiempo solo se cumple de verdad si el motor está en un proceso aparte (antes: 24 s y más de 100 s)."""
    from pregunta_al_censo.herramientas.sql_seguro import TIEMPO_MAX_S, EjecutorAislado

    ej = cli._ejecutor(db_sintetica)
    try:
        assert isinstance(ej, EjecutorAislado) and ej.tiempo_max_s == TIEMPO_MAX_S
    finally:
        ej.cerrar()


def test_ask_sin_modelo_cita_solo_las_fuentes_de_las_columnas_usadas(db_sintetica, capsys):
    """Antes citaba al CONAPO y al Marco Geoestadístico para un dato que es solo del censo."""
    assert cli.main(["--db", str(db_sintetica), "ask", "¿Cuántos habitantes tenía Ecatepec en el censo 2020?"]) == 0
    out = capsys.readouterr().out
    assert "Censo de Población y Vivienda 2020" in out and "CONAPO, Índice" not in out and "Marco Geo" not in out


def test_el_banco_se_encuentra_tambien_fuera_del_clon(tmp_path, monkeypatch):
    """Instalado como paquete no existe `evals/` junto al código: el banco va dentro del paquete o se explica."""
    from pregunta_al_censo.evaluacion import banco

    assert banco.ruta_del_banco("preguntas.yaml").exists()
    monkeypatch.setattr(banco, "CARPETAS_DEL_BANCO", [tmp_path / "no-hay"])
    with pytest.raises(banco.BancoNoDisponible, match="clon"):
        banco.cargar_preguntas()
    monkeypatch.setattr(banco, "CARPETAS_DEL_BANCO", [tmp_path / "no-hay", banco.EVALS])
    assert len(banco.cargar_preguntas()) > 40


def test_ask_sin_banco_lo_explica(db_sintetica, tmp_path, monkeypatch, capsys):
    from pregunta_al_censo.evaluacion import banco

    monkeypatch.setattr(banco, "CARPETAS_DEL_BANCO", [tmp_path / "no-hay"])
    assert cli.main(["--db", str(db_sintetica), "ask", "una pregunta"]) == 2
    assert "Modo sin modelo" in capsys.readouterr().out
    assert cli.main(["--db", str(db_sintetica), "eval"]) == 1
    assert "clon" in capsys.readouterr().err
