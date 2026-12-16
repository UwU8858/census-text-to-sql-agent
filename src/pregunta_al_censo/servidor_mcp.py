"""Servidor MCP (stdio): la IA del propio usuario consulta los datos con las herramientas selladas.

No llama a ninguna API de modelos: el modelo es el cliente que lo conecta (Claude Code, Claude Desktop...).
Las herramientas devuelven texto JSON; nada se escribe en stdout salvo el protocolo MCP.
"""

from __future__ import annotations

import contextlib
import json
import sys
import threading
import time
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import catalogo, guia
from .esquema import linea_fuentes
from .herramientas.lugares import buscar_lugar as _buscar_lugar
from .herramientas.lugares import describir_tabla as _describir_tabla
from .herramientas.mapa import MapaError
from .herramientas.mapa import hacer_mapa as _hacer_mapa
from .herramientas.sql_seguro import EjecutorSeguro, SQLFallo, SQLRechazado, validar
from .rutas import carpeta_datos, carpeta_mapas, ruta_db

DESCARGA_MB = 680  # solo si hay que armar la base desde las fuentes (ITER, AGEB, CONAPO, Marco y DENUE ~610)
BASE_MB = 83
AVISO_DESCARGA = (
    f"Primera vez: voy a bajar la base ya armada con datos abiertos del INEGI y el CONAPO (unos {BASE_MB} MB, "
    "verificada con SHA-256; tarda uno o dos minutos) y guardarla en {carpeta}. Si no se pudiera, la armo desde las "
    f"fuentes oficiales: unos {DESCARGA_MB} MB y de 10 a 25 minutos. "
    "Llama a `estado_datos` para ver el avance y vuelve a preguntar cuando diga «lista»."
)


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, indent=None)


class Preparacion:
    """Descarga y armado de la base en un hilo, con bitácora consultable desde ``estado_datos``."""

    def __init__(self) -> None:
        self.hilo: threading.Thread | None = None
        self.bitacora: list[str] = []
        self.error: str | None = None
        self.inicio: float | None = None
        self.fin: float | None = None
        self._cerrojo = threading.Lock()

    @property
    def corriendo(self) -> bool:
        return self.hilo is not None and self.hilo.is_alive()

    def iniciar(self, fabrica=None) -> bool:
        """Arranca la preparación si no hay una en curso. Devuelve True si arrancó ahora."""
        with self._cerrojo:
            if self.corriendo:
                return False
            self.error, self.fin, self.inicio = None, None, time.time()
            self.bitacora = []
            self.hilo = threading.Thread(target=self._correr, args=(fabrica,), daemon=True, name="preparar-datos")
            self.hilo.start()
            return True

    def _log(self, *a) -> None:
        self.bitacora.append(" ".join(str(x) for x in a))

    def _correr(self, fabrica) -> None:
        try:
            if fabrica is not None:
                fabrica(self._log)
            else:
                from .datos import preparar_todo

                # print() de librerías no debe tocar stdout (es el canal del protocolo)
                with contextlib.redirect_stdout(sys.stderr):
                    preparar_todo("15", carpeta_datos(), True, self._log, limpiar=True, regenerar_catalogo=False)
        except Exception as e:  # noqa: BLE001 - se reporta en estado_datos
            self.error = f"{type(e).__name__}: {e}"
            self._log(f"ERROR: {self.error}")
        finally:
            self.fin = time.time()


PREP = Preparacion()
_EJECUTOR: dict[str, EjecutorSeguro] = {}


def _tamano_mb(ruta: Path) -> int:
    return round(ruta.stat().st_size / 1e6) if ruta.exists() else 0


def datos_listos() -> bool:
    return ruta_db().exists() and not PREP.corriendo


