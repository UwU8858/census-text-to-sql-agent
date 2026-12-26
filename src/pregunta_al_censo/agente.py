"""Agente con Claude (herramientas propias, ciclo propio). PREPARADO, NO SE EJECUTA EN LA FASE 1.

Usa el SDK oficial ``anthropic`` con el cliente sin argumentos (``Anthropic()``), que toma la credencial del
entorno. Modelo por omisión: ``claude-opus-5-5`` con pensamiento adaptativo. Las pruebas usan un cliente falso;
ninguna prueba llama a la API.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import catalogo
from .esquema import TABLAS_VISIBLES, linea_fuentes
from .herramientas.lugares import buscar_lugar, describir_tabla
from .herramientas.mapa import MapaError, hacer_mapa
from .herramientas.salida import filas_para_modelo
from .herramientas.sql_seguro import EjecutorSeguro, SQLFallo, SQLRechazado

MODELO_POR_OMISION = "claude-opus-5-5"
MAX_PASOS = 8
# USD por millón de tokens (entrada, salida, lectura de caché), de PLAN.md
PRECIOS = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}

HERRAMIENTAS = [
    {
        "name": "buscar_variable",
        "description": "Busca métricas y variables del catálogo por texto (español, sin acentos, sinónimos). Devuelve tabla/vista, fórmula y notas.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"texto": {"type": "string"}},
            "required": ["texto"],
            "additionalProperties": False,
        },
    },
    {
        "name": "buscar_lugar",
        "description": "Resuelve un nombre de municipio o localidad a su cvegeo. Avisa si hay ambigüedad.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "nombre": {"type": "string"},
                "nivel": {"type": "string", "enum": ["municipio", "localidad"]},
            },
            "required": ["nombre", "nivel"],
            "additionalProperties": False,
        },
    },
    {
        "name": "describir_tabla",
        "description": "Columnas, tipos y filas de ejemplo de una tabla o vista.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"tabla": {"type": "string"}},
            "required": ["tabla"],
            "additionalProperties": False,
        },
    },
    {
        "name": "consultar_sql",
        "description": "Ejecuta UNA consulta SELECT de solo lectura (DuckDB con spatial) y devuelve hasta 200 filas.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"sql": {"type": "string"}, "proposito": {"type": "string"}},
            "required": ["sql", "proposito"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hacer_mapa",
        "description": "Genera un mapa (PNG o HTML) de una consulta que devuelva cvegeo (5 o 13 dígitos) y un valor numérico.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "titulo": {"type": "string"},
                "formato": {"type": "string", "enum": ["png", "html"]},
            },
            "required": ["sql", "titulo", "formato"],
            "additionalProperties": False,
        },
    },
    {
        "name": "responder",
        "description": "Cierra el turno con la respuesta estructurada. Si no se puede responder con los datos, usa sin_respuesta=true y el motivo.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "texto": {"type": "string"},
                "cifras": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "etiqueta": {"type": "string"},
                            "valor": {"type": "number"},
                            "unidad": {"type": "string"},
                            "clave": {"type": "string"},
                        },
                        "required": ["etiqueta", "valor", "unidad", "clave"],
                        "additionalProperties": False,
                    },
                },
                "sql_final": {"type": "string"},
                "sin_respuesta": {"type": "boolean"},
                "motivo": {"type": "string"},
            },
            "required": ["texto", "cifras", "sql_final", "sin_respuesta", "motivo"],
            "additionalProperties": False,
        },
    },
]


def prompt_sistema() -> str:
    tablas = "\n".join(f"- {t}: {d}" for t, d in TABLAS_VISIBLES.items())
    mets = "\n".join(f"- {m['id']} ({', '.join(m['niveles'])}): {m['nombre']}" for m in catalogo.metricas())
    return (
        "Eres un analista de datos que responde preguntas en español sobre el Estado de México con datos abiertos "
        "(Censo 2020 del INEGI, índice de marginación 2020 del CONAPO, DENUE 11/2026 solo en conteos).\n\n"
        "Método: 1) busca variables y lugares con las herramientas; 2) escribe UNA consulta SQL de solo lectura (DuckDB) "
        "preferentemente sobre las vistas *_metricas; 3) verifica el resultado; 4) cierra SIEMPRE con `responder`, "
        "poniendo en `cifras` las cifras clave (con `clave` = cvegeo cuando sean lugares; vacío si no aplica). "
        "Si el dato no existe (ingreso, años posteriores a 2020, otros estados, datos de negocios concretos), usa "
        "sin_respuesta=true con el motivo; no inventes.\n\n"
        f"Tablas:\n{tablas}\n\nReglas de los datos (obligatorias):\n{catalogo.texto_reglas()}\n\nMétricas del catálogo:\n{mets}\n"
    )


@dataclass
class ResultadoAgente:
    respuesta: dict | None = None
    pasos: int = 0
    tokens_entrada: int = 0
    tokens_salida: int = 0
    tokens_cache: int = 0
    costo_usd: float = 0.0
    sql_final: str | None = None
    tablas: set[str] = field(default_factory=set)
    mapas: list[str] = field(default_factory=list)
    bitacora: list[dict] = field(default_factory=list)
    error: str | None = None


def costo(modelo: str, entrada: int, salida: int, cache: int) -> float:
    pi, po, pc = PRECIOS.get(modelo, PRECIOS[MODELO_POR_OMISION])
    return (entrada * pi + salida * po + cache * pc) / 1e6


def _ejecutar(nombre: str, args: dict, ej: EjecutorSeguro, salidas: Path, res: ResultadoAgente) -> dict:
    try:
        if nombre == "buscar_variable":
            return {"resultados": catalogo.buscar(args["texto"], 10)}
        if nombre == "buscar_lugar":
            return buscar_lugar(ej, args["nombre"], args["nivel"])
        if nombre == "describir_tabla":
            return describir_tabla(ej, args["tabla"])
        if nombre == "consultar_sql":
            r = ej.consultar(args["sql"])
            res.sql_final, res.tablas = args["sql"], r.tablas
            filas, recorte = filas_para_modelo(r.filas)  # JSON válido y de tamaño acotado
            truncado = r.truncado or recorte["filas_omitidas"] > 0 or recorte["celdas_recortadas"] > 0
            return {"columnas": r.columnas, "filas": filas, "truncado": truncado}
        if nombre == "hacer_mapa":
            ruta = salidas / f"mapa_{len(res.mapas) + 1}.{args['formato']}"
            m = hacer_mapa(ej, args["sql"], args["titulo"], ruta)
            res.mapas.append(str(m.ruta))
            return {"ruta": str(m.ruta), "poligonos": m.n_poligonos, "sin_dato": m.n_sin_dato, "aviso": m.aviso}
    except (SQLRechazado, SQLFallo, MapaError) as e:
        return {"error": str(e)}
    return {"error": f"Herramienta desconocida: {nombre}"}


def preguntar(
    pregunta: str,
    ej: EjecutorSeguro,
    cliente=None,
    modelo: str = MODELO_POR_OMISION,
    effort: str = "medium",
    salidas: Path = Path("salidas"),
    max_pasos: int = MAX_PASOS,
) -> ResultadoAgente:
    """Ciclo de herramientas. ``cliente=None`` crea ``anthropic.Anthropic()`` (credencial del entorno)."""
    if cliente is None:
        import anthropic

        cliente = anthropic.Anthropic()
    res = ResultadoAgente()
    mensajes: list[dict] = [{"role": "user", "content": pregunta}]
    sistema = [{"type": "text", "text": prompt_sistema(), "cache_control": {"type": "ephemeral"}}]
    for paso in range(max_pasos):
        resp = cliente.messages.create(
            model=modelo,
            max_tokens=8000,
            system=sistema,
            tools=HERRAMIENTAS,
            messages=mensajes,
            thinking={"type": "adaptive"},
            output_config={"effort": effort},
        )
        res.pasos = paso + 1
        u = resp.usage
        res.tokens_entrada += u.input_tokens
        res.tokens_salida += u.output_tokens
        res.tokens_cache += getattr(u, "cache_read_input_tokens", 0) or 0
        res.costo_usd = costo(modelo, res.tokens_entrada, res.tokens_salida, res.tokens_cache)
        mensajes.append({"role": "assistant", "content": resp.content})  # incluye bloques de pensamiento
        usos = [b for b in resp.content if b.type == "tool_use"]
        if not usos:
            res.error = "El modelo terminó sin llamar a `responder`"
            break
        resultados = []
        for b in usos:
            if b.name == "responder":
                res.respuesta = dict(b.input)
                res.respuesta["fuentes"] = linea_fuentes(res.tablas)  # la arma el código, no el modelo
                res.bitacora.append({"herramienta": b.name, "entrada": b.input})
                return res
            salida = _ejecutar(b.name, dict(b.input), ej, salidas, res)
            res.bitacora.append(
                {
                    "herramienta": b.name,
                    "entrada": dict(b.input),
                    "salida_resumen": json.dumps(salida, default=str)[:300],
                }
            )
            resultados.append(
                {
                    "type": "tool_result",
                    "tool_use_id": b.id,
                    "content": json.dumps(salida, ensure_ascii=False, default=str),
                }
            )
        mensajes.append({"role": "user", "content": resultados})
    else:
        res.error = f"Se alcanzó el límite de {max_pasos} pasos"
    return res


def candidato_desde_respuesta(pregunta: dict, resp: dict | None) -> dict | None:
    """Convierte la salida de `responder` al formato que califica el evaluador."""
    if resp is None:
        return None
    if resp.get("sin_respuesta"):
        return {"tipo": "abstencion"}
    cifras = resp.get("cifras") or []
    if pregunta["tipo"] == "numero":
        return {"tipo": "numero", "valor": cifras[0]["valor"] if cifras else None}
    claves = [c.get("clave") for c in cifras if c.get("clave")]
    if pregunta["tipo"] == "conjunto":
        return {"tipo": "conjunto", "claves": sorted(claves)}
    return {"tipo": "lista", "claves": claves, "valores": [c["valor"] for c in cifras if c.get("clave")]}


def agente_claude(ej: EjecutorSeguro, modelo: str = MODELO_POR_OMISION, cliente=None, effort: str = "medium"):
    """Adaptador para el corredor de evaluación (fase 2)."""

    def correr(p: dict) -> dict:
        r = preguntar(p["pregunta"], ej, cliente, modelo, effort)
        return {
            "candidato": candidato_desde_respuesta(p, r.respuesta),
            "sql": r.sql_final,
            "ejecuto": r.error is None,
            "pasos": r.pasos,
            "tokens": r.tokens_entrada + r.tokens_salida + r.tokens_cache,
            "costo_usd": r.costo_usd,
        }

    return correr
