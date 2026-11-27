"""Dataset sintético con ceros sospechosos (como Pima: ceros que son faltantes y ceros legítimos).

No se versiona el CSV: las pruebas lo escriben en una carpeta temporal con la semilla fija.
"""

from pathlib import Path

import numpy as np
import pandas as pd

# Columnas cuyos ceros son faltantes (en la terminal se marcaron ceros_como_faltantes); Embarazos tiene
# ceros legítimos y se conserva.
CEROS_FALTANTES = ["Glucosa", "Presion", "Pliegue", "Insulina", "IMC"]
CEROS_LEGITIMOS = "Embarazos"


def dataset_ceros(n: int = 600, semilla: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    datos = pd.DataFrame({
        "Embarazos": rng.poisson(3, n),
        "Glucosa": rng.normal(120, 30, n).round().clip(45, 199),
        "Presion": rng.normal(70, 12, n).round().clip(30, 120),
        "Pliegue": rng.normal(28, 9, n).round().clip(7, 60),
        "Insulina": rng.lognormal(4.8, 0.6, n).round().clip(15, 800),
        "IMC": rng.normal(32, 6, n).round(1).clip(18, 60),
        "Edad": rng.integers(21, 70, n),
    })
    logit = -9 + 0.045 * datos["Glucosa"] + 0.08 * datos["IMC"] + 0.02 * datos["Edad"]
    datos["Resultado"] = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    for columna, proporcion in zip(CEROS_FALTANTES, (0.01, 0.05, 0.25, 0.4, 0.015)):
        filas = rng.choice(n, max(1, int(n * proporcion)), replace=False)
        datos.loc[filas, columna] = 0
    return datos


def escribir_dataset_ceros(carpeta: Path) -> Path:
    ruta = Path(carpeta) / "ceros_sintetico.csv"
    dataset_ceros().to_csv(ruta, index=False)
    return ruta
