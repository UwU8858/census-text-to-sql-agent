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