def _estado() -> dict:
    db = ruta_db()
    if PREP.corriendo:
        estado = "preparando"
    elif PREP.error:
        estado = "error"
    elif db.exists():
        estado = "lista"
    else:
        estado = "sin_datos"
    e: dict = {"estado": estado, "carpeta_datos": str(carpeta_datos()), "base": str(db), "base_mb": _tamano_mb(db)}
    if estado == "sin_datos":
        e["mensaje"] = AVISO_DESCARGA.format(carpeta=carpeta_datos()) + " Se inicia con `preparar_datos`."
    if estado == "preparando":
        e["mensaje"] = "Descargando y armando la base; no hace falta repetir la orden. " + (
            f"Último paso: {PREP.bitacora[-1]}" if PREP.bitacora else ""
        )
        e["segundos"] = round(time.time() - (PREP.inicio or time.time()))
    if estado == "error":
        e["mensaje"] = f"Falló la preparación: {PREP.error}. Puedes reintentar con `preparar_datos`."
    if PREP.bitacora:
        e["bitacora_reciente"] = PREP.bitacora[-8:]
    return e


def _asegurar_datos() -> dict | None:
    """Si faltan los datos, arranca la descarga (primera vez) y devuelve el aviso; si no, None."""
    if datos_listos():
        return None
    if not PREP.corriendo and not ruta_db().exists() and PREP.error is None:
        PREP.iniciar()
        return {
            "estado": "preparando",
            "mensaje": AVISO_DESCARGA.format(carpeta=carpeta_datos()),
            "reintentar": "Avísale al usuario del peso y del tiempo, y reintenta cuando `estado_datos` diga «lista».",
        }
    return _estado()


def _ejecutor() -> EjecutorSeguro:
    clave = str(ruta_db())
    if clave not in _EJECUTOR:
        _EJECUTOR[clave] = EjecutorSeguro(ruta_db())
    return _EJECUTOR[clave]


INSTRUCCIONES = (
    "Preguntas en español sobre el Estado de México con datos abiertos (Censo 2020 INEGI, marginación CONAPO 2020, "
    "DENUE 11/2026 en conteos). Todo se consulta con SQL de solo lectura sobre una base local.\n\n" + guia.CORTA
)

servidor = MCPServer("pregunta-al-censo", instructions=INSTRUCCIONES)


@servidor.tool(
    description=(
        "Dice si la base local de datos está lista, dónde está y cuánto pesa. Llámala primero. Si no existe, "
        f"explica que la primera vez baja la base ya armada (~{BASE_MB} MB, uno o dos minutos) y que, si eso falla, "
        f"la arma desde las fuentes oficiales (~{DESCARGA_MB} MB, 10 a 25 minutos)."
    )
)
def estado_datos() -> str:
    return _json(_estado())


@servidor.tool(
    description=(
        f"Baja la base ya armada (~{BASE_MB} MB, verificada con SHA-256) a la carpeta de datos del usuario, en segundo "
        f"plano; si no se puede, la arma desde las fuentes oficiales (~{DESCARGA_MB} MB, 10 a 25 minutos) y borra las "
        "fuentes crudas. Avisa al usuario del peso antes. Regresa de inmediato: consulta `estado_datos` para ver el avance."
    )
)
def preparar_datos() -> str:
    if ruta_db().exists() and not PREP.corriendo:
        return _json({**_estado(), "mensaje": "La base ya está lista; no hace falta descargar nada."})
    arranco = PREP.iniciar()
    return _json({**_estado(), "arranco_ahora": arranco, "aviso": AVISO_DESCARGA.format(carpeta=carpeta_datos())})


@servidor.tool(
    description=(
        "Busca en el catálogo de métricas (~60 curadas, con el denominador correcto) y en las variables del censo, por "
        "texto en español y sinónimos (p. ej. «sin internet», «adultos mayores», «farmacias»). Devuelve id, fórmula, "
        "niveles y notas. Las métricas son columnas de las vistas municipio_metricas, localidad_metricas, "
        "ageb_metricas y manzana_metricas: úsalas en vez de las columnas crudas (VPH_INTER, PSINDER...)."
    )
)
def buscar_metricas(texto: str, limite: int = 10) -> str:
    return _json({"resultados": catalogo.buscar(texto, max(1, min(limite, 30)))})


