# DATA.md: datos públicos que usa el agente

Este documento dice qué datos usa el proyecto, de dónde se bajan, con qué licencia y qué preguntas permiten responder.

Todas las URLs se revisaron el **16 de diciembre de 2026**.

**Cómo se revisaron.** El servidor del INEGI responde `200 OK` con una página HTML a **cualquier** `HEAD`, incluso a archivos que no existen. Por eso `curl -I` no sirve para comprobarlas. Cada URL se revisó así:

- se pidieron los primeros bytes con `curl -r 0-3`;
- la respuesta debía ser `206 Partial Content` y empezar con la firma de un ZIP (`PK\x03\x04`) o de un XLS/XLSX;
- el tamaño exacto se tomó de la cabecera `Content-Range`.

Ningún archivo de más de 200 MB se descargó completo.

## Reglas de datos del proyecto

1. **Solo datos públicos, abiertos y agregados**, que se puedan descargar sin cuenta ni token.
2. **Nada de datos de personas ni de empresas concretas.** El DENUE trae nombre, razón social, teléfono, correo y dirección de cada negocio. Al cargarlo se **descartan** esas columnas y solo se guardan **conteos** por zona, actividad (SCIAN) y tamaño (ver `DESIGN.md`).
3. **Se respeta la confidencialidad del INEGI.** En el censo por manzana y AGEB, los valores protegidos aparecen como `*` (y algunos como `N/D`). Se cargan como `NULL` y nunca se "rellenan".
4. **Crédito a la fuente** en cada respuesta y cada mapa (requisito de las licencias; ver abajo).

## Fuentes elegidas

| # | Fuente | Nivel geográfico | Formato | Tamaño (ZIP) | Licencia |
|---|---|---|---|---|---|
| 1 | Censo 2020, Principales resultados por localidad (ITER) | Entidad, municipio, localidad | CSV en ZIP | 1.8 MB (Edomex), 36.6 MB (nacional) | Libre uso INEGI |
| 2 | Censo 2020, Principales resultados por AGEB y manzana urbana | AGEB urbana y manzana | CSV en ZIP | 25.4 MB (Edomex), 247 MB las 32 entidades | Libre uso INEGI |
| 3 | Marco Geoestadístico, Censo 2020 | Polígonos de entidad, municipio, AGEB urbana y rural, localidad y manzana | Shapefile en ZIP | 226.7 MB el ZIP de Edomex; **solo se extraen las capas útiles (≈7 MB)** | Libre uso INEGI |
| 4 | DENUE 11/2026, descarga masiva por sector SCIAN | Establecimiento, que se agrega a AGEB o municipio | CSV en ZIP | De 0.06 a 65 MB por sector; ≈610 MB los ~25 sectores | Libre uso INEGI |
| 5 | CONAPO, Índice de marginación 2020 | Entidad, municipio, localidad, AGEB urbana y colonia | XLS/XLSX/ZIP | 0.06 a 43 MB | CC BY 4.0 (en datos.gob.mx) |

### 1. Censo 2020: ITER (resultados por localidad)

**URLs** (patrón `iter_{EE}_cpv2020_csv.zip`, donde `EE` es la clave de entidad y `00` es nacional):

- Estado de México: `https://www.inegi.org.mx/contenidos/programas/ccpv/2020/datosabiertos/iter/iter_15_cpv2020_csv.zip`. Verificado: 1,799,151 bytes.
- Nacional: `https://www.inegi.org.mx/contenidos/programas/ccpv/2020/datosabiertos/iter/iter_00_cpv2020_csv.zip`. Verificado: 36,615,814 bytes.

**Contenido.** Un CSV en UTF-8 con BOM, de 286 columnas, más un diccionario de datos en CSV y metadatos.

- En Edomex son 5,136 filas.
- Las filas especiales son:
  - `MUN='000'` (total de la entidad);
  - `LOC='0000'` (total del municipio);
  - `LOC='9998'` y `'9999'` (localidades de una y dos viviendas).

**Preguntas que responde.** Población, edad, discapacidad, lengua indígena, escolaridad, afiliación a salud y características de la vivienda (internet, computadora, auto, agua, piso de tierra…), a nivel municipio y localidad. Incluye localidades **rurales**, que el archivo por AGEB no trae.

- «¿Qué municipios del Estado de México tienen menos viviendas con internet?»
- «¿Cuál es el grado promedio de escolaridad en Naucalpan?»

### 2. Censo 2020: resultados por AGEB y manzana urbana

