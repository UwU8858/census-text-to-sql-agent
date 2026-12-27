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
    monkeypatch.setattr(servidor_mcp, "PREP", servidor_mcp.Preparacion())
    servidor_mcp._cerrar_ejecutores()
    servidor_mcp._REVISION.clear()
    yield tmp_path
    servidor_mcp._cerrar_ejecutores()
    servidor_mcp._REVISION.clear()


@pytest.fixture()
def sin_datos(tmp_path, monkeypatch):
    monkeypatch.setenv("PREGUNTA_AL_CENSO_DATOS", str(tmp_path))
    servidor_mcp._cerrar_ejecutores()
    servidor_mcp._REVISION.clear()
    nueva = servidor_mcp.Preparacion()
    monkeypatch.setattr(servidor_mcp, "PREP", nueva)
    yield tmp_path
    servidor_mcp._cerrar_ejecutores()
    servidor_mcp._REVISION.clear()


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


def test_primera_vez_avisa_el_peso_y_descarga_sola(sin_datos, monkeypatch, db_sintetica):
    pasos = []

    def falsa(log):
        log("descargando (falso)")
        shutil.copy(db_sintetica, sin_datos / "mx.duckdb")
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


# ---------- ronda de calidad ----------


def llamar_varias(pedidos: list[tuple[str, dict]], params: StdioServerParameters | None = None) -> list:
    """Lanza todas las llamadas A LA VEZ (asyncio.gather), como hace un cliente MCP con herramientas en paralelo."""

    async def _():
        async with Client(params or servidor) as c:
            resultados: list = [None] * len(pedidos)

            async def una(i, nombre, args):
                try:
                    r = await c.call_tool(nombre, args)
                    resultados[i] = json.loads(r.content[0].text)
                except Exception as e:  # noqa: BLE001 - la prueba cuenta los fallos
                    resultados[i] = {"excepcion": f"{type(e).__name__}: {e}"}

            async with anyio.create_task_group() as tg:
                for i, (nombre, args) in enumerate(pedidos):
                    tg.start_soon(una, i, nombre, args)
            return resultados

    return anyio.run(_)


