from __future__ import annotations

import pytest

from pregunta_al_censo.herramientas.mapa import MapaError, hacer_mapa


def test_png_municipios(ej, tmp_path):
    m = hacer_mapa(
        ej,
        "SELECT cvegeo, 100.0 * VPH_INTER / VIVPAR_HAB AS pct_internet FROM municipio",
        "Internet",
        tmp_path / "a.png",
        tablas={"municipio"},
    )
    assert m.ruta.exists() and m.ruta.stat().st_size > 2000
    assert m.n_poligonos == 3 and m.n_sin_dato == 1 and m.nivel == "municipio"  # Gamma: dato protegido (NULL) -> gris


def test_png_ageb_con_aviso_de_conteo(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, POBTOT AS habitantes FROM ageb", "Habitantes", tmp_path / "b.png")
    assert m.nivel == "ageb" and "conteo absoluto" in m.aviso


def test_html(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "X", tmp_path / "c.html", tablas={"municipio"})
    html = m.ruta.read_text(encoding="utf-8")
    assert "Fuente: INEGI" in html and "leaflet" in html.lower()


def test_errores_claros(ej, tmp_path):
    with pytest.raises(MapaError, match="cvegeo"):
        hacer_mapa(ej, "SELECT NOM_MUN, POBTOT FROM municipio", "x", tmp_path / "d.png")
    with pytest.raises(MapaError, match="filas"):
        hacer_mapa(ej, "SELECT cvegeo, POBTOT FROM municipio WHERE 1 = 0", "x", tmp_path / "d.png")
    with pytest.raises(MapaError, match="5 dígitos"):
        hacer_mapa(ej, "SELECT cvegeo, POBTOT FROM localidad", "x", tmp_path / "d.png")


# ---------- ronda de calidad: fuentes, escape, duplicados, DECIMAL, marginación ----------


def test_el_mapa_cita_el_denue_cuando_dibuja_datos_del_denue(ej, tmp_path):
    """Antes: el servidor no pasaba las tablas y el pie decía solo Censo, CONAPO y Marco."""
    m = hacer_mapa(
        ej, "SELECT cvegeo, consultorios_medicos FROM municipio_metricas", "Consultorios", tmp_path / "f.html"
    )
    assert "DENUE" in m.fuentes and "DENUE" in m.ruta.read_text(encoding="utf-8")
    assert "CONAPO, Índice" not in m.fuentes  # y no cita de más: la consulta no usa marginación
    m = hacer_mapa(ej, "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "X", tmp_path / "g.png")
    assert "DENUE" not in m.fuentes and "Marco Geoestadístico" in m.fuentes


def test_titulo_y_alias_con_html_no_se_ejecutan(ej, tmp_path):
    malo = "<img src=x onerror=alert(1)>"
    m = hacer_mapa(
        ej, f'SELECT cvegeo, POBTOT AS "{malo}" FROM municipio', malo + "<script>alert(1)</script>", tmp_path / "x.html"
    )
    texto = m.ruta.read_text(encoding="utf-8")
    assert "<img src=x" not in texto and "<script>alert(1)" not in texto
    assert "&lt;img src=x" in texto
    assert '<html lang="es">' in texto


def test_cvegeo_repetido_se_rechaza(ej, tmp_path):
    with pytest.raises(MapaError, match="varias filas"):
        hacer_mapa(ej, "SELECT a.cvegeo, b.POBTOT FROM municipio a, municipio b", "dup", tmp_path / "d.png")


def test_acepta_decimal_y_descarta_nan(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, 1.5::DECIMAL(5,2) AS pct_v FROM municipio", "d", tmp_path / "e.png")
    assert m.n_poligonos == 3 and m.n_sin_dato == 0
    m = hacer_mapa(
        ej,
        "SELECT cvegeo, CASE WHEN cvegeo = '15001' THEN 'nan'::DOUBLE ELSE POBTOT END AS pct_v FROM municipio",
        "n",
        tmp_path / "n.png",
    )
    assert m.n_sin_dato == 1


def test_titulo_con_signos_de_pesos_no_truena(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "$x^{ $ costo en $", tmp_path / "p.png")
    assert m.ruta.stat().st_size > 2000


def test_marginacion_se_pinta_al_reves_y_lo_dice(ej, tmp_path):
    """IM_2020 más alto = MENOS marginado: el color más oscuro debe ser el más marginado, y debe avisarse."""
    from pregunta_al_censo.herramientas import mapa

    datos = mapa.preparar(ej, "SELECT cvegeo, IM_2020 AS indice_marginacion FROM municipio")
    colores, _, clase = mapa._clasificar(datos)
    por_clave = dict(zip(datos.gdf["cvegeo"], clase, strict=True))

    def oscuridad(hex_):  # menor suma RGB = más oscuro
        return -sum(int(hex_[i : i + 2], 16) for i in (1, 3, 5))

    # Gamma (15003, IM 40, «Muy alto») es el más marginado; Alfa (15001, IM 60) el menos
    assert oscuridad(colores[por_clave["15003"]]) > oscuridad(colores[por_clave["15001"]])
    m = hacer_mapa(
        ej, "SELECT cvegeo, IM_2020 AS indice_marginacion FROM municipio", "Marginación", tmp_path / "m.html"
    )
    assert "MENOS marginación" in m.aviso and "MÁS marginación" in m.ruta.read_text(encoding="utf-8")
    # con otro nombre de columna no se puede rotular solo, pero se avisa
    m = hacer_mapa(ej, "SELECT cvegeo, IM_2020 AS valor FROM municipio", "Marginación", tmp_path / "m2.png")
    assert "MENOS" in m.aviso
    # la severidad ya va en el sentido intuitivo: sin inversión
    datos = mapa.preparar(ej, "SELECT cvegeo, -IM_2020 AS marginacion_severidad FROM municipio")
    colores, _, clase = mapa._clasificar(datos)
    por_clave = dict(zip(datos.gdf["cvegeo"], clase, strict=True))
    assert oscuridad(colores[por_clave["15003"]]) > oscuridad(colores[por_clave["15001"]])


def test_superficie_no_dispara_el_aviso_de_conteo(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, area_km2 FROM municipio", "Superficie", tmp_path / "s.png")
    assert "conteo" not in m.aviso


def test_la_leyenda_usa_el_nombre_de_la_metrica():
    from pregunta_al_censo.herramientas.mapa import _rotulo

    assert _rotulo("pct_viviendas_internet").startswith("Porcentaje de viviendas particulares habitadas con internet")
    assert "(%)" in _rotulo("pct_viviendas_internet") and _rotulo("columna_propia") == "columna_propia"


@pytest.mark.datos
def test_mapa_estatal_por_ageb_dibuja_todas(ej_real, tmp_path):
    """Antes: 1,000 de 4,465 AGEB, sin aviso (LIMIT 1000 fijo)."""
    m = hacer_mapa(ej_real, "SELECT cvegeo, pct_viviendas_internet FROM ageb_metricas", "Internet", tmp_path / "a.png")
    assert m.n_poligonos == 4465


# ---------- ronda 2: el texto de fuera no pasa por plantillas ----------


@pytest.mark.parametrize(
    "carga",
    [
        "C{{'pwn'|upper}}D",
        "{{ cycler.__init__.__globals__ }}",
        "{% for x in range(3) %}z{% endfor %}",
        "{# comentario #} llaves {{ sueltas",
        "{% raw %}",
        "{% endraw %}{{'pwn'|upper}}",
    ],
)
def test_titulo_y_alias_no_se_evaluan_como_plantilla(ej, tmp_path, carga):
    """Antes: `folium.Element` compilaba el título y el alias como plantilla Jinja2 (ejecución de código)."""
    alias = carga.replace('"', "")
    m = hacer_mapa(ej, f'SELECT cvegeo, POBTOT AS "{alias}" FROM municipio', carga, tmp_path / "ssti.html")
    texto = m.ruta.read_text(encoding="utf-8")
    assert "PWN" not in texto and "zzz" not in texto  # (los ids de folium son hexadecimales: no usar números)
    import html as _html

    assert texto.count(_html.escape(carga)) >= 3  # <title>, <h1> y el rótulo de la leyenda, tal cual se escribió


def test_el_html_no_trae_marcadores_sin_sustituir(ej, tmp_path):
    m = hacer_mapa(ej, "SELECT cvegeo, POBTOT AS pct_x FROM municipio", "pac-marca-0 {{x}}", tmp_path / "m.html")
    texto = m.ruta.read_text(encoding="utf-8")
    assert "pac-marca-0 {{x}}" in texto and "PACMARCA" not in texto


def test_los_nombres_del_geojson_no_llevan_llaves():
    """folium evalúa como plantilla hasta las propiedades del GeoJSON: los nombres van sin llaves literales."""
    from pregunta_al_censo.herramientas.mapa import _sin_llaves

    assert _sin_llaves("San {{7*191}} {% x %}") == "San &#123;&#123;7*191&#125;&#125; &#123;% x %&#125;"
