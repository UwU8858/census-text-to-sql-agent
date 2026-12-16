# pregunta-al-censo

Spanish-language geospatial Q&A over Mexican open data (INEGI census, CONAPO marginalization index), with a
**verified benchmark**: every reference answer is computed by a script, never typed by hand.

> **Status: phase 1 (no model).** Data pipeline, metric catalog, sealed read-only SQL executor, 52-question benchmark
> with an oracle mode (100% by construction), map generator and CLI are done and tested. The Claude agent is written
> and unit-tested against a fake client, but **it has not been run against the API yet** (phase 2).

Scope of v1: the State of Mexico (125 municipalities, 4,465 urban AGEBs, 136,907 blocks). The loader takes any state
code, so scaling to the whole country is a matter of download time.

## Why it is not "just text-to-SQL"

- **A curated semantic layer** (`catalogo/metricas.yaml`, ~60 metrics with the right denominator, synonyms in Spanish)
  and clean views (`municipio_metricas`, `ageb_metricas`, ...). The raw INEGI columns are cryptic (`VPH_INTER`, `PSINDER`).
- **Six documented data traps**, fixed in the data layer and covered by tests against the real data:
  1. the AGEB/block CSV mixes municipality, locality, AGEB and block rows (summing without filtering inflates figures);
  2. CONAPO's 2020 marginalization index runs backwards (higher = *less* marginalized);
  3. areas must be computed in an equal-area projection (EPSG:6933); the native LCC underestimates by 0.56%;
  4. `ST_Touches` finds only 3 of Toluca's 9 neighbours because of ~0.4 m² overlaps; `ST_Intersects` finds all 9;
  5. 145 urban AGEBs (488k people) only have a polygon in the rural layer;
  6. protected values (`*`) must stay `NULL`, never 0.
- **Safe SQL by construction**: two independent layers (a `sqlglot` analysis and a sealed DuckDB engine: read-only
  file, `enable_external_access=false`, locked configuration, timeout, memory and row limits), with a 45-attack test battery.
- **Measured, not demoed**: 52 questions (20 for tuning, 32 held out), 17 with an independent second reference in
  pandas/GeoPandas, a deterministic grader that compares numbers (no LLM judge) and an oracle mode that must score 100%.

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

pregunta-al-censo datos --entidad 15      # downloads the sources and builds data/mx.duckdb (~85 MB), runs integrity checks
pregunta-al-censo verificar               # integrity checks again
pregunta-al-censo eval --modelo ninguno   # oracle mode: runs the reference queries, must print 100%
pregunta-al-censo ask "¿Cuántos habitantes tenía Ecatepec en el censo 2020?"   # no-model mode: answers bank questions only
pregunta-al-censo sql "SELECT NOM_MUN, POBTOT FROM municipio ORDER BY POBTOT DESC LIMIT 5"
pregunta-al-censo mapa "SELECT cvegeo, pct_viviendas_internet FROM municipio_metricas" --titulo "Viviendas con internet" --salida salidas/internet.png
```

`datos` is reproducible and polite with the sources: files above 200 MB are never downloaded whole (the Marco
Geoestadístico ZIP, 227 MB, is read with HTTP `Range` requests and only the 4 needed layers, ~15 MB, are extracted);
DENUE is reduced to **counts only** (no names, phones, e-mails or addresses are ever stored).

### Claude mode (phase 2, not run yet)

`pregunta-al-censo ask "..." --modelo claude-opus-5-5` uses the official `anthropic` SDK with `Anthropic()` (credentials
from the environment), adaptive thinking, prompt caching, six strict tools and an own tool loop with a step limit and
cost accounting. The test-suite never calls the API.

## Data sources and attribution

This project is **not affiliated with, endorsed by or sponsored by INEGI or CONAPO**. All figures shown by the tool are
the project's own calculations over their public data.

| Data | Source | Terms |
|---|---|---|
| Census 2020 (ITER, results by AGEB and block) | INEGI, *Censo de Población y Vivienda 2020* | [Términos de libre uso de la información del INEGI](https://www.inegi.org.mx/inegi/terminos.html) |
| Geometries | INEGI, *Marco Geoestadístico, Censo de Población y Vivienda 2020* | same |
| Economic units (counts only) | INEGI, *DENUE* (edition 11/2026) | same |
| Marginalization index 2020 | CONAPO, *Índices de marginación 2020* | CC BY 4.0 |

Per INEGI's terms, every answer and map carries a line such as "Fuente: INEGI, Censo de Población y Vivienda 2020 (ITER);
CONAPO, Índice de marginación 2020. Cálculos propios; no los hizo ni los avala el INEGI ni el CONAPO." That line is built
by the code from the tables used, not written by the model. The data files themselves are **not** redistributed in this
repository (`data/` is git-ignored); the pipeline downloads them from the official sources.

## Layout

```
src/pregunta_al_censo/
  datos/        download (incl. remote ZIP by ranges), cleaning, DuckDB build, integrity checks
  catalogo/     metricas.yaml (curated), variables.yaml (generated from the official dictionaries), views
  herramientas/ sealed SQL executor, place search, table description, maps (PNG/HTML)
  evaluacion/   grader, benchmark, second references (pandas), oracle runner
  agente.py     Claude agent (prepared)    cli.py   command line
evals/          preguntas.yaml, respuestas.json (computed), calcular_respuestas.py
DATA.md · DESIGN.md · EVAL.md · PLAN.md   design documents (Spanish)
```

## Development

```bash
ruff check . && pytest -q
```

Tests that need the real database are skipped when `data/mx.duckdb` is missing. The CI runs them in a second job after
building the data once (cached).

## License

MIT for the code (see `LICENSE`). Data keep their own licenses (see above).
