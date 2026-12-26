---
name: preguntar-al-censo
description: Responde preguntas en español sobre población, vivienda, educación, salud, marginación y establecimientos del Estado de México (Censo 2020 INEGI, CONAPO, DENUE) y genera mapas. Úsala cuando pregunten por municipios, localidades o AGEB del Edomex.
---

# Preguntar al censo (Estado de México)

Trabaja SIEMPRE con las herramientas del servidor MCP `censo`; no respondas de memoria.

1. **Datos.** Llama a `estado_datos`. Si no hay base, avisa al usuario de que la primera vez se baja la base ya armada
   (unos 83 MB, uno o dos minutos) y usa `preparar_datos`; consulta `estado_datos` hasta que diga «lista». Solo si esa
   descarga falla se arma desde las fuentes oficiales (unos 680 MB y de 10 a 25 minutos): el propio `estado_datos` lo dice.
   Si dice «dañada», `preparar_datos` la baja de nuevo.
2. **Encuentra.** `buscar_metricas` (qué columna usar) y `buscar_lugar` (cvegeo del municipio o localidad).
   «Toluca» sin contexto = municipio 15106; dilo. Si `buscar_lugar` trae un `aviso` de ambigüedad («Atizapán» es el
   15012, no Atizapán de Zaragoza), pregunta o di cuál usaste. Si `buscar_metricas` trae `avisos`, repítelos.
3. **Consulta.** UNA consulta SELECT con `consultar_sql`, de preferencia sobre las vistas `municipio_metricas`,
   `ageb_metricas`, etc. Si dudas de columnas, `describir_tabla`.
4. **Trampas.** No sumes niveles distintos (`ageb` + `localidad` + `municipio`). En marginación CONAPO, `IM_2020` más
   alto = MENOS marginado (los más marginados: `ASC`). Áreas: usa `area_km2`. Vecinos: `municipio_vecino`. Valores
   protegidos son NULL, nunca 0. Para contar o listar localidades usa `NOT agrupada`.
5. **Mapa.** `hacer_mapa` con una consulta que devuelva `cvegeo` (5 o 13 dígitos), una fila por zona, y un valor;
   entrega la ruta del archivo y repite el `aviso` si lo trae (por ejemplo, cómo se lee el mapa de marginación).
6. **Responde** en español con la cifra, el SQL usado, la tabla/vista y el año, y pega la línea `fuentes` que devolvió la
   herramienta, tal cual.
7. **Abstente** si el dato no existe (ingreso en pesos, pobreza del CONEVAL, años posteriores a 2020, otros estados,
   datos de personas o negocios concretos): explica por qué y no inventes. De ingreso solo hay `municipio.PO2SM`
   (% de población ocupada con hasta 2 salarios mínimos, CONAPO 2020).
