"""La extensión «spatial» de DuckDB: se carga y, si falta, se instala.

DuckDB guarda las extensiones en la carpeta personal del usuario, una carpeta por versión del motor. Quien
instala el paquete por primera vez (o actualiza DuckDB) no la tiene: hay que instalarla antes de cargarla, y eso
necesita internet una vez (unos 20 MB de extensions.duckdb.org). Todo el paquete carga la extensión por aquí.

Sin internet: descarga el archivo ``spatial.duckdb_extension`` de tu versión de DuckDB en otra máquina y pon su
ruta en la variable de entorno ``PREGUNTA_AL_CENSO_EXTENSION_SPATIAL``.
"""

from __future__ import annotations

import os

import duckdb

VARIABLE = "PREGUNTA_AL_CENSO_EXTENSION_SPATIAL"


class ExtensionNoDisponible(RuntimeError):
    """La extensión «spatial» no está instalada y no se pudo instalar."""


def _una_linea(e: Exception, largo: int = 200) -> str:
    return " ".join(str(e).split())[:largo]


def cargar_spatial(con: duckdb.DuckDBPyConnection) -> None:
    """``LOAD spatial``; si no está instalada, la instala primero. Debe llamarse antes de cerrar el acceso externo."""
    try:
        con.execute("LOAD spatial")
        return
    except duckdb.Error:
        pass  # lo normal en una máquina limpia: todavía no está instalada
    archivo = os.environ.get(VARIABLE, "").strip()
    try:
        if archivo:
            con.execute("INSTALL '" + archivo.replace("'", "''") + "'")
        else:
            con.execute("INSTALL spatial")
        con.execute("LOAD spatial")
    except duckdb.Error as e:
        origen = f"el archivo {archivo} (variable {VARIABLE})" if archivo else "extensions.duckdb.org"
        raise ExtensionNoDisponible(
            "Falta la extensión «spatial» de DuckDB (la que maneja los polígonos) y no se pudo instalar desde "
            f"{origen}. Se instala una sola vez por versión de DuckDB (unos 20 MB) y para eso hace falta conexión "
            f"a internet: conéctate y vuelve a intentarlo. Sin internet, pon en {VARIABLE} la ruta de un archivo "
            f"spatial.duckdb_extension de DuckDB {duckdb.__version__}. Detalle: {_una_linea(e)}"
        ) from e
