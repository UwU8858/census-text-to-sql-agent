"""Catálogo de métricas y variables, en español."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import yaml

AQUI = Path(__file__).resolve().parent

# Categorías del DENUE que se exponen como métricas por zona (prefijos SCIAN).
DENUE_CATEGORIAS = {
    "consultorios_medicos": (
        "6211",
        "Consultorios médicos del sector privado (SCIAN 6211)",
        ["consultorios", "doctores", "médicos"],
    ),
    "farmacias": ("4641", "Farmacias y comercio de productos farmacéuticos (SCIAN 4641)", ["farmacia", "boticas"]),
    "escuelas_basicas": (
        "6111",
        "Escuelas de educación básica y media superior (SCIAN 6111)",
        ["escuelas", "primarias", "secundarias"],
    ),
    "hospitales": ("622", "Hospitales (SCIAN 622)", ["hospital", "clínicas"]),
    "restaurantes": (
        "7225",
        "Restaurantes y servicios de preparación de alimentos (SCIAN 7225)",
        ["restaurantes", "fondas", "comida"],
    ),
    "tiendas_abarrotes": (
        "4611",
        "Abarrotes, alimentos y bebidas (SCIAN 4611)",
        ["tienditas", "abarrotes", "misceláneas"],
    ),
}
NIVELES = ("municipio", "localidad", "ageb", "manzana")


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    t = re.sub(r"[^a-z0-9ñ ]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn"))
    return re.sub(r"\s+", " ", t).strip()


@lru_cache(maxsize=1)
def cargar_metricas() -> dict:
    return yaml.safe_load((AQUI / "metricas.yaml").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def cargar_variables() -> dict:
    ruta = AQUI / "variables.yaml"
    if not ruta.exists():
        return {}
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def metricas() -> list[dict]:
    base = list(cargar_metricas()["metricas"])
    for k, (_prefijo, desc, sin) in DENUE_CATEGORIAS.items():
        base.append(
            {
                "id": k,
                "nombre": f"Establecimientos: {desc}",
                "sinonimos": sin,
                "niveles": ["municipio", "ageb"],
                "unidad": "establecimientos",
                "formula": k,
                "nota": "DENUE 11/2026, conteo por zona.",
                "fuente_tabla": "denue_conteo",
            }
        )
        base.append(
            {
                "id": f"{k}_por_10k",
                "nombre": f"{desc}: por cada 10 mil habitantes",
                "sinonimos": sin,
                "niveles": ["municipio", "ageb"],
                "unidad": "por 10 mil hab.",
                "formula": f"10000.0 * {k} / NULLIF(POBTOT, 0)",
                "fuente_tabla": "denue_conteo",
            }
        )
    return base


def reglas() -> list[dict]:
    return cargar_metricas()["reglas"]


def texto_reglas() -> str:
    return "\n".join(f"- {r['texto']}" for r in reglas())


def vista_nombre(nivel: str) -> str:
    return f"{nivel}_metricas"


def crear_vistas(con) -> list[str]:
    """Crea las vistas limpias ``{nivel}_metricas`` con una columna por métrica (id de métrica)."""
    tablas = {r[0] for r in con.sql("SHOW TABLES").fetchall()}
    creadas = []
    for nivel in NIVELES:
        if nivel not in tablas:
            continue
        cols = {r[0] for r in con.sql(f"DESCRIBE {nivel}").fetchall()}
        nombre = {"municipio": "NOM_MUN", "localidad": "NOM_LOC", "ageb": None, "manzana": None}[nivel]
        sel = ["t.cvegeo"] + ([f"t.{nombre} AS nombre"] if nombre else [])
        usa_denue = "denue_conteo" in tablas and nivel in ("municipio", "ageb")
        for m in metricas():
            if nivel not in m["niveles"]:
                continue
            if m.get("fuente_tabla") == "denue_conteo" and not usa_denue:
                continue
            if m["id"] in DENUE_CATEGORIAS:
                sel.append(f"coalesce(d.{m['id']}, 0) AS {m['id']}")
            elif m["id"].endswith("_por_10k") and m["id"][:-8] in DENUE_CATEGORIAS:
                sel.append(f"10000.0 * coalesce(d.{m['id'][:-8]}, 0) / NULLIF(t.POBTOT, 0) AS {m['id']}")
            else:
                if any(c in m["formula"] for c in ("IM_2020",)) and "IM_2020" not in cols:
                    continue
                sel.append(f"{_calificar(m['formula'], cols)} AS {m['id']}")
        join = ""
        if usa_denue:
            llave = "cvegeo_mun" if nivel == "municipio" else "cvegeo_ageb"
            aggs = ", ".join(
                f"sum(n) FILTER (WHERE scian LIKE '{p}%') AS {k}" for k, (p, _, _) in DENUE_CATEGORIAS.items()
            )
            join = f"LEFT JOIN (SELECT {llave} AS k, {aggs} FROM denue_conteo GROUP BY 1) d ON d.k = t.cvegeo"
        con.sql(f"CREATE OR REPLACE VIEW {vista_nombre(nivel)} AS SELECT {', '.join(sel)} FROM {nivel} t {join}")
        creadas.append(vista_nombre(nivel))
    return creadas


def _calificar(formula: str, cols: set[str]) -> str:
    """Antepone ``t.`` a los nombres de columna para evitar choques con la tabla de DENUE."""

    def sub(m):
        w = m.group(0)
        return f"t.{w}" if w in cols else w

    return re.sub(r"\b[A-Za-z_][A-Za-z_0-9]*\b", sub, formula)


def buscar(texto: str, n: int = 10) -> list[dict]:
    """Busca métricas y variables por texto sin acentos y por sinónimos."""
    palabras = [p for p in normalizar(texto).split() if len(p) > 2]
    if not palabras:
        return []
    candidatos = []
    for m in metricas():
        hay = normalizar(" ".join([m["id"].replace("_", " "), m["nombre"], *m.get("sinonimos", [])]))
        pts = sum(3 if p in hay.split() else (1 if p in hay else 0) for p in palabras)
        if pts:
            candidatos.append((pts + 1, {"tipo": "metrica", **{k: v for k, v in m.items() if k != "fuente_tabla"}}))
    for mnem, v in cargar_variables().items():
        hay = normalizar(f"{mnem} {v['indicador']}")
        pts = sum(2 if p in hay.split() else (1 if p in hay else 0) for p in palabras)
        if pts:
            candidatos.append(
                (
                    pts,
                    {
                        "tipo": "variable",
                        "id": mnem,
                        "nombre": v["indicador"],
                        "descripcion": v["descripcion"][:300],
                        "niveles": v["niveles"],
                        "fuente": v["fuente"],
                    },
                )
            )
    candidatos.sort(key=lambda x: -x[0])
    return [c for _, c in candidatos[:n]]
