"""Banco v0.7 — dataset D: nominales de muchas categorías (15 a 40), unas causales y otras ruido. Tamaño 2000.

    python generar_d.py            # semilla 704

Cuatro nominales con frecuencias de Zipf (pocas categorías frecuentes y una cola de categorías raras):

- ``ciudad`` (30 categorías) → ``ingreso``: causal;
- ``programa`` (20) → ``horas_estudio`` y → ``gradua`` (el objetivo): causal;
- ``ocupacion_padre`` (15): la causa ``nivel_socio``, pero no causa nada (nominal como efecto);
- ``colegio`` (40): ruido (aislada).

El efecto de cada categoría se sortea N(0; 0,8) con la semilla, así que las frecuentes llevan la señal y las raras
casi no pesan (es lo que permite agruparlas sin perder la relación).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from comun import binaria, escribir, estandarizar as z, nombres_categorias, nominal, ordinal, zipf

SEMILLA = 704
N = 2000
TAMANOS = [2000]
CATEGORIAS = {"ciudad": 30, "programa": 20, "ocupacion_padre": 15, "colegio": 40}


def _modelo(rng: np.random.Generator) -> dict:
    nombres = {c: nombres_categorias(k, rng) for c, k in CATEGORIAS.items()}
    efectos = {
        "ciudad_ingreso": rng.normal(0, 0.8, CATEGORIAS["ciudad"]),
        "programa_horas": rng.normal(0, 0.8, CATEGORIAS["programa"]),
        "programa_gradua": rng.normal(0, 0.8, CATEGORIAS["programa"]),
        "nivel_ocupacion": rng.normal(0, 1.0, CATEGORIAS["ocupacion_padre"]),
    }
    return {"nombres": nombres, "efectos": efectos}


def generar(n: int = N, semilla: int = SEMILLA) -> tuple[pd.DataFrame, dict]:
    rng = np.random.default_rng(semilla)
    m = _modelo(rng)
    nombres, ef = m["nombres"], m["efectos"]
    ciudad = rng.choice(CATEGORIAS["ciudad"], size=n, p=zipf(CATEGORIAS["ciudad"]))
    programa = rng.choice(CATEGORIAS["programa"], size=n, p=zipf(CATEGORIAS["programa"]))
    colegio = rng.choice(CATEGORIAS["colegio"], size=n, p=zipf(CATEGORIAS["colegio"]))
    nivel_socio = ordinal(np.zeros(n), 5, rng, proporciones=[0.3, 0.3, 0.2, 0.12, 0.08]) + 1
    base = np.log(zipf(CATEGORIAS["ocupacion_padre"]))
    logits = base[None, :] + np.outer(z(nivel_socio), ef["nivel_ocupacion"])
    ocupacion = nominal(logits, rng)
    edad = np.round(17 + rng.gamma(2.0, 1.5, n), 1)
    ingreso = np.round(np.exp(14.5 + 0.35 * (0.6 * z(nivel_socio) + ef["ciudad_ingreso"][ciudad]
                                             + rng.standard_normal(n))), -3)
    trabajo = ordinal(0.6 * z(edad) - 0.6 * z(np.log(ingreso)), 6, rng)
    horas = np.round(np.clip(12 + 4 * (ef["programa_horas"][programa] - 0.6 * z(trabajo) + rng.standard_normal(n)),
                             0, None), 1)
    promedio = np.round(np.clip(3.4 + 0.4 * (0.6 * z(horas) + 0.4 * z(np.log(ingreso)) + rng.standard_normal(n)), 0, 5), 2)
    gradua = binaria(0.2 + 1.0 * z(promedio) + ef["programa_gradua"][programa] - 0.5 * z(trabajo), rng)
    datos = pd.DataFrame({
        "ciudad": np.array(nombres["ciudad"])[ciudad], "programa": np.array(nombres["programa"])[programa],
        "colegio": np.array(nombres["colegio"])[colegio], "nivel_socio": nivel_socio,
        "ocupacion_padre": np.array(nombres["ocupacion_padre"])[ocupacion], "edad": edad, "ingreso": ingreso,
        "trabajo_dias": trabajo, "horas_estudio": horas, "promedio": promedio, "gradua": gradua,
    })
    modelo = {
        "ciudad": f"nominal {CATEGORIAS['ciudad']}, Zipf(1,1) (raíz)",
        "programa": f"nominal {CATEGORIAS['programa']}, Zipf(1,1) (raíz)",
        "colegio": f"nominal {CATEGORIAS['colegio']}, Zipf(1,1) (raíz, aislada: ruido)",
        "nivel_socio": "ordinal 5 (1-5), proporciones 0,3/0,3/0,2/0,12/0,08 (raíz)",
        "ocupacion_padre": f"nominal {CATEGORIAS['ocupacion_padre']}: logits log Zipf + z(nivel_socio)·efecto_categoria",
        "edad": "continua: 17 + Gamma(2; 1,5) (raíz)",
        "ingreso": "continua: exp(14,5 + 0,35·(0,6·z(nivel_socio) + efecto_ciudad + N(0,1))), redondeada a miles",
        "trabajo_dias": "ordinal 6: 0,6·z(edad) - 0,6·z(log ingreso) + N(0,1)",
        "horas_estudio": "continua: 12 + 4·(efecto_programa_horas - 0,6·z(trabajo_dias) + N(0,1)), recortada en 0",
        "promedio": "continua: 3,4 + 0,4·(0,6·z(horas_estudio) + 0,4·z(log ingreso) + N(0,1)), en [0, 5]",
        "gradua": "binaria: logística(0,2 + 1,0·z(promedio) + efecto_programa_gradua - 0,5·z(trabajo_dias))",
        "efectos_por_categoria": {
            clave: {nombre: round(float(v), 4) for nombre, v in zip(nombres[c], ef[clave])}
            for clave, c in (("ciudad_ingreso", "ciudad"), ("programa_horas", "programa"),
                             ("programa_gradua", "programa"), ("nivel_ocupacion", "ocupacion_padre"))
        },
    }
    return datos, modelo


ARISTAS = [
    ("ciudad", "ingreso"), ("nivel_socio", "ingreso"), ("nivel_socio", "ocupacion_padre"), ("edad", "trabajo_dias"),
    ("ingreso", "trabajo_dias"), ("programa", "horas_estudio"), ("trabajo_dias", "horas_estudio"),
    ("horas_estudio", "promedio"), ("ingreso", "promedio"), ("promedio", "gradua"), ("programa", "gradua"),
    ("trabajo_dias", "gradua"),
]
TIPOS = {
    "ciudad": "nominal", "programa": "nominal", "colegio": "nominal", "nivel_socio": "ordinal",
    "ocupacion_padre": "nominal", "edad": "continua", "ingreso": "continua", "trabajo_dias": "ordinal",
    "horas_estudio": "continua", "promedio": "continua", "gradua": "binaria",
}

if __name__ == "__main__":
    datos, modelo = generar()
    escribir("d", datos, TAMANOS, {
        "objetivo": "gradua", "tipos": TIPOS, "aristas": ARISTAS, "latentes": {},
        "modificables": ["horas_estudio", "trabajo_dias"], "modelo": modelo, "semilla": SEMILLA,
        "descripcion": "Nominales de 15 a 40 categorías (Zipf): ciudad y programa causales, ocupacion_padre efecto, "
                       "colegio ruido.",
    })
