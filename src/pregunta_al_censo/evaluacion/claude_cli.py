"""Evaluación con la IA del propio usuario: corre cada pregunta con ``claude -p`` y el servidor MCP.

No usa la API de pago: ``claude -p`` usa la sesión/plan del usuario. El modelo solo puede usar las herramientas del
servidor MCP (``--strict-mcp-config`` + ``--tools ""`` + ``--allowedTools`` con las siete herramientas) y debe cerrar
con una salida JSON (``--json-schema``) que el calificador entiende.

Modo falso (``--falso``): en lugar de ``claude`` se usa un ejecutor que responde con la consulta de referencia del
banco, pasando por las mismas rutas de código (configuración MCP, parseo del JSON, calificación). Sirve para CI.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from ..agente import candidato_desde_respuesta
from ..herramientas.sql_seguro import EjecutorSeguro

NOMBRE_SERVIDOR = "censo"
HERRAMIENTAS_MCP = [
    "estado_datos",
    "preparar_datos",
    "buscar_metricas",
    "buscar_lugar",
    "describir_tabla",
    "consultar_sql",
    "hacer_mapa",
]
PERMITIDAS = [f"mcp__{NOMBRE_SERVIDOR}__{h}" for h in HERRAMIENTAS_MCP]

ESQUEMA_RESPUESTA = {
    "type": "object",
    "properties": {
        "texto": {"type": "string", "description": "Respuesta breve en español."},
        "cifras": {
            "type": "array",
            "description": "Cifras clave. `clave` = cvegeo cuando sean lugares; cadena vacía si no aplica.",
            "items": {
                "type": "object",
                "properties": {
                    "etiqueta": {"type": "string"},
                    "valor": {"type": "number"},
                    "unidad": {"type": "string"},
                    "clave": {"type": "string"},
                },
                "required": ["etiqueta", "valor", "unidad", "clave"],
            },
        },
        "sql_final": {"type": "string"},
        "sin_respuesta": {"type": "boolean", "description": "true si los datos no permiten responder."},
        "motivo": {"type": "string"},
    },
    "required": ["texto", "cifras", "sql_final", "sin_respuesta", "motivo"],
}

INSTRUCCION = (
    "Responde la pregunta usando SOLO las herramientas del servidor MCP «censo» (empieza por la guía de sus "
    "instrucciones). Cuando termines, entrega la respuesta final en el formato JSON pedido: pon en `cifras` las "
    "cifras clave (con `clave` = cvegeo cuando sean lugares), el SQL final en `sql_final`, y si el dato no existe "
    "usa sin_respuesta=true con el motivo, sin inventar. Si la respuesta es una lista o un conjunto de lugares "
    "(p. ej. los vecinos de un municipio), pon CADA lugar en `cifras` con su cvegeo en `clave` (y `valor` = la "
    "métrica pedida, o 0 si solo se pide el conjunto)."
)


def config_mcp(ruta_db: Path | None = None, python: str | None = None) -> dict:
    """Contenido de ``--mcp-config``: el servidor por stdio con el intérprete actual."""
    env = {}
    if ruta_db is not None:
        env["PREGUNTA_AL_CENSO_DATOS"] = str(Path(ruta_db).parent)
    return {
        "mcpServers": {
            NOMBRE_SERVIDOR: {
                "command": python or sys.executable,
                "args": ["-m", "pregunta_al_censo", "mcp"],
                "env": env,
            }
        }
    }


def comando_claude(pregunta: str, ruta_config: Path, modelo: str = "sonnet", max_turnos: int = 16) -> list[str]:
    return [
        "claude",
        "-p",
        pregunta,
        "--model",
        modelo,
        "--output-format",
        "json",
        "--mcp-config",
        str(ruta_config),
        "--strict-mcp-config",
        "--tools",
        "",  # sin herramientas propias de Claude Code (Bash, Read, ...)
        "--allowedTools",
        *PERMITIDAS,
        "--json-schema",
        json.dumps(ESQUEMA_RESPUESTA),
        "--append-system-prompt",
        INSTRUCCION,
        "--max-turns",
        str(max_turnos),
        "--disable-slash-commands",
        "--no-session-persistence",
    ]


class ClaudeNoDisponible(RuntimeError):
    pass


Ejecutor = Callable[[list[str], int], subprocess.CompletedProcess]


def ejecutor_real(cmd: list[str], tiempo_s: int) -> subprocess.CompletedProcess:
    if shutil.which(cmd[0]) is None:
        raise ClaudeNoDisponible("No se encontró `claude` en el PATH.")
    with tempfile.TemporaryDirectory(prefix="censo-eval-") as cwd:  # sin CLAUDE.md ni configuración del proyecto
        return subprocess.run(cmd, capture_output=True, text=True, timeout=tiempo_s, cwd=cwd, env=os.environ.copy())


def analizar_salida(stdout: str) -> dict:
    """Extrae la respuesta estructurada, el costo y los turnos del JSON de ``claude -p``."""
    datos = json.loads(stdout)
    if isinstance(datos, list):  # algunas versiones devuelven la lista de eventos
        datos = next((d for d in reversed(datos) if d.get("type") == "result"), {})
    resp = datos.get("structured_output")
    if resp is None and isinstance(datos.get("result"), str):
        txt = datos["result"].strip()
        ini, fin = txt.find("{"), txt.rfind("}")
        if ini >= 0 and fin > ini:
            try:
                resp = json.loads(txt[ini : fin + 1])
            except json.JSONDecodeError:
                resp = None
    uso = datos.get("usage") or {}
    tokens = sum(int(uso.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens"))
    return {
        "respuesta": resp if isinstance(resp, dict) else None,
        "turnos": int(datos.get("num_turns") or 0),
        "tokens": tokens,
        "costo_equivalente_usd": float(datos.get("total_cost_usd") or 0.0),  # equivalente de API; con plan no se cobra
        "error": datos.get("result") if datos.get("is_error") else None,
    }


def agente_claude_cli(
    ruta_db: Path,
    modelo: str = "sonnet",
    ejecutor: Ejecutor = ejecutor_real,
    tiempo_s: int = 600,
):
    """Adaptador para ``evaluar``: una llamada a ``claude -p`` por pregunta."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, prefix="censo-mcp-") as f:
        json.dump(config_mcp(ruta_db), f)
        ruta_config = Path(f.name)
    atexit.register(lambda: ruta_config.unlink(missing_ok=True))  # antes quedaba un archivo temporal por corrida

    def correr(p: dict) -> dict:
        try:
            proc = ejecutor(comando_claude(p["pregunta"], ruta_config, modelo), tiempo_s)
        except subprocess.TimeoutExpired:
            return _fallo(f"Tiempo agotado ({tiempo_s} s)")
        if proc.returncode != 0 and not proc.stdout.strip():
            raise ClaudeNoDisponible((proc.stderr or "claude -p falló sin salida")[:300])
        try:
            r = analizar_salida(proc.stdout)
        except (json.JSONDecodeError, StopIteration):
            return _fallo("Salida de claude -p no es JSON válido")
        cand = candidato_desde_respuesta(p, r["respuesta"])
        return {
            "candidato": cand,
            "sql": (r["respuesta"] or {}).get("sql_final") or None,
            "ejecuto": r["respuesta"] is not None and r["error"] is None,
            "pasos": r["turnos"],
            "tokens": r["tokens"],
            "costo_usd": r["costo_equivalente_usd"],
        }

    return correr


