"""Descarga, limpieza y carga de datos."""

from __future__ import annotations

from pathlib import Path

import duckdb

from ..espacial import ExtensionNoDisponible, cargar_spatial
from .descarga import DATOS, descargar_todo
from .integridad import verificar


def limpiar_fuentes(datos: Path, log=print) -> int:
    """Borra las fuentes crudas y los CSV intermedios; deja solo ``mx.duckdb``. Devuelve los MB liberados."""
    import shutil

    liberado = 0
    for r in (datos / "crudo", datos / "denue_conteos.csv", datos / "scian.csv"):
        if r.is_dir():
            liberado += sum(f.stat().st_size for f in r.rglob("*") if f.is_file())
            shutil.rmtree(r)
        elif r.exists():
            liberado += r.stat().st_size
            r.unlink()
    log(f"Fuentes crudas borradas: {liberado / 1e6:.0f} MB liberados; queda solo mx.duckdb.")
    return round(liberado / 1e6)


ENTIDADES_DISPONIBLES = {"15": "Estado de México"}


class EntidadNoDisponible(ValueError):
    """Se pidió una entidad que esta versión no sabe armar."""


def _actualizar_vistas(ruta: Path, log=print) -> None:
    """La base publicada trae las vistas de cuando se armó: se rehacen con el catálogo de este paquete."""
    from ..catalogo import asegurar_vistas

    estado, detalle = asegurar_vistas(ruta)
    if estado == "sin_extension":
        raise ExtensionNoDisponible(detalle)
    if estado in ("danada", "pendiente"):
        raise RuntimeError(f"La base no quedó lista: {detalle}")
    if estado == "actualizadas":
        log(f"Base ya armada: {detalle}.")


def preparar_todo(
    cve_ent: str = "15",
    datos: Path = DATOS,
    con_denue: bool = True,
    log=print,
    limpiar: bool = False,
    regenerar_catalogo: bool = True,
    desde_fuentes: bool = False,
) -> Path:
    """Un comando: deja ``mx.duckdb`` lista.

    Por omisión baja la base ya armada (~83 MB, verificada con SHA-256); si eso falla, o con ``desde_fuentes=True``,
    descarga las fuentes oficiales, construye mx.duckdb, genera catálogo, vistas y corre las pruebas de integridad.
    Si lo único que falta es la extensión «spatial» de DuckDB (``ExtensionNoDisponible``), no se arma nada desde
    las fuentes: armar también la necesita. Se avisa y la base descargada se conserva.
    La base se arma en un archivo aparte y solo reemplaza a la anterior si pasó las pruebas: una interrupción no
    deja una base a medias.

    ``limpiar=True`` borra las fuentes crudas al terminar (solo si las pruebas de integridad pasaron).
    ``regenerar_catalogo=False`` conserva el ``variables.yaml`` que viene con el paquete (instalación con uvx/pip).
    """
    from ..catalogo import cargar_variables, crear_vistas
    from ..catalogo.generar import generar_variables
    from .base_prearmada import BaseNoDisponible, obtener_base
    from .construir_base import construir

    cve_ent = str(cve_ent).strip().zfill(2)
    if cve_ent not in ENTIDADES_DISPONIBLES:
        raise EntidadNoDisponible(
            f"Esta versión solo cubre el Estado de México (entidad 15); se pidió la entidad {cve_ent}. "
            "No se descargó ni se cambió nada."
        )
    if not desde_fuentes:
        try:
            ruta = obtener_base(datos, log)
            _actualizar_vistas(ruta, log)
            return ruta
        except BaseNoDisponible as e:
            log(
                f"No se pudo usar la base ya armada. Motivo: {e}. Se arma desde las fuentes oficiales: tarda de 10 a 25 minutos y baja ~680 MB."
            )

    descargar_todo(cve_ent, datos, con_denue, log)
    final = datos / "mx.duckdb"
    nueva = datos / "mx.duckdb.construyendo"
    construir(cve_ent, datos, destino=nueva, log=log)
    if regenerar_catalogo:
        generar_variables(datos / "crudo" / "csv", datos / "crudo")
        cargar_variables.cache_clear()
    con = duckdb.connect(str(nueva))
    try:
        cargar_spatial(con)
        con.sql("SET geometry_always_xy = true")
        vistas = crear_vistas(con)
        log(f"Vistas: {', '.join(vistas)}")
        resultados = verificar(con)
    finally:
        con.close()
    for nombre, ok, detalle in resultados:
        log(f"  [{'ok' if ok else 'FALLA'}] {nombre}: {detalle}")
    fallas = [r for r in resultados if not r[1]]
    if fallas:
        nueva.unlink(missing_ok=True)
        raise RuntimeError(f"Fallaron {len(fallas)} pruebas de integridad; se conserva la base anterior, si había")
    nueva.replace(final)
    if limpiar:
        limpiar_fuentes(datos, log)
    return final
