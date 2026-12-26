# DESIGN.md: arquitectura del agente

> **Nota (dic-2026).** Este es el documento de diseño original (fase 0). El camino principal terminó siendo un
> servidor MCP que usa la IA del usuario (`servidor_mcp.py`), no un agente propio: la herramienta `responder` existe
> solo en el agente opcional de API (`agente.py`). El ejecutor sellado hoy corre en un proceso aparte que se puede
> matar (`EjecutorAislado`). El estado real está en el [README](README.md).

## Idea en una frase

El usuario pregunta en español. El agente:

1. busca en un **catálogo curado** qué tablas y métricas sirven;
2. escribe **una consulta SQL de solo lectura** sobre DuckDB con la extensión spatial;
3. la ejecuta en un entorno sellado;
4. responde con cifras, la consulta usada, las fuentes y un mapa.

Un banco de preguntas con respuestas calculadas por script mide cuánto acierta.

```
pregunta ─► agente (Claude, tool use) ─► herramientas ─► DuckDB (solo lectura, sin red ni archivos)
                 ▲                            │
                 └──── resultados JSON ◄──────┘
respuesta = texto + tabla + SQL + mapa (PNG/HTML) + "Fuente: INEGI…; CONAPO…" (puesta por código)
```

## 1. Carga de datos (`ingest/`)

Es un pipeline reproducible: `pregunta-al-censo datos --entidad 15` hace todo, sin pasos a mano.

1. **Descarga.** Lee las URLs de `DATA.md`, que también están en un `fuentes.yaml` versionado con la URL, el tamaño esperado y el SHA-256.
   - Del Marco Geoestadístico extrae **solo** las capas necesarias con peticiones HTTP `Range`, sin bajar el ZIP de 227 MB.
   - Lo hace un módulo pequeño que lee el directorio central del ZIP. Se probó: bajó 7.4 MB.
2. **Limpieza:**
   - Lee los CSV con `all_varchar=true, quote='"'`. Sin `quote` explícito, el detector de DuckDB falla en Edomex porque hay nombres de localidad con comas.
   - Convierte a número con `TRY_CAST`: `*` y `N/D` quedan en `NULL`.
   - Separa los niveles mezclados (total de municipio, localidad, AGEB y manzana; ver `DATA.md`).
   - Del DENUE quita nombres, razón social, teléfono, correo, web y dirección, y agrega a conteos.
   - Decodifica el DENUE con UTF-8 y, si falla, CP1252, línea por línea.
3. **Carga a DuckDB.** Archivo `data/mx.duckdb`, fuera de git:
   - geometrías en su CRS original (EPSG:6372) con índice R-tree;
   - una columna `geom_wgs84` (EPSG:4326) para los mapas web.
4. **Pruebas de integridad**, que se corren al terminar la carga:
   - la suma de AGEB más lo rural cuadra con el total municipal;
   - el 100% de las AGEB del censo tiene polígono, en la capa urbana o la rural;
   - el área total coincide con la oficial con menos de 0.1% de error, usando EPSG:6933;
   - el número de municipios es 125.

### Esquema (tablas visibles para el agente)

| Tabla | Grano | Clave | Fuente |
|---|---|---|---|
| `municipio` | 1 fila por municipio: censo + marginación + geometría | `cvegeo` (5) | ITER + IMM + MG |
| `localidad` | localidad (urbana y rural) | `cvegeo` (9) | ITER |
| `ageb` | AGEB urbana: censo + marginación urbana + geometría | `cvegeo` (13) | Censo AGEB + IMU + MG (`15a` ∪ `15ar`) |
| `manzana` | manzana urbana (sin geometría en v1) | `cvegeo` (16) | Censo AGEB/manzana |
| `denue_conteo` | (AGEB, SCIAN 6 dígitos, estrato) → número de establecimientos | `cvegeo_ageb, scian, estrato` | DENUE |
| `scian` | catálogo de actividades económicas | `scian` | DENUE |

Las tablas tienen nombres en español y claves `cvegeo` homogéneas. Las columnas del censo conservan el nombre del INEGI (`POB65_MAS`, `VPH_INTER`…), para que quien conozca el censo las reconozca y para poder citar el diccionario oficial.

## 2. Cómo "ve" el agente el esquema: el catálogo

Los nombres del INEGI son crípticos: `VPH_INTER`, `P3YM_HLI`, `PSINDER`, `GRAPROES`. Por eso el agente **no** recibe las 286 columnas, sino un **catálogo** en YAML, versionado y revisado a mano una vez.

El catálogo se construye en dos pasos:

1. **Automático.** Un script lee los `diccionario_datos_*.csv` oficiales (mnemónico, indicador, descripción y rango) y genera una entrada por variable, en español y con la descripción del INEGI.
2. **Curado.** Unas 40 a 60 **métricas** de uso frecuente, con su fórmula, su denominador correcto y sinónimos. Ejemplo:

