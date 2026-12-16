"""Genera el diccionario de variables a partir de los diccionarios oficiales y arma las vistas limpias."""

from __future__ import annotations

import csv
import re
from pathlib import Path

import python_calamine
import yaml

AQUI = Path(__file__).resolve().parent
SALIDA_VARIABLES = AQUI / "variables.yaml"
CLAVES = {"ENTIDAD", "NOM_ENT", "MUN", "NOM_MUN", "LOC", "NOM_LOC", "AGEB", "MZA"}


def _leer_diccionario_inegi(ruta: Path) -> dict[str, dict]:
    filas = list(csv.reader(open(ruta, encoding="utf-8-sig", newline="")))
    inicio = next(i for i, f in enumerate(filas) if f and f[0].strip().startswith("Núm"))
    out: dict[str, dict] = {}
    for f in filas[inicio + 1 :]:
        if len(f) < 5 or not f[0].strip().isdigit():
            continue
        mnem = f[3].strip()
        out[mnem] = {"indicador": f[1].strip(), "descripcion": re.sub(r"\s+", " ", f[2]).strip(), "rango": f[4].strip()}
    return out


def _leer_diccionario_conapo(ruta: Path) -> dict[str, str]:
    filas = python_calamine.CalamineWorkbook.from_path(str(ruta)).get_sheet_by_name("Diccionario").to_python()
    return {str(f[0]).strip(): str(f[1]).strip() for f in filas[3:] if f and len(f) > 1 and f[0] and f[1]}


def generar_variables(csvd: Path, crudo: Path, salida: Path = SALIDA_VARIABLES) -> Path:
    iter_ = _leer_diccionario_inegi(csvd / "iter_dic.csv")
    ageb = _leer_diccionario_inegi(csvd / "ageb_dic.csv")
    marg_m = _leer_diccionario_conapo(crudo / "IMM_2020.xlsx")
    marg_a = _leer_diccionario_conapo(csvd / "IMU_2020.xls")
    variables: dict[str, dict] = {}
    for mnem, d in iter_.items():
        if mnem in CLAVES:
            continue
        niveles = ["municipio", "localidad"] + (["ageb", "manzana"] if mnem in ageb else [])
        variables[mnem] = {**d, "fuente": "INEGI, Censo 2020", "niveles": niveles}
    for mnem, d in ageb.items():
        if mnem in CLAVES or mnem in variables:
            continue
        variables[mnem] = {**d, "fuente": "INEGI, Censo 2020", "niveles": ["ageb", "manzana"]}
    alias = {"PL.5000": "PL_5000", "OSCEL": "OVSCEL"}  # el diccionario de CONAPO difiere de los nombres de las hojas
    for nivel, dic in (("municipio", marg_m), ("ageb", marg_a)):
        for mnem, desc in dic.items():
            mnem = alias.get(mnem, mnem)
            if mnem in CLAVES or mnem in ("CVE_ENT", "CVE_MUN", "CVE_AGEB", "ENT", "POB_TOT", "POB_TOTAL"):
                continue
            clave = (
                mnem if mnem not in variables or variables[mnem]["fuente"].startswith("CONAPO") else f"{mnem}__conapo"
            )
            if clave in variables:
                variables[clave]["niveles"] = sorted(set(variables[clave]["niveles"]) | {nivel})
                if nivel == "ageb":
                    variables[clave]["descripcion_ageb"] = desc
                continue
            variables[clave] = {
                "indicador": desc,
                "descripcion": desc,
                "rango": "",
                "fuente": "CONAPO, Índice de marginación 2020",
                "niveles": [nivel],
            }
    salida.write_text(
        "# Generado por `pregunta-al-censo catalogo` desde los diccionarios oficiales. No editar a mano.\n"
        + yaml.safe_dump(variables, allow_unicode=True, sort_keys=True, width=120),
        encoding="utf-8",
    )
    return salida
