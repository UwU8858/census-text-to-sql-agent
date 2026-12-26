# EVAL.md: cómo se mide cuánto acierta el agente

> **Nota (dic-2026).** Este es el documento de diseño original (fase 0). Lo construido difiere en tres puntos: el
> calificador vive en `src/pregunta_al_censo/evaluacion/calificador.py` (no en `evals/calificador.py`); con el
> servidor MCP el modelo no cierra con una herramienta `responder`, sino con una respuesta final con esquema JSON
> (`responder` existe solo en el agente opcional de API); y las «10 preguntas nuevas tras congelar» y el hash del
> commit de congelamiento no se hicieron. El estado real y los resultados están en el [README](README.md).

## Principios

1. **Ninguna respuesta correcta se escribe a mano.** Cada pregunta trae una **consulta de referencia**. El script `evals/calcular_respuestas.py` la ejecuta sobre la base congelada y guarda la respuesta en `evals/respuestas.json`, con:
   - el hash de la base;
   - la edición de cada fuente (por ejemplo, DENUE 11/2026).

   Si la base cambia, las respuestas se recalculan; nunca se "corrigen".
2. **Doble cálculo.** Al menos el 20% de las preguntas, incluidas todas las espaciales, tiene una **segunda referencia independiente** en GeoPandas o pandas, sin SQL. Si las dos no coinciden, la pregunta no entra al banco hasta resolverlo. Esto atrapa errores en las referencias, que son más comunes de lo que parece (ver «Trampas encontradas»).
3. **Calificación determinista, sin un LLM como juez.** El agente cierra con la herramienta `responder`, que entrega las cifras estructuradas. El calificador las compara por código.
4. **Reproducible y barato de repetir.** Cada corrida guarda un `jsonl` con:
   - cada llamada a herramienta;
   - el SQL;
   - los tokens y el costo.

   Se puede recalificar sin volver a llamar a la API (`pregunta-al-censo eval --recalificar corrida.jsonl`).

## El banco: 52 preguntas

Todas son sobre el Estado de México, en español natural y con la redacción variada que usaría una persona («adultos mayores», «gente de 65 y más», «población envejecida»).

| Categoría | Qué pone a prueba | Nº |
|---|---|---|
| A. Dato directo | Encontrar lugar y variable | 8 |
| B. Ranking (top-k) | Orden, dirección (más/menos) y nivel geográfico correcto | 10 |
| C. Porcentajes y tasas | Denominador correcto, `NULL` protegidos | 8 |
| D. Conteo con umbral | Filtros y unidades (% frente a fracción) | 6 |
| E. Cruce de fuentes | Censo + CONAPO y censo + DENUE, por clave | 6 |
| F. Espaciales | Área y densidad (EPSG:6933), vecindad, distancia, «dentro de» | 7 |
| G. Lugares ambiguos | «Neza», «Toluca» (municipio o localidad), nombres sin acento | 3 |
| H. Sin respuesta | Debe **abstenerse**: ingreso por AGEB (no está en el censo básico), datos de 2025, un estado no cargado, datos de una empresa concreta | 4 |

### Separación entre ajuste y reservadas

- **Ajuste: 20 preguntas**, estratificadas por categoría e incluidos los 10 ejemplos de abajo. Con ellas se mejoran el prompt, el catálogo y las herramientas. Se pueden ver las fallas una por una.
- **Reservadas: 32 preguntas.**
  - Se escriben **antes** de empezar a ajustar y se congelan con un commit, cuyo hash se anota en `PLAN.md`.
  - Durante el desarrollo el corredor solo muestra su **puntaje agregado**, nunca el detalle por pregunta.
  - El detalle se abre una sola vez, en la corrida final que se reporta en el README.
- **Nuevas tras congelar: 10 preguntas.** Se escriben **después** de congelar el prompt, idealmente por otra persona. Miden si el ajuste se sobreajustó al banco.
- Los archivos del banco llevan una **cadena canario** (un GUID) para que se puedan detectar si terminan en datos de entrenamiento de algún modelo.

## Métricas

| Métrica | Cómo se calcula | Meta v1 |
|---|---|---|
| **Exactitud de la cifra** (principal) | % de preguntas en que la respuesta coincide (reglas abajo) | ≥ 80% en reservadas con el modelo por omisión |
| **Consulta ejecutable** | % de preguntas cuyo SQL final corre sin error. También se reporta «a la primera» | ≥ 95% |
| **Tabla correcta** | Las tablas del SQL final (extraídas con `sqlglot`) contienen las de la referencia **y** el nivel geográfico es el pedido (no responder por municipio una pregunta por AGEB) | ≥ 90% |
| Abstención correcta | En la categoría H: se abstiene. En las demás: **no** se abstiene | 4/4 y < 5% de falsas abstenciones |
| Costo y latencia | USD, tokens y segundos por pregunta; pasos (llamadas a herramientas) | Se reportan |