@servidor.tool(
    description=(
        "Resuelve el nombre de un municipio o localidad a su cvegeo (5 dígitos municipio, 9 localidad). Tolera "
        "acentos y apodos («Neza»). Avisa si hay ambigüedad: «Toluca» sin más contexto es el municipio 15106."
    )
)
def buscar_lugar(nombre: str, nivel: str = "municipio") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    return _json(_buscar_lugar(_ejecutor(), nombre, nivel))


@servidor.tool(
    description=(
        "Describe una tabla o vista: columnas, tipos y 3 filas de ejemplo. Tablas: entidad, municipio, "
        "municipio_vecino, localidad, ageb, manzana, denue_conteo, scian y las vistas *_metricas. Con tabla vacía "
        "lista todas."
    )
)
def describir_tabla(tabla: str = "") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    if not tabla.strip():
        from .esquema import TABLAS_VISIBLES

        return _json({"tablas": TABLAS_VISIBLES})
    return _json(_describir_tabla(_ejecutor(), tabla))


@servidor.tool(
    description=(
        "Ejecuta UNA consulta SELECT de solo lectura (DuckDB con spatial) en un ejecutor sellado (sin red ni "
        "archivos, con tiempo y filas limitados; devuelve hasta 200 filas). Rechaza todo lo que no sea SELECT sobre "
        "las tablas públicas. Devuelve columnas, filas, si se truncó y la línea `fuentes` armada por el código "
        "(cítala tal cual). Prefiere las vistas *_metricas. " + guia.TRAMPAS_CORTAS + " " + guia.ABSTENERSE
    )
)
def consultar_sql(sql: str, proposito: str = "") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    try:
        r = _ejecutor().consultar(sql)
    except (SQLRechazado, SQLFallo) as e:
        return _json({"error": str(e)})
    return _json(
        {
            "columnas": r.columnas,
            "filas": [list(f) for f in r.filas],
            "truncado": r.truncado,
            "tablas": sorted(r.tablas),
            "fuentes": linea_fuentes(r.tablas),
        }
    )


@servidor.tool(
    description=(
        "Genera un mapa coroplético (PNG por omisión, o HTML interactivo) de una consulta SELECT que devuelva una "
        "columna cvegeo (5 dígitos = municipio, 13 = AGEB) y una columna numérica. Guarda el archivo en la carpeta "
        "de datos del usuario y DEVUELVE LA RUTA (no la imagen): díselo al usuario. El mapa ya lleva sus fuentes. "
        "Recuerda que en marginación CONAPO un valor más alto significa menos marginación."
    )
)
def hacer_mapa(sql: str, titulo: str, formato: str = "png") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    if formato not in ("png", "html"):
        return _json({"error": "formato debe ser 'png' o 'html'"})
    carpeta = carpeta_mapas()
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"mapa_{time.strftime('%Y%m%d-%H%M%S')}.{formato}"
    try:
        m = _hacer_mapa(_ejecutor(), sql, titulo, ruta)
        tablas = validar(sql)[1]
    except (SQLRechazado, SQLFallo, MapaError) as e:
        return _json({"error": str(e)})
    return _json(
        {
            "ruta": str(m.ruta),
            "poligonos": m.n_poligonos,
            "sin_dato": m.n_sin_dato,
            "aviso": m.aviso,
            "fuentes": linea_fuentes(tablas),
        }
    )


@servidor.prompt(
    name="guia_censo",
    description="Guía para contestar preguntas sobre el Estado de México: tablas, trampas de los datos, cómo citar y cuándo abstenerse.",
)
def guia_censo(pregunta: str = "") -> str:
    texto = guia.guia_completa()
    return f"{texto}\nPregunta del usuario: {pregunta}" if pregunta else texto


def main() -> None:
    servidor.run("stdio")
