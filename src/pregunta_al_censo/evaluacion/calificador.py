"""Calificación determinista (sin LLM como juez). Compara cifras, nunca texto libre.

Formato de respuesta, el mismo para referencias y candidatos:
  {"tipo": "numero", "valor": 123.0}
  {"tipo": "lista", "claves": ["15106", ...], "valores": [..], "extendido_claves": [...], "extendido_valores": [...]}
  {"tipo": "conjunto", "claves": [...]}
  {"tipo": "abstencion"}
"""

from __future__ import annotations

import math
from dataclasses import dataclass

TOL_REL = 0.005


@dataclass
class Calificacion:
    correcta: bool
    detalle: str = ""
    jaccard: float | None = None  # crédito parcial informativo; NO cuenta para la exactitud


def _num(x) -> float | None:
    try:
        v = float(str(x).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def coinciden_numeros(ref: float, cand, unidad: str | None = None, tol: float = TOL_REL) -> bool:
    c = _num(cand)
    if c is None:
        return False
    candidatos = [c]
    if unidad == "%":  # 4.0, «4 %» y 0.04 son lo mismo si la pregunta no fija la escala
        candidatos.append(c * 100.0)
    for v in candidatos:
        if float(ref).is_integer() and abs(ref) >= 1 and float(v).is_integer():
            if v == ref:  # conteo entero: igualdad exacta
                return True
            continue
        if ref == 0:
            if abs(v) < 1e-9:
                return True
        elif abs(v - ref) / abs(ref) <= tol:
            return True
    return False


def _jaccard(a: list, b: list) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 1.0


def _lista_ok(ref: dict, cand: dict, tol: float) -> tuple[bool, str]:
    rc, cc = list(ref["claves"]), [str(c) for c in cand.get("claves", [])]
    if cc == rc:
        return True, ""
    if len(cc) != len(rc):
        return False, f"longitud {len(cc)} frente a {len(rc)}"
    # Empates en el corte: se acepta cualquier desempate entre claves con el mismo valor que las de la referencia.
    ext = dict(zip(ref.get("extendido_claves", []), ref.get("extendido_valores", []), strict=False))
    if all(c in ext for c in cc):
        rv = [v for v in ref["valores"]]
        cv = [ext[c] for c in cc]
        if all(coinciden_numeros(a, b, None, 1e-9) or (a == b) for a, b in zip(rv, cv, strict=True)):
            return True, "empate en el corte"
    return False, f"orden o conjunto distinto: {cc} frente a {rc}"


def calificar(pregunta: dict, ref: dict, cand: dict | None, tol: float = TOL_REL) -> Calificacion:
    tipo = pregunta["tipo"]
    if cand is None or "tipo" not in cand:
        return Calificacion(False, "sin respuesta estructurada")
    if tipo == "abstencion":
        ok = cand["tipo"] == "abstencion"
        return Calificacion(ok, "" if ok else "debía abstenerse")
    if cand["tipo"] == "abstencion":
        return Calificacion(False, "falsa abstención")
    if tipo == "numero":
        ok = coinciden_numeros(ref["valor"], cand.get("valor"), pregunta.get("unidad"), tol)
        return Calificacion(ok, "" if ok else f"{cand.get('valor')} frente a {ref['valor']}")
    if tipo == "conjunto":
        ok = {str(c) for c in cand.get("claves", [])} == set(ref["claves"])
        return Calificacion(ok, "" if ok else "conjunto distinto", _jaccard(cand.get("claves", []), ref["claves"]))
    if tipo == "lista":
        ok, det = _lista_ok(ref, cand, tol)
        return Calificacion(ok, det, _jaccard(cand.get("claves", []), ref["claves"]))
    raise ValueError(f"Tipo de pregunta desconocido: {tipo}")


def wilson(aciertos: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Intervalo de confianza del 95% de Wilson para una proporción."""
    if n == 0:
        return (0.0, 0.0)
    p = aciertos / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    mitad = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centro - mitad), min(1.0, centro + mitad))


def extraer(pregunta: dict, columnas: list[str], filas: list[tuple]) -> dict:
    """Convierte el resultado de una consulta (referencia o del agente) al formato de respuesta."""
    tipo = pregunta["tipo"]
    cols = [c.lower() for c in columnas]
    if tipo == "abstencion":
        return {"tipo": "abstencion"}
    if tipo == "numero":
        if not filas:
            return {"tipo": "numero", "valor": None}
        i = cols.index("respuesta") if "respuesta" in cols else 0
        v = filas[0][i]
        return {"tipo": "numero", "valor": None if v is None else float(v)}
    i = cols.index("clave")
    claves = [str(f[i]) for f in filas]
    if tipo == "conjunto":
        return {"tipo": "conjunto", "claves": sorted(claves)}
    j = cols.index("valor")
    return {"tipo": "lista", "claves": claves, "valores": [None if f[j] is None else float(f[j]) for f in filas]}
