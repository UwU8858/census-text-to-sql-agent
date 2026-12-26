# PLAN.md: fases, tiempo, costo y riesgos

> **Nota (dic-2026).** Este es el plan original (fase 0). La corrida con Claude ya se hizo, pero con `claude -p` y
> el servidor MCP en vez de la API de pago: 19/20 en ajuste y 32/32 en reservadas (ver README). No se hicieron las
> «10 preguntas nuevas tras congelar», la comparación entre modelos ni el commit de congelamiento con su hash.

## Fases para construir

Cada fase termina con algo que funciona y con pruebas en verde.

| Fase | Entregable | Termina cuando… | Horas |
|---|---|---|---|
| **0. Investigación y diseño** (esta) | `DATA.md`, `DESIGN.md`, `EVAL.md`, `PLAN.md`; prototipo desechable que validó URLs, esquema y las 10 consultas | el autor aprueba las decisiones de abajo | hecha |
| **1. Datos** | `pregunta-al-censo datos --entidad 15`:<br>- descarga (con extracción por rangos del ZIP del Marco Geoestadístico)<br>- limpieza y base `mx.duckdb`<br>- pruebas de integridad | La base se reconstruye desde cero con un comando y pasan las 5 pruebas de integridad | 10–14 |
| **2. Catálogo y herramientas** | `catalogo.yaml` (generado y curado, unas 50 métricas); `buscar_variable`, `buscar_lugar`, `describir_tabla`, `consultar_sql` sellado, `responder` | 100% de bloqueos en la batería de SQL malicioso; pruebas unitarias | 10–12 |
| **3. Banco de evaluación** | Las 52 preguntas con referencias, doble cálculo, `calcular_respuestas.py`, calificador con pruebas; **commit que congela las reservadas** | `pregunta-al-censo eval --modelo ninguno` da 100% | 10–14 |
| **4. Agente** | Ciclo con Claude (con caché, conteo de costo y límite de pasos), CLI `ask`/`chat`, primera corrida sobre el conjunto de ajuste | Corrida completa con informe de costo | 6–8 |
| **5. Ajuste** | Iteraciones de prompt, catálogo y herramientas sobre las 20 de ajuste; luego la corrida final sobre las reservadas y las 10 nuevas | Exactitud reservada ≥ 80% o un informe honesto de por qué no | 6–10 |
| **6. Mapas e interfaces** | PNG y HTML de mapas, servidor MCP y galería en Streamlit con respuestas pregrabadas | Funciona en Claude Desktop; la galería abre sin API key | 8–10 |
| **7. Publicación** | README (en español con resumen en inglés), GIF de demo, tabla de resultados por modelo, licencia, CI con el modo sin modelo | Un clon limpio corre `uv sync && pytest` en verde | 4–6 |

**Total: unas 55 a 75 horas.**

- A 10 horas por semana (tardes y fines de semana), son **6 a 8 semanas**.
- Con 15 horas por semana, **4 a 5 semanas**.
- Las fases 1 y 2 se pueden hacer en paralelo con la escritura del banco (fase 3); lo que no se puede adelantar es el congelamiento de las reservadas.

## Costo de API estimado (USD)

**Precios.** Son las tarifas de la API de Anthropic que publica el SDK, consultadas el 16-dic-2026, en USD por millón de tokens:

