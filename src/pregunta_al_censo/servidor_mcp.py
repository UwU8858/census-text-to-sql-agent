"""Servidor MCP (stdio): la IA del propio usuario consulta los datos con las herramientas selladas.

No llama a ninguna API de modelos: el modelo es el cliente que lo conecta (Claude Code, Claude Desktop...).
Las herramientas devuelven texto JSON; nada se escribe en stdout salvo el protocolo MCP.
"""

from __future__ import annotations

import contextlib
import functools
import os
import sys
import threading
import time
import uuid
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import catalogo, guia
from .esquema import linea_fuentes
from .herramientas.lugares import buscar_lugar as _buscar_lugar
from .herramientas.lugares import describir_tabla as _describir_tabla
from .herramientas.mapa import MapaError
from .herramientas.mapa import hacer_mapa as _hacer_mapa
from .herramientas.salida import MAX_CELDA, MAX_RESPUESTA, a_json
from .herramientas.sql_seguro import EjecutorAislado, EjecutorSeguro, SQLFallo, SQLRechazado
from .herramientas.trampas import avisos_de_trampas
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
    """JSON válido siempre: sin NaN ni Infinity, con decimales como números."""
    return a_json(obj)


def _segura(f):
    """Ninguna herramienta debe terminar en «Error executing tool»: el modelo necesita el motivo para corregirse."""

    @functools.wraps(f)
    def envoltura(*a, **kw):
        try:
            return f(*a, **kw)
        except (SQLRechazado, SQLFallo, MapaError) as e:
            return _json({"error": str(e)})
        except Exception as e:  # noqa: BLE001 - se informa al modelo en vez de tumbar la llamada
            return _json({"error": f"Fallo interno de la herramienta ({type(e).__name__}): {str(e)[:300]}"})

    return envoltura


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
_EJECUTOR: dict[str, EjecutorSeguro | EjecutorAislado] = {}
_REVISION: dict[tuple, tuple[str, str]] = {}
_CERROJO_ESTADO = threading.Lock()


def _tamano_mb(ruta: Path) -> int:
    return round(ruta.stat().st_size / 1e6) if ruta.exists() else 0


def _cerrar_ejecutores() -> None:
    for e in list(_EJECUTOR.values()):
        with contextlib.suppress(Exception):
            e.cerrar()
    _EJECUTOR.clear()


def _revisar_base() -> tuple[str, str]:
    """Abre la base y deja sus vistas al día con el catálogo de este paquete. Devuelve (estado, detalle).

    Que el archivo exista no basta: puede estar dañado (descarga cortada), traer las vistas ``*_metricas`` de una
    versión anterior, con fórmulas ya corregidas, o faltar la extensión «spatial» de DuckDB (máquina nueva o
    DuckDB recién actualizado). El resultado se guarda mientras el archivo no cambie.
    """
    db = ruta_db()
    with _CERROJO_ESTADO:
        try:
            st = db.stat()
        except OSError:
            return "sin_datos", ""
        clave = (str(db), st.st_mtime_ns, st.st_size, catalogo.huella_catalogo())
        if clave in _REVISION:
            return _REVISION[clave]
        estado, detalle = catalogo.asegurar_vistas(db)
        if estado == "actualizadas":
            _cerrar_ejecutores()
            PREP.bitacora.append(f"Base de una versión anterior: {detalle}.")
            estado = "al_dia"
            st = db.stat()
            clave = (str(db), st.st_mtime_ns, st.st_size, catalogo.huella_catalogo())
        if estado not in ("pendiente", "sin_extension"):  # estos dos se reintentan en cada llamada
            _REVISION.clear()
            _REVISION[clave] = (estado, detalle)
        return estado, detalle


def datos_listos() -> bool:
    return ruta_db().exists() and not PREP.corriendo and _revisar_base()[0] == "al_dia"


