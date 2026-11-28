"""Banco v0.7 — dataset E: todo discreto (ordinales de 3 a 5 niveles) con relaciones **no monótonas**. Tamaños 800
y 3000.

    python generar_e.py            # semilla 705

Es el caso que favorece a chisq: varias aristas tienen forma de U (o de U invertida) sobre el código ordinal, así
que su correlación (lo que mide fisherz) es casi nula aunque la dependencia sea fuerte. Sin él, el banco solo tendría
relaciones monótonas y la rama «chisq» de la regla de selección de prueba no quedaría validada.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from comun import binaria, escribir, estandarizar as z, ordinal

SEMILLA = 705
N = 3000
TAMANOS = [800, 3000]

MODELO = {
    "carga": "ordinal 3 (raíz)",
    "estres": "ordinal 4 (raíz)",
    "beca": "binaria, p = 0,4 (raíz)",
    "rendimiento": "ordinal 4: U invertida en carga: 1,6·[carga = 1] + N(0,1)",
    "sueno": "ordinal 4: -1,0·(z(estres))² + 0,7·beca + N(0,1) (U invertida en estres)",
    "habito": "ordinal 3: 0,9·z(rendimiento) + N(0,1)",
    "salud": "ordinal 5: 1,1·|z(sueno)| + N(0,1) (forma de U en sueno)",
    "ruido": "ordinal 3 (raíz, aislada)",
    "aprueba": "binaria: logística(0,9·z(habito) - 1,0·|z(salud)| + 0,6·beca)",
}


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    carga = ordinal(np.zeros(n), 3, rng)
    estres = ordinal(np.zeros(n), 4, rng)
    beca = binaria(np.full(n, np.log(0.4 / 0.6)), rng)
    rendimiento = ordinal(1.6 * (carga == 1), 4, rng)
    sueno = ordinal(-1.0 * z(estres) ** 2 + 0.7 * beca, 4, rng)
    habito = ordinal(0.9 * z(rendimiento), 3, rng)
    salud = ordinal(1.1 * np.abs(z(sueno)), 5, rng)
    ruido = ordinal(np.zeros(n), 3, rng)
    aprueba = binaria(0.9 * z(habito) - 1.0 * np.abs(z(salud)) + 0.6 * beca, rng)
    return pd.DataFrame({
        "carga": carga, "estres": estres, "beca": beca, "rendimiento": rendimiento, "sueno": sueno, "habito": habito,
        "salud": salud, "ruido": ruido, "aprueba": aprueba,
    })


ARISTAS = [
    ("carga", "rendimiento"), ("estres", "sueno"), ("beca", "sueno"), ("rendimiento", "habito"), ("sueno", "salud"),
    ("habito", "aprueba"), ("salud", "aprueba"), ("beca", "aprueba"),
]
TIPOS = {c: "ordinal" for c in ("carga", "estres", "rendimiento", "sueno", "habito", "salud", "ruido")}
TIPOS.update({"beca": "binaria", "aprueba": "binaria"})

if __name__ == "__main__":
    escribir("e", generar(), TAMANOS, {
        "objetivo": "aprueba", "tipos": TIPOS, "aristas": ARISTAS, "latentes": {},
        "modificables": ["habito", "sueno"], "modelo": MODELO, "semilla": SEMILLA,
        "descripcion": "Todo discreto (3 a 5 niveles) con relaciones no monótonas (U sobre el código ordinal).",
    })
