"""buscar_lugar: nombres oficiales, apodos, adornos, homónimos y errores de dedo."""

from __future__ import annotations

import duckdb
import pytest

from pregunta_al_censo.catalogo import normalizar
from pregunta_al_censo.herramientas.lugares import buscar_lugar, limpiar_nombre
from pregunta_al_censo.herramientas.sql_seguro import EjecutorSeguro

MUNICIPIOS = [
    ("15012", "Atizapán", 12984),
    ("15013", "Atizapán de Zaragoza", 523674),
    ("15025", "Chalco", 400057),
    ("15033", "Ecatepec de Morelos", 1645352),
    ("15040", "Ixtapan de la Sal", 36911),
    ("15041", "Ixtapan del Oro", 6475),
    ("15056", "Morelos", 33164),
    ("15058", "Nezahualcóyotl", 1077208),
    ("15064", "El Oro", 36937),
    ("15106", "Toluca", 910608),
    ("15122", "Valle de Chalco Solidaridad", 391731),
]
# 1,200 localidades de relleno más pobladas que las de prueba: antes solo se miraban las 1,000 más pobladas
LOCALIDADES = [(f"15106{i:04d}", "15106", f"Relleno {i}", 5000 + i, False) for i in range(1, 1201)] + [
    ("150120001", "15012", "Santa Cruz Atizapán", 9000, False),
    ("150580001", "15058", "Ciudad Nezahualcóyotl", 1072676, False),
    ("151060001", "15106", "Toluca de Lerdo", 223876, False),
    ("150250055", "15025", "San José", 40, False),
    ("150640077", "15064", "San José", 35, False),
    ("150410012", "15041", "Doxtejé Centro", 12, False),
    ("150250099", "15025", "San José Chalmita", 8, False),
    ("150259998", "15025", "Localidades de una vivienda", 31, True),
]


