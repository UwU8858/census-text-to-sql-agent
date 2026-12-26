"""Descarga de la base ya armada, con una descarga falsa (sin red)."""

from __future__ import annotations

import hashlib
import io

import pytest

from pregunta_al_censo import datos as paquete_datos
from pregunta_al_censo.datos import base_prearmada
from pregunta_al_censo.datos.base_prearmada import BaseNoDisponible, obtener_base

CONTENIDO = b"contenido-de-una-base-falsa" * 1000
SHA = hashlib.sha256(CONTENIDO).hexdigest()


def _fuentes(sha: str = SHA) -> dict:
    return {
        "base_prearmada": {"url": "https://ejemplo.invalid/mx.duckdb", "sha256": sha, "tamano_bytes": len(CONTENIDO)}
    }


def _abrir_falso(contenido: bytes = CONTENIDO):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return lambda url: Resp(contenido)


def _sin_validar(ruta):
    return None


def test_funciona_y_deja_la_base(tmp_path):
    ruta = obtener_base(tmp_path, abrir=_abrir_falso(), validar=_sin_validar, fuentes=_fuentes())
    assert ruta == tmp_path / "mx.duckdb"
    assert ruta.read_bytes() == CONTENIDO
    assert not list(tmp_path.glob("*.part")) and not (tmp_path / "mx.duckdb.nueva").exists()


def test_rechaza_checksum_malo_y_no_deja_nada(tmp_path):
    with pytest.raises(BaseNoDisponible, match="SHA-256"):
        obtener_base(tmp_path, abrir=_abrir_falso(), validar=_sin_validar, fuentes=_fuentes(sha="0" * 64), esperas=())
    assert list(tmp_path.iterdir()) == []


def test_rechaza_archivo_alterado(tmp_path):
    with pytest.raises(BaseNoDisponible):
        obtener_base(
            tmp_path, abrir=_abrir_falso(CONTENIDO[:-1] + b"X"), validar=_sin_validar, fuentes=_fuentes(), esperas=()
        )
    assert not (tmp_path / "mx.duckdb").exists()


def test_respaldo_desde_fuentes_si_la_descarga_falla(tmp_path, monkeypatch):
    llamadas = []
    monkeypatch.setattr(base_prearmada, "obtener_base", lambda *a, **k: (_ for _ in ()).throw(BaseNoDisponible("x")))
    monkeypatch.setattr(paquete_datos, "descargar_todo", lambda *a, **k: llamadas.append("descargar"))
    monkeypatch.setattr(
        "pregunta_al_censo.datos.construir_base.construir", lambda *a, **k: llamadas.append("construir")
    )
    with pytest.raises(Exception):  # noqa: B017 - la base falsa no existe: basta ver que se intentó armar desde fuentes
        paquete_datos.preparar_todo("15", tmp_path, log=lambda *a: None)
    assert llamadas[:2] == ["descargar", "construir"]


