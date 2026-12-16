"""Línea de comandos: ``pregunta-al-censo``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .catalogo import normalizar
from .datos.descarga import DATOS

AVISO_SIN_MODELO = (
    "Modo sin modelo: esta pregunta no está en el banco de evaluación, así que no hay una consulta de referencia que "
    "ejecutar. Para preguntas libres usa `--modelo claude-opus-5-5` (necesita la credencial de Anthropic en el entorno; "
    'se activa en la fase 2). Mientras tanto puedes usar `pregunta-al-censo sql "SELECT ..."`.'
)


def _ruta_db(args) -> Path:
    ruta = Path(args.db) if getattr(args, "db", None) else DATOS / "mx.duckdb"
    if not ruta.exists():
        sys.exit(f"No existe {ruta}. Corre primero: pregunta-al-censo datos --entidad 15")
    return ruta


def _imprimir_resultado(r) -> None:
    print(" | ".join(r.columnas))
    for f in r.filas:
        print(" | ".join("" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v)) for v in f))
    if r.truncado:
        print("(resultado truncado)")


def cmd_datos(args) -> int:
    from .datos import preparar_todo

    preparar_todo(args.entidad, Path(args.datos), con_denue=not args.sin_denue)
    return 0


def cmd_ask(args) -> int:
    from .esquema import linea_fuentes
    from .evaluacion.banco import cargar_preguntas
    from .herramientas.sql_seguro import EjecutorSeguro

    ej = EjecutorSeguro(_ruta_db(args))
    if args.modelo == "ninguno":
        clave = normalizar(args.pregunta)
        coincide = next((p for p in cargar_preguntas() if normalizar(p["pregunta"]) == clave), None)
        if not coincide:
            print(AVISO_SIN_MODELO)
            return 2
        if coincide["tipo"] == "abstencion":
            print(f"Sin respuesta: {coincide['motivo']}")
            return 0
        r = ej.consultar(coincide["sql"])
        print("(modo sin modelo: consulta de referencia del banco)\n")
        _imprimir_resultado(r)
        print(f"\nSQL:\n{coincide['sql']}\n\n{linea_fuentes(r.tablas)}")
        return 0
    from . import agente

    try:
        res = agente.preguntar(args.pregunta, ej, modelo=args.modelo, salidas=Path(args.salidas))
    except Exception as e:  # noqa: BLE001 - se re-lanza si no es de credencial
        if type(e).__name__ == "AuthenticationError" or "authentication" in str(e).lower():
            sys.exit(
                "El modo Claude no encontró una credencial de Anthropic válida. "
                "Inicia sesión con `ant auth login` o define ANTHROPIC_API_KEY."
            )
        raise
    if res.error:
        print(f"Error: {res.error}")
    if res.respuesta:
        print(res.respuesta["texto"])
        for c in res.respuesta["cifras"]:
            print(f"  - {c['etiqueta']}: {c['valor']:,} {c['unidad']}")
        print(f"\nSQL:\n{res.respuesta['sql_final']}\n\n{res.respuesta['fuentes']}")
    for m in res.mapas:
        print(f"Mapa: {m}")
    print(f"\n({res.pasos} pasos, {res.costo_usd:.3f} USD)")
    return 0 if res.respuesta else 1


def cmd_sql(args) -> int:
    from .herramientas.sql_seguro import EjecutorSeguro, SQLFallo, SQLRechazado

    try:
        _imprimir_resultado(EjecutorSeguro(_ruta_db(args)).consultar(args.sql))
    except (SQLRechazado, SQLFallo) as e:
        print(f"Rechazado: {e}")
        return 1
    return 0


def cmd_mapa(args) -> int:
    from .herramientas.mapa import hacer_mapa
    from .herramientas.sql_seguro import EjecutorSeguro

    m = hacer_mapa(EjecutorSeguro(_ruta_db(args)), args.sql, args.titulo, args.salida)
    print(f"{m.ruta} ({m.n_poligonos} polígonos, {m.n_sin_dato} sin dato)")
    if m.aviso:
        print("Aviso:", m.aviso)
    return 0


def cmd_catalogo(args) -> int:
    import duckdb

    from .catalogo import crear_vistas
    from .catalogo.generar import generar_variables

    datos = Path(args.datos)
    print(generar_variables(datos / "crudo" / "csv", datos / "crudo"))
    con = duckdb.connect(str(_ruta_db(args)))
    con.sql("LOAD spatial; SET geometry_always_xy = true")
    print("Vistas:", ", ".join(crear_vistas(con)))
    return 0


def cmd_verificar(args) -> int:
    import duckdb

    from .datos.integridad import verificar

    con = duckdb.connect(str(_ruta_db(args)), read_only=True)
    con.sql("LOAD spatial")
    res = verificar(con)
    for nombre, ok, detalle in res:
        print(f"[{'ok' if ok else 'FALLA'}] {nombre}: {detalle}")
    return 0 if all(r[1] for r in res) else 1


def cmd_eval(args) -> int:
    from .evaluacion.banco import calcular_respuestas
    from .evaluacion.correr import agente_oraculo, evaluar, guardar, informe_md
    from .herramientas.sql_seguro import EjecutorSeguro

    ruta = _ruta_db(args)
    if args.recalcular:
        r = calcular_respuestas(ruta)
        print(json.dumps(r["meta"], ensure_ascii=False))
        return 1 if r["problemas"] else 0
    if args.modelo != "ninguno":
        sys.exit("La evaluación con modelo se activa en la fase 2. Por ahora: --modelo ninguno (oráculo).")
    ej = EjecutorSeguro(ruta)
    ev = evaluar(agente_oraculo(ej), args.conjunto, ruta, "ninguno", args.final)
    print(informe_md(ev))
    if args.guardar:
        print("Guardado:", *guardar(ev))
    return 0 if ev["metricas"]["exactitud"] == 1.0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pregunta-al-censo", description="Preguntas en español sobre datos abiertos del Estado de México."
    )
    ap.add_argument("--db", help="ruta a mx.duckdb (por omisión data/mx.duckdb)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("datos", help="descarga y construye la base (un comando)")
    s.add_argument("--entidad", default="15")
    s.add_argument("--datos", default=str(DATOS))
    s.add_argument("--sin-denue", action="store_true")
    s.set_defaults(f=cmd_datos)

    s = sub.add_parser("ask", help="hace una pregunta")
    s.add_argument("pregunta")
    s.add_argument(
        "--modelo",
        default="ninguno",
        help="ninguno (por omisión), claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5",
    )
    s.add_argument("--salidas", default="salidas")
    s.set_defaults(f=cmd_ask)

    s = sub.add_parser("sql", help="ejecuta una consulta SELECT en el ejecutor sellado")
    s.add_argument("sql")
    s.set_defaults(f=cmd_sql)

    s = sub.add_parser("mapa", help="genera un mapa (PNG o HTML) de una consulta con cvegeo y valor")
    s.add_argument("sql")
    s.add_argument("--titulo", default="Mapa")
    s.add_argument("--salida", default="salidas/mapa.png")
    s.set_defaults(f=cmd_mapa)

    s = sub.add_parser("catalogo", help="regenera variables.yaml y las vistas limpias")
    s.add_argument("--datos", default=str(DATOS))
    s.set_defaults(f=cmd_catalogo)

    s = sub.add_parser("verificar", help="pruebas de integridad de la base")
    s.set_defaults(f=cmd_verificar)

    s = sub.add_parser("eval", help="evaluación (por ahora solo oráculo, --modelo ninguno)")
    s.add_argument("--conjunto", default="todo", choices=["todo", "ajuste", "reservadas"])
    s.add_argument("--modelo", default="ninguno")
    s.add_argument("--final", action="store_true")
    s.add_argument("--guardar", action="store_true")
    s.add_argument("--recalcular", action="store_true", help="recalcula evals/respuestas.json")
    s.set_defaults(f=cmd_eval)

    args = ap.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    raise SystemExit(main())