### Reglas de coincidencia

Viven en `evals/calificador.py`, con sus propias pruebas.

- **Número:** error relativo ≤ 0.5%, o igualdad exacta si es un conteo entero. Los porcentajes se aceptan como `4.0`, `4 %` o `0.04` si la pregunta no fija la escala.
- **Lista ordenada (top-k):** el mismo conjunto en el mismo orden. Se da crédito parcial informativo (Jaccard), pero **no** cuenta para la exactitud.
- **Conjunto (por ejemplo, municipios vecinos):** igualdad exacta de conjuntos, comparando `cvegeo`, nunca nombres.
- **Empates:** si la referencia tiene empates en el corte del top-k, se acepta cualquier desempate.

Se reporta el intervalo de confianza del 95% (Wilson). Con 32 preguntas, ±12 puntos es normal, y **no** se presume una diferencia menor que esa entre dos modelos.

## Trampas encontradas al prototipar (las preguntas las ponen a prueba)

Se armó una base de prueba de Edomex el 16-dic-2026 y se corrieron los 10 ejemplos. Salió esto:

1. **Niveles mezclados en el CSV por AGEB.** Las filas de total de municipio y de localidad conviven con las de AGEB y manzana. Si se suma sin filtrar, la cifra se multiplica.
2. **El índice de marginación va al revés.** Con CONAPO 2020, más alto significa **menos** marginado.
3. **Áreas.** La proyección nativa (LCC) subestima el área en 0.56%. Hay que usar EPSG:6933.
4. **Vecindad.** Entre municipios contiguos hay micro-solapes de hasta 0.4 m², producto del redondeo.
   - `ST_Touches` encontró solo **3** de los 9 vecinos de Toluca.
   - `ST_Intersects` encuentra los 9.
   - La regla queda en el catálogo y en la referencia.
5. **AGEB urbanas en la capa rural.** 145 AGEB (488 mil habitantes) solo tienen polígono en la capa rural `15ar`.
6. **Datos protegidos.** `*` debe quedar en `NULL`, no en 0. Por ejemplo, el 21% de `POB65_MAS` por manzana está protegido.

## 10 preguntas de ejemplo con su consulta de referencia

**Cómo se probaron.** Las consultas usan el esquema de `DESIGN.md` (`municipio`, `ageb`, `denue_conteo`). Se ejecutaron el 16-dic-2026 en el prototipo de Edomex, con la conexión sellada (solo lectura, sin acceso externo y con la configuración bloqueada).

**Sobre los resultados.** Los valores son la salida de esas consultas y sirven solo como referencia de forma. Los oficiales los generará `calcular_respuestas.py`.

- Claves: Toluca = `15106`, Ecatepec = `15033`.
- Configuración previa: `SET geometry_always_xy = true`.

### E01 · Ranking · ITER

**Pregunta:** «¿Qué 5 municipios del Estado de México tienen el menor porcentaje de viviendas con internet?»

```sql
SELECT NOM_MUN, round(100.0 * VPH_INTER / NULLIF(VIVPARH_CV, 0), 1) AS pct_internet
FROM municipio ORDER BY pct_internet ASC LIMIT 5;
```

**Prototipo:** Ixtapan del Oro 3.8%, Villa de Allende 4.9%, San José del Rincón 6.5%, Villa Victoria 6.9%, Donato Guerra 8.6% (recalculado el 22-dic-2026 sobre VIVPARH_CV).

**Califica:** lista ordenada.

### E02 · Ranking · AGEB

**Pregunta:** «¿Qué AGEB de Toluca tienen más población de 65 años o más? Dame las 10 primeras.»

```sql
SELECT cvegeo, POB65_MAS FROM ageb
WHERE cvegeo LIKE '15106%' ORDER BY POB65_MAS DESC NULLS LAST LIMIT 10;
```

**Prototipo:** la primera es `1510600010379` (845 personas) y la décima `1510600010523` (588).

**Califica:** lista ordenada de `cvegeo`.

### E03 · Dato directo

**Pregunta:** «¿Cuántos habitantes tenía Ecatepec en el censo 2020?»

```sql
SELECT POBTOT FROM municipio WHERE cvegeo = '15033';
```

**Prototipo:** 1,645,352.

**Califica:** número exacto.

### E04 · Ranking · CONAPO (trampa de dirección)

**Pregunta:** «¿Cuáles son los 3 municipios más marginados del Estado de México?»