def _fallo(motivo: str) -> dict:
    return {
        "candidato": None,
        "sql": None,
        "ejecuto": False,
        "error": motivo,
        "pasos": 0,
        "tokens": 0,
        "costo_usd": 0.0,
    }


def ejecutor_falso(ruta_db: Path) -> Ejecutor:
    """Finge a ``claude -p``: responde con la consulta de referencia de la pregunta (pasa por el mismo parseo)."""
    from .banco import cargar_preguntas

    por_texto = {p["pregunta"]: p for p in cargar_preguntas()}
    ej = EjecutorSeguro(ruta_db)

    def correr(cmd: list[str], _t: int) -> subprocess.CompletedProcess:
        p = por_texto[cmd[cmd.index("-p") + 1]]
        if p["tipo"] == "abstencion":
            resp = {"texto": p["motivo"], "cifras": [], "sql_final": "", "sin_respuesta": True, "motivo": p["motivo"]}
        else:
            r = ej.consultar(p["sql"], max_filas=1000)
            col = {c: i for i, c in enumerate(r.columnas)}
            if p["tipo"] == "numero":
                cifras = [{"etiqueta": "respuesta", "valor": float(r.filas[0][0]), "unidad": "", "clave": ""}]
            else:
                cifras = [
                    {
                        "etiqueta": str(f[col["clave"]]),
                        "valor": float(f[col["valor"]]) if "valor" in col and f[col["valor"]] is not None else 0.0,
                        "unidad": "",
                        "clave": str(f[col["clave"]]),
                    }
                    for f in r.filas
                ]
            resp = {"texto": "ok", "cifras": cifras, "sql_final": p["sql"], "sin_respuesta": False, "motivo": ""}
        salida = {"type": "result", "is_error": False, "num_turns": 2, "total_cost_usd": 0.0, "structured_output": resp}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(salida), "")

    return correr
