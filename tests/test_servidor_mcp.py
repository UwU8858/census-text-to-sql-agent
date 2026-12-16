"""Servidor MCP: cliente en memoria y una sesión stdio real. Sin datos reales y sin ninguna API de modelos."""

from __future__ import annotations

import json
import shutil
import sys
import time

import anyio
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from pregunta_al_censo import guia, servidor_mcp
from pregunta_al_censo.servidor_mcp import servidor

HERRAMIENTAS = {
    "estado_datos",
    "preparar_datos",
    "buscar_metricas",
    "buscar_lugar",
    "describir_tabla",
    "consultar_sql",
    "hacer_mapa",
}


@pytest.fixture()
def datos(tmp_path, db_sintetica, monkeypatch):
    """Carpeta de datos del usuario con la base sintética como mx.duckdb."""
    shutil.copy(db_sintetica, tmp_path / "mx.duckdb")
    monkeypatch.setenv("PREGUNTA_AL_CENSO_DATOS", str(tmp_path))
    servidor_mcp._EJECUTOR.clear()
    yield tmp_path
    for e in servidor_mcp._EJECUTOR.values():
        e.cerrar()
    servidor_mcp._EJECUTOR.clear()


@pytest.fixture()
def sin_datos(tmp_path, monkeypatch):
    monkeypatch.setenv("PREGUNTA_AL_CENSO_DATOS", str(tmp_path))
    servidor_mcp._EJECUTOR.clear()
    nueva = servidor_mcp.Preparacion()
    monkeypatch.setattr(servidor_mcp, "PREP", nueva)
    return tmp_path


def llamar(nombre: str, args: dict | None = None):
    async def _():
        async with Client(servidor) as c:
            r = await c.call_tool(nombre, args or {})
            return json.loads(r.content[0].text)

    return anyio.run(_)


def test_expone_las_herramientas_y_el_prompt():
    async def _():
        async with Client(servidor) as c:
            return await c.list_tools(), await c.list_prompts(), await c.get_prompt("guia_censo", {})

    tools, prompts, prompt = anyio.run(_)
    assert {t.name for t in tools.tools} == HERRAMIENTAS
    assert [p.name for p in prompts.prompts] == ["guia_censo"]
    texto = prompt.messages[0].content.text
    assert "IM_2020 MÁS ALTO" in texto and "CUÁNDO ABSTENERSE" in texto and "CÓMO CITAR" in texto


def test_descripciones_llevan_la_guia_clave():
    async def _():
        async with Client(servidor) as c:
            return {t.name: t.description for t in (await c.list_tools()).tools}

    d = anyio.run(_)
    for trampa in ("ST_Intersects", "NULL", "IM_2020", "area_km2", "15106"):
        assert trampa in d["consultar_sql"]
    assert "ABSTENERSE" in d["consultar_sql"] or "abstener" in d["consultar_sql"].lower()
    assert "fuentes" in d["consultar_sql"]
    assert "RUTA" in d["hacer_mapa"]
    assert guia.CORTA in servidor_mcp.INSTRUCCIONES


def test_consultar_sql_usa_el_ejecutor_sellado(datos):
    r = llamar("consultar_sql", {"sql": "SELECT NOM_MUN, POBTOT FROM municipio ORDER BY POBTOT DESC LIMIT 2"})
    assert r["filas"] == [["Beta", 2000], ["Alfa", 1000]]
    assert r["fuentes"].startswith("Fuente: INEGI") and "no los hizo ni los avala" in r["fuentes"]
    for malo in ("DROP TABLE municipio", "SELECT * FROM read_csv('/etc/passwd')", "COPY municipio TO '/tmp/x.csv'"):
        assert "error" in llamar("consultar_sql", {"sql": malo})


def test_buscar_y_describir(datos):
    assert llamar("buscar_metricas", {"texto": "adultos mayores"})["resultados"]
    assert llamar("buscar_lugar", {"nombre": "alfa"})["candidatos"][0]["cvegeo"] == "15001"
    d = llamar("describir_tabla", {"tabla": "municipio"})
    assert d["tabla"] == "municipio" and d["columnas"]
    assert "municipio" in llamar("describir_tabla", {})["tablas"]
    assert "error" in llamar("describir_tabla", {"tabla": "pg_catalog"})


