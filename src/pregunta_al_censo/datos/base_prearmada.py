"""Descarga de la base ya armada (``mx.duckdb``) desde un archivo adjunto de un release de GitHub.

Es el camino por omisión de la primera vez (~83 MB). Si algo falla (sin red, release inexistente, checksum
distinto, base que no pasa las pruebas de integridad), el llamador arma la base desde las fuentes como antes.
"""

from __future__ import annotations

import hashlib
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ..espacial import ExtensionNoDisponible, cargar_spatial
from .descarga import cargar_fuentes
from .zip_remoto import UA


class BaseNoDisponible(Exception):
    """La base ya armada no se pudo obtener o no es de fiar."""


def _abrir(url: str):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120)


def bajar_base(
    url: str,
    sha256_esperado: str,
    destino: Path,
    log=print,
    abrir: Callable = _abrir,
    tamano_esperado: int | None = None,
) -> Path:
    """Baja ``url`` a ``destino`` y solo lo deja ahí si su SHA-256 coincide. Si no, borra todo y lanza error."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".part")
    tmp.unlink(missing_ok=True)
    h = hashlib.sha256()
    total = 0
    siguiente_aviso = 10_000_000
    try:
        with abrir(url) as r, open(tmp, "wb") as f:
            while bloque := r.read(1 << 20):
                f.write(bloque)
                h.update(bloque)
                total += len(bloque)
                if total >= siguiente_aviso:
                    log(f"  base ya armada: {total / 1e6:.0f} MB ...")
                    siguiente_aviso += 10_000_000
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise BaseNoDisponible(f"no se pudo bajar {url}: {type(e).__name__}: {e}") from e
    if tamano_esperado is not None and total != tamano_esperado:
        tmp.unlink(missing_ok=True)
        raise BaseNoDisponible(f"tamaño distinto al esperado ({total} bytes, esperados {tamano_esperado})")
    if h.hexdigest().lower() != sha256_esperado.lower():
        tmp.unlink(missing_ok=True)
        raise BaseNoDisponible("el SHA-256 de la descarga no coincide; se descarta el archivo")
    tmp.replace(destino)
    return destino


def _validar_integridad(ruta: Path) -> None:
    import duckdb

    from .integridad import verificar

    con = duckdb.connect(str(ruta), read_only=True)
    try:
        cargar_spatial(con)
        con.sql("SET geometry_always_xy = true")
        fallas = [n for n, ok, _ in verificar(con) if not ok]
    finally:
        con.close()
    if fallas:
        raise BaseNoDisponible(f"la base descargada no pasa las pruebas de integridad: {', '.join(fallas)}")


def obtener_base(
    datos: Path,
    log=print,
    abrir: Callable = _abrir,
    validar: Callable[[Path], None] = _validar_integridad,
    fuentes: dict | None = None,
    esperas: tuple[float, ...] = (5, 15),
    dormir: Callable[[float], None] = time.sleep,
) -> Path:
    """Deja ``datos/mx.duckdb`` listo desde la base ya armada. Lanza ``BaseNoDisponible`` si no se puede."""
    cfg = (fuentes or cargar_fuentes())["base_prearmada"]
    final = datos / "mx.duckdb"
    candidato = datos / "mx.duckdb.nueva"
    log(f"Bajando la base ya armada (~{cfg['tamano_bytes'] / 1e6:.0f} MB) ...")
    for intento in range(len(esperas) + 1):
        try:
            bajar_base(cfg["url"], cfg["sha256"], candidato, log, abrir, cfg["tamano_bytes"])
            break
        except BaseNoDisponible as e:
            if intento == len(esperas):
                raise
            log(f"  Falló la descarga ({e}). Reintento {intento + 1} de {len(esperas)} en {esperas[intento]:.0f} s ...")
            dormir(esperas[intento])
    try:
        validar(candidato)
    except ExtensionNoDisponible:
        # La descarga es buena (su SHA-256 coincide); lo que falta es la extensión «spatial» para abrirla. Se
        # conserva: cuando la extensión se pueda instalar no hay que bajar nada otra vez.
        candidato.replace(final)
        log("Base descargada y verificada con su SHA-256; falta la extensión «spatial» de DuckDB para usarla.")
        raise
    except BaseNoDisponible:
        candidato.unlink(missing_ok=True)
        raise
    except Exception as e:
        candidato.unlink(missing_ok=True)
        raise BaseNoDisponible(f"la base descargada no se pudo abrir: {type(e).__name__}: {e}") from e
    candidato.replace(final)
    log("Base lista (verificada con su SHA-256).")
    return final
