from __future__ import annotations

import http.server
import io
import threading
import zipfile
from pathlib import Path

import pytest

from pregunta_al_censo.datos import descarga
from pregunta_al_censo.datos.zip_remoto import abrir_zip_remoto, extraer_miembros


class ManejadorRango(http.server.BaseHTTPRequestHandler):
    """Servidor mínimo con soporte de ``Range`` (como el del INEGI) y que miente en HEAD."""

    archivos: dict[str, bytes] = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        datos = self.archivos.get(self.path)
        if datos is None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html>no existe</html>")
            return
        rango = self.headers.get("Range")
        if rango:
            ini, fin = rango.split("=")[1].split("-")
            ini = int(ini)
            fin = min(int(fin) if fin else len(datos) - 1, len(datos) - 1)
            cuerpo = datos[ini : fin + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {ini}-{fin}/{len(datos)}")
        else:
            cuerpo = datos
            self.send_response(200)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)


@pytest.fixture()
def servidor():
    ManejadorRango.archivos = {}
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ManejadorRango)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", ManejadorRango.archivos
    s.shutdown()


def zip_bytes(miembros: dict[str, bytes]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in miembros.items():
            z.writestr(n, d)
    return b.getvalue()


def test_zip_remoto_baja_solo_lo_necesario(servidor, tmp_path):
    base, archivos = servidor
    import os

    grande = os.urandom(3_000_000)  # incompresible: simula las capas pesadas que no se necesitan
    archivos["/m.zip"] = zip_bytes({"d/15mun.shp": b"A" * 5000, "d/15mun.dbf": b"B" * 100, "d/15fm.shp": grande})
    n = extraer_miembros(f"{base}/m.zip", ["15mun.shp", "15mun.dbf"], tmp_path)
    assert (tmp_path / "15mun.shp").read_bytes() == b"A" * 5000
    assert not (tmp_path / "15fm.shp").exists()
    assert n < 100_000 < len(archivos["/m.zip"])  # una fracción mínima del ZIP


def test_zip_remoto_miembro_inexistente(servidor, tmp_path):
    base, archivos = servidor
    archivos["/m.zip"] = zip_bytes({"a.txt": b"x"})
    with pytest.raises(FileNotFoundError):
        extraer_miembros(f"{base}/m.zip", ["nada.shp"], tmp_path)


def test_listar_zip_remoto(servidor):
    base, archivos = servidor
    archivos["/m.zip"] = zip_bytes({"a.txt": b"x", "b.txt": b"y"})
    z, f = abrir_zip_remoto(f"{base}/m.zip")
    assert sorted(i.filename for i in z.infolist()) == ["a.txt", "b.txt"]
    assert f.bytes_descargados < len(archivos["/m.zip"]) * 2


def test_tamano_remoto_detecta_html_donde_debia_haber_zip(servidor):
    base, _ = servidor
    with pytest.raises(OSError):
        descarga.tamano_remoto(f"{base}/no_existe.zip")


def test_bajar_rechaza_archivos_de_mas_de_200_mb(monkeypatch, tmp_path):
    monkeypatch.setattr(descarga, "tamano_remoto", lambda url: 226_724_467)
    with pytest.raises(ValueError, match="200 MB"):
        descarga.bajar("http://x/15_mexico.zip", tmp_path / "x.zip")
    assert not (tmp_path / "x.zip").exists()


def test_bajar_archivo_chico(servidor, tmp_path):
    base, archivos = servidor
    archivos["/ok.zip"] = zip_bytes({"a": b"hola"})
    ruta = descarga.bajar(f"{base}/ok.zip", tmp_path / "ok.zip")
    assert zipfile.is_zipfile(ruta)
    assert descarga.bajar(f"{base}/ok.zip", ruta) == ruta  # idempotente


def test_fuentes_yaml_respeta_limite():
    f = descarga.cargar_fuentes()
    assert f["maximo_descarga_mb"] == 200
    assert f["inegi"]["marco_geoestadistico"]["tamano_edomex"] > 200_000_000  # por eso se lee por rangos
    assert len(f["inegi"]["denue"]["sectores"]) == 25


def test_denue_decodifica_mixto_y_solo_guarda_conteos(tmp_path):
    cab = '"ID","CLEE","NOM_ESTAB","RAZ_SOCIAL","CODIGO_ACT","NOMBRE_ACT","PER_OCU","TELEFONO","CORREOELEC","CVE_ENT","CVE_MUN","CVE_LOC","CVE_AGEB","LATITUD","LONGITUD"\n'
    filas = [
        '"1","c","CONSULTORIO DEL DR. PÉREZ","RAZON SA","621111","Consultorios","0 a 5 personas","5551234567","a@b.mx","15","106","0001","0379","19.2","-99.6"\n',
        '"2","c","OTRO","R","621111","Consultorios","0 a 5 personas","5559999999","c@d.mx","15","106","0001","0379","19.2","-99.6"\n',
        '"3","c","FUERA","R","621111","Consultorios","0 a 5 personas","1","e@f.mx","09","002","0001","0001","19.4","-99.1"\n',
    ]
    crudo = (cab + "".join(filas)).encode("utf-8")
    # una línea en Windows-1252 (bytes sueltos no UTF-8), como en el DENUE real
    crudo += '"4","c","ÑANDÚ CAFÉ","R","722515","Cafeterías","11 a 30 personas","1","x@y.mx","15","054","0001","0100","19.2","-99.6"\n'.encode(
        "cp1252"
    )
    ruta = tmp_path / "d.zip"
    ruta.write_bytes(
        zip_bytes({"conjunto_de_datos/denue_inegi_62_.csv": crudo, "diccionario_de_datos/x.csv": b"basura"})
    )
    cuentas, nombres = descarga.contar_denue_zip(ruta, "15")
    assert cuentas[("106", "0001", "0379", "621111", "0 a 5 personas")] == 2
    assert cuentas[("054", "0001", "0100", "722515", "11 a 30 personas")] == 1
    assert sum(cuentas.values()) == 3  # el de otra entidad no cuenta
    # jamás aparecen nombres de establecimientos, teléfonos ni correos
    texto = repr(cuentas) + repr(nombres)
    for prohibido in ("PÉREZ", "5551234567", "a@b.mx", "RAZON", "ÑANDÚ"):
        assert prohibido not in texto
    assert nombres["621111"] == "Consultorios"


def test_preparar_denue_escribe_solo_columnas_de_conteo(monkeypatch, tmp_path):
    cab = '"CODIGO_ACT","NOMBRE_ACT","PER_OCU","NOM_ESTAB","TELEFONO","CVE_ENT","CVE_MUN","CVE_LOC","CVE_AGEB"\n'
    z = zip_bytes(
        {
            "conjunto_de_datos/d.csv": (
                cab + '"621111","Consultorios","0 a 5 personas","SECRETO","555","15","106","0001","0379"\n'
            ).encode()
        }
    )

    def falso_bajar(url, destino, maximo=200):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        Path(destino).write_bytes(z)
        return destino

    monkeypatch.setattr(descarga, "bajar", falso_bajar)
    fuentes = {
        "maximo_descarga_mb": 200,
        "inegi": {"denue": {"url": "http://x/{sector}.zip", "sectores": ["62", "72_1"], "edicion": "11/2026"}},
    }
    salida = descarga.preparar_denue("15", fuentes, tmp_path / "tmp", tmp_path / "denue_conteos.csv")
    texto = salida.read_text()
    assert texto.splitlines()[0] == "cve_mun,cve_loc,cve_ageb,scian,estrato,n,edicion"
    assert "SECRETO" not in texto and "555" not in texto
    assert "106,0001,0379,621111,0 a 5 personas,2,11/2026" in texto  # dos sectores falsos: cuenta 1 + 1
    assert list((tmp_path / "tmp").glob("*.zip")) == []  # los ZIP se borran
