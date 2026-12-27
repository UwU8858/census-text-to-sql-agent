"""Avisos de las trampas de los datos que se pueden reconocer en el propio SQL.

Las descripciones de las herramientas ya las explican, pero un modelo puede caer igual. Aquí se detectan dos, con
el SQL que se acaba de ejecutar, y se devuelve un aviso junto al resultado:

* ordenar por el índice de marginación del CONAPO (más alto = MENOS marginación);
* juntar en una suma o en un UNION tablas de niveles distintos (municipio + AGEB + localidad + manzana).

Son avisos, no rechazos: nunca cambian el resultado ni lanzan errores.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

from ..esquema import MARGINACION_INVERTIDA

NIVEL_DE_TABLA = {
    "entidad": "entidad",
    "municipio": "municipio",
    "municipio_metricas": "municipio",
    "localidad": "localidad",
    "localidad_metricas": "localidad",
    "ageb": "ageb",
    "ageb_metricas": "ageb",
    "manzana": "manzana",
    "manzana_metricas": "manzana",
}
AVISO_ORDEN_DESC = (
    "Ordenaste por el índice de marginación del CONAPO de MAYOR a menor: los primeros son los MENOS marginados "
    "(índice más alto = menos marginación). Para «los más marginados» usa ASC, o `marginacion_severidad` DESC."
)
AVISO_ORDEN_ASC = (
    "Ordenaste por el índice de marginación del CONAPO de menor a mayor: los primeros son los MÁS marginados "
    "(índice más bajo = más marginación)."
)
AVISO_NIVELES = (
    "La consulta junta tablas de niveles distintos ({niveles}). No se suman entre sí: el municipio ya contiene a sus "
    "localidades, AGEB y manzanas, y `ageb` y `manzana` solo cubren la parte urbana. Usa un solo nivel para un total."
)


def _columna_ordenada(orden: exp.Ordered, seleccion: exp.Expression | None) -> str | None:
    """Nombre de la columna por la que se ordena, si es una columna sola (resuelve posiciones y alias)."""
    e = orden.this
    proyecciones = list(seleccion.expressions) if isinstance(seleccion, exp.Select) else []
    if isinstance(e, exp.Literal) and e.is_number:
        try:
            e = proyecciones[int(e.this) - 1]
        except (ValueError, IndexError):
            return None
    elif isinstance(e, exp.Column) and not e.table:
        for p in proyecciones:
            if isinstance(p, exp.Alias) and p.alias.lower() == e.name.lower():
                e = p
                break
    if isinstance(e, exp.Alias):
        if e.alias.lower() in MARGINACION_INVERTIDA and not isinstance(e.this, exp.Column):
            return None  # una expresión propia con ese nombre: no se sabe en qué sentido va
        e = e.this
    return e.name.lower() if isinstance(e, exp.Column) else None


def _aviso_orden(arbol: exp.Expression) -> str | None:
    for orden in arbol.find_all(exp.Order):
        if not orden.expressions or isinstance(orden.parent, exp.Window):
            continue
        primero = orden.expressions[0]
        if not isinstance(primero, exp.Ordered):
            continue
        if _columna_ordenada(primero, orden.parent) in MARGINACION_INVERTIDA:
            return AVISO_ORDEN_DESC if primero.args.get("desc") else AVISO_ORDEN_ASC
    return None


def _niveles(e: exp.Expression) -> set[str]:
    return {NIVEL_DE_TABLA[t.name.lower()] for t in e.find_all(exp.Table) if t.name.lower() in NIVEL_DE_TABLA}


def _aviso_niveles(arbol: exp.Expression) -> str | None:
    """Sumas entre subconsultas o UNION cuyos lados leen niveles distintos."""
    for nodo in arbol.find_all(exp.SetOperation, exp.Add):
        lados = [_niveles(nodo.this), _niveles(nodo.expression)]
        if isinstance(nodo, exp.Add) and not (nodo.this.find(exp.Select) and nodo.expression.find(exp.Select)):
            continue
        juntos = lados[0] | lados[1]
        if all(lados) and len(juntos) > 1:
            total = _niveles(arbol)
            return AVISO_NIVELES.format(niveles=", ".join(sorted(total)))
    return None


def avisos_de_trampas(sql: str) -> list[str]:
    try:
        arbol = sqlglot.parse_one(sql, read="duckdb")
    except Exception:  # noqa: BLE001 - es solo un aviso: si no se puede analizar, no hay aviso
        return []
    if arbol is None:
        return []
    avisos = []
    for buscar in (_aviso_orden, _aviso_niveles):
        try:
            if aviso := buscar(arbol):
                avisos.append(aviso)
        except Exception:  # noqa: BLE001, S112 - ídem
            continue
    return avisos
