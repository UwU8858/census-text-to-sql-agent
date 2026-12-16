---
name: preguntar-al-censo
description: Responde preguntas en español sobre población, vivienda, educación, salud, marginación y establecimientos del Estado de México (Censo 2020 INEGI, CONAPO, DENUE) y genera mapas. Úsala cuando pregunten por municipios, localidades o AGEB del Edomex.
---

# Preguntar al censo (Estado de México)

Trabaja SIEMPRE con las herramientas del servidor MCP `censo`; no respondas de memoria.

1. **Datos.** Llama a `estado_datos`. Si no hay base, avisa al usuario del peso (~680 MB de descarga, queda ~83 MB) y usa
   `preparar_datos`; consulta `estado_datos` hasta que diga «lista» (10 a 25 min).
2. **Encuentra.** `buscar_metricas` (qué columna usar) y `buscar_lugar` (cvegeo del municipio o localidad).
   «Toluca» sin contexto = municipio 15106; dilo.
3. **Consulta.** UNA consulta SELECT con `consultar_sql`, de preferencia sobre las vistas `municipio_metricas`,
   `ageb_metricas`, etc. Si dudas de columnas, `describir_tabla`.
4. **Trampas.** No sumes niveles distintos (`ageb` + `localidad` + `municipio`). En marginación CONAPO, `IM_2020` más
   alto = MENOS marginado (los más marginados: `ASC`). Áreas: usa `area_km2`. Vecinos: `municipio_vecino`. Valores
   protegidos son NULL, nunca 0.
5. **Mapa.** `hacer_mapa` con una consulta que devuelva `cvegeo` (5 o 13 dígitos) y un valor; entrega la ruta del archivo.
6. **Responde** en español con la cifra, el SQL usado, la tabla/vista y el año, y pega la línea `fuentes` que devolvió la
   herramienta, tal cual.
7. **Abstente** si el dato no existe (ingreso, años posteriores a 2020, otros estados, datos de personas o negocios
   concretos): explica por qué y no inventes.
