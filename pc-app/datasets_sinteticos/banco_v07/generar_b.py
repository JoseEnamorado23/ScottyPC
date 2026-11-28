"""Banco v0.7 — dataset B: mixto (ordinales de 5 a 12 niveles, continuas y nominales), con un confusor latente.
Tamaños 500 y 3000.

    python generar_b.py            # semilla 702

El confusor latente ``motivacion`` (no está en el CSV) causa ``horas_estudio`` y ``asistencia``, que no tienen
arista entre sí: PC debería verlas dependientes por la latente (la fase 4 lo usa para medir el margen).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from comun import binaria, escribir, estandarizar as z, nominal, ordinal

SEMILLA = 702
N = 3000
TAMANOS = [500, 3000]
REGIONES = ["Andina", "Caribe", "Pacifico", "Orinoquia", "Amazonia"]
EFECTO_REGION_PUNTAJE = np.array([0.4, -0.2, -0.5, 0.1, -0.4])
EFECTO_REGION_SATISFACCION = np.array([0.0, 0.6, -0.3, 0.5, -0.6])

MODELO = {
    "motivacion": "LATENTE, N(0,1)",
    "edad": "continua: 17 + Gamma(2, 1,5) (raíz)",
    "nivel_socio": "ordinal 6 niveles, proporciones 0,25/0,25/0,2/0,15/0,1/0,05 (raíz)",
    "region": f"nominal 5 {REGIONES}, proporciones 0,4/0,25/0,15/0,12/0,08 (raíz)",
    "puntaje_ingreso": "continua: 300 + 40·(0,6·z(nivel_socio) + efecto_region + N(0,1)), efecto_region = "
                       f"{EFECTO_REGION_PUNTAJE.tolist()}",
    "trabajo_dias": "ordinal 8 niveles (0-7 días): 0,6·z(edad) - 0,6·z(nivel_socio) + N(0,1)",
    "horas_estudio": "continua: 12 + 4·(-0,5·z(trabajo_dias) + 0,7·motivacion + N(0,1)), recortada en 0",
    "asistencia": "ordinal 10 niveles: -0,6·z(trabajo_dias) + 0,7·motivacion + N(0,1)",
    "satisfaccion": "ordinal 5 niveles (Likert): efecto_region + 0,6·z(asistencia) + N(0,1), efecto_region = "
                    f"{EFECTO_REGION_SATISFACCION.tolist()}",
    "tutorias": "ordinal 12 niveles (0-11): 0,7·z(puntaje_ingreso) + N(0,1)",
    "rendimiento": "continua: 3 + 0,5·(0,5·z(puntaje) + 0,5·z(horas_estudio) + 0,5·z(asistencia) + 0,4·z(tutorias) "
                   "+ N(0,1))",
    "beca": "binaria: logística(-1 - 0,7·z(nivel_socio) + 0,9·z(puntaje_ingreso))",
    "ruido_nom": "nominal 4 (Norte, Sur, Este, Oeste), iguales (raíz, aislada)",
    "aprueba": "binaria: logística(0,3 + 1,1·z(rendimiento) + 0,7·z(beca) + 0,6·z(satisfaccion))",
}


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    motivacion = rng.standard_normal(n)
    edad = np.round(17 + rng.gamma(2.0, 1.5, n), 1)
    nivel_socio = ordinal(np.zeros(n), 6, rng, proporciones=[0.25, 0.25, 0.2, 0.15, 0.1, 0.05]) + 1
    region_i = rng.choice(5, size=n, p=[0.4, 0.25, 0.15, 0.12, 0.08])
    puntaje = np.round(300 + 40 * (0.6 * z(nivel_socio) + EFECTO_REGION_PUNTAJE[region_i] + rng.standard_normal(n)))
    trabajo = ordinal(0.6 * z(edad) - 0.6 * z(nivel_socio), 8, rng)
    horas = np.round(np.clip(12 + 4 * (-0.5 * z(trabajo) + 0.7 * motivacion + rng.standard_normal(n)), 0, None), 1)
    asistencia = ordinal(-0.6 * z(trabajo) + 0.7 * motivacion, 10, rng) + 1
    satisfaccion = ordinal(EFECTO_REGION_SATISFACCION[region_i] + 0.6 * z(asistencia), 5, rng) + 1
    tutorias = ordinal(0.7 * z(puntaje), 12, rng)
    rendimiento = np.round(3 + 0.5 * (0.5 * z(puntaje) + 0.5 * z(horas) + 0.5 * z(asistencia) + 0.4 * z(tutorias)
                                      + rng.standard_normal(n)), 2)
    beca = binaria(-1 - 0.7 * z(nivel_socio) + 0.9 * z(puntaje), rng)
    ruido_nom = np.array(["Norte", "Sur", "Este", "Oeste"])[rng.integers(0, 4, n)]
    aprueba = binaria(0.3 + 1.1 * z(rendimiento) + 0.7 * z(beca) + 0.6 * z(satisfaccion), rng)
    return pd.DataFrame({
        "edad": edad, "nivel_socio": nivel_socio, "region": np.array(REGIONES)[region_i], "puntaje_ingreso": puntaje,
        "trabajo_dias": trabajo, "horas_estudio": horas, "asistencia": asistencia, "satisfaccion": satisfaccion,
        "tutorias": tutorias, "rendimiento": rendimiento, "beca": beca, "ruido_nom": ruido_nom, "aprueba": aprueba,
    })


ARISTAS = [
    ("nivel_socio", "puntaje_ingreso"), ("region", "puntaje_ingreso"), ("edad", "trabajo_dias"),
    ("nivel_socio", "trabajo_dias"), ("trabajo_dias", "horas_estudio"), ("trabajo_dias", "asistencia"),
    ("region", "satisfaccion"), ("asistencia", "satisfaccion"), ("puntaje_ingreso", "tutorias"),
    ("puntaje_ingreso", "rendimiento"), ("horas_estudio", "rendimiento"), ("asistencia", "rendimiento"),
    ("tutorias", "rendimiento"), ("nivel_socio", "beca"), ("puntaje_ingreso", "beca"),
    ("rendimiento", "aprueba"), ("beca", "aprueba"), ("satisfaccion", "aprueba"),
]
TIPOS = {
    "edad": "continua", "nivel_socio": "ordinal", "region": "nominal", "puntaje_ingreso": "continua",
    "trabajo_dias": "ordinal", "horas_estudio": "continua", "asistencia": "ordinal", "satisfaccion": "ordinal",
    "tutorias": "ordinal", "rendimiento": "continua", "beca": "binaria", "ruido_nom": "nominal", "aprueba": "binaria",
}

if __name__ == "__main__":
    escribir("b", generar(), TAMANOS, {
        "objetivo": "aprueba", "tipos": TIPOS, "aristas": ARISTAS,
        "latentes": {"motivacion": ["horas_estudio", "asistencia"]},
        "modificables": ["horas_estudio", "tutorias", "asistencia"], "modelo": MODELO, "semilla": SEMILLA,
        "descripcion": "Mixto: ordinales de 5 a 12 niveles, continuas y nominales; confusor latente motivacion.",
    })
