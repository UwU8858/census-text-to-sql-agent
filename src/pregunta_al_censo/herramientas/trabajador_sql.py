"""Proceso hijo de ``EjecutorAislado``: atiende consultas por tuberías y muere si se queda sin memoria.

Protocolo: mensajes ``pickle`` con prefijo de 8 bytes (largo), pedidos por la entrada estándar y respuestas por
la salida estándar. El descriptor 1 se aparta al arrancar para que ninguna librería escriba en el canal.
"""

from __future__ import annotations

import os
import sys
import threading
import time


def _memoria_mb() -> float | None:
    """Memoria residente de este proceso, en MB. ``None`` donde no se puede medir sin dependencias (Windows)."""
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    try:
        import resource

        pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return pico / 1e6 if sys.platform == "darwin" else pico / 1e3
    except (ImportError, OSError, ValueError):
        return None


def _vigilar_memoria(tope_mb: int, salida: int) -> None:
    while True:
        usada = _memoria_mb()
        if usada is None:
            return
        if usada > tope_mb:
            os._exit(salida)  # sin limpieza: el motor está a media consulta
        time.sleep(0.05)


def main(argv: list[str]) -> int:
    ruta, tiempo, memoria, extra = argv[0], float(argv[1]), int(argv[2]), argv[3] if len(argv) > 3 else ""
    # El canal de respuestas es una copia del descriptor 1; el 1 original queda apuntando a la nada.
    sal = os.fdopen(os.dup(1), "wb")
    nada = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nada, 1)
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - vive lo que el proceso
    ent = sys.stdin.buffer

    from .sql_seguro import SALIDA_POR_MEMORIA, EjecutorSeguro, SQLFallo, SQLRechazado, _escribir, _leer

    try:
        ej = EjecutorSeguro(ruta, tiempo_max_s=tiempo, tablas_extra=set(filter(None, extra.split(","))))
    except Exception as e:  # noqa: BLE001 - se informa al padre y se termina
        _escribir(sal, ("error", type(e).__name__, str(e)[:400]))
        return 1
    if memoria > 0:
        threading.Thread(target=_vigilar_memoria, args=(memoria, SALIDA_POR_MEMORIA), daemon=True).start()
    _escribir(sal, ("listo", os.getpid()))
    while True:
        try:
            pedido = _leer(ent)
        except EOFError:
            return 0
        try:
            if pedido["op"] == "columnas":
                respuesta = ("ok", ej.columnas_de(pedido["tabla"]))
            else:
                respuesta = ("ok", ej.consultar(pedido["sql"], pedido["max_filas"], pedido["validar"]))
        except SQLRechazado as e:
            respuesta = ("error", "SQLRechazado", str(e))
        except SQLFallo as e:
            respuesta = ("error", "SQLFallo", str(e))
        except MemoryError:
            os._exit(SALIDA_POR_MEMORIA)
        except Exception as e:  # noqa: BLE001 - nada debe tumbar el ciclo
            respuesta = ("error", "SQLFallo", f"{type(e).__name__}: {str(e)[:300]}")
        _escribir(sal, respuesta)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
