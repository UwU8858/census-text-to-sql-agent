# Changelog

## Sin publicar

- Corregido el denominador de las 12 métricas `VPH_*`: ahora es `VIVPARH_CV` (viviendas particulares habitadas con características, como las define el INEGI) en vez de `VIVPAR_HAB`. A nivel municipio, localidad, AGEB y manzana los porcentajes bajan un poco en la mayoría de las zonas (Toluca, internet: 60.5% → 58.2%) y ya ninguno pasa de 100%. Donde `VIVPARH_CV` está protegido o falta, el porcentaje queda vacío (NULL).
- Al bajar la base ya armada se rehacen las vistas `*_metricas` con el catálogo del paquete. Una base ya descargada se actualiza volviendo a correr `pregunta-al-censo datos`.
- Banco de evaluación: 7 consultas de referencia y sus respuestas recalculadas (incluye preguntas reservadas, ya congeladas; el resultado publicado del 16-dic-2026 es contra las referencias anteriores y no se ha vuelto a correr).

## 0.2.2

- El repositorio pasó a llamarse `census-text-to-sql-agent`; URLs actualizadas. Paquete, comando, servidor MCP (`censo`) y plugin conservan su nombre. Sin cambios en los datos (la base sigue siendo el adjunto v0.2.0).

## 0.2.1

- `catalogo` sin las fuentes crudas ya no truena: explica que regenera desde las fuentes y que se use `datos --desde-fuentes`.
- La descarga de la base ya armada reintenta 2 veces con espera, imprime el motivo de cada falla y avisa que el respaldo desde las fuentes tarda de 10 a 25 minutos.
- `.mcp.json`, el README y `configurar` fijan el código a la versión (`@v0.2.1`) en vez de seguir `main`.
- Nuevo campo `datos_version` en `fuentes.yaml`: la versión de los datos (v0.2.0, sin cambios) es independiente de la del código.

## 0.2.0

- Primera descarga de la base ya armada (~83 MB, SHA-256), con respaldo desde las fuentes oficiales.
