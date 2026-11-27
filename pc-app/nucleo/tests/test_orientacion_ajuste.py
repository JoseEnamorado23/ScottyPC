"""Política ``por_ajuste``: orientación de aristas sin orientar por BIC en grafos con verdad conocida."""

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.orientacion_ajuste import ErrorOrientacion, orientar_por_ajuste
from pcapp_nucleo.pc_config import configuracion_por_defecto
from pcapp_nucleo.utilidades import a_diccionario_serializable


def contenido(variables, objetivo, aristas, niveles=None):
    configuracion = configuracion_por_defecto(variables, objetivo)
    datos = a_diccionario_serializable(configuracion)
    if niveles is not None:
        datos["niveles"] = niveles
    return {
        "variables": variables, "configuracion": datos,
        "aristas": [
            {"origen": o, "destino": d, "tipo": t, "frecuencia_origen_destino": fo, "frecuencia_destino_origen": fd}
            for o, d, t, fo, fd in aristas
        ],
    }


def cadena(n=3000, semilla=1):
    """Verdad: A → B → C → Y (lineal gaussiana)."""
    rng = np.random.default_rng(semilla)
    a = rng.normal(size=n)
    b = 0.9 * a + rng.normal(size=n)
    c = 0.9 * b + rng.normal(size=n)
    y = 0.8 * c + rng.normal(size=n)
    return pd.DataFrame({"A": a, "B": b, "C": c, "Y": y})


def test_orienta_la_arista_segun_la_verdad_cuando_las_direcciones_no_son_equivalentes():
    # A → B dirigida; B — C sin orientar. C → B crearía la colisión A → B ← C, que los datos contradicen.
    datos = cadena()
    c = contenido(["A", "B", "C", "Y"], "Y", [
        ("A", "B", "dirigida", 0.9, 0.0), ("B", "C", "sin_orientar", 0.4, 0.4), ("C", "Y", "dirigida", 0.9, 0.0),
    ])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=["A"])
    assert (o.origen, o.destino) == ("B", "C")
    assert not o.empate and o.diferencia_bic > 10
    assert o.bic_elegida < o.bic_alternativa
    assert o.en_camino_modificable and o.advertencia  # A ⇝ B → C ⇝ Y
    assert "BIC" in o.motivo and o.filas == len(datos)
    assert o.a_orientacion_manual()["justificacion"].startswith("Orientada automáticamente")


def test_es_determinista():
    datos = cadena()
    c = contenido(["A", "B", "C", "Y"], "Y", [
        ("A", "B", "dirigida", 0.9, 0.0), ("B", "C", "sin_orientar", 0.4, 0.4), ("C", "Y", "dirigida", 0.9, 0.0),
    ])
    assert orientar_por_ajuste(c, datos, "Y", ["A"]) == orientar_por_ajuste(c, datos, "Y", ["A"])


def test_empate_markov_equivalente_se_desempata_por_frecuencia_y_es_advertencia():
    # B — C sin otros padres: B → C y C → B tienen exactamente el mismo BIC gaussiano.
    datos = cadena()
    c = contenido(["B", "C", "Y"], "Y", [("B", "C", "sin_orientar", 0.3, 0.5), ("C", "Y", "dirigida", 0.9, 0.0)])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=[])
    assert o.empate and o.advertencia and not o.en_camino_modificable
    assert (o.origen, o.destino) == ("C", "B")  # la dirección más frecuente en el bootstrap
    assert "frecuencia en el bootstrap" in o.motivo


def test_empate_sin_frecuencias_distintas_gana_el_orden_alfabetico():
    datos = cadena()
    c = contenido(["B", "C", "Y"], "Y", [("C", "B", "sin_orientar", 0.4, 0.4), ("C", "Y", "dirigida", 0.9, 0.0)])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=[])
    assert (o.origen, o.destino) == ("B", "C") and "orden alfabético" in o.motivo


def test_descarta_la_direccion_que_crea_un_ciclo():
    datos = cadena()
    c = contenido(["A", "B", "C", "Y"], "Y", [
        ("A", "B", "dirigida", 0.9, 0.0), ("B", "C", "dirigida", 0.9, 0.0), ("A", "C", "sin_orientar", 0.4, 0.4),
        ("C", "Y", "dirigida", 0.9, 0.0),
    ])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=[])
    assert (o.origen, o.destino) == ("A", "C")
    assert o.diferencia_bic is None and "ciclo" in o.motivo


def test_respeta_los_niveles():
    datos = cadena()
    c = contenido(["B", "C", "Y"], "Y", [("B", "Y", "sin_orientar", 0.4, 0.4), ("C", "Y", "dirigida", 0.9, 0.0)])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=[])
    assert (o.origen, o.destino) == ("B", "Y") and "niveles" in o.motivo


def test_falla_si_ninguna_direccion_es_posible():
    datos = cadena()
    # A y C en el mismo nivel; A → B → C dirigido y C → A ... A — C: A → C posible salvo ciclo; se fuerza con niveles.
    c = contenido(["A", "B", "C", "Y"], "Y", [
        ("A", "B", "dirigida", 0.9, 0.0), ("B", "C", "dirigida", 0.9, 0.0), ("A", "C", "sin_orientar", 0.4, 0.4),
        ("C", "Y", "dirigida", 0.9, 0.0),
    ], niveles=[["C"], ["A", "B"], ["Y"]])  # A → C contradice los niveles; C → A crea un ciclo
    with pytest.raises(ErrorOrientacion, match="A — C no se puede orientar"):
        orientar_por_ajuste(c, datos, "Y", modificables=[])


def test_familia_logistica_para_variables_binarias():
    rng = np.random.default_rng(5)
    n = 3000
    a = rng.normal(size=n)
    x = (rng.uniform(size=n) < 1 / (1 + np.exp(-1.5 * a))).astype(float)
    y = 0.8 * x + rng.normal(size=n)
    datos = pd.DataFrame({"A": a, "X": x, "Y": y})
    c = contenido(["A", "X", "Y"], "Y", [("A", "X", "dirigida", 0.9, 0.0), ("X", "Y", "sin_orientar", 0.4, 0.4)])
    (o,) = orientar_por_ajuste(c, datos, "Y", modificables=["X"])
    assert (o.origen, o.destino) == ("X", "Y")  # además, Y → X contradice los niveles