def _estado() -> dict:
    db = ruta_db()
    detalle = ""
    if PREP.corriendo:
        estado = "preparando"
    elif not db.exists():
        estado = "error" if PREP.error else "sin_datos"
    else:
        revision, detalle = _revisar_base()
        nombres = {"al_dia": "lista", "danada": "dañada", "pendiente": "vistas_desactualizadas"}
        estado = {**nombres, "sin_extension": "falta_extension"}.get(revision, revision)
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
    if estado == "dañada":
        e["mensaje"] = (
            f"El archivo de la base existe pero no sirve: {detalle}. Suele pasar si una descarga o un armado se "
            "interrumpió. Llama a `preparar_datos` para bajarla de nuevo (unos "
            f"{BASE_MB} MB); el archivo dañado se reemplaza."
        )
    if estado == "vistas_desactualizadas":
        e["mensaje"] = f"No se puede consultar todavía: {detalle}"
    if estado == "falta_extension":
        e["mensaje"] = (
            f"La base ya está descargada, pero todavía no se puede consultar. {detalle} "
            "No hay que bajar la base otra vez: en cuanto la extensión se pueda instalar, cualquier herramienta "
            "vuelve a intentarlo sola."
        )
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


def _ejecutor() -> EjecutorSeguro | EjecutorAislado:
    """El motor corre en un proceso aparte que se puede matar (ver ``EjecutorAislado``).

    ``PREGUNTA_AL_CENSO_SIN_AISLAR=1`` lo deja en este proceso (por si el sistema no permite crear procesos).
    """
    clave = str(ruta_db())
    with _CERROJO_ESTADO:
        if clave not in _EJECUTOR:
            aislar = os.environ.get("PREGUNTA_AL_CENSO_SIN_AISLAR", "") not in ("1", "true", "si", "sí")
            _EJECUTOR[clave] = EjecutorAislado(ruta_db()) if aislar else EjecutorSeguro(ruta_db())
        return _EJECUTOR[clave]


INSTRUCCIONES = (
    "Preguntas en español sobre el Estado de México con datos abiertos (Censo 2020 INEGI, marginación CONAPO 2020, "
    "DENUE 11/2026 en conteos). Todo se consulta con SQL de solo lectura sobre una base local.\n\n" + guia.CORTA
)

servidor = MCPServer("pregunta-al-censo", instructions=INSTRUCCIONES)


@servidor.tool(
    description=(
        "Dice si la base local de datos está lista (existe, abre y se puede consultar), dónde está y cuánto pesa. "
        "Llámala primero. Si no existe, "
        f"explica que la primera vez baja la base ya armada (~{BASE_MB} MB, uno o dos minutos) y que, si eso falla, "
        f"la arma desde las fuentes oficiales (~{DESCARGA_MB} MB, 10 a 25 minutos)."
    )
)
@_segura
def estado_datos() -> str:
    return _json(_estado())


@servidor.tool(
    description=(
        f"Baja la base ya armada (~{BASE_MB} MB, verificada con SHA-256) a la carpeta de datos del usuario, en segundo "
        f"plano; si no se puede, la arma desde las fuentes oficiales (~{DESCARGA_MB} MB, 10 a 25 minutos) y borra las "
        "fuentes crudas. Avisa al usuario del peso antes. Regresa de inmediato: consulta `estado_datos` para ver el avance."
    )
)
@_segura
def preparar_datos() -> str:
    if ruta_db().exists() and not PREP.corriendo:
        estado = _estado()
        if estado["estado"] == "lista":
            return _json({**estado, "mensaje": "La base ya está lista; no hace falta descargar nada."})
        if estado["estado"] != "dañada":
            return _json(estado)
        _cerrar_ejecutores()  # base dañada: se baja de nuevo y reemplaza al archivo que no sirve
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
@_segura
def buscar_metricas(texto: str, limite: int = 10) -> str:
    r: dict = {"resultados": catalogo.buscar(texto, max(1, min(limite, 30)))}
    if avisos := catalogo.avisos_busqueda(texto):
        r["avisos"] = avisos
    if not r["resultados"] and not avisos:
        r["avisos"] = ["Sin coincidencias en el catálogo. Prueba con otra palabra o revisa `describir_tabla`."]
    return _json(r)


