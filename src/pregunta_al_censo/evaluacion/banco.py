"""Carga del banco, cálculo de respuestas de referencia y huella de la base."""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import duckdb
import yaml

from ..datos.descarga import DATOS
from ..herramientas.sql_seguro import EjecutorSeguro
from ..rutas import RAIZ
from .calificador import calificar, extraer

EVALS = RAIZ / "evals"
PREGUNTAS = EVALS / "preguntas.yaml"
RESPUESTAS = EVALS / "respuestas.json"
# Dónde buscar el banco: en el clon del repositorio (``evals/``) y, si el paquete se instaló con pip o uvx, en la
# copia que viaja dentro del paquete (ver ``force-include`` en pyproject.toml).
CARPETAS_DEL_BANCO = [EVALS, Path(__file__).resolve().parent / "banco_incluido"]


class BancoNoDisponible(FileNotFoundError):
    """No se encontró el banco de preguntas de evaluación."""


def ruta_del_banco(nombre: str) -> Path:
    for carpeta in CARPETAS_DEL_BANCO:
        if (carpeta / nombre).exists():
            return carpeta / nombre
    raise BancoNoDisponible(
        f"No se encontró el banco de evaluación ({nombre}). Este comando necesita el banco de preguntas: viene en "
        "el clon del repositorio (carpeta evals/) y dentro del paquete instalado."
    )


def cargar_preguntas(ruta: Path | None = None) -> list[dict]:
    ruta = ruta or ruta_del_banco("preguntas.yaml")
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))["preguntas"]


def huella_base(ruta_db: Path) -> str:
    """Huella del contenido (no del archivo, que cambia de un build a otro)."""
    import hashlib

    con = duckdb.connect(str(ruta_db), read_only=True)
    partes = []
    for t, llave in [("municipio", "cvegeo"), ("localidad", "cvegeo"), ("ageb", "cvegeo"), ("manzana", "cvegeo")]:
        n, h = con.sql(
            f"SELECT count(*), sum(hash({llave} || coalesce(POBTOT::VARCHAR, '') || coalesce(VIVPAR_HAB::VARCHAR, ''))) FROM {t}"
        ).fetchall()[0]
        partes.append(f"{t}:{n}:{h}")
    n, h = con.sql(
        "SELECT count(*), sum(hash(cvegeo_mun || scian || estrato || n::VARCHAR)) FROM denue_conteo"
    ).fetchall()[0]
    partes.append(f"denue:{n}:{h}")
    con.close()
    return hashlib.sha256("|".join(partes).encode()).hexdigest()


def _ampliar_limite(sql: str, extra: int = 10) -> str:
    return re.sub(
        r"LIMIT\s+(\d+)\s*$", lambda m: f"LIMIT {int(m.group(1)) + extra}", sql.strip().rstrip(";"), flags=re.I
    )


def respuesta_sql(ej: EjecutorSeguro, pregunta: dict) -> dict:
    r = ej.consultar(pregunta["sql"], max_filas=1000)
    resp = extraer(pregunta, r.columnas, r.filas)
    if pregunta["tipo"] == "lista":
        ext = ej.consultar(_ampliar_limite(pregunta["sql"]), max_filas=1000)
        e = extraer(pregunta, ext.columnas, ext.filas)
        resp["extendido_claves"], resp["extendido_valores"] = e["claves"], e["valores"]
    return resp


def calcular_respuestas(
    ruta_db: Path | None = None, salida: Path = RESPUESTAS, con_doble: bool = True, log=print
) -> dict:
    from . import referencias_pandas

    ruta_db = ruta_db or DATOS / "mx.duckdb"
    ej = EjecutorSeguro(ruta_db)
    preguntas = cargar_preguntas()
    respuestas, doble, problemas = {}, {}, []
    for p in preguntas:
        if p["tipo"] == "abstencion":
            respuestas[p["id"]] = {"tipo": "abstencion"}
            continue
        ref = respuesta_sql(ej, p)
        respuestas[p["id"]] = ref
        if p.get("doble") and con_doble:
            otra = referencias_pandas.calcular(p["id"])
            if otra is None:
                problemas.append(f"{p['id']}: marcada `doble` pero no hay segunda referencia")
                continue
            c = calificar(p, ref, otra)
            doble[p["id"]] = {"coincide": c.correcta, "detalle": c.detalle}
            if not c.correcta:
                problemas.append(f"{p['id']}: SQL y pandas no coinciden ({c.detalle})")
    meta = {
        "huella_base": huella_base(ruta_db),
        "duckdb": duckdb.__version__,
        "ediciones": {"denue": "11/2026", "censo": "2020", "conapo": "2020", "marco_geoestadistico": "Censo 2020"},
        "generado": dt.date.today().isoformat(),
        "n_preguntas": len(preguntas),
        "n_con_doble_calculo": len(doble),
    }
    salida.write_text(
        json.dumps({"meta": meta, "respuestas": respuestas, "doble": doble}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    ej.cerrar()
    for pr in problemas:
        log("PROBLEMA " + pr)
    return {"meta": meta, "problemas": problemas}


def cargar_respuestas(ruta: Path | None = None) -> dict:
    ruta = ruta or ruta_del_banco("respuestas.json")
    return json.loads(ruta.read_text(encoding="utf-8"))
