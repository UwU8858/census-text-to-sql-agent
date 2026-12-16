"""Pruebas de integridad de la base, que se corren al terminar la carga."""

from __future__ import annotations

import duckdb


def verificar(con: duckdb.DuckDBPyConnection, esperados_municipios: int = 125) -> list[tuple[str, bool, str]]:
    """Devuelve una lista de (nombre, ok, detalle)."""

    def q(s: str):
        return con.sql(s).fetchall()[0]

    res: list[tuple[str, bool, str]] = []

    (n,) = q("SELECT count(*) FROM municipio")
    res.append(("Número de municipios", n == esperados_municipios, f"{n} (esperados {esperados_municipios})"))

    (n,) = q("SELECT count(*) FROM municipio WHERE geom IS NULL")
    res.append(("Todos los municipios tienen polígono", n == 0, f"{n} sin polígono"))

    (n, t) = q("SELECT count(*), count(*) FILTER (WHERE geom IS NULL) FROM ageb")
    res.append(("Todas las AGEB del censo tienen polígono (capa urbana o rural)", t == 0, f"{t} de {n} sin polígono"))

    # El ITER publica los totales de municipio y de localidad por separado y no siempre cuadran
    # (en Edomex la suma de localidades excede 0.04% al estado; Otumba, 2.6%). Se vigila que no se disparen.
    (peor,) = q("""
        SELECT max(abs(l.s - m.POBTOT) * 100.0 / m.POBTOT) FROM municipio m
        JOIN (SELECT cvegeo_mun, sum(POBTOT) s FROM localidad GROUP BY 1) l ON l.cvegeo_mun = m.cvegeo
    """)
    res.append(
        (
            "Población municipal ~ suma de sus localidades (diferencia < 3%)",
            (peor or 0) < 3,
            f"diferencia máxima {peor:.2f}%",
        )
    )

    (excede,) = q("""
        SELECT count(*) FROM municipio m JOIN (SELECT cvegeo_mun, sum(POBTOT) s FROM ageb GROUP BY 1) a
        ON a.cvegeo_mun = m.cvegeo WHERE a.s > m.POBTOT
    """)
    res.append(
        (
            "Suma de AGEB urbanas <= población del municipio (el resto es población rural)",
            excede == 0,
            f"{excede} municipios donde la suma excede el total",
        )
    )

    (tot,) = q("SELECT sum(POBTOT) FROM municipio")
    (est,) = q("SELECT POBTOT FROM entidad")
    res.append(("Población estatal = suma de municipios", tot == est, f"{tot} frente a {est}"))

    (a,) = q("SELECT sum(area_km2) FROM municipio")
    (oficial,) = q("SELECT area_km2 FROM entidad")
    err = abs(a - oficial) / oficial
    res.append(("Área total en EPSG:6933 coincide con la de la entidad (<0.1%)", err < 0.001, f"error {err:.5%}"))

    (ceros_falsos,) = q("SELECT count(*) FROM manzana WHERE POBTOT IS NOT NULL AND POB65_MAS IS NULL")
    res.append(
        (
            "Los datos protegidos (*) quedaron en NULL, no en 0",
            ceros_falsos > 0,
            f"{ceros_falsos} manzanas con POB65_MAS protegido",
        )
    )

    tablas = {r[0] for r in con.sql("SHOW TABLES").fetchall()}
    if "denue_conteo" in tablas:
        cols = {r[0].lower() for r in con.sql("DESCRIBE denue_conteo").fetchall()}
        prohibidas = {"nom_estab", "raz_social", "telefono", "correoelec", "www", "latitud", "longitud", "nombre"}
        res.append(
            (
                "DENUE solo trae conteos (sin nombres, teléfonos ni coordenadas)",
                not (cols & prohibidas),
                str(sorted(cols)),
            )
        )
    return res