@pytest.fixture(scope="module")
def ej_lugares(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("lugares") / "lugares.duckdb"
    con = duckdb.connect(str(ruta))
    con.sql("CREATE TABLE municipio (cvegeo VARCHAR, NOM_MUN VARCHAR, POBTOT BIGINT)")
    con.executemany("INSERT INTO municipio VALUES (?, ?, ?)", MUNICIPIOS)
    con.sql(
        "CREATE TABLE localidad (cvegeo VARCHAR, cvegeo_mun VARCHAR, NOM_LOC VARCHAR, POBTOT BIGINT, agrupada BOOLEAN)"
    )
    con.executemany("INSERT INTO localidad VALUES (?, ?, ?, ?, ?)", LOCALIDADES)
    con.close()
    return EjecutorSeguro(ruta)


def claves(r: dict) -> list[str]:
    return [c["cvegeo"] for c in r["candidatos"]]


def test_atizapan_ya_no_se_convierte_en_atizapan_de_zaragoza(ej_lugares):
    """Antes: el apodo mandaba «Atizapán» (15012) a Atizapán de Zaragoza (15013), sin aviso."""
    for nombre in ("Atizapán", "atizapan", "ATIZAPÁN", "municipio de Atizapán", "Atizapán, Estado de México"):
        r = buscar_lugar(ej_lugares, nombre)
        assert claves(r)[:2] == ["15012", "15013"], nombre
        assert r["candidatos"][0]["coincidencia"] == "exacta"
        assert "15013" in r["aviso"] and "distintos" in r["aviso"]
    assert claves(buscar_lugar(ej_lugares, "Atizapán de Zaragoza")) == ["15013"]


def test_cada_nombre_oficial_resuelve_a_su_propia_clave(ej_lugares):
    for cve, nombre, _ in MUNICIPIOS:
        for variante in (nombre, nombre.upper(), normalizar(nombre), f"municipio de {nombre}", f"{nombre}, Edomex"):
            assert claves(buscar_lugar(ej_lugares, variante))[0] == cve, variante


def test_apodos_y_adornos(ej_lugares):
    for nombre in ("Neza", "Ciudad Neza", "Cd. Neza", "cd neza", "Ciudad Nezahualcóyotl", "Nezahualcoyotl"):
        assert claves(buscar_lugar(ej_lugares, nombre)) == ["15058"], nombre
    assert claves(buscar_lugar(ej_lugares, "Ecatepec")) == ["15033"]
    assert claves(buscar_lugar(ej_lugares, "Valle de Chalco")) == ["15122"]
    assert claves(buscar_lugar(ej_lugares, "Ixtapan del Oro, Estado de México")) == ["15041"]  # antes: El Oro primero
    assert claves(buscar_lugar(ej_lugares, "municipio de Valle de Chalco Solidaridad")) == ["15122"]  # antes: Chalco
    assert claves(buscar_lugar(ej_lugares, "Ixtapan")) == ["15040", "15041"]
    r = buscar_lugar(ej_lugares, "Chalco")
    assert claves(r) == ["15025", "15122"] and "distintos" in r["aviso"]


def test_nombres_vacios_o_genericos_no_devuelven_ciudades_al_azar(ej_lugares):
    """Antes: «a», «de» o «la» devolvían los municipios más grandes por coincidencia de letras."""
    for nombre in ("a", "de", "la", "", "   ", "de la", "el"):
        r = buscar_lugar(ej_lugares, nombre)
        assert r["candidatos"] == [] and "aviso" in r, nombre
    assert claves(buscar_lugar(ej_lugares, "oro")) == ["15064", "15041"]  # palabra completa, no letras sueltas
    assert claves(buscar_lugar(ej_lugares, "luca")) == []  # «luca» no es «Toluca»


def test_errores_de_dedo_dan_candidatos_aproximados(ej_lugares):
    r = buscar_lugar(ej_lugares, "Nezahualcoyot")
    assert claves(r) == ["15058"] and r["candidatos"][0]["coincidencia"] == "aproximada" and "parecidos" in r["aviso"]
    assert buscar_lugar(ej_lugares, "Guadalajara")["candidatos"] == []


def test_toluca_sigue_avisando_la_ambiguedad(ej_lugares):
    r = buscar_lugar(ej_lugares, "Toluca")
    assert claves(r) == ["15106"] and "localidad" in r["aviso"]


def test_localidades_poco_pobladas_se_encuentran(ej_lugares):
    """Antes: solo se buscaba entre las 1,000 localidades más pobladas (de 5,008) y decía «sin coincidencias»."""
    r = buscar_lugar(ej_lugares, "Doxtejé Centro", "localidad")
    assert claves(r) == ["150410012"] and r["candidatos"][0]["municipio"] == "Ixtapan del Oro"
    assert claves(buscar_lugar(ej_lugares, "San José Chalmita", "localidad")) == ["150250099"]


def test_homonimos_traen_su_municipio_y_se_pueden_acotar(ej_lugares):
    r = buscar_lugar(ej_lugares, "San José", "localidad")
    assert claves(r)[:2] == ["150250055", "150640077"] and {c["municipio"] for c in r["candidatos"][:2]} == {
        "Chalco",
        "El Oro",
    }
    assert "más de un candidato" in r["aviso"]
    assert claves(buscar_lugar(ej_lugares, "San José", "localidad", municipio="El Oro")) == ["150640077"]
    assert claves(buscar_lugar(ej_lugares, "San José", "localidad", municipio="15064")) == ["150640077"]
    assert buscar_lugar(ej_lugares, "San José", "localidad", municipio="Narnia")["candidatos"] == []


def test_muchas_coincidencias_se_cuentan(ej_lugares):
    r = buscar_lugar(ej_lugares, "Relleno", "localidad")
    assert len(r["candidatos"]) == 8 and r["total_coincidencias"] == 1200 and "municipio" in r["aviso"]


def test_filas_agregadas_no_son_lugares(ej_lugares):
    assert buscar_lugar(ej_lugares, "Localidades de una vivienda", "localidad")["candidatos"] == []


def test_neza_como_localidad(ej_lugares):
    assert claves(buscar_lugar(ej_lugares, "Neza", "localidad")) == ["150580001"]


def test_limpiar_nombre():
    assert limpiar_nombre("  Municipio de Ixtapan del Oro, Estado de México ") == "ixtapan del oro"
    assert limpiar_nombre("Cd. Neza") == "ciudad neza"
    assert limpiar_nombre("México") == "mexico"  # nunca se queda vacío por quitar el sufijo
    assert len(limpiar_nombre("x" * 5000)) <= 120


def test_nivel_invalido(ej_lugares):
    assert "error" in buscar_lugar(ej_lugares, "Toluca", "colonia")


# ---------- con la base real ----------


@pytest.mark.datos
def test_los_125_municipios_resuelven_a_su_clave(ej_real):
    """Simulación de los probadores (750 variantes, 8 fallos) en versión corta: 125 municipios x 6 formas."""
    filas = ej_real.consultar("SELECT cvegeo, NOM_MUN FROM municipio ORDER BY cvegeo").filas
    assert len(filas) == 125
    fallos = []
    for cve, nombre in filas:
        formas = (
            nombre,
            nombre.upper(),
            normalizar(nombre),
            f"municipio de {nombre}",
            f"{nombre}, Estado de México",
            f"  {nombre.lower()}  ",
        )
        for forma in formas:
            r = buscar_lugar(ej_real, forma)
            if not r["candidatos"] or r["candidatos"][0]["cvegeo"] != cve:
                fallos.append((forma, claves(r)[:3]))
    assert not fallos, fallos[:10]


@pytest.mark.datos
def test_toda_localidad_se_encuentra_por_su_nombre(ej_real):
    """Antes: de 5,008 localidades solo se alcanzaban las 1,000 más pobladas. Muestra de 400 repartida por tamaño."""
    filas = ej_real.consultar(
        "SELECT l.cvegeo, l.NOM_LOC, m.NOM_MUN FROM localidad l JOIN municipio m ON m.cvegeo = l.cvegeo_mun "
        "WHERE NOT l.agrupada ORDER BY l.POBTOT DESC NULLS LAST, l.cvegeo",
        max_filas=10000,
    ).filas
    assert len(filas) == 4894
    fallos = []
    for cve, nombre, municipio in filas[::12]:
        r = buscar_lugar(ej_real, nombre, "localidad", municipio=municipio, n=50)
        if cve not in claves(r):
            fallos.append((cve, nombre, municipio, claves(r)[:3]))
    assert not fallos, fallos[:10]
