# Attribution and licenses of the redistributed database

`mx.duckdb` (the pre-built database that `pregunta-al-censo` downloads on first run, attached to the GitHub release)
is a **derived work**: it reorganizes, aggregates and joins public data, and adds computed columns and views.
It is **not an official publication** of INEGI or CONAPO, and it is not endorsed or sponsored by either.
The code of this repository is MIT (see `LICENSE`); the data keep the terms below.

## What it contains and where it comes from

| Content in `mx.duckdb` | Source |
|---|---|
| Census 2020 by locality (ITER) and by AGEB/block, State of Mexico | Fuente: INEGI, Censo de Población y Vivienda 2020 |
| Geostatistical Framework (municipality, locality, AGEB and block polygons) | Fuente: INEGI, Marco Geoestadístico (the edition linked in `src/pregunta_al_censo/fuentes.yaml`) |
| DENUE: **establishment counts only** by municipality/locality/AGEB, SCIAN class and size stratum (no names, addresses or contacts) | Fuente: INEGI, Directorio Estadístico Nacional de Unidades Económicas (DENUE) |
| Marginalization index 2020, municipal and urban (AGEB) | Fuente: CONAPO (Secretaría Técnica del Consejo Nacional de Población), Índices de marginación 2020 |

## INEGI: Términos de libre uso de la información del INEGI

Page: <https://www.inegi.org.mx/inegi/terminos.html> (section "Del libre uso de la información del INEGI"), consulted
2026-12-16. Exact text:

> El usuario: Puede hacer y distribuir copias de la información, sin alterar ni suprimir sus metadatos. Puede difundir y publicar la información. Puede adaptar y reordenar la información. Puede extraer total o parcialmente la información. Puede explotar comercialmente la información, utilizándola como insumo para generar otros productos o servicios. Debe otorgar los créditos correspondientes al INEGI como autor, y cuando técnicamente sea posible, mencionar la fuente de extracción de la información de la siguiente manera: "Fuente: INEGI, nombre del producto de donde se extrae la información" y en su caso fecha de actualización, ejemplo: "Fuente: INEGI, Censos Económicos 2009". Asegurarse de notificar al usuario final de cualquier análisis o transformación que haga a la información y que la misma no sea presentada de tal manera que sugiera que dicho análisis o transformación fue realizada por parte del INEGI. No debe aparentar que el uso que haga de la información representa una postura oficial del INEGI o que el mismo está avalado, integrado, patrocinado o apoyado por la fuente de origen.

Conclusion: distributing a database that adapts, reorders and extracts INEGI data, even commercially, is allowed with
credit to INEGI as author, notice of the transformation, and no suggestion of official endorsement. This file and the
tools' source lines (`Fuente: INEGI, ...`) are how those conditions are met.

## CONAPO: Creative Commons Attribution 4.0

Dataset "Índices de marginación" (publisher: Secretaría Técnica del Consejo Nacional de Población), at
<https://www.datos.gob.mx/dataset/indices_marginacion>, consulted 2026-12-16. The page lists the license as
"Creative Commons Attribution 4.0" and applies it to the dataset's resources, including "Índice de marginación
municipal 2020" and "Índice de marginación urbana AGEB". The legal summary at
<https://creativecommons.org/licenses/by/4.0/deed.en> says:

> Share — copy and redistribute the material in any medium or format for any purpose, even commercially.
> Adapt — remix, transform, and build upon the material for any purpose, even commercially.
> Attribution — You must give appropriate credit, provide a link to the license, and indicate if changes were made.

Credit: Fuente: CONAPO, Índice de marginación 2020 (Índices de marginación, datos.gob.mx), licensed
CC BY 4.0 (<https://creativecommons.org/licenses/by/4.0/>). **Changes made:** the municipal and AGEB tables were
loaded into DuckDB, joined with INEGI census and geography, and keys were normalized. Note: CONAPO's 2020 index
runs backwards (higher means less marginalized); the database keeps CONAPO's values and documents this in the catalog.
Some older copies of these resources on `historico.datos.gob.mx` show "Libre Uso MX"; the current dataset page says
CC BY 4.0, which is the one relied on here.

## Disclaimer

Figures can differ from official publications because of rounding, protected values (kept as NULL) and the
transformations above. For official figures, consult INEGI and CONAPO directly.
