"""Lectura de un ZIP remoto por rangos HTTP (sin bajarlo completo)."""

from __future__ import annotations

import urllib.request
import zipfile

UA = {"User-Agent": "pregunta-al-censo/0.1 (open-source research tool)"}


class ArchivoHTTP:
    """Objeto tipo archivo, de solo lectura, que usa peticiones ``Range``."""

    def __init__(self, url: str, tamano: int | None = None):
        self.url = url
        self.pos = 0
        self.bytes_descargados = 0
        self.tamano = tamano if tamano is not None else self._pedir_tamano()

    def _pedir_tamano(self) -> int:
        req = urllib.request.Request(self.url, headers={**UA, "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            if r.status != 206:
                raise OSError(f"El servidor no acepta Range ({r.status}): {self.url}")
            return int(r.headers["Content-Range"].split("/")[-1])

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        if whence == 0:
            self.pos = off
        elif whence == 1:
            self.pos += off
        else:
            self.pos = self.tamano + off
        return self.pos

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.tamano - self.pos
        n = min(n, self.tamano - self.pos)
        if n <= 0:
            return b""
        fin = self.pos + n - 1
        req = urllib.request.Request(self.url, headers={**UA, "Range": f"bytes={self.pos}-{fin}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            if r.status != 206:
                raise OSError(f"Respuesta inesperada {r.status}")
            datos = r.read()
        self.bytes_descargados += len(datos)
        self.pos += len(datos)
        return datos


def abrir_zip_remoto(url: str, tamano: int | None = None) -> tuple[zipfile.ZipFile, ArchivoHTTP]:
    f = ArchivoHTTP(url, tamano)
    return zipfile.ZipFile(f), f


def extraer_miembros(url: str, patrones: list[str], destino, tamano: int | None = None) -> int:
    """Extrae los miembros cuyo nombre termina en algún patrón. Devuelve bytes descargados."""
    from pathlib import Path

    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    z, f = abrir_zip_remoto(url, tamano)
    encontrados = 0
    for info in z.infolist():
        if any(info.filename.lower().endswith(p.lower()) for p in patrones):
            ruta = destino / Path(info.filename).name
            with z.open(info) as src, open(ruta, "wb") as dst:
                while bloque := src.read(1 << 20):
                    dst.write(bloque)
            encontrados += 1
    if not encontrados:
        raise FileNotFoundError(f"Ningún miembro coincide con {patrones} en {url}")
    return f.bytes_descargados
