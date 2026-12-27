"""Línea de comandos: ``pregunta-al-censo``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .catalogo import normalizar
from .datos.descarga import DATOS
from .espacial import ExtensionNoDisponible, cargar_spatial

REPO_GIT = "git+https://github.com/UwU8858/census-text-to-sql-agent"
MENSAJE_SIN_FUENTES = (
    "No se encontraron las fuentes crudas del INEGI ({ruta}/iter_dic.csv).\n"
    "El comando `catalogo` regenera el catálogo y las vistas a partir de esas fuentes. "
    "Si solo bajaste la base ya armada, no lo necesitas: ya viene lista.\n"
    "Para regenerar desde las fuentes oficiales, corre primero `pregunta-al-censo datos --desde-fuentes`."
)

AVISO_SIN_MODELO = (
    "Modo sin modelo: esta pregunta no está en el banco de evaluación, así que no hay una consulta de referencia que "
    "ejecutar. Para preguntas libres usa tu propia IA con el servidor MCP (`pregunta-al-censo mcp`; ver README) o, "
    "como opción, `--modelo claude-opus-5-5` (extra `[api]` y credencial de Anthropic en el entorno). "
    'Mientras tanto puedes usar `pregunta-al-censo sql "SELECT ..."`.'
)


def _ruta_db(args, revisar: bool = True) -> Path:
    ruta = Path(args.db) if getattr(args, "db", None) else DATOS / "mx.duckdb"
    if not ruta.exists():
        sys.exit(f"No existe {ruta}. Corre primero: pregunta-al-censo datos --entidad 15")
    if revisar:
        from .catalogo import asegurar_vistas

        # una base bajada con una versión anterior trae vistas con fórmulas viejas: se rehacen antes de usarla
        estado, detalle = asegurar_vistas(ruta)
        if estado == "danada":
            sys.exit(f"La base {ruta} no sirve: {detalle}. Bájala de nuevo con: pregunta-al-censo datos")
        if estado == "pendiente":
            sys.exit(f"No se puede usar {ruta} todavía: {detalle}")
        if estado == "sin_extension":
            sys.exit(detalle)
        if estado == "actualizadas":
            print(f"(Base de una versión anterior: {detalle}.)", file=sys.stderr)
    return ruta


def _no_abre(ruta: Path, e: Exception) -> str:
    """Mensaje para cuando la base no se puede abrir o usar (sin traceback)."""
    if isinstance(e, ExtensionNoDisponible):
        return str(e)
    motivo = " ".join(str(e).split())[:200]
    return (
        f"La base {ruta} no se pudo abrir o no es una base de este proyecto ({motivo}). "
        "Bájala de nuevo con: pregunta-al-censo datos"
    )


def _ejecutor(ruta: Path):
    """El motor en un proceso aparte, como en el servidor MCP: así el límite de tiempo y el de memoria se cumplen
    de verdad (dentro de este proceso DuckDB no sabe interrumpir una función escalar enorme)."""
    from .herramientas.sql_seguro import EjecutorAislado

    return EjecutorAislado(ruta)


def _celda_texto(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, (bytes, bytearray)):
        return f"<binario de {len(v):,} bytes>"
    texto = str(v)
    return texto if len(texto) <= 2000 else f"{texto[:2000]}… [recortado: {len(texto):,} caracteres]"


def _imprimir_resultado(r) -> None:
    print(" | ".join(r.columnas))
    for f in r.filas:
        print(" | ".join(_celda_texto(v) for v in f))
    if r.truncado:
        print("(resultado truncado)")


def cmd_datos(args) -> int:
    from .datos import EntidadNoDisponible, preparar_todo

    try:
        preparar_todo(
            args.entidad,
            Path(args.datos),
            con_denue=not args.sin_denue,
            limpiar=args.limpiar,
            regenerar_catalogo=not args.limpiar,
            desde_fuentes=args.desde_fuentes,
        )
    except EntidadNoDisponible as e:
        print(e, file=sys.stderr)
        return 2
    except ExtensionNoDisponible as e:
        print(e, file=sys.stderr)
        return 1
    except OSError as e:
        print(
            f"No se pudo escribir en la carpeta de datos {args.datos} ({e.filename or ''}: {e.strerror or e}). "
            "Elige otra con --datos o revisa los permisos.",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_mcp(args) -> int:
    from .servidor_mcp import main as servir

    servir()
    return 0


def _comando_servidor() -> tuple[str, list[str]]:
    """El mejor comando para lanzar el servidor: uvx si existe; si no, el Python actual (alternativa con pip)."""
    import shutil

    if shutil.which("uvx"):
        return "uvx", ["--from", f"{REPO_GIT}@v{__version__}", "pregunta-al-censo", "mcp"]
    exe = shutil.which("pregunta-al-censo")
    if exe:
        return exe, ["mcp"]
    return sys.executable, ["-m", "pregunta_al_censo", "mcp"]


def cmd_configurar(args) -> int:
    """Imprime (o escribe, con --escribir) la configuración para Claude Desktop o Claude Code."""
    cmd, a = _comando_servidor()
    bloque = {"mcpServers": {"censo": {"command": cmd, "args": a}}}
    if args.destino == "code":
        print(f"claude mcp add censo -- {cmd} {' '.join(a)}")
        return 0
    if args.escribir:
        ruta = Path(args.escribir)
        try:
            actual = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            print(f"{ruta} no es un JSON válido ({e}). No se cambió nada: corrígelo o bórralo.", file=sys.stderr)
            return 1
        if not isinstance(actual, dict) or not isinstance(actual.get("mcpServers", {}), dict):
            print(
                f"{ruta} no tiene la forma esperada (un objeto con `mcpServers`). No se cambió nada.", file=sys.stderr
            )
            return 1
        actual.setdefault("mcpServers", {})["censo"] = bloque["mcpServers"]["censo"]
        try:
            if ruta.exists():
                ruta.with_suffix(".json.bak").write_text(ruta.read_text(encoding="utf-8"), encoding="utf-8")
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(json.dumps(actual, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            print(f"No se pudo escribir {ruta}: {e.strerror or e}. No se cambió nada.", file=sys.stderr)
            return 1
        print(f"Escrito en {ruta}. Reinicia Claude Desktop.")
        return 0
    print(json.dumps(bloque, indent=2))
    return 0


def cmd_ask(args) -> int:
    from .esquema import linea_fuentes
    from .evaluacion.banco import BancoNoDisponible, cargar_preguntas
    from .herramientas.sql_seguro import EjecutorSeguro, SQLFallo, SQLRechazado

    ruta = _ruta_db(args)
    if args.modelo == "ninguno":
        clave = normalizar(args.pregunta)
        try:
            preguntas = cargar_preguntas()
        except BancoNoDisponible:
            preguntas = []
        coincide = next((p for p in preguntas if normalizar(p["pregunta"]) == clave), None)
        if not coincide:
            print(AVISO_SIN_MODELO)
            return 2
        if coincide["tipo"] == "abstencion":
            print(f"Sin respuesta: {coincide['motivo']}")
            return 0
        aislado = _ejecutor(ruta)
        try:
            r = aislado.consultar(coincide["sql"])
        except (SQLRechazado, SQLFallo) as e:
            print(f"Falló la consulta de referencia: {e}", file=sys.stderr)
            return 1
        finally:
            aislado.cerrar()
        print("(modo sin modelo: consulta de referencia del banco)\n")
        _imprimir_resultado(r)
        # con las columnas que usó la consulta: no se cita al CONAPO ni al Marco por un dato que es solo del censo
        print(f"\nSQL:\n{coincide['sql']}\n\n{linea_fuentes(r.tablas, r.columnas_sql)}")
        return 0
    ej = EjecutorSeguro(ruta)
    try:
        import anthropic  # noqa: F401 - el modo API es opcional (extra [api])

        from . import agente
    except ImportError:
        sys.exit(
            "El modo API necesita el extra opcional `api`. El paquete no está en PyPI: instálalo desde el repositorio con\n"
            f'  pip install "pregunta-al-censo[api] @ {REPO_GIT}"\n'
            "Lo normal es usar tu propia IA con `pregunta-al-censo mcp`, que no necesita ese extra."
        )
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
    from .herramientas.sql_seguro import SQLFallo, SQLRechazado

    ej = _ejecutor(_ruta_db(args))
    try:
        _imprimir_resultado(ej.consultar(args.sql))
    except SQLRechazado as e:
        print(f"Rechazado: {e}")
        return 1
    except SQLFallo as e:
        print(f"Falló: {e}")
        return 1
    finally:
        ej.cerrar()
    return 0


def cmd_mapa(args) -> int:
    from .herramientas.mapa import MapaError, hacer_mapa
    from .herramientas.sql_seguro import SQLFallo, SQLRechazado

    ej = _ejecutor(_ruta_db(args))
    try:
        m = hacer_mapa(ej, args.sql, args.titulo, args.salida)
    except (SQLRechazado, SQLFallo, MapaError) as e:
        print(f"No se pudo hacer el mapa: {e}", file=sys.stderr)
        return 1
    finally:
        ej.cerrar()
    print(f"{m.ruta} ({m.n_poligonos} polígonos, {m.n_sin_dato} sin dato)")
    if m.aviso:
        print("Aviso:", m.aviso)
    print(m.fuentes)
    return 0


def cmd_catalogo(args) -> int:
    import duckdb

    from .catalogo import crear_vistas
    from .catalogo.generar import generar_variables

    datos = Path(args.datos)
    if not (datos / "crudo" / "csv" / "iter_dic.csv").exists():
        print(MENSAJE_SIN_FUENTES.format(ruta=datos / "crudo" / "csv"), file=sys.stderr)
        return 1
    print(generar_variables(datos / "crudo" / "csv", datos / "crudo"))
    ruta = _ruta_db(args, revisar=False)
    try:
        con = duckdb.connect(str(ruta))
        try:
            cargar_spatial(con)
            con.sql("SET geometry_always_xy = true")
            print("Vistas:", ", ".join(crear_vistas(con)))
        finally:
            con.close()
    except (duckdb.Error, ExtensionNoDisponible) as e:
        print(_no_abre(ruta, e), file=sys.stderr)
        return 1
    return 0


def cmd_verificar(args) -> int:
    import duckdb

    from .datos.integridad import verificar

    ruta = _ruta_db(args, revisar=False)
    try:
        con = duckdb.connect(str(ruta), read_only=True)
        try:
            cargar_spatial(con)
            res = verificar(con)
        finally:
            con.close()
    except (duckdb.Error, ExtensionNoDisponible) as e:
        print(_no_abre(ruta, e), file=sys.stderr)
        return 1
    for nombre, ok, detalle in res:
        print(f"[{'ok' if ok else 'FALLA'}] {nombre}: {detalle}")
    return 0 if all(r[1] for r in res) else 1


def cmd_eval(args) -> int:
    from .evaluacion.banco import BancoNoDisponible, calcular_respuestas
    from .evaluacion.correr import agente_oraculo, evaluar, guardar, informe_md
    from .herramientas.sql_seguro import EjecutorSeguro

    ruta = _ruta_db(args)
    if args.recalcular:
        try:
            r = calcular_respuestas(ruta)
        except FileNotFoundError as e:
            print(
                f"`eval --recalcular` vuelve a calcular las respuestas de referencia con una segunda vía (pandas) que "
                f"lee las fuentes crudas del INEGI, y no están: {e.filename or e}.\n"
                "Bájalas primero con `pregunta-al-censo datos --desde-fuentes` (sin `--limpiar`).",
                file=sys.stderr,
            )
            return 1
        print(json.dumps(r["meta"], ensure_ascii=False))
        return 1 if r["problemas"] else 0
    if args.modelo.startswith("claude-cli"):
        return _eval_claude_cli(args, ruta)
    if args.modelo != "ninguno":
        sys.exit("Modelos válidos: ninguno (oráculo), claude-cli[:modelo] (tu `claude -p`) o --falso para CI.")
    ej = EjecutorSeguro(ruta)
    try:
        ev = evaluar(agente_oraculo(ej), args.conjunto, ruta, "ninguno", args.final)
    except BancoNoDisponible as e:
        print(e, file=sys.stderr)
        return 1
    print(informe_md(ev))
    if args.guardar:
        print("Guardado:", *guardar(ev))
    return 0 if ev["metricas"]["exactitud"] == 1.0 else 1


def _eval_claude_cli(args, ruta: Path) -> int:
    """Corre el banco con `claude -p` + el servidor MCP (o con el ejecutor falso para CI)."""
    from .evaluacion.claude_cli import ClaudeNoDisponible, agente_claude_cli, ejecutor_falso, ejecutor_real
    from .evaluacion.correr import evaluar, guardar, informe_md

    preguntas = None
    if args.solo:  # primero se mira si existe: si no, el mensaje de las reservadas no viene al caso
        from .evaluacion.banco import cargar_preguntas

        preguntas = [p for p in cargar_preguntas() if p["id"] == args.solo]
        if not preguntas:
            sys.exit(f"No existe la pregunta {args.solo} en el banco.")
        if preguntas[0]["conjunto"] != "ajuste" and not args.final:
            sys.exit("Las preguntas reservadas exigen --final.")
    elif args.conjunto != "ajuste" and not args.final:
        sys.exit("Con tu propia IA solo se corren las preguntas de ajuste. Las reservadas exigen --final.")
    modelo = args.modelo.split(":", 1)[1] if ":" in args.modelo else "sonnet"
    ejecutor = ejecutor_falso(ruta) if args.falso else ejecutor_real
    etiqueta = f"claude-cli-{modelo}" + ("-falso" if args.falso else "") + (f"-solo-{args.solo}" if args.solo else "")
    try:
        ev = evaluar(
            agente_claude_cli(ruta, modelo, ejecutor), args.conjunto, ruta, etiqueta, args.final, preguntas=preguntas
        )
    except ClaudeNoDisponible as e:
        print(f"claude -p no está disponible: {e}")
        return 3
    print(informe_md(ev))
    if args.guardar:
        print("Guardado:", *guardar(ev))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pregunta-al-censo", description="Preguntas en español sobre datos abiertos del Estado de México."
    )
    ap.add_argument("--version", action="version", version=f"pregunta-al-censo {__version__}")
    ap.add_argument("--db", help="ruta a mx.duckdb (por omisión data/mx.duckdb)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("datos", help="descarga y construye la base (un comando)")
    s.add_argument("--entidad", default="15")
    s.add_argument("--datos", default=str(DATOS))
    s.add_argument("--sin-denue", action="store_true")
    s.add_argument("--limpiar", action="store_true", help="al terminar borra las fuentes crudas (queda solo mx.duckdb)")
    s.add_argument(
        "--desde-fuentes",
        action="store_true",
        help="no usa la base ya armada (~83 MB): descarga las fuentes oficiales (~680 MB) y la arma aquí",
    )
    s.set_defaults(f=cmd_datos)

    s = sub.add_parser("mcp", help="servidor MCP por stdio: úsalo con tu propia IA (Claude Code, Claude Desktop...)")
    s.set_defaults(f=cmd_mcp)

    s = sub.add_parser("configurar", help="imprime la configuración para Claude Desktop o Claude Code")
    s.add_argument("destino", choices=["desktop", "code"], nargs="?", default="desktop")
    s.add_argument("--escribir", metavar="RUTA", help="mezcla la configuración en este claude_desktop_config.json")
    s.set_defaults(f=cmd_configurar)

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

    s = sub.add_parser("eval", help="evaluación: oráculo o tu propia IA con `claude -p`")
    s.add_argument("--conjunto", default="todo", choices=["todo", "ajuste", "reservadas"])
    s.add_argument("--modelo", default="ninguno", help="ninguno (oráculo) | claude-cli[:sonnet] (tu `claude -p`)")
    s.add_argument(
        "--falso", action="store_true", help="con claude-cli: ejecutor falso (CI, sin llamar a ningún modelo)"
    )
    s.add_argument("--solo", metavar="ID", help="corre solo una pregunta del banco (por ejemplo F02)")
    s.add_argument("--final", action="store_true")
    s.add_argument("--guardar", action="store_true")
    s.add_argument("--recalcular", action="store_true", help="recalcula evals/respuestas.json")
    s.set_defaults(f=cmd_eval)

    args = ap.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    raise SystemExit(main())
