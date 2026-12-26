"""Convierte resultados del motor en algo que un modelo puede leer: JSON válido y de tamaño acotado.

El límite de filas no basta: una sola celda puede pesar megabytes (una geometría, una lista de 100 mil claves,
un texto fabricado con ``repeat``). Aquí se recorta cada celda y el total, y se dice que se recortó.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from decimal import Decimal

MAX_CELDA = 2_000  # caracteres por celda
MAX_RESPUESTA = 60_000  # caracteres de todas las filas juntas
AVISO_BINARIO = (
    "<binario de {n:,} bytes: no se muestra. Si es una geometría usa ST_AsText(ST_Centroid(geom)), "
    "ST_AsGeoJSON(ST_Simplify(geom_wgs84, 0.001)) o area_km2>"
)


def celda(v, max_celda: int = MAX_CELDA) -> tuple[object, bool]:
    """(valor serializable, ¿se recortó?). Nunca devuelve NaN ni infinito (no son JSON)."""
    if v is None or isinstance(v, (bool, int)):
        return v, False
    if isinstance(v, Decimal):
        v = float(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN", False
        if math.isinf(v):
            return "Infinity" if v > 0 else "-Infinity", False
        return v, False
    if isinstance(v, (bytes, bytearray, memoryview)):
        return AVISO_BINARIO.format(n=len(v)), True
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat(), False
    if isinstance(v, str):
        if len(v) > max_celda:
            return f"{v[:max_celda]}… [recortado: {len(v):,} caracteres en total]", True
        return v, False
    if isinstance(v, (list, tuple, dict, set, frozenset)):
        limpio = limpiar(v)
        texto = json.dumps(limpio, ensure_ascii=False, default=str)
        if len(texto) > max_celda:
            n = len(v)
            return f"{texto[:max_celda]}… [recortado: {n:,} elementos, {len(texto):,} caracteres en total]", True
        return limpio, False
    return celda(str(v), max_celda)


def limpiar(obj):
    """Copia de ``obj`` lista para ``json.dumps(allow_nan=False)`` (sin recortar tamaños)."""
    if isinstance(obj, dict):
        return {str(k): limpiar(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [limpiar(v) for v in obj]
    if isinstance(obj, (str, bool, int)) or obj is None:
        return obj
    return celda(obj, max_celda=10**9)[0]


def filas_para_modelo(
    filas: list[tuple], max_celda: int = MAX_CELDA, max_total: int = MAX_RESPUESTA
) -> tuple[list[list], dict]:
    """Filas serializables y acotadas. Devuelve (filas, {"celdas_recortadas": n, "filas_omitidas": n})."""
    salida: list[list] = []
    recortadas, usado = 0, 0
    for fila in filas:
        nueva = []
        for v in fila:
            c, corto = celda(v, max_celda)
            recortadas += corto
            nueva.append(c)
        peso = len(json.dumps(nueva, ensure_ascii=False, default=str))
        if salida and usado + peso > max_total:
            break
        usado += peso
        salida.append(nueva)
    return salida, {"celdas_recortadas": recortadas, "filas_omitidas": len(filas) - len(salida)}


def a_json(obj) -> str:
    return json.dumps(limpiar(obj), ensure_ascii=False, default=str, allow_nan=False)
