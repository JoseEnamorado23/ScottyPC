"""Piezas comunes de los generadores del banco de validación v0.7 (fase 3).

Cada dataset del banco sale de un modelo causal **conocido**: un DAG sobre variables observadas (y, si hay, latentes)
con una ecuación estructural por nodo. El generador escribe, para cada tamaño, ``<nombre>_n<filas>.csv`` y un único
``<nombre>_verdad.json`` con el grafo verdadero, el tipo de cada columna, el modelo generador y la semilla.

Convenciones del modelo:

- Los puntajes se estandarizan antes de discretizar, así un coeficiente ``β`` significa lo mismo en todas las
  ecuaciones (efecto de una desviación estándar del padre sobre el puntaje latente del hijo, con ruido N(0, 1)).
- Ordinal de ``k`` niveles: el puntaje del hijo (efecto de los padres + ruido) se corta en cuantiles con probabilidades
  ``proporciones`` (por defecto, iguales).
- Binaria: Bernoulli(logística(intercepto + puntaje)).
- Nominal: multinomial logit; cada categoría tiene su efecto (padres → nominal) y cada categoría aporta su efecto a
  los hijos (nominal → hijo). Las frecuencias base siguen una ley de Zipf para que haya categorías raras.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

CARPETA = Path(__file__).resolve().parent

_SILABAS = ("ba", "ce", "di", "fo", "gu", "la", "me", "ni", "po", "ru", "sa", "te", "vi", "zo", "ca", "lo", "mu",
            "pe", "ri", "to", "na", "be", "go", "ju", "ke", "da", "fi", "le", "mo", "su")


def estandarizar(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    s = x.std()
    return (x - x.mean()) / s if s > 0 else x - x.mean()


def logistica(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def ordinal(puntaje: np.ndarray, niveles: int, rng: np.random.Generator, ruido: float = 1.0,
            proporciones: list[float] | None = None) -> np.ndarray:
    """Códigos 0..niveles-1 cortando ``puntaje + ruido`` en cuantiles."""
    z = np.asarray(puntaje, dtype=float) + ruido * rng.standard_normal(len(puntaje))
    p = np.asarray(proporciones if proporciones is not None else [1.0] * niveles, dtype=float)
    cortes = np.quantile(z, np.cumsum(p / p.sum())[:-1])
    return np.searchsorted(cortes, z, side="right").astype(int)


def binaria(puntaje: np.ndarray, rng: np.random.Generator, intercepto: float = 0.0) -> np.ndarray:
    return (rng.random(len(puntaje)) < logistica(intercepto + puntaje)).astype(int)


def nombres_categorias(k: int, rng: np.random.Generator) -> list[str]:
    """``k`` nombres inventados de 2-3 sílabas, distintos y sin números (para que no parezcan un orden)."""
    vistos: list[str] = []
    while len(vistos) < k:
        nombre = "".join(rng.choice(_SILABAS, size=int(rng.integers(2, 4)))).capitalize()
        if nombre not in vistos:
            vistos.append(nombre)
    return vistos


def zipf(k: int, s: float = 1.1) -> np.ndarray:
    p = 1.0 / np.arange(1, k + 1) ** s
    return p / p.sum()


def nominal(logits: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Índice de categoría por fila desde una matriz de logits (filas × categorías)."""
    logits = logits - logits.max(axis=1, keepdims=True)
    p = np.exp(logits)
    p /= p.sum(axis=1, keepdims=True)
    u = rng.random((len(p), 1))
    return (p.cumsum(axis=1) < u).sum(axis=1).clip(max=p.shape[1] - 1)


def huella(modelo: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(modelo, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def escribir(nombre: str, datos: pd.DataFrame, tamanos: list[int], verdad: dict[str, Any]) -> None:
    """Escribe ``<nombre>_n<filas>.csv`` (las primeras filas de una misma muestra) y ``<nombre>_verdad.json``.

    ``verdad``: ``objetivo``, ``tipos`` ({columna: continua|ordinal|binaria|nominal}), ``ordenes`` (ordinales),
    ``aristas`` ([origen, destino] entre observadas), ``latentes`` ({latente: [hijos]}), ``modificables``,
    ``modelo`` (ecuaciones en texto) y ``semilla``.
    """
    observadas = list(datos.columns)
    aristas = [list(a) for a in verdad["aristas"]]
    for o, d in aristas:
        assert o in observadas and d in observadas, (o, d)
    padres = {v: sorted(o for o, d in aristas if d == v) for v in observadas}
    hijos_latentes = {h for hs in verdad.get("latentes", {}).values() for h in hs}
    verdad = {
        **verdad,
        "nombre": nombre,
        "columnas": observadas,
        "tamanos": tamanos,
        "aristas": aristas,
        # Exógenas: sin padres observados ni latentes (las que la fase 3 usa como «inmutables»).
        "exogenas": [v for v in observadas if not padres[v] and v not in hijos_latentes and v != verdad["objetivo"]],
    }
    verdad["huella_modelo"] = huella({k: verdad[k] for k in ("aristas", "latentes", "modelo", "semilla", "tipos")})
    for n in tamanos:
        datos.head(n).to_csv(CARPETA / f"{nombre}_n{n}.csv", index=False)
    (CARPETA / f"{nombre}_verdad.json").write_text(json.dumps(verdad, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{nombre}: {len(observadas)} columnas, {len(aristas)} aristas verdaderas, tamaños {tamanos}")
