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
    ("15009", "Amecameca", 53441),
    ("15011", "Atenco", 75489),
    ("15054", "Metepec", 242307),
    ("15070", "La Paz", 304088),
    ("15076", "San Mateo Atenco", 97418),
    ("15104", "Tlalnepantla de Baz", 672202),
    ("15113", "Villa Guerrero", 69086),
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
    ("150130001", "15013", "Ciudad López Mateos", 523065, False),
    ("150700001", "15070", "Los Reyes Acaquilpan", 85359, False),
    ("150090001", "15009", "Amecameca de Juárez", 34000, False),
    ("150670018", "15025", "La Y", 120, False),
    ("150250301", "15025", "Barrio de México", 300, False),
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


# ---------- ronda 2: errores de dedo, otros estados, cabeceras y palabras que sobran ----------


@pytest.mark.parametrize(
    "escrito,esperado",
    [
        ("ecatepc de morelos", "15033"),  # antes: Morelos (15056), sin aviso
        ("ecatapec de morelos", "15033"),
        ("ecaatepec de morelos", "15033"),
        ("atizapan d zaragoza", "15013"),  # antes: Atizapán (15012), sin aviso
        ("atizapan de aragoza", "15013"),
        ("san mate atenco", "15076"),  # antes: Atenco (15011), sin aviso
        ("sann mateo atenco", "15076"),
        ("son mateo atenco", "15076"),
        ("valel de chalco solidaridad", "15122"),  # antes: Chalco (15025), sin aviso
        ("valle d chalco solidaridad", "15122"),
        ("vallle de chalco solidaridad", "15122"),
        ("valle de chalco silidaridad", "15122"),
    ],
)
def test_un_error_de_dedo_no_manda_a_otro_municipio_sin_aviso(ej_lugares, escrito, esperado):
    r = buscar_lugar(ej_lugares, escrito)
    assert claves(r)[0] == esperado, r
    assert r["candidatos"][0]["coincidencia"] == "aproximada" and "parecidos" in r["aviso"]


@pytest.mark.parametrize(
    "escrito,esperado",
    [
        ("amceameca", "15009"),  # antes: sin coincidencias
        ("ameiameca", "15009"),
        ("Ecatepc", "15033"),  # error de dedo en el apodo
        ("Tlanepantla", "15104"),
        ("Tlalnepantal", "15104"),
        ("Nezahualcoyot", "15058"),
    ],
)
def test_errores_de_dedo_en_nombres_y_apodos(ej_lugares, escrito, esperado):
    r = buscar_lugar(ej_lugares, escrito)
    assert claves(r)[:1] == [esperado] and r["candidatos"][0]["coincidencia"] == "aproximada", r
    assert "parecidos" in r["aviso"]


@pytest.mark.parametrize(
    "escrito,esperado",
    [
        ("Netza", "15058"),
        ("Tlalne", "15104"),
        ("Los Reyes", "15070"),
        ("Los Reyes La Paz", "15070"),
        ("Ciudad López Mateos", "15013"),  # la cabecera municipal también nombra al municipio
        ("Los Reyes Acaquilpan", "15070"),
        ("Amecameca de Juárez", "15009"),
        ("Toluca de Lerdo", "15106"),
    ],
)
def test_apodos_populares_y_cabeceras(ej_lugares, escrito, esperado):
    r = buscar_lugar(ej_lugares, escrito)
    assert claves(r) == [esperado] and r["candidatos"][0]["coincidencia"] == "apodo", r


@pytest.mark.parametrize(
    "escrito,clave,estado",
    [
        ("Toluca, Jalisco", "15106", "Jalisco"),
        ("Metepec, Hidalgo", "15054", "Hidalgo"),
        ("Metepec Hidalgo", "15054", "Hidalgo"),
        ("Toluca, CDMX", "15106", "Ciudad de México"),
        ("Chalco, Ciudad de México", "15025", "Ciudad de México"),
    ],
)
def test_otro_estado_en_el_nombre_se_avisa(ej_lugares, escrito, clave, estado):
    """Antes: «Toluca, Jalisco» devolvía Toluca (15106) como si nada."""
    r = buscar_lugar(ej_lugares, escrito)
    assert claves(r)[0] == clave and estado in r["aviso"] and "solo cubre el Estado de México" in r["aviso"], r