def test_llamadas_paralelas_por_stdio_no_se_mezclan(datos):
    """Simulación de los probadores en corto. Antes, con 40 llamadas: 51 errores, 18 vacías y 4 de OTRA consulta."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "pregunta_al_censo", "mcp"],
        env={"PREGUNTA_AL_CENSO_DATOS": str(datos), "PATH": "/usr/bin:/bin"},
    )
    pedidos = []
    for i in range(60):
        if i % 6 == 4:
            pedidos.append(("buscar_lugar", {"nombre": "Beta"}))
        elif i % 6 == 5:
            pedidos.append(("describir_tabla", {"tabla": "municipio"}))
        else:
            pedidos.append(("consultar_sql", {"sql": f"SELECT {i} AS marca, count(*) AS n FROM municipio"}))
    pedidos.append(("hacer_mapa", {"sql": "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "titulo": "A"}))
    pedidos.append(("hacer_mapa", {"sql": "SELECT cvegeo, POBFEM AS pct_y FROM municipio", "titulo": "B"}))
    res = llamar_varias(pedidos, params)
    malos = []
    for i, ((nombre, _), r) in enumerate(zip(pedidos, res, strict=True)):
        if nombre == "consultar_sql":
            bien = r.get("filas") == [[i, 3]]
        elif nombre == "buscar_lugar":
            bien = [c["cvegeo"] for c in r.get("candidatos", [])] == ["15002"]
        elif nombre == "describir_tabla":
            bien = r.get("tabla") == "municipio"
        else:
            bien = r.get("poligonos") == 3
        if not bien:
            malos.append((i, nombre, r))
    assert not malos, malos[:3]
    assert res[-1]["ruta"] != res[-2]["ruta"]  # dos mapas en el mismo segundo no se pisan


def test_una_base_con_vistas_viejas_se_actualiza_sola(datos):
    """Antes: una base ya descargada servía para siempre las vistas con la fórmula vieja y decía «lista»."""
    import duckdb

    con = duckdb.connect(str(datos / "mx.duckdb"))
    con.sql("CREATE OR REPLACE VIEW municipio_metricas AS SELECT cvegeo, 2700.0 AS pct_mujeres FROM municipio")
    con.sql("DROP TABLE pac_meta")  # como la base publicada antes de que existiera la huella
    con.close()
    servidor_mcp._REVISION.clear()
    r = llamar("consultar_sql", {"sql": "SELECT pct_mujeres FROM municipio_metricas WHERE cvegeo = '15001'"})
    assert r["filas"] == [[52.0]]
    e = llamar("estado_datos")
    assert e["estado"] == "lista" and "versión anterior" in " ".join(e["bitacora_reciente"])


def test_base_danada_se_dice_y_se_puede_reparar(datos, db_sintetica, monkeypatch):
    """Antes: «lista», «no hace falta descargar nada» y luego IOException sin atrapar en cada herramienta."""
    (datos / "mx.duckdb").write_bytes(b"esto no es una base de datos" * 100)
    servidor_mcp._REVISION.clear()
    e = llamar("estado_datos")
    assert e["estado"] == "dañada" and "preparar_datos" in e["mensaje"]
    for nombre, args in (
        ("consultar_sql", {"sql": "SELECT 1"}),
        ("buscar_lugar", {"nombre": "Alfa"}),
        ("describir_tabla", {"tabla": "municipio"}),
        ("hacer_mapa", {"sql": "SELECT cvegeo, POBTOT FROM municipio", "titulo": "x"}),
    ):
        assert llamar(nombre, args)["estado"] == "dañada", nombre

    def falsa(log):
        shutil.copy(db_sintetica, datos / "mx.duckdb")

    monkeypatch.setattr(
        servidor_mcp.PREP, "iniciar", lambda fabrica=None: servidor_mcp.Preparacion.iniciar(servidor_mcp.PREP, falsa)
    )
    assert llamar("preparar_datos")["arranco_ahora"] is True
    servidor_mcp.PREP.hilo.join(5)
    assert llamar("estado_datos")["estado"] == "lista"
    assert llamar("consultar_sql", {"sql": "SELECT count(*) FROM municipio"})["filas"] == [[3]]


def test_sql_roto_devuelve_un_error_que_el_modelo_puede_leer(datos):
    for malo in ('SELECT "', "SELECT 'Atizapán", "SELECT 1 /*"):
        r = llamar("consultar_sql", {"sql": malo})
        assert "No se pudo analizar" in r["error"] and "\x1b" not in r["error"]
        assert "error" in llamar("hacer_mapa", {"sql": malo, "titulo": "x"})
    assert llamar("consultar_sql", {"sql": "SELECT count(*) AS n FROM municipio -- cuántos"})["filas"] == [[3]]


def test_la_respuesta_tiene_tope_de_tamano(datos):
    """Antes: SELECT * FROM municipio devolvía 17 MB (geometrías como bytes) y repeat() 30 MB en una celda."""
    r = llamar("consultar_sql", {"sql": "SELECT * FROM municipio"})
    assert len(json.dumps(r)) < 20_000 and "recortaron" in r["aviso"]
    assert any(isinstance(v, str) and v.startswith("<binario") for v in r["filas"][0])
    r = llamar("consultar_sql", {"sql": "SELECT repeat('x', 500000) AS x, cvegeo FROM municipio"})
    assert len(json.dumps(r)) < 20_000 and "recortado" in r["filas"][0][0]
    cruz = "SELECT a.NOM_MUN || repeat('y', 1500) AS t FROM municipio a, municipio b, municipio c, municipio d"
    r = llamar("consultar_sql", {"sql": cruz})  # 81 filas de 1,500 letras: pasa el tope total
    assert r["truncado"] and len(json.dumps(r)) < 80_000 and "omitieron" in r["aviso"]


def test_json_valido_con_nan_infinito_y_decimales(datos):
    sql = "SELECT 'nan'::DOUBLE AS a, 'inf'::DOUBLE AS b, 1.50::DECIMAL(5,2) AS c, DATE '2020-03-15' AS d FROM entidad"
    r = llamar("consultar_sql", {"sql": sql})
    assert r["filas"] == [["NaN", "Infinity", 1.5, "2020-03-15"]]


def test_las_fuentes_no_citan_de_mas(datos):
    r = llamar("consultar_sql", {"sql": "SELECT cvegeo, pct_mujeres FROM municipio_metricas"})
    assert "DENUE" not in r["fuentes"] and "CONAPO, Índice" not in r["fuentes"] and "Censo" in r["fuentes"]
    r = llamar(
        "consultar_sql", {"sql": "SELECT cvegeo, consultorios_medicos, indice_marginacion FROM municipio_metricas"}
    )
    assert "DENUE 11/2026" in r["fuentes"] and "CONAPO, Índice de marginación 2020 (CC BY 4.0)" in r["fuentes"]
    r = llamar("consultar_sql", {"sql": "SELECT * FROM municipio_metricas"})
    assert "DENUE" in r["fuentes"] and "CONAPO, Índice" in r["fuentes"]
    r = llamar(
        "consultar_sql", {"sql": "WITH municipio AS (SELECT * FROM municipio) SELECT sum(POBTOT) FROM municipio"}
    )
    assert r["tablas"] == ["municipio"] and r["fuentes"].startswith("Fuente: INEGI")


def test_mapa_por_el_servidor_cita_denue_y_avisa_marginacion(datos):
    r = llamar("hacer_mapa", {"sql": "SELECT cvegeo, consultorios_medicos FROM municipio_metricas", "titulo": "C"})
    assert "DENUE" in r["fuentes"]
    r = llamar("hacer_mapa", {"sql": "SELECT cvegeo, indice_marginacion FROM municipio_metricas", "titulo": "M"})
    assert "MENOS marginación" in r["aviso"]
    r = llamar("hacer_mapa", {"sql": "SELECT a.cvegeo, b.POBTOT FROM municipio a, municipio b", "titulo": "dup"})
    assert "varias filas" in r["error"]


def test_buscar_metricas_avisa_lo_que_no_existe(datos):
    r = llamar("buscar_metricas", {"texto": "ingreso promedio"})
    assert "PO2SM" in " ".join(r["avisos"])
    assert "avisos" in llamar("buscar_metricas", {"texto": "xyzzy"})
    assert llamar("buscar_metricas", {"texto": "sin internet"})["resultados"][0]["id"] == "pct_viviendas_internet"


def test_la_guia_precisa_que_no_hay_ingreso_en_pesos():
    assert "ingreso en pesos" in guia.ABSTENERSE and "PO2SM" in guia.ABSTENERSE
    assert "NOT agrupada" in guia.TRAMPAS_CORTAS


# ---------- ronda 2: avisos de las trampas que se reconocen en el SQL ----------


@pytest.mark.parametrize(
    "sql,esperado",
    [
        ("SELECT nombre, indice_marginacion FROM municipio_metricas ORDER BY 2 DESC LIMIT 3", "MENOS marginados"),
        ("SELECT NOM_MUN, IM_2020 FROM municipio ORDER BY IM_2020 DESC LIMIT 3", "MENOS marginados"),
        ("SELECT NOM_MUN, IM_2020 AS im FROM municipio ORDER BY im DESC", "MENOS marginados"),
        ("SELECT NOM_MUN FROM municipio m ORDER BY m.IM_2020 DESC", "MENOS marginados"),
        ("SELECT NOM_MUN, IM_2020 FROM municipio ORDER BY IM_2020 LIMIT 3", "MÁS marginados"),
        ("SELECT NOM_MUN, IM_2020 FROM municipio ORDER BY IM_2020 ASC", "MÁS marginados"),
    ],
)
def test_consultar_sql_avisa_del_sentido_de_la_marginacion(datos, sql, esperado):
    """Antes: ORDER BY indice_marginacion DESC devolvía los MENOS marginados sin ningún aviso."""
    r = llamar("consultar_sql", {"sql": sql})
    assert r["filas"] and esperado in r.get("aviso", ""), r


def test_consultar_sql_no_avisa_de_marginacion_si_no_toca(datos):
    for sql in (
        "SELECT NOM_MUN, POBTOT FROM municipio ORDER BY POBTOT DESC",
        "SELECT NOM_MUN, -IM_2020 AS marginacion_severidad FROM municipio ORDER BY 2 DESC",
        "SELECT NOM_MUN, IM_2020 FROM municipio ORDER BY NOM_MUN",
        "SELECT NOM_MUN, rank() OVER (ORDER BY IM_2020 DESC) AS r FROM municipio ORDER BY NOM_MUN",
    ):
        assert "marginad" not in llamar("consultar_sql", {"sql": sql}).get("aviso", ""), sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT (SELECT sum(POBTOT) FROM ageb) + (SELECT sum(POBTOT) FROM localidad) + (SELECT sum(POBTOT) FROM municipio) AS t",
        "SELECT sum(POBTOT) AS t FROM (SELECT POBTOT FROM municipio UNION ALL SELECT POBTOT FROM ageb UNION ALL "
        "SELECT POBTOT FROM localidad UNION ALL SELECT POBTOT FROM manzana)",
        "SELECT POBTOT FROM municipio_metricas m JOIN municipio USING (cvegeo) UNION SELECT POBTOT FROM manzana",
    ],
)
def test_consultar_sql_avisa_si_se_juntan_niveles(datos, sql):
    """Antes: municipio + AGEB + localidad daba un total inflado, con su línea de fuentes y sin aviso."""
    r = llamar("consultar_sql", {"sql": sql})
    assert r["filas"] and "niveles distintos" in r["aviso"] and "municipio" in r["aviso"], r


def test_consultar_sql_no_avisa_de_niveles_en_usos_normales(datos):
    for sql in (
        "SELECT m.NOM_MUN, count(*) AS n FROM ageb a JOIN municipio m ON m.cvegeo = a.cvegeo_mun GROUP BY 1",
        "SELECT sum(POBTOT) + 1 AS t FROM municipio",
        "SELECT cvegeo FROM municipio WHERE POBTOT > 900 UNION ALL SELECT cvegeo FROM municipio WHERE POBTOT < 600",
        "SELECT (SELECT sum(POBTOT) FROM municipio) - (SELECT max(POBTOT) FROM municipio) AS resto",
    ):
        assert "niveles" not in llamar("consultar_sql", {"sql": sql}).get("aviso", ""), sql


def test_los_errores_del_motor_no_dan_consejos_imposibles(datos):
    r = llamar("consultar_sql", {"sql": "SELECT columna_que_no_existe FROM municipio"})
    assert "error" in r and "SET " not in r["error"] and "columna" in r["error"].lower()