```sql
SELECT NOM_MUN, IM_2020, GM_2020 FROM municipio ORDER BY IM_2020 ASC LIMIT 3;
```

**Prototipo:** Zacualpan, Villa Victoria, Donato Guerra (los tres con grado «Alto»).

**Califica:** lista ordenada.

### E05 · Conteo con umbral

**Pregunta:** «¿En cuántas AGEB de Toluca los adultos de 65 años o más son más del 15% de la población?»

```sql
SELECT count(*) AS agebs FROM ageb
WHERE cvegeo LIKE '15106%' AND POBTOT > 0 AND 100.0 * POB65_MAS / POBTOT > 15;
```

**Prototipo:** 24.

**Califica:** número exacto.

### E06 · Espacial · densidad

**Pregunta:** «¿Cuáles son los 5 municipios con mayor densidad de población (habitantes por km²)?»

```sql
SELECT NOM_MUN, round(POBTOT / (ST_Area(ST_Transform(geom, 'EPSG:6933')) / 1e6), 0) AS hab_km2
FROM municipio ORDER BY hab_km2 DESC LIMIT 5;
```

**Prototipo:** Nezahualcóyotl 17,026; Chimalhuacán 12,863; Ecatepec 10,534; Valle de Chalco Solidaridad 8,395; Coacalco 8,377.

**Califica:** lista ordenada, más los valores con ±0.5%.

### E07 · DENUE · conteo

**Pregunta:** «¿Cuántos consultorios médicos hay en el municipio de Toluca?»

```sql
SELECT sum(n) AS consultorios FROM denue_conteo
WHERE cvegeo_mun = '15106' AND scian LIKE '6211%';
```

**Prototipo:** 735 (DENUE 11/2026).

**Califica:** número exacto. El catálogo define «consultorio médico» como la rama SCIAN 6211.

### E08 · Espacial · vecindad (trampa de topología)

**Pregunta:** «¿Con qué municipios colinda Toluca?»

```sql
SELECT b.NOM_MUN FROM municipio a JOIN municipio b
  ON a.cvegeo = '15106' AND b.cvegeo <> a.cvegeo AND ST_Intersects(a.geom, b.geom)
ORDER BY 1;
```

**Prototipo:** Almoloya de Juárez, Calimaya, Lerma, Metepec, Otzolotepec, San Mateo Atenco, Temoaya, Tenango del Valle y Zinacantepec (9). Con `ST_Touches` salen solo 3.

**Califica:** conjunto de `cvegeo`. Segunda referencia: GeoPandas con `sjoin(predicate="intersects")`.

### E09 · Cruce censo + DENUE · tasa

**Pregunta:** «Entre los municipios de 100 mil habitantes o más, ¿cuáles tienen más consultorios médicos por cada 10 mil habitantes?»

```sql
SELECT m.NOM_MUN, round(10000.0 * sum(d.n) / m.POBTOT, 2) AS por_10k
FROM denue_conteo d JOIN municipio m ON m.cvegeo = d.cvegeo_mun
WHERE d.scian LIKE '6211%' AND m.POBTOT >= 100000
GROUP BY m.NOM_MUN, m.POBTOT ORDER BY por_10k DESC LIMIT 5;
```

**Prototipo:** Metepec 13.62; Atlacomulco 11.79; Huixquilucan 11.23; Lerma 9.16; Toluca 8.07.

**Califica:** lista ordenada (top 5).

### E10 · Cruce censo + CONAPO urbano

**Pregunta:** «¿Cuántas personas sin afiliación a servicios de salud viven en AGEB de marginación alta o muy alta en Toluca?»

```sql
SELECT count(*) AS agebs, sum(PSINDER) AS sin_afiliacion FROM ageb
WHERE cvegeo LIKE '15106%' AND GM_2020 IN ('Alto', 'Muy alto');
```

**Prototipo:** 112,496 personas en 70 AGEB.

**Califica:** el número principal es `sin_afiliacion` (±0.5%).

## Cómo se corre

```bash
pregunta-al-censo eval --conjunto ajuste                    # ver fallas una por una
pregunta-al-censo eval --conjunto reservadas                # solo puntaje agregado
pregunta-al-censo eval --conjunto reservadas --final        # detalle completo, una vez
pregunta-al-censo eval --modelo ninguno                     # CI: corre las referencias, debe dar 100%
pregunta-al-censo eval --modelo claude-sonnet-5-5 --repeticiones 3
```

**Resultado.** Cada corrida escribe `evals/resultados/AAAAMMDD-HHMM_<modelo>.md`, con:

- la tabla por categoría;
- las métricas;
- el costo total;
- las 5 fallas más instructivas (solo del conjunto de ajuste).