@pytest.mark.parametrize("escrito", ["Ciudad de México", "CDMX", "Jalisco", "Nuevo León", "cd. de méxico", "D.F."])
def test_otro_estado_solo_no_da_candidatos(ej_lugares, escrito):
    r = buscar_lugar(ej_lugares, escrito)
    assert r["candidatos"] == [] and "solo cubre el Estado de México" in r["aviso"], r


def test_un_estado_que_tambien_es_municipio_se_aclara(ej_lugares):
    r = buscar_lugar(ej_lugares, "Morelos")
    assert claves(r)[0] == "15056" and "otro estado" in r["aviso"]
    r = buscar_lugar(ej_lugares, "Guerrero")
    assert claves(r) == ["15113"] and "otro estado" in r["aviso"]
    assert "otro estado" not in buscar_lugar(ej_lugares, "Ecatepec de Morelos").get("aviso", "")
    assert "otro estado" not in buscar_lugar(ej_lugares, "Villa Guerrero").get("aviso", "")


@pytest.mark.parametrize("nivel", ["municipio", "localidad"])
@pytest.mark.parametrize("escrito", ["México", "Estado de México", "Edomex", "edo. de méx."])
def test_el_nombre_del_estado_no_es_un_lugar(ej_lugares, escrito, nivel):
    """Antes: «México» como localidad devolvía «Barrio de México»."""
    r = buscar_lugar(ej_lugares, escrito, nivel)
    assert r["candidatos"] == [] and "125 municipios" in r["aviso"], r


def test_las_palabras_que_sobran_se_avisan(ej_lugares):
    """Antes: «Toluca centro» devolvía Toluca sin decir que «centro» no se había reconocido."""
    r = buscar_lugar(ej_lugares, "Toluca centro")
    assert claves(r) == ["15106"] and "«centro»" in r["aviso"] and r["candidatos"][0]["coincidencia"] == "parcial"
    r = buscar_lugar(ej_lugares, "zona metropolitana de Toluca")
    assert claves(r) == ["15106"] and "zona metropolitana" in r["aviso"]
    assert "no se reconoció" not in buscar_lugar(ej_lugares, "Ixtapan").get("aviso", "")


def test_nombre_oficial_corto_se_encuentra(ej_lugares):
    """Antes: «La Y» (localidad oficial) se rechazaba por «demasiado corto» antes de buscarla."""
    r = buscar_lugar(ej_lugares, "La Y", "localidad")
    assert claves(r) == ["150670018"] and r["candidatos"][0]["coincidencia"] == "exacta"


def test_sin_coincidencias_recuerda_la_cobertura(ej_lugares):
    r = buscar_lugar(ej_lugares, "Guadalajara")
    assert r["candidatos"] == [] and "solo cubre el Estado de México" in r["aviso"]


def test_una_clave_tambien_se_resuelve(ej_lugares):
    r = buscar_lugar(ej_lugares, "15106")
    assert claves(r) == ["15106"] and r["candidatos"][0]["nombre"] == "Toluca"
    assert claves(buscar_lugar(ej_lugares, "150670018", "localidad")) == ["150670018"]
    assert buscar_lugar(ej_lugares, "99999")["candidatos"] == []


def test_adornos_del_estado_abreviados(ej_lugares):
    for escrito in ("Toluca, Edo. de Méx.", "Toluca, Estado de Méx.", "Toluca Edo. Méx", "Toluca, Méx."):
        r = buscar_lugar(ej_lugares, escrito)
        assert claves(r) == ["15106"] and r["candidatos"][0]["coincidencia"] == "exacta", escrito
        assert "no se reconoció" not in r["aviso"]


