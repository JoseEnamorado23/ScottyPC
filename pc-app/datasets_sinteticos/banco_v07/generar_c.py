"""Banco v0.7 — dataset C: mayoría continuas, con relaciones no lineales suaves. Tamaño 1000.

    python generar_c.py            # semilla 703

Diez continuas, una binaria (``grupo``) y el objetivo ``evento`` (binario). No linealidades: tanh, una cuadrática
suave, softplus y una U invertida parcial (``x9`` → ``evento``, para probar la detección de relaciones no monótonas).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from comun import binaria, escribir, estandarizar as z

SEMILLA = 703
N = 1000
TAMANOS = [1000]

MODELO = {
    "x1": "N(0,1) (raíz)",
    "x2": "N(0,1) (raíz)",
    "x3": "lognormal(0; 0,5) (raíz, asimétrica)",
    "grupo": "binaria, p = 0,4 (raíz)",
    "x4": "0,6·x1 + 0,5·tanh(1,5·x2) + N(0; 0,8)",
    "x5": "0,5·x2 + 0,5·z(x3) + N(0; 0,8)",
    "x6": "0,6·z(x4) + 0,15·z(x4)² + 0,5·grupo + N(0; 0,8)",
    "x7": "0,6·z(x5) - 0,4·x1 + N(0; 0,8)",
    "x8": "0,5·z(x6) + 0,6·softplus(z(x7)) + N(0; 0,8)",
    "x9": "0,6·z(x3) + N(0; 0,8)",
    "x10": "N(0,1) (raíz, aislada)",
    "evento": "binaria: logística(0,9·z(x8) - 0,6·z(x7) + 0,6·grupo + 0,7·z(x9) - 0,35·z(x9)²)",
}


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)

    def e(s=0.8):
        return s * rng.standard_normal(n)

    x1, x2 = rng.standard_normal(n), rng.standard_normal(n)
    x3 = rng.lognormal(0.0, 0.5, n)
    grupo = binaria(np.full(n, np.log(0.4 / 0.6)), rng)
    x4 = 0.6 * x1 + 0.5 * np.tanh(1.5 * x2) + e()
    x5 = 0.5 * x2 + 0.5 * z(x3) + e()
    x6 = 0.6 * z(x4) + 0.15 * z(x4) ** 2 + 0.5 * grupo + e()
    x7 = 0.6 * z(x5) - 0.4 * x1 + e()
    x8 = 0.5 * z(x6) + 0.6 * np.log1p(np.exp(z(x7))) + e()
    x9 = 0.6 * z(x3) + e()
    x10 = rng.standard_normal(n)
    evento = binaria(0.9 * z(x8) - 0.6 * z(x7) + 0.6 * grupo + 0.7 * z(x9) - 0.35 * z(x9) ** 2, rng)
    datos = {"x1": x1, "x2": x2, "x3": x3, "grupo": grupo, "x4": x4, "x5": x5, "x6": x6, "x7": x7, "x8": x8,
             "x9": x9, "x10": x10, "evento": evento}
    return pd.DataFrame({k: (np.round(v, 4) if k not in ("grupo", "evento") else v) for k, v in datos.items()})


ARISTAS = [
    ("x1", "x4"), ("x2", "x4"), ("x2", "x5"), ("x3", "x5"), ("x4", "x6"), ("grupo", "x6"), ("x5", "x7"),
    ("x1", "x7"), ("x6", "x8"), ("x7", "x8"), ("x3", "x9"), ("x8", "evento"), ("x7", "evento"), ("grupo", "evento"),
    ("x9", "evento"),
]
TIPOS = {c: "continua" for c in ("x1", "x2", "x3", "x4", "x5", "x6", "x7", "x8", "x9", "x10")}
TIPOS.update({"grupo": "binaria", "evento": "binaria"})

if __name__ == "__main__":
    escribir("c", generar(), TAMANOS, {
        "objetivo": "evento", "tipos": TIPOS, "aristas": ARISTAS, "latentes": {},
        "modificables": ["x6", "x8"], "modelo": MODELO, "semilla": SEMILLA,
        "descripcion": "Mayoría continuas; no linealidades suaves (tanh, cuadrática, softplus, U invertida parcial).",
    })
