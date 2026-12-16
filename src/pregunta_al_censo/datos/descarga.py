"""Descarga reproducible de las fuentes para una entidad (por omisión, 15 = Edomex)."""

from __future__ import annotations

import csv
import hashlib
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from .zip_remoto import UA, extraer_miembros

RAIZ = Path(__file__).resolve().parents[3]
DATOS = RAIZ / "data"


def cargar_fuentes() -> dict:
    ruta = Path(__file__).resolve().parents[1] / "fuentes.yaml"
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))


def tamano_remoto(url: str) -> int:
    req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-3"})
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.status != 206:
            raise OSError(f"{url}: el servidor no devolvió 206 (devolvió {r.status})")
        if r.read(4)[:2] != b"PK" and not url.endswith((".xls", ".xlsx")):
            raise OSError(f"{url}: no parece un ZIP (el INEGI responde HTML a lo que no existe)")
        return int(r.headers["Content-Range"].split("/")[-1])


def bajar(url: str, destino: Path, maximo_mb: int = 200) -> Path:
    """Baja un archivo completo, rechazando los de más de ``maximo_mb`` MB."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    tam = tamano_remoto(url)
    if tam > maximo_mb * 1_000_000:
        raise ValueError(f"{url} pesa {tam / 1e6:.0f} MB (> {maximo_mb} MB); usa lectura por rangos")
    tmp = destino.with_suffix(destino.suffix + ".part")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        while bloque := r.read(1 << 20):
            f.write(bloque)
    if tmp.stat().st_size != tam:
        raise OSError(f"Tamaño incompleto en {url}")
    tmp.rename(destino)
    return destino


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


# ---------- DENUE: solo conteos ----------

COLUMNAS_DENUE = ("CVE_ENT", "CVE_MUN", "CVE_LOC", "CVE_AGEB", "CODIGO_ACT", "PER_OCU")


def _lineas_decodificadas(flujo):
    """Decodifica por línea: UTF-8 y, si falla, CP1252 (el DENUE mezcla ambas)."""
    for crudo in flujo:
        try:
            yield crudo.decode("utf-8")
        except UnicodeDecodeError:
            yield crudo.decode("cp1252", errors="replace")


def contar_denue_zip(ruta_zip: Path, cve_ent: str) -> tuple[Counter, dict[str, str]]:
    """Cuenta establecimientos por (mun, loc, ageb, scian, estrato) y nada más.

    Nombre, razón social, teléfono, correo, web y dirección jamás se guardan.
    """
    cuentas: Counter = Counter()
    nombres: dict[str, str] = {}
    with zipfile.ZipFile(ruta_zip) as z:
        csvs = [
            i
            for i in z.infolist()
            if i.filename.lower().endswith(".csv")
            and "diccionario" not in i.filename.lower()
            and "conjunto_de_datos" in i.filename.lower()
        ]
        for info in csvs:
            with z.open(info) as f:
                lector = csv.reader(_lineas_decodificadas(f))
                cab = [c.strip().strip("﻿").upper() for c in next(lector)]
                idx = {c: cab.index(c) for c in COLUMNAS_DENUE}
                i_nom = cab.index("NOMBRE_ACT")  # nombre de la actividad (catálogo SCIAN), no de personas
                for fila in lector:
                    if len(fila) <= max(idx.values()) or fila[idx["CVE_ENT"]].strip() != cve_ent:
                        continue
                    cuentas[tuple(fila[idx[c]].strip() for c in COLUMNAS_DENUE[1:])] += 1
                    nombres.setdefault(fila[idx["CODIGO_ACT"]].strip(), fila[i_nom].strip())
    return cuentas, nombres


def preparar_denue(cve_ent: str, fuentes: dict, temp: Path, salida: Path, procesos: int = 4) -> Path:
    """Baja cada sector, lo reduce a conteos y borra el ZIP. Escribe ``denue_conteos.csv``."""
    d = fuentes["inegi"]["denue"]
    maximo = fuentes["maximo_descarga_mb"]

    def uno(sector: str) -> tuple[Counter, dict[str, str]]:
        zip_ = temp / f"denue_{sector}.zip"
        try:
            bajar(d["url"].format(sector=sector), zip_, maximo)
            return contar_denue_zip(zip_, cve_ent)
        finally:
            zip_.unlink(missing_ok=True)

    salida.parent.mkdir(parents=True, exist_ok=True)
    total: Counter = Counter()
    nombres: dict[str, str] = {}
    with ThreadPoolExecutor(procesos) as ex:
        for c, n in ex.map(uno, d["sectores"]):
            total.update(c)
            nombres.update(n)
    with open(salida.with_name("scian.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["scian", "nombre"])
        w.writerows(sorted(nombres.items()))
    with open(salida, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["cve_mun", "cve_loc", "cve_ageb", "scian", "estrato", "n", "edicion"])
        for k in sorted(total):
            w.writerow([*k, total[k], d["edicion"]])
    return salida


# ---------- orquestador ----------


def descargar_todo(cve_ent: str = "15", datos: Path = DATOS, con_denue: bool = True, log=print) -> Path:
    f = cargar_fuentes()
    maximo = f["maximo_descarga_mb"]
    crudo = datos / "crudo"
    crudo.mkdir(parents=True, exist_ok=True)
    iter_ = f["inegi"]["iter"]["url"].format(EE=cve_ent)
    log("ITER ...")
    bajar(iter_, crudo / f"iter_{cve_ent}.zip", maximo)
    log("Censo por AGEB y manzana ...")
    bajar(f["inegi"]["ageb_manzana"]["url"].format(EE=cve_ent), crudo / f"ageb_mza_{cve_ent}.zip", maximo)
    log("CONAPO ...")
    bajar(f["conapo"]["municipio"]["url"], crudo / "IMM_2020.xlsx", maximo)
    bajar(f["conapo"]["ageb"]["url"], crudo / "IMU_2020.zip", maximo)
    log("Marco Geoestadístico (por rangos del ZIP; solo las capas útiles) ...")
    mg = f["inegi"]["marco_geoestadistico"]
    destino_mg = crudo / f"marco_{cve_ent}"
    if not (destino_mg / f"{cve_ent}mun.shp").exists():
        url = mg["url"].format(EE=cve_ent, nombre=mg["nombre_edomex"])
        pat = [f"{cve_ent}{c}.{ext}" for c in mg["capas"] for ext in ("shp", "shx", "dbf", "prj", "cpg")]
        n = extraer_miembros(url, pat, destino_mg)
        log(f"  bajados {n / 1e6:.1f} MB de un ZIP de {mg['tamano_edomex'] / 1e6:.0f} MB")
    if con_denue:
        log("DENUE (25 sectores; solo se guardan conteos) ...")
        salida = datos / "denue_conteos.csv"
        if not salida.exists():
            preparar_denue(cve_ent, f, crudo / "tmp_denue", salida)
    return datos