**URLs** (patrón `ageb_mza_urbana_{EE}_cpv2020_csv.zip`; **no existe** un archivo nacional `_00_`):

- Estado de México: `https://www.inegi.org.mx/contenidos/programas/ccpv/2020/datosabiertos/ageb_manzana/ageb_mza_urbana_15_cpv2020_csv.zip`. Verificado: 25,353,813 bytes, con un CSV de 88 MB dentro.
- Las 32 entidades existen. Juntas suman 247 MB comprimidos.

**Contenido.** 230 columnas y 142,214 filas en Edomex. En un mismo archivo vienen varios niveles, y **mezclarlos es el error más común**:

| Filtro | Qué es | Filas Edomex |
|---|---|---|
| `AGEB='0000' AND MZA='000'` | Totales de entidad, municipio y localidad (`NOM_LOC` = «Total del municipio», «Total de la localidad urbana») | 842 |
| `AGEB<>'0000' AND MZA='000'` | **Total de cada AGEB urbana** (`NOM_LOC='Total AGEB urbana'`) | 4,465 |
| `MZA<>'000'` | Manzanas | 136,907 |

Verificación hecha. La suma de las AGEB urbanas de Toluca da 869,426 habitantes; el total del municipio es 910,608. La diferencia es la población rural. Si se suman todas las filas, la cifra sale varias veces más grande.

**Confidencialidad.** En las manzanas, el 21% de los valores de `POB65_MAS` aparece como `*`. En las AGEB aparecen muy pocos `*` (91 de 4,465).

**Preguntas que responde.** Las mismas variables que el ITER, pero dentro de la ciudad:

- «¿Qué AGEB de Toluca tienen más población de 65 años o más?»
- «¿Cuántas manzanas de Ecatepec no tienen ninguna vivienda con internet?»

### 3. Marco Geoestadístico, Censo de Población y Vivienda 2020

Este es el marco que corresponde al censo 2020. Sus claves (`CVEGEO`) coinciden con las del censo.

**URLs** (patrón `.../marcogeo/889463807469/{EE}_{nombre}.zip`):

- Estado de México: `https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/espanol/bvinegi/productos/geografia/marcogeo/889463807469/15_mexico.zip`. Verificado: 226,724,467 bytes, **más de 200 MB**.
- Nacional integrado (solo para referencia, no se usa): `.../889463807469/mg_2020_integrado.zip`, 257,527,530 bytes.
- Otros estados como referencia: CDMX 83 MB, Jalisco 143 MB, Nuevo León 91 MB.

**Cómo usarlo sin descargar los 227 MB.** Un ZIP guarda su índice al final. Con peticiones HTTP `Range` se puede leer ese índice (7 KB) y bajar **solo** las capas que se necesitan. Se probó con Edomex y se descargaron 7.4 MB en total:

| Capa | Archivo | Comprimido |
|---|---|---|
| Entidad | `15ent.shp` | 0.2 MB |
| Municipios | `15mun.shp` | 1.9 MB |
| AGEB urbanas | `15a.shp` | 3.9 MB |
| AGEB rurales | `15ar.shp` | 4.2 MB |
| Localidades amanzanadas | `15l.shp` | 5.5 MB |
| Manzanas (opcional) | `15m.shp` | 40 MB |

Las capas que **no** se bajan son frentes de manzana (`15fm`, 655 MB sin comprimir), ejes de calle (`15e`) y servicios (`15si*`).

**Detalles técnicos comprobados:**

- **Proyección.** Lambert Cónica Conforme ITRF2008 (`MEXICO_ITRF_2008_LCC`, equivalente a EPSG:6372), en metros.
  - El área calculada en esa proyección da 22,227 km² para Edomex, 0.56% menos que la oficial.
  - Reproyectada a una proyección de áreas iguales (EPSG:6933) da 22,351.8 km², que coincide con la cifra oficial de 22,351 km².
- **Codificación del DBF.** Es `ISO 88591`. En DuckDB se lee con `open_options=['ENCODING=ISO-8859-1']`; con `LATIN1` falla.
- **AGEB urbanas en AGEB rurales.** 145 de las 4,465 AGEB del censo urbano de Edomex (488,431 habitantes) **no** están en la capa urbana `15a`. Sí están en la capa rural `15ar`, con la clave `ENT+MUN+AGEB` de 9 caracteres. El cruce debe probar las dos capas.

**Alternativa descartada por ahora.** El servicio web del INEGI `gaia.inegi.org.mx/wscatgeo/v2/geo/...` entrega GeoJSON por municipio y AGEB. El 16-dic respondía con un error de base de datos interna (`PSQLException`), así que no es confiable como fuente principal. Además, sirve el marco **vigente**, no el de 2020.

