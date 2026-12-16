"""Corredor de la evaluación. Modo ``ninguno`` = oráculo: corre las consultas de referencia y debe dar 100%."""

from __future__ import annotations

import datetime as dt
import json
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from ..datos.descarga import DATOS
from ..herramientas.sql_seguro import EjecutorSeguro, SQLFallo, SQLRechazado, validar
from .banco import EVALS, cargar_preguntas, cargar_respuestas, huella_base
from .calificador import calificar, extraer, wilson

Agente = Callable[[dict], dict]  # pregunta -> {"candidato", "sql", "ejecuto", "pasos", "tokens", "costo_usd"}


def agente_oraculo(ej: EjecutorSeguro) -> Agente:
    """Agente determinista: ejecuta la consulta de referencia de cada pregunta con el ejecutor sellado."""

    def correr(p: dict) -> dict:
        if p["tipo"] == "abstencion":
            return {
                "candidato": {"tipo": "abstencion"},
                "sql": None,
                "ejecuto": True,
                "pasos": 0,
                "tokens": 0,
                "costo_usd": 0.0,
            }
        r = ej.consultar(p["sql"], max_filas=1000)
        return {
            "candidato": extraer(p, r.columnas, r.filas),
            "sql": p["sql"],
            "ejecuto": True,
            "pasos": 1,
            "tokens": 0,
            "costo_usd": 0.0,
        }

    return correr


def _tablas(sql: str | None) -> set[str]:
    if not sql:
        return set()
    try:
        return validar(sql)[1]
    except SQLRechazado:
        return set()


def evaluar(
    agente: Agente,
    conjunto: str = "todo",
    ruta_db: Path | None = None,
    modelo: str = "ninguno",
    final: bool = False,
    preguntas: list[dict] | None = None,
    respuestas: dict | None = None,
) -> dict:
    preguntas = preguntas if preguntas is not None else cargar_preguntas()
    respuestas = respuestas or cargar_respuestas()
    if conjunto != "todo":
        preguntas = [p for p in preguntas if p["conjunto"] == conjunto]
    resultados = []
    for p in preguntas:
        t0 = time.time()
        try:
            salida = agente(p)
        except (SQLFallo, SQLRechazado) as e:
            salida = {
                "candidato": None,
                "sql": None,
                "ejecuto": False,
                "error": str(e),
                "pasos": 0,
                "tokens": 0,
                "costo_usd": 0.0,
            }
        ref = respuestas["respuestas"][p["id"]]
        cal = calificar(p, ref, salida["candidato"])
        tablas_ref = _tablas(p.get("sql"))
        tablas_cand = _tablas(salida.get("sql"))
        resultados.append(
            {
                "id": p["id"],
                "categoria": p["categoria"],
                "conjunto": p["conjunto"],
                "tipo": p["tipo"],
                "correcta": cal.correcta,
                "detalle": cal.detalle,
                "jaccard": cal.jaccard,
                "ejecuto": salida.get("ejecuto", True),
                "tabla_correcta": (not tablas_ref) or tablas_ref <= tablas_cand,
                "abstuvo": (salida["candidato"] or {}).get("tipo") == "abstencion",
                "debia_abstenerse": p["tipo"] == "abstencion",
                "sql": salida.get("sql"),
                "candidato": salida.get("candidato"),
                "pasos": salida.get("pasos", 0),
                "tokens": salida.get("tokens", 0),
                "costo_usd": salida.get("costo_usd", 0.0),
                "segundos": round(time.time() - t0, 3),
            }
        )
    return {
        "modelo": modelo,
        "conjunto": conjunto,
        "final": final,
        "resultados": resultados,
        "metricas": metricas(resultados),
        "huella_base": huella_base(ruta_db or DATOS / "mx.duckdb")
        if (ruta_db or DATOS / "mx.duckdb").exists()
        else None,
        "huella_referencia": respuestas["meta"]["huella_base"],
        "fecha": dt.datetime.now().isoformat(timespec="seconds"),
    }


