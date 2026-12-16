"""Dónde viven los datos del usuario.

Orden: variable de entorno ``PREGUNTA_AL_CENSO_DATOS``; si se corre desde un clon del repositorio, ``data/`` del
clon; en cualquier otro caso (``uvx``, ``pip install``) la carpeta de datos del usuario (``platformdirs``).
"""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_data_dir

APP = "pregunta-al-censo"
RAIZ = Path(__file__).resolve().parents[2]


def carpeta_datos() -> Path:
    env = os.environ.get("PREGUNTA_AL_CENSO_DATOS")
    if env:
        return Path(env).expanduser()
    if (RAIZ / "pyproject.toml").exists() and (RAIZ / "evals" / "preguntas.yaml").exists():
        return RAIZ / "data"  # clon del repositorio (desarrollo)
    return Path(user_data_dir(APP))


def ruta_db() -> Path:
    return carpeta_datos() / "mx.duckdb"


def carpeta_mapas() -> Path:
    return carpeta_datos() / "mapas"