| Modelo | Entrada | Salida | Lectura de caché |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`) | 4 | 20 | 0.20 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | 2 | 10 | 0.10 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | 0.10 | 0.50 | — |

**Supuestos por pregunta:**

- 4 llamadas al modelo;
- prefijo fijo de unos 6k tokens (prompt, herramientas y lista del catálogo), leído de caché;
- unos 3k tokens de entrada nueva por llamada;
- unas 1k de salida (incluido el razonamiento, con effort `medium`).

| Modelo | USD por pregunta | 1 corrida de 52 | 3 repeticiones de 62 (52 + 10 nuevas) |
|---|---|---|---|
| Opus 5.5 | ≈ 0.13 | ≈ 7 | ≈ 25 |
| Sonnet 5.5 | ≈ 0.07 | ≈ 3.5 | ≈ 12 |
| Haiku 5.5 | ≈ 0.004 | ≈ 0.2 | ≈ 1 |

**Presupuesto del proyecto:**

- unas 15 iteraciones de ajuste sobre las 20 preguntas con Sonnet: ≈ 20 USD;
- corrida final comparando los tres modelos con 3 repeticiones: ≈ 38 USD;
- **Total: unos 60 USD.** En el peor caso, con el doble de pasos y de razonamiento, unos 120 USD.

**Recomendaciones de gasto:**

- poner un **límite de gasto mensual de 50 USD** en la consola de Anthropic;
- medir el costo real con `usage` después de las primeras 5 preguntas y corregir esta tabla;
- el modo sin modelo y `--recalificar` no gastan nada; con ellos se hace todo el trabajo de herramientas y calificador.

## Riesgos y cómo se mitigan

| Riesgo | Prob. | Mitigación |
|---|---|---|
| Las URLs del INEGI cambian, o su servidor "miente": `HEAD` siempre da 200, y los patrones por entidad del DENUE ya desaparecieron | Alta | `fuentes.yaml` con tamaño y SHA-256; verificación por `Range` y firma del ZIP; caché local; aviso claro si un archivo cambió |
| Servicios inestables: `wscatgeo` caído y datos.gob.mx da 403 a clientes automáticos | Alta | No depender de ellos. Las fuentes principales son las descargas directas, probadas el 16-dic |
| Errores en las respuestas de referencia: niveles mezclados, índice invertido, `ST_Touches`, área en LCC | Media | Doble cálculo, pruebas de integridad y reglas en el catálogo; las 6 trampas ya documentadas en `EVAL.md` |
| Sobreajuste al banco o fuga de las reservadas | Media | Reservadas congeladas antes de ajustar, puntaje solo agregado, 10 preguntas nuevas tras congelar y cadena canario |
| Codificaciones (DENUE mixto UTF-8/CP1252, DBF en ISO-8859-1) | Alta | Decodificación por línea con respaldo; pruebas con nombres acentuados |
| SQL malicioso o costoso | Baja | Dos capas (análisis con `sqlglot` y motor sellado `read_only` + `enable_external_access=false` + `lock_configuration`), límite de tiempo y de memoria |
| Datos de empresas o personas | Baja | Del DENUE solo se cargan conteos; nada de nombres, teléfonos ni direcciones; la regla está en `DATA.md` |
| Licencia o atribución: dar a entender que el INEGI avala el proyecto | Baja | El nombre no lleva «INEGI»; fuentes puestas por código; aviso de «cálculos propios» |
| DuckDB 2.0 cambia la API (por ejemplo, `fetchone()` en relaciones ya no existe) | Media | Versión fijada en `uv.lock`; pruebas en CI |
| Costo de API más alto de lo estimado | Baja | Límite en la consola; medir pronto; Sonnet para iterar |
| Proyecto parecido ya publicado (ver abajo) | — | Diferenciar con claridad: banco verificable, consultas generales y MCP |
| Tiempo disponible de el autor | Media | Fases cortas; la fase 1 + 3 ya es un repo mostrable («banco de preguntas geoespaciales en español») aunque el agente llegue después |

## Qué lo hace distinto de un «text-to-SQL» genérico

1. **Banco verificable en español sobre datos oficiales de México.** No encontré otro con respuestas calculadas por script, doble referencia y conjunto reservado. Es publicable por sí solo y es lo que más pesa en un portafolio de ciencia de datos: **medir**, no solo hacer una demo.
2. **Capa semántica curada.** Métricas con su denominador oficial, el sentido del índice de CONAPO, la regla de vecindad y el área en una proyección de áreas iguales. Un text-to-SQL genérico solo ve los nombres crípticos de las columnas y falla justo ahí (las 6 trampas de `EVAL.md` salieron al prototipar).
3. **Razonamiento espacial correcto.** Proyecciones, topología con tolerancia, AGEB urbanas que viven en la capa rural y uniones por `CVEGEO` en varios niveles. No es solo `WHERE` y `GROUP BY`.
4. **Responsable con los datos:**
   - respeta la confidencialidad del INEGI (`*` queda en `NULL`, nunca 0);
   - sabe **abstenerse** cuando el dato no existe;
   - cita fuentes por código;
   - no expone datos de negocios.
5. **Seguridad demostrable.** SQL de solo lectura en dos capas, con pruebas de ataque.
6. **Útil fuera del repo.** Servidor MCP para usarlo desde Claude, y modo sin modelo para correr en CI sin costo.

## Proyectos parecidos en GitHub

Se revisaron el 16-dic-2026.

| Proyecto | Qué hace | Datos y motor | Evaluación | En qué se diferencia el nuestro |
|---|---|---|---|---|
| [Jose07Rdz/site-selection-copilot](https://github.com/Jose07Rdz/site-selection-copilot) (MIT, ★2, oct-2026) | Agente que recomienda **dónde abrir un negocio** en Jalisco (ranking de AGEB por competencia, isócronas) | DENUE + Censo AGEB + MG 2020 en DuckDB spatial; Claude u OpenAI; Streamlit | 31 preguntas con calificación determinista, 31/31 con gpt-5-mini | **Es el más parecido: misma pila y mismas fuentes.** El nuestro responde **preguntas analíticas generales** en 4 niveles (municipio, localidad, AGEB, manzana) y agrega CONAPO. Su banco mide casos de uso de sus herramientas; el nuestro mide **cifras exactas** con conjunto reservado y doble referencia. También suma MCP y abstención |
| [caesarHQ/textSQL](https://github.com/caesarHQ/textSQL) (CensusGPT; MIT, ★1.6k, sin cambios desde oct-2023) | Lenguaje natural → SQL sobre el censo de EE. UU. y datos de San Francisco | Postgres; GPT-3.5 | No encontré un banco de evaluación en su README; los mapas figuraban como «próximamente» | Text-to-SQL genérico **sin capa semántica ni motor espacial**. El nuestro agrega geometría, catálogo curado y medición de exactitud |
| [gladcolor/LLM-Geo](https://github.com/gladcolor/LLM-Geo) (GPL-3.0, ★464, activo; artículo «Autonomous GIS», 2023) | El LLM diseña un grafo de solución y **escribe programas completos** de GeoPandas para cada pregunta | Archivos que baja el propio programa; GPT-4 | Casos de estudio en video; sin métricas de exactitud | Más ambicioso pero frágil y caro («usa muchos tokens», según su README). El nuestro restringe el espacio a SQL de solo lectura sobre una base curada: más barato, auditable y medible |

**Otros vistos, menos cercanos:**

- [GeoQuery](https://huggingface.co/spaces/GerardCB/GeoQuery): un Space de Hugging Face, no un repo de GitHub; LLM + DuckDB spatial con mapas;
- [BRKMYR/kartograf](https://github.com/BRKMYR/kartograf): Overture Maps con un LLM local y 20 preguntas bilingües DE/EN;
- [KonstantinosChantzis/GeoSQL-Agent](https://github.com/KonstantinosChantzis/GeoSQL-Agent): PostGIS de solo lectura, EN/DE;
- [vanna-ai/vanna](https://github.com/vanna-ai/vanna): text-to-SQL genérico, ★23.7k.

**Conclusión.** La combinación de agente en español, datos oficiales de México, varios niveles geográficos y **un banco verificable con conjunto reservado** no está cubierta. Aun así, `site-selection-copilot` muestra que «INEGI + DuckDB + Claude» ya existe. El README debe vender el banco, la capa semántica y las trampas documentadas, no solo «pregúntale al censo».

## Decisiones (tomadas el 16-dic-2026)

1. **Nombre del proyecto.** No debe llevar «INEGI», porque los términos de libre uso piden no dar a entender un aval.
   - a) `pregunta-al-censo`: el actual; descriptivo pero genérico.
   - b) `pregunta-al-censo`: claro y memorable; no existe en GitHub.
   - c) `geopregunta`: corto, aunque ya hay dos repos de juegos con nombre parecido.

   **Recomendación: b)**, con el subtítulo en inglés «Spanish-language geospatial Q&A agent over Mexican open data, with a verified benchmark».
2. **Alcance de la v1.** Solo Estado de México (recomendado: más rápido y con las preguntas de ejemplo) o nacional desde el inicio (más descarga y más preguntas ambiguas).
3. **DENUE sí o no en la v1.** Recomiendo **sí**, solo con conteos agregados por AGEB y actividad. Hace posibles los cruces más interesantes (E07, E09).
4. **Licencia del código.** MIT (recomendado, la más simple) o Apache-2.0.
5. **Presupuesto de API.** Unos 60 USD en total y un límite mensual de 50 USD en la consola de Anthropic. Hace falta una cuenta de la consola con crédito; es aparte de la suscripción de Claude.
6. **Interfaz extra.** MCP (recomendado), galería web o las dos.

**Resueltas:** nombre `pregunta-al-censo` (opción b), alcance Estado de México, DENUE en la v1 (solo conteos), licencia MIT.
Pendientes para la fase 2: presupuesto de API y límite mensual en la consola, e interfaz extra (MCP o galería).

## Estado de la fase 1 «sin modelo» (16-dic-2026)

Hecho y probado: descarga reproducible (`pregunta-al-censo datos`), base `data/mx.duckdb` (unos 85 MB), catálogo de ~60 métricas
con vistas limpias, las 6 trampas corregidas en la capa de datos, ejecutor SQL sellado con batería de 45 ataques, banco de 52 preguntas
(20 de ajuste y 32 reservadas; 17 con doble cálculo en pandas/GeoPandas), calificador, modo oráculo (100%), mapas PNG/HTML, CLI
(`ask` en modo sin modelo y modo Claude preparado, no ejecutado), CI con acciones fijadas por SHA.

Falta (fase 2): correr el agente con Claude sobre el conjunto de ajuste y medir su costo real, afinar prompt y catálogo,
congelar las reservadas con un commit antes de ajustar, escribir las 10 preguntas nuevas, y la comparación entre modelos.