def test_hacer_mapa_devuelve_la_ruta(datos):
    r = llamar("hacer_mapa", {"sql": "SELECT cvegeo, POBTOT FROM municipio", "titulo": "Población"})
    assert r["ruta"].startswith(str(datos / "mapas")) and r["ruta"].endswith(".png")
    assert (datos / "mapas").exists() and r["poligonos"] == 3
    assert "error" in llamar("hacer_mapa", {"sql": "SELECT 1", "titulo": "x", "formato": "gif"})


def test_estado_con_datos(datos):
    e = llamar("estado_datos")
    assert e["estado"] == "lista" and e["base_mb"] >= 0
    assert "ya está lista" in llamar("preparar_datos")["mensaje"]


def test_primera_vez_avisa_el_peso_y_descarga_sola(sin_datos, monkeypatch):
    pasos = []

    def falsa(log):
        log("descargando (falso)")
        (sin_datos / "mx.duckdb").write_bytes(b"x" * 10)
        pasos.append(1)

    monkeypatch.setattr(
        servidor_mcp.PREP, "iniciar", lambda fabrica=None: servidor_mcp.Preparacion.iniciar(servidor_mcp.PREP, falsa)
    )
    e = llamar("estado_datos")
    assert e["estado"] == "sin_datos" and "MB" in e["mensaje"]
    r = llamar("consultar_sql", {"sql": "SELECT 1"})  # primera consulta: arranca sola y avisa
    assert r["estado"] == "preparando" and str(servidor_mcp.DESCARGA_MB) in r["mensaje"]
    for _ in range(50):
        if not servidor_mcp.PREP.corriendo:
            break
        time.sleep(0.05)
    assert pasos and llamar("estado_datos")["estado"] == "lista"


def test_error_de_preparacion_se_reporta(sin_datos):
    def mala(log):
        raise OSError("sin red")

    servidor_mcp.PREP.iniciar(mala)
    servidor_mcp.PREP.hilo.join(5)
    e = llamar("estado_datos")
    assert e["estado"] == "error" and "sin red" in e["mensaje"]


def test_limpiar_fuentes_deja_solo_la_base(tmp_path):
    from pregunta_al_censo.datos import limpiar_fuentes

    (tmp_path / "crudo" / "csv").mkdir(parents=True)
    (tmp_path / "crudo" / "csv" / "a.csv").write_bytes(b"x" * 2_000_000)
    (tmp_path / "denue_conteos.csv").write_text("a")
    (tmp_path / "scian.csv").write_text("a")
    (tmp_path / "mx.duckdb").write_bytes(b"db")
    assert limpiar_fuentes(tmp_path, log=lambda *a: None) >= 2
    assert [p.name for p in tmp_path.iterdir()] == ["mx.duckdb"]


def test_sesion_stdio_real(datos):
    """Lanza el servidor como lo hará `uvx pregunta-al-censo mcp` y habla con él por stdio."""

    async def _():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "pregunta_al_censo", "mcp"],
            env={"PREGUNTA_AL_CENSO_DATOS": str(datos), "PATH": "/usr/bin:/bin"},
        )
        async with Client(params) as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            r = await c.call_tool("consultar_sql", {"sql": "SELECT count(*) AS n FROM municipio"})
            return tools, json.loads(r.content[0].text)

    tools, r = anyio.run(_)
    assert tools == HERRAMIENTAS
    assert r["filas"] == [[3]]


def test_configurar_imprime_configuracion(capsys):
    from pregunta_al_censo.cli import main

    assert main(["configurar", "desktop"]) == 0
    cfg = json.loads(capsys.readouterr().out)
    assert cfg["mcpServers"]["censo"]["command"]
    assert main(["configurar", "code"]) == 0
    assert capsys.readouterr().out.startswith("claude mcp add censo --")


def test_configurar_escribe_sin_perder_lo_existente(tmp_path):
    from pregunta_al_censo.cli import main

    ruta = tmp_path / "claude_desktop_config.json"
    ruta.write_text(json.dumps({"mcpServers": {"otro": {"command": "x"}}, "tema": 1}))
    assert main(["configurar", "desktop", "--escribir", str(ruta)]) == 0
    cfg = json.loads(ruta.read_text())
    assert set(cfg["mcpServers"]) == {"otro", "censo"} and cfg["tema"] == 1
    assert ruta.with_suffix(".json.bak").exists()
