# Pregunta al censo (agente de texto a SQL)

Servidor MCP y plugin de Claude Code (el paquete y el plugin se llaman `pregunta-al-censo`).
[English version](README.md).

Haz preguntas en español sobre datos abiertos del **Estado de México** (Censo 2020 del INEGI, índice de marginación
2020 del CONAPO y conteos del DENUE) y recibe **respuestas, mapas y fuentes citadas, con tu propio Claude**. No
necesitas clave de API ni servidor: todo corre en tu computadora y la IA que razona es la que ya usas.

## Qué puedes preguntar

- «¿Cuántos habitantes tiene Ecatepec?»
- «¿Qué municipios tienen más viviendas con internet? Hazme un mapa.»
- «¿Cuáles son los cinco municipios más marginados?»
- «¿Cuántas farmacias hay en Metepec por cada 10 mil habitantes?»

Alcance: 125 municipios, 4,894 localidades, 4,465 AGEB urbanas y 136,907 manzanas del Estado de México.

## Lo que NO hay (y la herramienta lo dice en vez de inventar)

- Ingreso o salario en pesos. Solo existe un indicador del CONAPO por municipio: el porcentaje de población ocupada
  que gana hasta 2 salarios mínimos (`PO2SM`).
- Pobreza del CONEVAL, delitos o seguridad.
- Datos de población posteriores a 2020 (el DENUE es de 11/2026, solo conteos de establecimientos).
- Otros estados.
- Datos de personas o de negocios concretos (nombres, teléfonos, direcciones).

## Instalación

Necesitas Python 3.12 o más nuevo. El paquete **no está en PyPI**: se instala desde este repositorio.

**Claude Code (plugin):**

```bash
claude plugin marketplace add UwU8858/census-text-to-sql-agent
claude plugin install pregunta-al-censo
```

**Cualquier cliente MCP, con uv** (<https://docs.astral.sh/uv/>):

```bash
uvx --from git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2 pregunta-al-censo mcp
```

**Con pip, dentro de un entorno virtual:**

```bash
python3 -m venv .venv && source .venv/bin/activate      # en Windows: .venv\Scripts\activate
pip install "git+https://github.com/UwU8858/census-text-to-sql-agent@v0.2.2"
pregunta-al-censo mcp
```

No uses `pip install pregunta-al-censo` ni `uvx pregunta-al-censo`: este proyecto no ha publicado nada en PyPI.

> **Problema conocido de la versión etiquetada (v0.2.2).** Calcula los porcentajes de vivienda (internet, celular,
> luz, etc.) sobre todas las viviendas habitadas y no sobre las viviendas con características (`VIVPARH_CV`, la
> definición del INEGI): salen un poco altos por municipio (Toluca, internet: 60.5% en vez de 58.2%) y pueden pasar de
> 100% en zonas pequeñas. Además cuenta ópticas y tiendas naturistas como farmacias. Las dos cosas ya están
> corregidas en `main` y saldrán en la siguiente etiqueta. Mientras tanto, para usar el código corregido cambia
> `@v0.2.2` por `@main`.

## La primera vez

La primera pregunta baja la base ya armada (`mx.duckdb`, unos **83 MB**, uno o dos minutos), verificada con SHA-256,
y la guarda en tu carpeta de datos de usuario. Si esa descarga falla, se arma desde las fuentes oficiales (unos
680 MB y de 10 a 25 minutos). Una base bajada con una versión anterior se actualiza sola al usarse.

## Cómo leer los resultados

- **Marginación (CONAPO 2020):** el índice va al revés de lo que uno espera. Un valor **más alto** significa
  **menos** marginación. En los mapas de `indice_marginacion` el color más oscuro marca las zonas **más** marginadas
  y la leyenda lo dice.
- **Datos protegidos:** el INEGI oculta los valores muy pequeños. Aquí aparecen vacíos (NULL), nunca como cero, y en
  los mapas van en gris.
- **AGEB y manzanas** son solo urbanas: su suma es menor que el total del municipio porque falta la población rural.
- **«Toluca»** sin más contexto es el municipio (15106), no la localidad Toluca de Lerdo. **«Atizapán»** (15012) y
  **Atizapán de Zaragoza** (15013) son municipios distintos.
- **Localidades:** 114 filas llamadas «Localidades de una vivienda» o «de dos viviendas» son agregados del INEGI,
  no lugares.
- **Establecimientos (DENUE):** son conteos por clase de actividad. «Farmacias» no incluye ópticas ni naturistas, y
  «tiendas de abarrotes» no incluye carnicerías ni fruterías.
- **El mapa interactivo (HTML)** es un archivo local, pero al abrirlo tu navegador descarga Leaflet y el mapa de fondo
  de OpenStreetMap desde internet. El mapa PNG no usa la red.

## Fuentes

Este proyecto **no está afiliado al INEGI ni al CONAPO, ni cuenta con su aval**. Las cifras son cálculos propios
sobre sus datos públicos. Cada resultado y cada mapa llevan su línea de fuentes, armada por el código. Las licencias
están en [ATTRIBUTION.md](ATTRIBUTION.md).

Lo demás (herramientas MCP, evaluación, seguridad del SQL, línea de comandos y desarrollo) está en el
[README en inglés](README.md). Código con licencia MIT.
