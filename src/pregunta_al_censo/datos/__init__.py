"""Descarga, limpieza y carga de datos."""

from __future__ import annotations

from pathlib import Path

import duckdb

from .descarga import DATOS, descargar_todo
from .integridad import verificar


def preparar_todo(cve_ent: str = "15", datos: Path = DATOS, con_denue: bool = True, log=print) -> Path:
    """Un comando: descarga, construye mx.duckdb, genera catálogo, vistas y corre las pruebas de integridad."""
    from ..catalogo import cargar_variables, crear_vistas
    from ..catalogo.generar import generar_variables
    from .construir_base import construir

    descargar_todo(cve_ent, datos, con_denue, log)
    ruta = construir(cve_ent, datos, log=log)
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
    return ruta