def test_desde_fuentes_ni_intenta_la_descarga(tmp_path, monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debía intentar la base ya armada")

    monkeypatch.setattr(base_prearmada, "obtener_base", prohibido)
    monkeypatch.setattr(paquete_datos, "descargar_todo", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fuentes")))
    with pytest.raises(RuntimeError, match="fuentes"):
        paquete_datos.preparar_todo("15", tmp_path, log=lambda *a: None, desde_fuentes=True)


def test_la_huella_del_paquete_es_hex_valido():
    cfg = base_prearmada.cargar_fuentes()["base_prearmada"]
    assert len(cfg["sha256"]) == 64 and int(cfg["sha256"], 16) >= 0
    assert cfg["url"].endswith(f"/{cfg['datos_version']}/mx.duckdb")
    assert cfg["datos_version"] == "v0.2.0"  # la base no cambió en 0.2.2


def test_dist_release_coincide_con_la_huella_del_paquete():
    from pathlib import Path

    d = Path(__file__).resolve().parents[1] / "dist-release"
    if not (d / "mx.duckdb").exists():
        pytest.skip("no hay dist-release/ en este clon")
    esperado = base_prearmada.cargar_fuentes()["base_prearmada"]["sha256"]
    assert (d / "mx.duckdb.sha256").read_text().split()[0] == esperado


def test_cli_acepta_desde_fuentes(monkeypatch, tmp_path):
    from pregunta_al_censo import cli

    visto = {}
    monkeypatch.setattr(paquete_datos, "preparar_todo", lambda *a, **k: visto.update(k))
    assert cli.main(["datos", "--datos", str(tmp_path), "--desde-fuentes"]) == 0
    assert visto["desde_fuentes"] is True


def test_reintenta_dos_veces_y_dice_el_motivo(tmp_path):
    intentos, esperas, mensajes = [], [], []

    def abrir_que_falla(url):
        intentos.append(url)
        raise OSError("conexión reiniciada")

    with pytest.raises(BaseNoDisponible, match="conexión reiniciada"):
        obtener_base(
            tmp_path, log=mensajes.append, abrir=abrir_que_falla, validar=_sin_validar,
            fuentes=_fuentes(), dormir=esperas.append,
        )  # fmt: skip
    assert len(intentos) == 3 and len(esperas) == 2
    assert sum("conexión reiniciada" in m for m in mensajes) == 2


def test_se_recupera_si_el_segundo_intento_funciona(tmp_path):
    llamadas = []
    bueno = _abrir_falso()

    def abrir(url):
        llamadas.append(url)
        if len(llamadas) == 1:
            raise OSError("falla pasajera")
        return bueno(url)

    ruta = obtener_base(
        tmp_path, log=lambda *a: None, abrir=abrir, validar=_sin_validar, fuentes=_fuentes(), dormir=lambda s: None
    )
    assert ruta.exists() and len(llamadas) == 2


def test_el_respaldo_avisa_motivo_y_duracion(tmp_path, monkeypatch):
    mensajes = []
    monkeypatch.setattr(
        base_prearmada, "obtener_base", lambda *a, **k: (_ for _ in ()).throw(BaseNoDisponible("sin red"))
    )
    monkeypatch.setattr(paquete_datos, "descargar_todo", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("alto")))
    with pytest.raises(RuntimeError, match="alto"):
        paquete_datos.preparar_todo("15", tmp_path, log=mensajes.append)
    aviso = next(m for m in mensajes if "Motivo" in m)
    assert "sin red" in aviso and "10 a 25 minutos" in aviso


def test_la_base_bajada_recibe_las_vistas_del_catalogo_actual(tmp_path, monkeypatch):
    """La base publicada trae las vistas de cuando se armó; al bajarla se rehacen con el catálogo del paquete."""
    import duckdb

    def bajar_falso(datos, log):
        ruta = datos / "mx.duckdb"
        con = duckdb.connect(str(ruta))
        con.sql("CREATE TABLE municipio AS SELECT '15001' AS cvegeo, 'Alfa' AS NOM_MUN, 1 AS x")
        con.sql("CREATE VIEW municipio_metricas AS SELECT cvegeo, 0 AS vieja FROM municipio")
        con.close()
        return ruta

    vistas = []
    monkeypatch.setattr(base_prearmada, "obtener_base", bajar_falso)
    monkeypatch.setattr("pregunta_al_censo.catalogo.crear_vistas", lambda con: vistas.append("ok") or [])
    paquete_datos.preparar_todo("15", tmp_path, log=lambda *a: None)
    assert vistas == ["ok"]


def test_armar_desde_fuentes_no_destruye_la_base_anterior_si_falla(tmp_path, monkeypatch):
    """Antes: se escribía directo sobre mx.duckdb; una falla a medias dejaba una base inservible que se reportaba «lista»."""
    import duckdb

    from pregunta_al_censo.datos import construir_base

    (tmp_path / "mx.duckdb").write_bytes(b"base anterior")

    def construir_falso(cve_ent, datos, destino=None, log=print):
        con = duckdb.connect(str(destino))
        con.sql("CREATE TABLE municipio AS SELECT '15001' AS cvegeo, 'Alfa' AS NOM_MUN, 10 AS POBTOT")
        con.close()
        return destino

    monkeypatch.setattr(paquete_datos, "descargar_todo", lambda *a, **k: tmp_path)
    monkeypatch.setattr(construir_base, "construir", construir_falso)
    monkeypatch.setattr(paquete_datos, "verificar", lambda con: [("prueba", False, "falla a propósito")])
    with pytest.raises(RuntimeError, match="integridad"):
        paquete_datos.preparar_todo("15", tmp_path, log=lambda *a: None, desde_fuentes=True, regenerar_catalogo=False)
    assert (tmp_path / "mx.duckdb").read_bytes() == b"base anterior"
    assert not (tmp_path / "mx.duckdb.construyendo").exists()
    # y si las pruebas pasan, la nueva reemplaza a la anterior, ya con sus vistas y su huella
    monkeypatch.setattr(paquete_datos, "verificar", lambda con: [("prueba", True, "")])
    ruta = paquete_datos.preparar_todo(
        "15", tmp_path, log=lambda *a: None, desde_fuentes=True, regenerar_catalogo=False
    )
    con = duckdb.connect(str(ruta), read_only=True)
    assert con.sql("SELECT poblacion_total FROM municipio_metricas").fetchall() == [(10,)]
    con.close()