```yaml
- id: pct_viviendas_internet
  nombre: "Porcentaje de viviendas particulares habitadas con internet"
  sinonimos: ["viviendas con internet", "hogares conectados", "acceso a internet en casa"]
  formula: "100.0 * VPH_INTER / NULLIF(VIVPARH_CV, 0)"
  niveles: [municipio, localidad, ageb, manzana]
  unidad: "%"
  nota: "Denominador: VIVPARH_CV (viviendas particulares habitadas con características). Valores protegidos (*) son NULL."
- id: marginacion_municipal
  formula: "IM_2020"
  orden_mas_marginado: "ASC"      # DP2 2020: más alto = MENOS marginación
```

**Cómo lo usa el agente:**

- El prompt del sistema lleva solo la **lista corta** de tablas y métricas: ~3k tokens, que se guardan en caché.
- El detalle de cada variable se pide con la herramienta `buscar_variable`, que busca por texto sin acentos y por sinónimos.

Esto es lo que más sube la exactitud: el modelo no tiene que adivinar que «adultos mayores» es `POB65_MAS` ni que el índice de CONAPO va al revés.

## 3. Herramientas del agente

Son pocas, con esquema estricto (`strict: true`) y salidas en JSON pequeño.

| Herramienta | Entrada | Qué hace |
|---|---|---|
| `buscar_variable` | texto | Devuelve hasta 10 variables o métricas del catálogo, con tabla, fórmula y nota |
| `buscar_lugar` | nombre, nivel | Resuelve «Toluca», «Neza» o «Ecatepec» a `cvegeo`. Tolera acentos y alias, y avisa si hay ambigüedad (por ejemplo, localidad Toluca de Lerdo frente a municipio Toluca) |
| `describir_tabla` | tabla | Columnas, tipos y 3 filas de ejemplo |
| `consultar_sql` | sql, propósito | Ejecuta **una** consulta de solo lectura (sección 4) y devuelve hasta 200 filas, con aviso si se truncó |
| `hacer_mapa` | sql (debe devolver `cvegeo` + valor), título, tipo | Genera el mapa (sección 5) y devuelve la ruta del archivo |
| `responder` | texto, cifras clave (lista de `{etiqueta, valor, unidad}`), sql_final, o bien `sin_respuesta` con el motivo | Cierra el turno con una respuesta **estructurada**. La CLI la muestra bonita y la evaluación la califica sin interpretar texto libre |

No hay herramientas de red ni de archivos. El agente no puede leer nada fuera de la base.

## 4. Cómo se garantiza que el SQL sea solo de lectura

Hay dos capas independientes. Cualquiera de las dos basta sola, y las dos se prueban.

**Capa 1: análisis antes de ejecutar** (con `sqlglot` y el dialecto `duckdb`):