def metricas(res: list[dict]) -> dict:
    n = len(res)
    ac = sum(r["correcta"] for r in res)
    lo, hi = wilson(ac, n)
    con_resp = [r for r in res if not r["debia_abstenerse"]]
    h = [r for r in res if r["debia_abstenerse"]]
    por_cat: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in res:
        por_cat[r["categoria"]][1] += 1
        por_cat[r["categoria"]][0] += r["correcta"]
    return {
        "n": n,
        "aciertos": ac,
        "exactitud": ac / n if n else 0.0,
        "ic95": (lo, hi),
        "ejecutable": sum(r["ejecuto"] for r in con_resp) / len(con_resp) if con_resp else 1.0,
        "tabla_correcta": sum(r["tabla_correcta"] for r in con_resp) / len(con_resp) if con_resp else 1.0,
        "abstencion_correcta": f"{sum(r['abstuvo'] for r in h)}/{len(h)}",
        "falsas_abstenciones": sum(r["abstuvo"] for r in con_resp) / len(con_resp) if con_resp else 0.0,
        "costo_usd": sum(r["costo_usd"] for r in res),
        "tokens": sum(r["tokens"] for r in res),
        "segundos": sum(r["segundos"] for r in res),
        "por_categoria": {k: tuple(v) for k, v in sorted(por_cat.items())},
    }


def informe_md(ev: dict) -> str:
    m = ev["metricas"]
    detalle = ev["conjunto"] != "reservadas" or ev["final"]
    L = [
        f"# Evaluación: {ev['modelo']} ({ev['conjunto']})",
        "",
        f"Fecha: {ev['fecha']}. Huella de la base: `{(ev['huella_base'] or 'no disponible')[:12]}` "
        f"(referencia: `{ev['huella_referencia'][:12]}`).",
        "",
        f"- **Exactitud: {m['aciertos']}/{m['n']} = {m['exactitud']:.1%}** (IC 95% Wilson {m['ic95'][0]:.1%} a {m['ic95'][1]:.1%})",
        f"- Consulta ejecutable: {m['ejecutable']:.1%}; tabla correcta: {m['tabla_correcta']:.1%}",
        f"- Abstención correcta (categoría H): {m['abstencion_correcta']}; falsas abstenciones: {m['falsas_abstenciones']:.1%}",
        f"- Costo: {m['costo_usd']:.2f} USD; tokens: {m['tokens']}; tiempo: {m['segundos']:.1f} s",
        "",
        "| Categoría | Aciertos |",
        "|---|---|",
    ]
    for c, (a, n) in m["por_categoria"].items():
        L.append(f"| {c} | {a}/{n} |")
    if detalle:
        fallas = [r for r in ev["resultados"] if not r["correcta"]]
        L += ["", f"## Fallas ({len(fallas)})", ""]
        L += [f"- {r['id']}: {r['detalle']}" for r in fallas] or ["Ninguna."]
    else:
        L += ["", "_Conjunto reservado: solo puntaje agregado (el detalle se abre una sola vez con `--final`)._"]
    return "\n".join(L) + "\n"


def guardar(ev: dict, carpeta: Path = EVALS / "resultados") -> tuple[Path, Path]:
    carpeta.mkdir(parents=True, exist_ok=True)
    marca = dt.datetime.now().strftime("%Y%m%d-%H%M")
    base = carpeta / f"{marca}_{ev['modelo']}"
    md = base.with_suffix(".md")
    md.write_text(informe_md(ev), encoding="utf-8")
    jl = base.with_suffix(".jsonl")
    with open(jl, "w", encoding="utf-8") as f:
        for r in ev["resultados"]:
            if ev["conjunto"] == "reservadas" and not ev["final"]:
                r = {k: r[k] for k in ("id", "correcta")}
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return md, jl
