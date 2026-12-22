"""Descarga, limpieza y carga de datos."""

from __future__ import annotations

from pathlib import Path

import duckdb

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


def _actualizar_vistas(ruta: Path) -> None:
    """La base publicada trae las vistas de cuando se armó: se rehacen con el catálogo de este paquete."""
    from ..catalogo import crear_vistas

    con = duckdb.connect(str(ruta))
    try:
        con.sql("LOAD spatial; SET geometry_always_xy = true")
        crear_vistas(con)
    finally:
        con.close()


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

    ``limpiar=True`` borra las fuentes crudas al terminar (solo si las pruebas de integridad pasaron).
    ``regenerar_catalogo=False`` conserva el ``variables.yaml`` que viene con el paquete (instalación con uvx/pip).
    """
    from ..catalogo import cargar_variables, crear_vistas
    from ..catalogo.generar import generar_variables
    from .base_prearmada import BaseNoDisponible, obtener_base
    from .construir_base import construir

    if not desde_fuentes:
        try:
            ruta = obtener_base(datos, log)
            _actualizar_vistas(ruta)
            return ruta
        except BaseNoDisponible as e:
            log(
                f"No se pudo usar la base ya armada. Motivo: {e}. Se arma desde las fuentes oficiales: tarda de 10 a 25 minutos y baja ~680 MB."
            )

    descargar_todo(cve_ent, datos, con_denue, log)
    ruta = construir(cve_ent, datos, log=log)
    if regenerar_catalogo:
        generar_variables(datos / "crudo" / "csv", datos / "crudo")
        cargar_variables.cache_clear()
    con = duckdb.connect(str(ruta))
    con.sql("LOAD spatial; SET geometry_always_xy = true")
    vistas = crear_vistas(con)
    log(f"Vistas: {', '.join(vistas)}")
    fallas = [r for r in verificar(con) if not r[1]]
    for nombre, ok, detalle in verificar(con):
        log(f"  [{'ok' if ok else 'FALLA'}] {nombre}: {detalle}")
    con.close()
    if fallas:
        raise RuntimeError(f"Fallaron {len(fallas)} pruebas de integridad")
    if limpiar:
        limpiar_fuentes(datos, log)
    return ruta
