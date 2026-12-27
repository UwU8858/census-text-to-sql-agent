"""La extensión «spatial» de DuckDB en una máquina limpia (carpeta personal vacía), que es la de quien instala con uvx.

Antes solo se instalaba al armar la base desde las fuentes: con la base ya descargada todo fallaba aunque el
estado dijera «lista». Estas pruebas corren en un proceso aparte con ``HOME`` vacío. Para no depender de la red,
la extensión se instala desde el archivo que ya tiene esta máquina (``PREGUNTA_AL_CENSO_EXTENSION_SPATIAL``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest


@pytest.fixture(scope="module")
def archivo_extension() -> str:
    con = duckdb.connect(":memory:")
    try:
        con.sql("INSTALL spatial; LOAD spatial")
        ruta = con.sql("SELECT install_path FROM duckdb_extensions() WHERE extension_name = 'spatial'").fetchall()[0][0]
    finally:
        con.close()
    assert Path(ruta).is_file()
    return ruta


def _entorno(hogar: Path, datos: Path, extension: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PREGUNTA_AL_CENSO")}
    env.update(HOME=str(hogar), USERPROFILE=str(hogar), PREGUNTA_AL_CENSO_DATOS=str(datos))
    env["PREGUNTA_AL_CENSO_EXTENSION_SPATIAL"] = extension
    return env


def _cli(args: list[str], env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - este mismo intérprete y este mismo paquete
        [sys.executable, "-m", "pregunta_al_censo", *args], env=env, capture_output=True, text=True, timeout=300
    )


@pytest.fixture()
def limpio(db_sintetica, tmp_path):
    hogar, datos = tmp_path / "hogar", tmp_path / "datos"
    hogar.mkdir()
    datos.mkdir()
    shutil.copy(db_sintetica, datos / "mx.duckdb")
    return hogar, datos


def test_cli_con_hogar_vacio_instala_la_extension_y_funciona(limpio, archivo_extension):
    hogar, datos = limpio
    env = _entorno(hogar, datos, archivo_extension)
    r = _cli(["--db", str(datos / "mx.duckdb"), "sql", "SELECT count(*) AS n FROM municipio"], env)
    assert r.returncode == 0 and "3" in r.stdout, r.stderr[-800:]
    assert list(hogar.rglob("spatial.duckdb_extension"))  # quedó instalada en la carpeta personal nueva


@pytest.mark.parametrize(
    "orden",
    [
        ["sql", "SELECT 1"],
        ["verificar"],
        ["mapa", "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "--salida", "{tmp}/m.png"],
        ["ask", "una pregunta"],
    ],
)
def test_cli_sin_la_extension_lo_explica_sin_traceback(limpio, tmp_path, orden):
    """Sin extensión y sin poder instalarla (sin red): un mensaje que dice qué falta, no un traceback de DuckDB."""
    hogar, datos = limpio
    env = _entorno(hogar, datos, str(tmp_path / "no-existe.duckdb_extension"))
    r = _cli(["--db", str(datos / "mx.duckdb"), *[o.replace("{tmp}", str(tmp_path)) for o in orden]], env)
    salida = r.stdout + r.stderr
    assert r.returncode != 0 and "Traceback" not in salida, salida[-800:]
    assert "spatial" in salida and "internet" in salida


_GUION_SERVIDOR = """
import json, os, sys
from pregunta_al_censo import servidor_mcp as s
salida = {}
salida["estado_sin"] = json.loads(s.estado_datos())
salida["consulta_sin"] = json.loads(s.consultar_sql("SELECT count(*) AS n FROM municipio"))
salida["preparar_sin"] = json.loads(s.preparar_datos())
os.environ["PREGUNTA_AL_CENSO_EXTENSION_SPATIAL"] = sys.argv[1]  # ahora sí se puede instalar
salida["estado_con"] = json.loads(s.estado_datos())
salida["consulta_con"] = json.loads(s.consultar_sql("SELECT count(*) AS n FROM municipio"))
s._cerrar_ejecutores()
print("RESULTADO" + json.dumps(salida))
"""


def test_servidor_sin_la_extension_no_dice_lista_y_se_repone(limpio, tmp_path, archivo_extension):
    """Antes: `estado_datos` decía «lista», todas las consultas fallaban y `preparar_datos` decía que no hacía falta nada."""
    hogar, datos = limpio
    env = _entorno(hogar, datos, str(tmp_path / "no-existe.duckdb_extension"))
    r = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _GUION_SERVIDOR, archivo_extension], env=env, capture_output=True, text=True, timeout=300
    )
    assert "RESULTADO" in r.stdout, r.stderr[-1500:]
    s = json.loads(r.stdout.split("RESULTADO", 1)[1])
    assert s["estado_sin"]["estado"] == "falta_extension" and "spatial" in s["estado_sin"]["mensaje"]
    assert s["consulta_sin"]["estado"] == "falta_extension" and "filas" not in s["consulta_sin"]
    assert s["preparar_sin"]["estado"] == "falta_extension" and "no hace falta" not in json.dumps(s["preparar_sin"])
    assert s["estado_con"]["estado"] == "lista"
    assert s["consulta_con"]["filas"] == [[3]]


def test_la_descarga_buena_no_se_tira_si_solo_falta_la_extension(tmp_path):
    """Antes: con el SHA-256 correcto, la falta de la extensión se tomaba por «base que no abre» y se armaba desde 680 MB."""
    import hashlib
    import io

    from pregunta_al_censo.datos.base_prearmada import obtener_base
    from pregunta_al_censo.espacial import ExtensionNoDisponible

    contenido = b"una base valida " * 100
    fuentes = {
        "base_prearmada": {"url": "x", "sha256": hashlib.sha256(contenido).hexdigest(), "tamano_bytes": len(contenido)}
    }

    def sin_extension(ruta):
        raise ExtensionNoDisponible("no se pudo instalar spatial")

    with pytest.raises(ExtensionNoDisponible):
        obtener_base(
            tmp_path,
            log=lambda *a: None,
            abrir=lambda url: io.BytesIO(contenido),
            validar=sin_extension,
            fuentes=fuentes,
        )
    assert (tmp_path / "mx.duckdb").read_bytes() == contenido  # la descarga verificada se conserva


def test_preparar_todo_no_arma_desde_fuentes_si_solo_falta_la_extension(tmp_path, monkeypatch):
    from pregunta_al_censo import datos
    from pregunta_al_censo.datos import base_prearmada, construir_base
    from pregunta_al_censo.espacial import ExtensionNoDisponible

    def falla(*a, **k):
        raise ExtensionNoDisponible("falta spatial y no hay internet")

    monkeypatch.setattr(base_prearmada, "obtener_base", falla)
    monkeypatch.setattr(datos, "descargar_todo", lambda *a, **k: pytest.fail("no debe bajar las fuentes"))
    monkeypatch.setattr(construir_base, "construir", lambda *a, **k: pytest.fail("no debe armar desde fuentes"))
    with pytest.raises(ExtensionNoDisponible):
        datos.preparar_todo("15", tmp_path, log=lambda *a: None)
