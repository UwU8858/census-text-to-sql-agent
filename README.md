# Census Text-to-SQL Agent

An MCP server and Claude Code plugin (package and plugin name: `pregunta-al-censo`).
**[Léelo en español](README.es.md).**

Ask questions in Spanish about Mexican open data (INEGI census 2020, CONAPO marginalization index, DENUE counts) and get
**answers, maps and cited sources, using your own Claude**. No API key, nothing to host: it is an
[MCP](https://modelcontextprotocol.io) server plus a Claude Code plugin that runs on your machine, and the AI that
reasons is the one you already use (Claude Code, Claude Desktop, any MCP client).

![A real session, condensed: question, six tool calls (one failed query, corrected), answer and map](docs/demo.gif)

<sub>Built from a real run of `claude -p --model sonnet` with this MCP server (2026-12-16, 7 turns, 11 s); the raw
event stream, with paths shortened, is in [`docs/demo-corrida-real.json`](docs/demo-corrida-real.json). The animation
only adds typing and pauses; the calls, the error and the answer are the model's. **The figures in the recording are
from v0.2.2 and are outdated:** they use the old denominator for housing percentages (see the note below). With the
corrected definition the top of that ranking is Coacalco de Berriozábal (75.7%), Cuautitlán Izcalli (74.6%) and
Metepec (73.4%); Huixquilucan is no longer first.</sub>

![Map produced by `hacer_mapa`: share of dwellings with internet by municipality](docs/mapa-internet.png)

<sub>Current output of `hacer_mapa` for the same question (corrected denominator). Legend, top five and source line
are written by the code.</sub>

Scope of v1: the State of Mexico (125 municipalities, 4,465 urban AGEBs, 136,907 blocks). Every figure the tools
return is computed by the sealed SQL tool over a local DuckDB file (~83 MB), and the source line is built by the code.
The tool descriptions tell the model to answer only with what it queried and to abstain when the data does not
exist; no server can force a model to obey, which is why the project ships a benchmark (below) instead of a promise.

> **Known issue in the tagged release (v0.2.2).** v0.2.2 divides the housing indicators (`VPH_*`: internet, mobile
> phone, electricity, ...) by all inhabited dwellings instead of the dwellings with recorded characteristics
> (`VIVPARH_CV`, INEGI's definition). Percentages come out slightly high for municipalities (Toluca, internet: 60.5%
> instead of 58.2%) and can exceed 100% for small areas. v0.2.2 also counts opticians and health-food shops as
> pharmacies. Both are fixed on `main` and will ship in the next tag (see [CHANGELOG](CHANGELOG.md)). Until then,
> the commands below install v0.2.2; to run the fixed code, replace `@v0.2.2` with `@main`.

## Use it with your own Claude

### Claude Code (plugin)

```bash
claude plugin marketplace add UwU8858/census-text-to-sql-agent
claude plugin install pregunta-al-censo
```

On Claude Code 2.1.275 or later it is one step, typed inside a session:

```text
/plugin install pregunta-al-censo --marketplace UwU8858/census-text-to-sql-agent
```

Then just ask: *"¿Qué municipios del Edomex tienen más viviendas con internet? Hazme un mapa."* The plugin adds the MCP
server (`censo`) and a short skill with the workflow.

### Any MCP client, one command

The package is **not on PyPI**: install it from this repository, pinned to a release. Needs Python 3.12 or newer.

```bash
# with uv (https://docs.astral.sh/uv/): nothing to install first
uvx --from git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2 pregunta-al-censo mcp

# with pip, inside a virtual environment
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install "git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2"
pregunta-al-censo mcp
```

Do not run `pip install pregunta-al-censo` or `uvx pregunta-al-censo`: this project has not published anything on
PyPI, so that name either fails or is somebody else's code. Claude Code without the plugin:
`claude mcp add censo -- uvx --from git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2 pregunta-al-censo mcp`.

### Claude Desktop

Add this to `claude_desktop_config.json` (Settings > Developer > Edit Config) and restart Claude Desktop:

```json
{
  "mcpServers": {
    "censo": { "command": "uvx", "args": ["--from", "git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2", "pregunta-al-censo", "mcp"] }
  }
}
```

Without uv, run `pregunta-al-censo configurar desktop` after the `pip install` above: it prints the right block for your machine
(`--escribir RUTA` merges it into the file and keeps a `.bak`).

### First run: the data

The first question triggers a one-time download of the **ready-made database** (`mx.duckdb`, about **83 MB**, a
release attachment), checked against a SHA-256 that ships with the package. It takes a minute or two and ends in your
user data folder (`platformdirs`; override with `PREGUNTA_AL_CENSO_DATOS`). If that download fails (offline, release
missing, checksum mismatch) it falls back to building the database from the official sources: about **680 MB**
(DENUE is ~610 MB and is reduced to counts), 10 to 25 minutes, and the raw files are deleted afterwards.
`pregunta-al-censo datos --desde-fuentes` forces the from-sources path. `estado_datos` shows progress;
`preparar_datos` starts it by hand. Maps are saved next to the database (`mapas/`).
A database downloaded by an older version is upgraded on first use: the `*_metricas` views are rebuilt from the
catalog of the installed code (a fingerprint stored in the file tells them apart), so a formula fix reaches data you
already have. A damaged file is reported as such and `preparar_datos` replaces it.
The database is a derived work of INEGI and CONAPO data: see [ATTRIBUTION.md](ATTRIBUTION.md) for the licenses.

### MCP tools

| Tool | What it does |
|---|---|
| `estado_datos` / `preparar_datos` | Is the local database ready? Download and build it (background, with progress). |
| `buscar_metricas` | Search the catalog of ~70 curated metrics (right denominator, Spanish synonyms); says so when a topic is not in the data (income in pesos, poverty, crime, years after 2020). |
| `buscar_lugar` | Resolve a municipality or locality name to its `cvegeo`: accents, nicknames, "municipio de ...", typos; warns about ambiguity ("Atizapán" vs "Atizapán de Zaragoza") and can narrow localities to one municipality. |
| `describir_tabla` | Columns, types and sample rows of a table or view. |
| `consultar_sql` | One read-only `SELECT` (DuckDB + spatial) through the sealed executor; returns up to 200 rows, valid JSON of bounded size (huge cells such as raw geometries are cut and flagged) and the source line. |
| `hacer_mapa` | Choropleth PNG/HTML from a query with `cvegeo` + a numeric column (one row per area); returns the file path. The legend uses the metric's name, and CONAPO's index is drawn reversed so darker always means more marginalized. |

The interactive HTML map is a local file, but **opening it contacts third parties**: it loads Leaflet, Bootstrap and
jQuery from public CDNs (`cdn.jsdelivr.net`, `cdnjs.cloudflare.com`, `code.jquery.com`, without integrity hashes)
and the basemap tiles from `tile.openstreetmap.org`. The PNG map needs no network.

The data traps, how to cite and when to abstain travel in the tool descriptions, in the server instructions and in the
`guia_censo` MCP prompt.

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
- **Safe SQL by construction**: two independent layers. Layer 1 is a `sqlglot` analysis: one `SELECT`, published
  tables only (CTE names are resolved by scope, so a CTE cannot shadow a system table), no file, network or
  configuration functions, no functions asked to fabricate giant values. Layer 2 is a sealed DuckDB engine:
  read-only file, `enable_external_access=false`, locked configuration, 2 GB engine memory limit, row limit. In the
  MCP server the engine runs in a **child process**: DuckDB only honours an interrupt between row batches, so a query
  that does not stop within 10 s plus a grace period is stopped by killing that process, and a new one starts for
  the next query. On Linux and macOS the child also exits if its memory passes 3 GB (on Windows only the time limit
  applies). Calls are serialized, so parallel tool calls cannot see each other's results. Covered by an attack
  battery, a fuzz test and concurrency tests (`tests/test_sql_seguro.py`, `tests/test_sql_robustez.py`).
  What it does not do: the source line says which tables were read, it does not certify every number a query
  computes (a model can still write a literal in its SQL).
- **Measured, not demoed**: 52 questions (20 for tuning, 32 held out), 17 with an independent second reference in
  pandas/GeoPandas, a deterministic grader that compares numbers (no LLM judge) and an oracle mode that must score 100%.

## Evaluation with your own AI

`pregunta-al-censo eval --modelo claude-cli:sonnet --conjunto ajuste --guardar` runs the benchmark through `claude -p`
(your login or plan, **no paid API calls**) with only this MCP server allowed (`--strict-mcp-config`, `--tools ""`,
`--allowedTools` limited to the seven `mcp__censo__*` tools) and a JSON-schema final answer. The grader compares
numbers; results go to `evals/resultados/` with date and model. `--falso` swaps `claude` for a fake that answers with the
reference queries (used by CI). The 32 held-out questions refuse to run without `--final`.

### Results (run once each, `claude -p --model sonnet`, 2026-12-16, database fingerprint `e1d325ec884b`)

| Set | Correct | Wilson 95% CI | Notes |
|---|---|---|---|
| **Held-out, 32 questions** (never used for tuning) | **32/32 = 100%** | 89.3% to 100% | 3/3 correct abstentions, 0 false abstentions, every query executed |
| Tuning, 20 questions | 19/20 = 95% | 76.4% to 99.1% | the miss, F02 (Toluca's neighbours), passed on a single re-run: flaky, not fixed |

These scores were measured before the `VPH_*` denominator fix and before the pharmacy reference of question E04 was
narrowed to SCIAN 464111/464112 (see CHANGELOG): 8 reference queries have changed since, and the benchmark has not
been re-run with a model.

Read these with care: one run per set, one model, and 52 questions written by the author, so the interval matters
more than the point estimate; questions outside the bank's eight categories may do worse. The "table correct" metric
(27.6% held-out, 36.8% tuning) is low because the model queries the clean `*_metricas` views while the references use
base tables: it is not an error. The "cost" printed by the harness is the list-price equivalent; runs used a Claude
subscription, not paid API credits. Reports, including raw answers: `evals/resultados/`.

## Optional: built-in API mode

If you would rather have the project call the Anthropic API itself (you pay for the tokens), install the extra:
`pip install 'pregunta-al-censo[api]'` and run `pregunta-al-censo ask "..." --modelo claude-opus-5-5`
(credentials from the environment). It uses the official SDK with adaptive thinking, prompt caching and a tool loop;
the test suite never calls the API. It is not the main path and has not been run for real.

## Command line

Needs Python 3.12 or newer and git. On recent Linux and macOS, `pip` refuses to install outside a virtual
environment ("externally-managed-environment"), so create one first:

```bash
git clone https://github.com/UwU8858/census-text-to-sql-agent && cd census-text-to-sql-agent
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pregunta-al-censo datos --entidad 15      # get the database (ready-made; add --desde-fuentes to build from the official sources); --limpiar deletes raw files
pregunta-al-censo verificar               # integrity checks
pregunta-al-censo eval --modelo ninguno   # oracle mode: runs the reference queries, must print 100%
pregunta-al-censo sql "SELECT NOM_MUN, POBTOT FROM municipio ORDER BY POBTOT DESC LIMIT 5"
pregunta-al-censo mapa "SELECT cvegeo, pct_viviendas_internet FROM municipio_metricas" --titulo "Viviendas con internet" --salida salidas/internet.png
```

`datos` is reproducible and polite with the sources: files above 200 MB are never downloaded whole (the Marco
Geoestadístico ZIP, 227 MB, is read with HTTP `Range` requests and only the 4 needed layers, ~15 MB, are extracted);
DENUE is reduced to **counts only** (no names, phones, e-mails or addresses are ever stored).

## Data sources and attribution

This project is **not affiliated with, endorsed by or sponsored by INEGI or CONAPO**. All figures shown by the tool are
the project's own calculations over their public data.

| Data | Source | Terms |
|---|---|---|
| Census 2020 (ITER, results by AGEB and block) | INEGI, *Censo de Población y Vivienda 2020* | [Términos de libre uso de la información del INEGI](https://www.inegi.org.mx/inegi/terminos.html) |
| Geometries | INEGI, *Marco Geoestadístico, Censo de Población y Vivienda 2020* | same |
| Economic units (counts only) | INEGI, *DENUE* (edition 11/2026) | same |
| Marginalization index 2020 | CONAPO, *Índices de marginación 2020* | CC BY 4.0 |

Per INEGI's terms, every tool result and map carries a line such as "Fuente: INEGI, Censo de Población y Vivienda 2020
(ITER); CONAPO, Índice de marginación 2020 (CC BY 4.0). Cálculos propios; no los hizo ni los avala el INEGI ni el
CONAPO." That line is built by the code from the tables and columns the query used (CONAPO, DENUE and the Marco
Geoestadístico are cited only when one of their columns is used), not written by the model. The data files are
**not** stored in this repository. By default the tool downloads a **ready-made database**, a derived work of these
sources that this project redistributes as a GitHub release attachment under the terms in
[ATTRIBUTION.md](ATTRIBUTION.md); `pregunta-al-censo datos --desde-fuentes` builds it instead from the official
sources on your machine.

## Layout

```
.claude-plugin/ plugin.json, marketplace.json     .mcp.json   skills/preguntar-al-censo/SKILL.md
src/pregunta_al_censo/
  servidor_mcp.py  MCP server (stdio)      guia.py  traps, citing, abstaining    rutas.py  user data folder
  datos/        download (incl. remote ZIP by ranges), cleaning, DuckDB build, integrity checks
  catalogo/     metricas.yaml (curated), variables.yaml (generated from the official dictionaries), views
  herramientas/ sealed SQL executor, place search, table description, maps (PNG/HTML)
  evaluacion/   grader, benchmark, second references (pandas), oracle runner, claude -p harness
  agente.py     optional Anthropic API agent ([api] extra)    cli.py   command line
evals/          preguntas.yaml, respuestas.json (computed), calcular_respuestas.py, resultados/
DATA.md · DESIGN.md · EVAL.md · PLAN.md   design documents (Spanish)
```

## Development

```bash
# inside the virtual environment of "Command line"
pip install -e ".[dev]" && ruff check . && ruff format --check . && pytest -q
claude plugin validate .
```

Tests that need the real database are skipped when it is missing; the MCP tests use a small synthetic database and
both an in-memory client and a real stdio session. CI runs the rest in a second job after building the data once (cached).

## License

MIT for the code (see `LICENSE`). Data keep their own licenses (see above).