def _errores_de_dedo(nombre: str) -> set[str]:
    """Todas las variantes a una tecla de distancia: letra borrada, duplicada o intercambiada con la siguiente."""
    v = set()
    for i, c in enumerate(nombre):
        if c == " ":
            continue
        v.add(nombre[:i] + nombre[i + 1 :])
        v.add(nombre[:i] + c + nombre[i:])
        if i + 1 < len(nombre) and nombre[i + 1] != " " and nombre[i + 1] != c:
            v.add(nombre[:i] + nombre[i + 1] + c + nombre[i + 2 :])
    v.discard(nombre)
    return v


def test_simulacion_de_errores_de_dedo(ej_lugares):
    """Cada variante a una tecla de cada nombre: nunca otro municipio sin aviso, y casi siempre el correcto."""
    from pregunta_al_censo.herramientas.lugares import ALIAS

    oficiales = {normalizar(n): c for c, n, _ in MUNICIPIOS}
    total = aciertos = 0
    for nombre, cve in oficiales.items():
        for v in sorted(_errores_de_dedo(nombre)):
            if v in oficiales or v in ALIAS:
                continue
            r = buscar_lugar(ej_lugares, v)
            total += 1
            aciertos += claves(r)[:1] == [cve]
            if claves(r) and cve not in claves(r):
                assert "parecidos" in r["aviso"] or "no se reconoció" in r["aviso"], (v, r)
    assert total > 500 and aciertos / total > 0.97, (aciertos, total)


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


@pytest.mark.datos
def test_simulacion_de_errores_de_dedo_con_los_125_municipios(ej_real):
    """Simulación de los probadores (5,800 variantes a una tecla de los 125 nombres y los apodos; antes 3% iba a
    OTRO municipio sin aviso), en versión corta: una de cada seis variantes."""
    from pregunta_al_censo.herramientas.lugares import ALIAS

    oficiales = {normalizar(n): c for c, n in ej_real.consultar("SELECT cvegeo, NOM_MUN FROM municipio").filas}
    objetivos = list(oficiales.items()) + [(a, oficiales[o]) for a, o in ALIAS.items() if o in oficiales]
    variantes = [(v, cve) for nombre, cve in objetivos for v in sorted(_errores_de_dedo(nombre))]
    total = aciertos = 0
    for v, cve in variantes[::6]:
        if v in oficiales or v in ALIAS:
            continue
        r = buscar_lugar(ej_real, v)
        total += 1
        aciertos += claves(r)[:1] == [cve]
        if claves(r) and cve not in claves(r):
            assert "parecidos" in r["aviso"] or "no se reconoció" in r["aviso"], (v, r)
    assert total > 600 and aciertos / total > 0.98, (aciertos, total)


@pytest.mark.datos
def test_cabeceras_y_trampas_con_la_base_real(ej_real):
    casos = {
        "Ciudad López Mateos": "15013",
        "Los Reyes": "15070",
        "Los Reyes Acaquilpan": "15070",
        "Texcoco de Mora": "15099",
        "Santiago Tianguistenco": "15101",
        "Xico": "15122",
        "Tlalne": "15104",
        "Netza": "15058",
        "Ecatepc": "15033",
        "Tlanepantla": "15104",
        "amceameca": "15009",
        "15106": "15106",
    }
    for escrito, cve in casos.items():
        assert claves(buscar_lugar(ej_real, escrito))[:1] == [cve], escrito
    for escrito in ("Ciudad de México", "CDMX", "Puebla", "Guadalajara", "Iztapalapa", "México", "Hidalgo"):
        assert buscar_lugar(ej_real, escrito)["candidatos"] == [], escrito
    assert claves(buscar_lugar(ej_real, "La Y", "localidad")) == ["150670018"]
    assert buscar_lugar(ej_real, "México", "localidad")["candidatos"] == []
    assert "Jalisco" in buscar_lugar(ej_real, "Toluca, Jalisco")["aviso"]