**Preguntas que responde.** Todo lo espacial:

- áreas y densidades;
- municipios vecinos;
- distancias;
- los mapas de las respuestas.

### 4. DENUE (Directorio Estadístico Nacional de Unidades Económicas), edición 11/2026

**Descarga masiva sin token.** Viene en un ZIP por sector SCIAN, a nivel nacional. Patrón: `https://www.inegi.org.mx/contenidos/masiva/denue/denue_00_{sector}_csv.zip`.

- Sectores verificados (tamaño del ZIP):
  - `11` (1.8 MB), `21`, `22`, `23` (2.9 MB);
  - `31-33` (61.9 MB), `43` (19.5 MB);
  - `46111` (64.9 MB), `46112-46311` (56.8 MB), `46321-46531` (62.1 MB), `46591-46911` (64.2 MB);
  - `48-49`, `51`, `52`, `53`, `54`, `55`, `56`;
  - `61` (16.6 MB), `62` (28.7 MB);
  - `71`, `72_1` (52.6 MB), `72_2` (28.1 MB);
  - `81_1` (53.4 MB), `81_2` (42.2 MB), `93`.
- Ninguno pasa de 70 MB. También existe la versión en shapefile (`denue_00_62_shp.zip`, 56.9 MB).
- Los patrones por entidad (`denue_15_csv.zip`) **ya no existen**: devuelven la página HTML de error.
- Página oficial: `https://www.inegi.org.mx/app/descarga/?ti=6`.

**Contenido.** Se probó con el sector 62 (servicios de salud): 282,327 establecimientos y 43 columnas.

- Columnas útiles:
  - `CODIGO_ACT` (SCIAN a 6 dígitos);
  - `NOMBRE_ACT`;
  - `PER_OCU` (estrato de personal ocupado: «0 a 5 personas» … «251 y más personas»);
  - `CVE_ENT`, `CVE_MUN`, `CVE_LOC`, `CVE_AGEB`, `CVE_MZA`;
  - `LATITUD`, `LONGITUD`, `FECHA_ALTA`.
- Columnas que **no se cargan**: `NOM_ESTAB`, `RAZ_SOCIAL`, `TELEFONO`, `CORREOELEC`, `WWW` y la dirección completa.
- **Codificación mezclada.** La mayor parte del archivo es UTF-8, pero hay bytes sueltos en Windows-1252. `iconv` desde CP1252 falla, y DuckDB lo rechaza como `latin-1`. Hay que decodificar línea por línea: UTF-8 y, si falla, CP1252.

**Advertencia.** El DENUE se actualiza (la edición 11/2026 se publicó el 25-nov-2026). Las respuestas de la evaluación se fijan a **una edición** y se guarda cuál fue.

**Preguntas que responde.**

- «¿Cuántos consultorios médicos hay en Toluca?»
- «¿Qué municipios de más de 100 mil habitantes tienen más consultorios por cada 10 mil habitantes?»

### 5. CONAPO: Índices de marginación 2020

**Página oficial:** `https://www.gob.mx/conapo/documentos/indices-de-marginacion-2020-284372`

**URLs directas** (todas verificadas, sin cuenta):

| Nivel | URL | Tamaño |
|---|---|---|
| Entidad | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Entidad_Federativa/IME_2020.xls` | 60 KB |
| Municipio | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Municipio/IMM_2020.xlsx` | 1.1 MB |
| Localidad | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Localidad/IML_2020.zip` | 13.6 MB |
| AGEB urbana | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Marginacion/IMU_2020.zip` | 16.0 MB (dentro, un XLS de 40 MB) |
| Colonia | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Colonia/IMC_2020.zip` | 43.4 MB |
| Colonia (shapefile) | `https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Colonia/imc2020_shp.zip` | 38.0 MB |

**Espejo en datos.gob.mx:** el conjunto `indices_marginacion` (`https://www.datos.gob.mx/dataset/indices_marginacion`) trae los mismos archivos en CSV, con licencia **Creative Commons Atribución 4.0**. Sus archivos (`repodatos.atdt.gob.mx/...`) respondieron `403` a `curl` el 16-dic. Por eso la fuente principal es la URL directa de CONAPO.

**Detalles comprobados:**