- exactamente **una** sentencia, de tipo `SELECT` o `WITH … SELECT`;
- se rechazan:
  - `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `ALTER`, `COPY`, `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`, `CALL`, `EXPORT`;
  - las funciones que leen archivos o la red: `read_*`, `st_read`, `glob`, `*_scan`, `query_table`;
- solo se permiten tablas del esquema publicado;
- si no trae `LIMIT`, se envuelve como `SELECT * FROM (…) LIMIT 1000`.

**Capa 2: el motor sellado.** Comprobado el 16-dic con DuckDB 2.0.1:

```python
con = duckdb.connect("data/mx.duckdb", read_only=True)
con.sql("LOAD spatial")  # antes de cerrar el acceso externo
con.sql("SET geometry_always_xy = true")  # orden lon/lat explícito en ST_Transform
con.sql("SET enable_external_access = false")  # sin archivos ni red
con.sql("SET lock_configuration = true")  # al final: después nadie puede cambiar nada
```

El orden importa: cualquier `SET` posterior a `lock_configuration` falla (comprobado).

Resultados de la prueba:

| Intento | Resultado |
|---|---|
| `read_csv('/etc/passwd')` | `PermissionException` |
| `CREATE TABLE` | rechazado (base `read_only`) |
| `SET enable_external_access=true` | rechazado (configuración bloqueada) |
| `INSTALL httpfs` | `PermissionException` |
| `COPY … TO` | `PermissionException` |
| `getenv()` | no existe |

Las funciones espaciales (`ST_Area`, `ST_Transform`, `ST_Touches`…) siguen funcionando.

**Límites de recursos:**

- tiempo máximo de 10 s por consulta: un `threading.Timer` llama a `con.interrupt()` (probado: corta en 0.5 s);
- `memory_limit='2GB'` y `threads=2`;
- respuesta máxima de 200 filas hacia el modelo.

**Pruebas.** Una batería de unas 30 consultas maliciosas (`tests/test_sql_seguro.py`) debe dar 100% de bloqueos en las dos capas por separado.

## 5. Mapas

Las consultas de mapa devuelven `cvegeo` y un valor. El código une ese resultado con la geometría y dibuja:

- **PNG estático.** Coropleta con GeoPandas y Matplotlib, en clases por cuantiles (5 por omisión). Lleva título, leyenda, unidad, fuente y fecha, y la AGEB o el municipio resaltado si la pregunta lo pide. Sirve para la CLI, el README y la evaluación (se guarda como evidencia).
- **HTML interactivo** (opcional). Folium o MapLibre con las geometrías en EPSG:4326 simplificadas (`ST_SimplifyPreserveTopology`, unos 20 m), para que el archivo pese menos de 3 MB por municipio.
- **Reglas fijas en código, no a cargo del modelo:**
  - las áreas se calculan en EPSG:6933;
  - `NULL` («dato protegido») se dibuja en gris con su propia entrada en la leyenda;
  - nunca se mapea un conteo absoluto sin avisar; se sugiere la tasa.

## 6. Interfaz

1. **CLI** (la primera):
   - `pregunta-al-censo ask "¿…?"` imprime la respuesta, la tabla y el SQL, y guarda el mapa en `salidas/`;
   - `pregunta-al-censo chat` abre el modo conversación;
   - `pregunta-al-censo eval` corre la evaluación (ver `EVAL.md`).
2. **Servidor MCP** (recomendado como segunda interfaz). Expone las mismas herramientas para Claude Desktop o Claude Code. Cuesta poco: las herramientas ya existen. Además lo distingue en el portafolio, porque cualquiera lo usa con su propio Claude **sin poner una API key en el proyecto**.
3. **Página web sencilla** (opcional, al final). Streamlit con una **galería de respuestas pregrabadas** (pregunta, respuesta y mapa), que se puede publicar sin costo de API. Las preguntas en vivo solo funcionan en local con la llave de cada quien.

## 7. Modelo

**Por omisión: Claude vía la API de Anthropic** (Messages API con herramientas propias), modelo `claude-opus-5-5`:

- pensamiento adaptativo (`thinking: {type: "adaptive"}`);
- `effort` explícito: `medium` para las preguntas y `high` para la evaluación final;
- caché del prompt del sistema y de las herramientas;
- `tool_choice: auto` con herramientas `strict`.

El SDK de Python ofrece un *Tool Runner* (`client.beta.messages.tool_runner` con `@beta_tool`) que hace el ciclo de herramientas solo. Se prefiere un **ciclo propio** por cuatro razones:

- registrar cada llamada para la evaluación;
- contar tokens y costo por pregunta;
- cortar a los N pasos;
- validar el SQL antes de ejecutarlo.

**Se puede cambiar el modelo por parámetro** (`--modelo claude-sonnet-5-5`, `claude-haiku-5-5`). Así la evaluación compara costo contra exactitud, que es una tabla muy útil para el README.

**Se descartó Managed Agents (agentes hospedados por Anthropic):**

- las herramientas leen una base DuckDB **local**;
- la evaluación debe ser reproducible en la máquina de quien clone el repo;
- se cobra tiempo de sesión además de los tokens.

**Modo sin modelo (`--modelo ninguno`)**, que es obligatorio. Un «agente» determinista ejecuta la **consulta de referencia** guardada para cada pregunta. Sirve para:

- probar el pipeline completo (herramientas, validador, mapas y calificador) en CI **sin API key ni costo**;
- tener una cota superior (100% si todo funciona);
- grabar y reproducir respuestas del modelo (`--repetir corrida.jsonl`), para recalificar sin volver a llamar a la API.

## 8. Estructura del repo

```
pregunta-al-censo/
├── src/pregunta_al_censo/
│   ├── datos/        # descarga (incluye ZIP remoto por rangos), limpieza, carga, pruebas de integridad
│   ├── catalogo/     # catalogo.yaml + generador desde diccionarios del INEGI
│   ├── herramientas/ # buscar_variable, buscar_lugar, consultar_sql (validador), hacer_mapa
│   ├── agente.py     # ciclo con Claude + modo sin modelo
│   ├── cli.py
│   └── mcp_server.py
├── evals/            # preguntas.yaml, referencias.sql, calcular_respuestas.py, correr.py, resultados/
├── tests/
├── fuentes.yaml
└── DATA.md · DESIGN.md · EVAL.md · PLAN.md
```

**Herramientas:**

- `uv` para dependencias;
- `pytest`;
- `ruff`;
- GitHub Actions con el modo sin modelo;
- Python 3.12 o superior.

**Dependencias:**

- `duckdb`;
- `sqlglot`;
- `geopandas`;
- `matplotlib`;
- `folium` (opcional);
- `anthropic`;
- `mcp`;
- `pyyaml`;
- `openpyxl`;
- `python-calamine`, para el XLS antiguo de CONAPO.
