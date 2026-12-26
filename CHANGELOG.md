# Changelog

## Sin publicar (será la 0.2.3)

La etiqueta `v0.2.2`, que es la que instalan el plugin y el README, **no** trae nada de esto.

### Cifras que cambian

- Corregido el denominador de las 13 métricas `VPH_*`: ahora es `VIVPARH_CV` (viviendas particulares habitadas con características, como las define el INEGI) en vez de `VIVPAR_HAB`. A nivel municipio, localidad, AGEB y manzana los porcentajes bajan un poco en la mayoría de las zonas (Toluca, internet: 60.5% → 58.2%) y ya ninguno pasa de 100%. Donde `VIVPARH_CV` está protegido o falta, el porcentaje queda vacío (NULL).
- Métricas del DENUE con clases SCIAN exactas en vez de prefijos de 4 dígitos: `farmacias` son 464111 y 464112 (antes 4641, que sumaba ópticas, ortopedia y naturistas: 21,679 → 15,854 en el estado; Toluca 1,201 → 665) y `tiendas_abarrotes` es 461110 (antes 4611, con carnicerías, fruterías y dulcerías: 186,768 → 101,757; Toluca 12,205 → 6,587). `consultorios_medicos` conserva la rama 6211 completa y su nombre ya no dice «del sector privado» (incluye 882 públicos).
- Métricas nuevas: `preescolares`, `primarias` y `secundarias` (antes «primarias» llevaba a todas las escuelas de la rama 6111) y `pct_viviendas_sanitario`.
- Las vistas `localidad_metricas`, `ageb_metricas` y `manzana_metricas` traen `cvegeo_mun`, y `localidad_metricas` trae `agrupada`: las 114 filas «Localidades de una/dos viviendas» son agregados, no lugares (`NOT agrupada` da 4,894 localidades).
- **Una base ya descargada se actualiza sola.** La base guarda la huella del catálogo con el que se hicieron sus vistas `*_metricas`; si no coincide con la del código, el servidor y la CLI las rehacen antes de consultar. Antes seguía sirviendo las fórmulas viejas y decía «lista».
- Banco de evaluación: 8 consultas de referencia y sus respuestas recalculadas (las 7 del denominador y E04, farmacias en Metepec: 277 → 162). Incluye preguntas reservadas, ya congeladas; el resultado publicado del 16-dic-2026 es contra las referencias anteriores y no se ha vuelto a correr.

### Seguridad y robustez del SQL

- **Llamadas en paralelo.** Todas las herramientas compartían una conexión DuckDB sin candado: con dos llamadas a la vez salían «connection is busy», resultados vacíos o las filas de OTRA consulta. Ahora las consultas se turnan y el temporizador solo interrumpe la suya.
- **El motor corre en un proceso aparte** (servidor MCP). DuckDB no atiende `interrupt` dentro de una función escalar: `repeat('a', 2000000000)` dejaba el servidor colgado minutos y con gigas de memoria. Si la consulta no termina en 10 s más 3 de gracia, o el proceso pasa de 3 GB (Linux y macOS), se mata el proceso y la siguiente consulta levanta otro. `PREGUNTA_AL_CENSO_SIN_AISLAR=1` lo desactiva.
- La capa 1 rechaza `repeat`, `lpad`, `rpad`, `range`, `generate_series` y similares cuando piden más de un millón de elementos.
- **Alcance de las CTE.** Una CTE declarada en una subconsulta dejaba leer la tabla real del mismo nombre fuera de ella (`duckdb_databases`, `pg_settings`, `sqlite_master`). Ahora cada nombre se resuelve en su alcance y ninguna CTE puede llamarse como un objeto del sistema. Una CTE con nombre de tabla publicada ya no borra la línea de fuentes.
- SQL roto (comilla o comentario sin cerrar) devuelve un rechazo con el motivo en vez de una excepción; un comentario `--` o un `; -- fin` al final ya no rompe la consulta.
- El límite interno de filas sale de lo que pide quien llama: los mapas por AGEB dibujaban 1,000 de 4,465 y `buscar_lugar` solo veía las 1,000 localidades más pobladas de 5,008.
- **Tamaño de la respuesta.** `consultar_sql` recorta celdas enormes (geometrías, listas, textos) y el total, y lo avisa: `SELECT * FROM municipio` devolvía 17 MB. El JSON ya no lleva `NaN` ni `Infinity` y los decimales salen como números.

### Lugares

- «Atizapán» (15012) ya no se convierte en Atizapán de Zaragoza (15013): se devuelven los dos con un aviso. Se entienden «municipio de…», «…, Estado de México», «Cd. Neza», errores de dedo, y las localidades traen su municipio (parámetro `municipio` para acotar homónimos). Palabras sueltas como «de» o «la» ya no devuelven ciudades al azar.

### Mapas

- El mapa de `indice_marginacion` se pinta al revés (más oscuro = más marginado) y lo dice en la leyenda y en `aviso`.
- La línea de fuentes del mapa sale de la consulta (antes omitía el DENUE) y cita solo las fuentes cuyas columnas se usaron, con edición del DENUE y licencia del CONAPO.
- El título y los nombres de columna van escapados en el HTML (antes ejecutaban JavaScript) y no se interpretan como fórmulas en el PNG. Se rechazan las consultas con `cvegeo` repetido y se aceptan valores `DECIMAL`.
- Leyenda con el nombre y la unidad de la métrica, cinco municipios destacados en el PNG, y en el HTML nombre del municipio al pasar el cursor, leyenda que cabe en un celular e idioma declarado.

### Datos y línea de comandos

- Una base dañada se reporta como «dañada» y `preparar_datos` la reemplaza; armar desde las fuentes ya no pisa la base anterior hasta pasar las pruebas de integridad.
- `datos --entidad 09` se rechaza (antes bajaba la base del Estado de México y decía «Base lista»).
- `mapa`, `configurar --escribir` y `eval --recalcular` explican los errores previsibles en vez de mostrar un traceback.
- `buscar_metricas` ignora palabras vacías («sin internet» encuentra internet), entiende palabras de la calle (carro, baño, viejitos, kínder) y avisa de lo que no existe (ingreso en pesos, pobreza, delitos, años posteriores a 2020).
- README: instalación solo desde este repositorio (el paquete no está en PyPI), versión en español y avisos sobre la versión etiquetada.

## 0.2.2

- El repositorio pasó a llamarse `census-text-to-sql-agent`; URLs actualizadas. Paquete, comando, servidor MCP (`censo`) y plugin conservan su nombre. Sin cambios en los datos (la base sigue siendo el adjunto v0.2.0).

## 0.2.1

- `catalogo` sin las fuentes crudas ya no truena: explica que regenera desde las fuentes y que se use `datos --desde-fuentes`.
- La descarga de la base ya armada reintenta 2 veces con espera, imprime el motivo de cada falla y avisa que el respaldo desde las fuentes tarda de 10 a 25 minutos.
- `.mcp.json`, el README y `configurar` fijan el código a la versión (`@v0.2.1`) en vez de seguir `main`.
- Nuevo campo `datos_version` en `fuentes.yaml`: la versión de los datos (v0.2.0, sin cambios) es independiente de la del código.

## 0.2.0

- Primera descarga de la base ya armada (~83 MB, SHA-256), con respaldo desde las fuentes oficiales.