- El archivo municipal tiene una hoja de portada. Los datos están en la hoja `IMM_2020`:
  - columnas `CVE_ENT`, `CVE_MUN` (5 dígitos, ya concatenado), `POB_TOT`, `ANALF`, `SBASC`, `OVSDE`, `OVSEE`, `OVSAE`, `OVPT`, `VHAC`, `PL.5000`, `PO2SM`, `IM_2020`, `GM_2020` e `IMN_2020`;
  - 2,469 municipios.
- El de AGEB está en la hoja `IMU_2020`: 50,790 AGEB urbanas, con clave `CVE_AGEB` de 13 caracteres, igual al `CVEGEO` del censo. Las 4,162 de Edomex cruzan al 100% con el censo.
- **Ojo con el sentido del índice.** Con el método DP2 de 2020, un `IM_2020` **más alto significa menos marginación**. Por ejemplo, Aguascalientes capital tiene 60.3 y grado «Muy bajo». «Los más marginados» se ordenan por `IM_2020 ASC` o se filtran por `GM_2020`.
- En la hoja de AGEB, el orden de las columnas de la portada no coincide con el de la hoja de datos (por ejemplo, `OVHAC`). Hay que leer siempre por nombre de columna.

**Preguntas que responde.**

- «¿Qué municipios del Edomex tienen mayor marginación?»
- «¿Cuánta población sin afiliación a la salud vive en AGEB de marginación alta o muy alta en Toluca?»

## Licencias y cómo citar

### Términos de Libre Uso de la Información del INEGI

`https://www.inegi.org.mx/inegi/terminos.html` aplica a las fuentes 1 a 4; lo citan los metadatos del propio DENUE.

**Se permite:**

- copiar y distribuir, sin alterar ni quitar los metadatos;
- difundir y publicar;
- adaptar y reordenar;
- extraer total o parcialmente;
- explotarla comercialmente como insumo de otros productos.

**Obligaciones:**

- **Dar crédito**, con el formato: «Fuente: INEGI, *nombre del producto*», y la fecha de actualización si aplica.
- **Avisar al usuario final** de cualquier análisis o transformación hecha a los datos, sin que parezca que la hizo el INEGI.
- **No dar a entender** que el INEGI avala o patrocina el proyecto. Por eso el nombre del proyecto **no debe incluir «INEGI»**.

### CONAPO

Los datos están publicados en datos.gob.mx con licencia **CC BY 4.0** (`https://creativecommons.org/licenses/by/4.0/`). Se citan como «Fuente: CONAPO, Índices de marginación 2020».

### Implementación

Cada respuesta del agente termina con una línea de fuentes. Ejemplo: «Fuente: INEGI, Censo de Población y Vivienda 2020 (ITER); CONAPO, Índice de marginación 2020. Cálculos propios.». Esa línea **la arma el código a partir de las tablas usadas**, no el modelo. Los mapas llevan la misma leyenda.

## Fuentes revisadas y no elegidas (por ahora)

- **SCINCE 2020.** Es una aplicación de escritorio para Windows. Sus paquetes son `.exe` por entidad (`gaia.inegi.org.mx/scince2020desktop/...`), así que no es una descarga abierta en formato estándar. Sus variables ya vienen en las fuentes 1 a 3, y no aporta nada que no tengamos.
- **API del DENUE con token.** Está excluida por regla; la descarga masiva cubre lo mismo.
- **datos.gob.mx (otros conjuntos).** Tiene conjuntos útiles para fases futuras, todos con CC BY 4.0, pero sus descargas en `repodatos.atdt.gob.mx` dieron `403` a clientes automáticos. Ejemplos:
  - CONAPO «Índice de calidad del entorno 2020», por municipio y localidad;
  - SEDATU «Rezago habitacional 2024».
- **Censo 2020, cuestionario ampliado (muestra).** Trae ingreso, ocupación y migración, pero solo es representativo por municipio y tiene márgenes de error. Queda como extensión; mezclarlo con el básico complica la evaluación.

## Alcance de la versión 1

- **Geografía.** Estado de México completo:
  - 125 municipios;
  - 4,894 localidades;
  - 4,465 AGEB urbanas;
  - 136,907 manzanas.
- **Escalado.** El código de carga acepta cualquier clave de entidad, así que escalar a todo el país es cuestión de tiempo de descarga (unos 250 MB de censo y unos 7 MB de capas por entidad), no de rediseño.
- **Espacio en disco de la base DuckDB de Edomex.** El prototipo de verificación ocupó 59 MB. Incluye censo municipal, de localidad, de AGEB y de manzana, polígonos de municipios y AGEB urbanas, CONAPO y conteos del DENUE de salud. Con los polígonos de manzana y todos los sectores del DENUE se estiman unos 150 MB.
