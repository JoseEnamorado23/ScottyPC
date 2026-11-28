"""Banco v0.7 — dataset A: todo discreto, pocos niveles (2 a 4). Tamaños 300 y 2000.

    python generar_a.py            # semilla 701

Doce variables observadas y el objetivo ``exito`` (binario). Una nominal de 3 categorías (``turno``, sin orden: su
efecto no es monótono en ningún código), una variable aislada (``ruido_bin``) y una con un solo padre (``ruido_ord``).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from comun import binaria, escribir, estandarizar as z, nominal, ordinal

SEMILLA = 701
N = 2000
TAMANOS = [300, 2000]

MODELO = {
    "sexo": "binaria, p = 0,5 (raíz)",
    "estrato": "ordinal 3 niveles, proporciones 0,4/0,4/0,2 (raíz)",
    "region": "ordinal 4 niveles (raíz)",
    "apoyo": "binaria: logística(-0,2 + 0,8·z(sexo) + 0,7·z(estrato))",
    "carga": "ordinal 3: 0,7·z(estrato) - 0,6·z(region) + N(0,1)",
    "distancia": "ordinal 4: 0,9·z(region) + N(0,1)",
    "habito": "binaria: logística(0,8·z(apoyo) + 0,7·z(carga))",
    "nivel_previo": "ordinal 3: 0,7·z(carga) - 0,8·z(distancia) + N(0,1)",
    "turno": "nominal 3 (manana, tarde, noche): logits 0 / 0,9·z(sexo) / 0,9·z(distancia)",
    "ruido_bin": "binaria, p = 0,5 (raíz, aislada)",
    "ruido_ord": "ordinal 3: 0,8·z(sexo) + N(0,1)",
    "exito": "binaria: logística(0,9·z(habito) + 0,8·z(nivel_previo) + efecto(turno)), efecto = 0 / -0,9 / 0,7",
}


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    sexo = binaria(np.zeros(n), rng)
    estrato = ordinal(np.zeros(n), 3, rng, proporciones=[0.4, 0.4, 0.2])
    region = ordinal(np.zeros(n), 4, rng)
    apoyo = binaria(-0.2 + 0.8 * z(sexo) + 0.7 * z(estrato), rng)
    carga = ordinal(0.7 * z(estrato) - 0.6 * z(region), 3, rng)
    distancia = ordinal(0.9 * z(region), 4, rng)
    habito = binaria(0.8 * z(apoyo) + 0.7 * z(carga), rng)
    nivel_previo = ordinal(0.7 * z(carga) - 0.8 * z(distancia), 3, rng)
    logits = np.column_stack([np.zeros(n), 0.9 * z(sexo), 0.9 * z(distancia)])
    turno_i = nominal(logits, rng)
    turno = np.array(["manana", "tarde", "noche"])[turno_i]
    ruido_bin = binaria(np.zeros(n), rng)
    ruido_ord = ordinal(0.8 * z(sexo), 3, rng)
    efecto_turno = np.array([0.0, -0.9, 0.7])[turno_i]
    exito = binaria(0.9 * z(habito) + 0.8 * z(nivel_previo) + efecto_turno, rng)
    return pd.DataFrame({
        "sexo": sexo, "estrato": estrato, "region": region, "apoyo": apoyo, "carga": carga, "distancia": distancia,
        "habito": habito, "nivel_previo": nivel_previo, "turno": turno, "ruido_bin": ruido_bin, "ruido_ord": ruido_ord,
        "exito": exito,
    })


ARISTAS = [
    ("sexo", "apoyo"), ("estrato", "apoyo"), ("estrato", "carga"), ("region", "carga"), ("region", "distancia"),
    ("apoyo", "habito"), ("carga", "habito"), ("carga", "nivel_previo"), ("distancia", "nivel_previo"),
    ("sexo", "turno"), ("distancia", "turno"), ("sexo", "ruido_ord"),
    ("habito", "exito"), ("nivel_previo", "exito"), ("turno", "exito"),
]
TIPOS = {
    "sexo": "binaria", "estrato": "ordinal", "region": "ordinal", "apoyo": "binaria", "carga": "ordinal",
    "distancia": "ordinal", "habito": "binaria", "nivel_previo": "ordinal", "turno": "nominal",
    "ruido_bin": "binaria", "ruido_ord": "ordinal", "exito": "binaria",
}

if __name__ == "__main__":
    escribir("a", generar(), TAMANOS, {
        "objetivo": "exito", "tipos": TIPOS, "aristas": ARISTAS, "latentes": {},
        "modificables": ["habito", "apoyo"], "modelo": MODELO, "semilla": SEMILLA,
        "descripcion": "Todo discreto, 2 a 4 niveles; una nominal de 3 categorías.",
    })