@servidor.tool(
    description=(
        "Resuelve el nombre de un municipio o localidad a su cvegeo (5 dígitos municipio, 9 localidad). Tolera "
        "acentos, apodos («Neza») y adornos («municipio de…», «…, Estado de México»). Avisa si hay ambigüedad: "
        "«Toluca» sin más contexto es el municipio 15106, y «Atizapán» (15012) no es Atizapán de Zaragoza (15013). "
        "Para localidades con nombre repetido, pasa `municipio` (nombre o cvegeo) para acotar."
    )
)
@_segura
def buscar_lugar(nombre: str, nivel: str = "municipio", municipio: str = "") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    return _json(_buscar_lugar(_ejecutor(), nombre, nivel, municipio=municipio))


@servidor.tool(
    description=(
        "Describe una tabla o vista: columnas, tipos y 3 filas de ejemplo. Tablas: entidad, municipio, "
        "municipio_vecino, localidad, ageb, manzana, denue_conteo, scian y las vistas *_metricas. Con tabla vacía "
        "lista todas."
    )
)
@_segura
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
        "archivos, con tiempo y filas limitados; devuelve hasta 200 filas y recorta las celdas enormes: no pidas "
        "geometrías crudas). Rechaza todo lo que no sea SELECT sobre las tablas públicas. Devuelve columnas, filas, "
        "si se truncó y la línea `fuentes` armada por el código (cítala tal cual). Prefiere las vistas *_metricas. "
        + guia.TRAMPAS_CORTAS
        + " "
        + guia.ABSTENERSE
    )
)
@_segura
def consultar_sql(sql: str, proposito: str = "") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    # las celdas enormes y el total se recortan al leer las filas, en el proceso del motor: no viajan enteras
    r = _ejecutor().consultar(sql, max_celda=MAX_CELDA, max_total=MAX_RESPUESTA)
    respuesta: dict = {
        "columnas": r.columnas,
        "filas": [list(f) for f in r.filas],
        "truncado": r.truncado or r.filas_omitidas > 0,
        "tablas": sorted(r.tablas),
        "fuentes": linea_fuentes(r.tablas, r.columnas_sql),
    }
    avisos = avisos_de_trampas(sql)
    if r.truncado and not r.filas_omitidas:
        avisos.append("Hay más filas que las 200 que se devuelven: agrega filtros, agrupa o usa LIMIT.")
    if r.filas_omitidas:
        avisos.append(f"La respuesta pesaba demasiado: se omitieron {r.filas_omitidas} filas. Pide menos columnas.")
    if r.celdas_recortadas:
        avisos.append(
            f"{r.celdas_recortadas} celdas eran demasiado grandes y se recortaron (geometrías, listas o "
            "textos largos): no las uses como dato completo."
        )
    if avisos:
        respuesta["aviso"] = " ".join(avisos)
    return _json(respuesta)


@servidor.tool(
    description=(
        "Genera un mapa coroplético (PNG por omisión, o HTML interactivo) de una consulta SELECT que devuelva una "
        "columna cvegeo (5 dígitos = municipio, 13 = AGEB), una fila por zona, y una columna numérica. Guarda el "
        "archivo en la carpeta de datos del usuario y DEVUELVE LA RUTA (no la imagen): díselo al usuario. El mapa ya "
        "lleva sus fuentes y la leyenda usa el nombre de la métrica si la columna se llama como en el catálogo. "
        "En marginación CONAPO un valor más alto significa MENOS marginación: si la columna se llama "
        "`indice_marginacion` el mapa se pinta al revés (más oscuro = más marginado) y lo rotula; repite el `aviso` "
        "al usuario. El HTML carga Leaflet y el fondo de OpenStreetMap desde internet al abrirse."
    )
)
@_segura
def hacer_mapa(sql: str, titulo: str, formato: str = "png") -> str:
    if (falta := _asegurar_datos()) is not None:
        return _json(falta)
    if formato not in ("png", "html"):
        return _json({"error": "formato debe ser 'png' o 'html'"})
    carpeta = carpeta_mapas()
    carpeta.mkdir(parents=True, exist_ok=True)
    # el sufijo evita que dos mapas pedidos en el mismo segundo se pisen
    ruta = carpeta / f"mapa_{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}.{formato}"
    m = _hacer_mapa(_ejecutor(), sql, titulo, ruta)
    return _json(
        {
            "ruta": str(m.ruta),
            "poligonos": m.n_poligonos,
            "sin_dato": m.n_sin_dato,
            "aviso": m.aviso,
            "fuentes": m.fuentes,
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
