"""Recalcula evals/respuestas.json ejecutando las consultas de referencia (y las de pandas/GeoPandas)."""

from pregunta_al_censo.evaluacion.banco import calcular_respuestas

if __name__ == "__main__":
    r = calcular_respuestas()
    print(r["meta"])
    raise SystemExit(1 if r["problemas"] else 0)
