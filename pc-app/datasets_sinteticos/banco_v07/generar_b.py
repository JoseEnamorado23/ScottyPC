"""Banco v0.7 — dataset B: mixto (ordinales de 5 a 12 niveles, continuas y nominales), con un confusor latente.
Tamaños 500 y 3000.

    python generar_b.py            # semilla 702

El confusor latente ``motivacion`` (no está en el CSV) causa ``horas_estudio`` y ``asistencia``, que no tienen
arista entre sí: PC debería verlas dependientes por la latente (la fase 4 lo usa para medir el margen).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from comun import escribir, logistica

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


COLUMNAS = [
    "edad", "nivel_socio", "region", "puntaje_ingreso", "trabajo_dias", "horas_estudio", "asistencia", "satisfaccion",
    "tutorias", "rendimiento", "beca", "ruido_nom", "aprueba",
]


def generar_ruido(n: int = N, semilla: int = SEMILLA) -> dict[str, np.ndarray]:
    """Todo lo aleatorio de cada fila (latente incluida), en el mismo orden de sorteo de siempre."""
    rng = np.random.default_rng(semilla)
    return {
        "motivacion": rng.standard_normal(n),
        "edad": rng.gamma(2.0, 1.5, n),
        "nivel_socio": rng.standard_normal(n),
        "region": rng.choice(5, size=n, p=[0.4, 0.25, 0.15, 0.12, 0.08]),
        "puntaje_ingreso": rng.standard_normal(n),
        "trabajo_dias": rng.standard_normal(n),
        "horas_estudio": rng.standard_normal(n),
        "asistencia": rng.standard_normal(n),
        "satisfaccion": rng.standard_normal(n),
        "tutorias": rng.standard_normal(n),
        "rendimiento": rng.standard_normal(n),
        "beca": rng.random(n),
        "ruido_nom": rng.integers(0, 4, n),
        "aprueba": rng.random(n),
    }


def simular(
    ruido: dict[str, np.ndarray], do: dict[str, Any] | None = None, constantes: dict[str, Any] | None = None,
) -> tuple[pd.DataFrame, np.ndarray, dict[str, Any]]:
    """Las ecuaciones estructurales sobre ``ruido`` → (datos, P verdadera de aprobar, constantes).

    ``do``: {variable: valor o arreglo} fija esas variables (do-operador) y propaga el efecto a sus descendientes con
    el mismo ruido de cada fila (contrafactual a nivel de unidad). ``constantes``: medias, desviaciones y cortes de
    cuantiles de la muestra original (las devuelve la simulación sin ``do``); con un ``do`` son obligatorias, para que
    estandarizar y discretizar no dependan de la muestra intervenida. Sin ``do`` ni ``constantes`` el resultado es el
    de ``generar`` (los CSV del banco no cambian)."""
    do = do or {}
    fijas = constantes is not None
    if do and not fijas:
        raise ValueError("Con un do hacen falta las constantes de la muestra original (simular(ruido) sin do).")
    c: dict[str, Any] = dict(constantes) if fijas else {}

    def zc(nombre: str, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if not fijas:
            c[f"z:{nombre}"] = (float(x.mean()), float(x.std()))
        media, s = c[f"z:{nombre}"]
        return (x - media) / s if s > 0 else x - media

    def ordc(nombre: str, puntaje: np.ndarray, niveles: int, proporciones: list[float] | None = None) -> np.ndarray:
        valores = np.asarray(puntaje, dtype=float) + 1.0 * ruido[nombre]
        if not fijas:
            p = np.asarray(proporciones if proporciones is not None else [1.0] * niveles, dtype=float)
            c[f"cortes:{nombre}"] = np.quantile(valores, np.cumsum(p / p.sum())[:-1])
        return np.searchsorted(c[f"cortes:{nombre}"], valores, side="right").astype(int)

    def fijar(nombre: str, x: np.ndarray) -> np.ndarray:
        if nombre not in do:
            return x
        valor = do[nombre]
        return np.broadcast_to(valor(x) if callable(valor) else valor, x.shape).astype(float)

    n = len(ruido["motivacion"])
    motivacion = ruido["motivacion"]
    edad = fijar("edad", np.round(17 + ruido["edad"], 1))
    nivel_socio = fijar("nivel_socio", ordc("nivel_socio", np.zeros(n), 6, [0.25, 0.25, 0.2, 0.15, 0.1, 0.05]) + 1)
    region_i = ruido["region"]
    puntaje = fijar("puntaje_ingreso", np.round(
        300 + 40 * (0.6 * zc("nivel_socio", nivel_socio) + EFECTO_REGION_PUNTAJE[region_i] + ruido["puntaje_ingreso"])))
    trabajo = fijar("trabajo_dias", ordc("trabajo_dias", 0.6 * zc("edad", edad) - 0.6 * zc("nivel_socio", nivel_socio), 8))
    horas = fijar("horas_estudio", np.round(np.clip(
        12 + 4 * (-0.5 * zc("trabajo_dias", trabajo) + 0.7 * motivacion + ruido["horas_estudio"]), 0, None), 1))
    asistencia = fijar("asistencia", ordc("asistencia", -0.6 * zc("trabajo_dias", trabajo) + 0.7 * motivacion, 10) + 1)
    satisfaccion = fijar("satisfaccion", ordc(
        "satisfaccion", EFECTO_REGION_SATISFACCION[region_i] + 0.6 * zc("asistencia", asistencia), 5) + 1)
    tutorias = fijar("tutorias", ordc("tutorias", 0.7 * zc("puntaje_ingreso", puntaje), 12))
    rendimiento = fijar("rendimiento", np.round(3 + 0.5 * (
        0.5 * zc("puntaje_ingreso", puntaje) + 0.5 * zc("horas_estudio", horas) + 0.5 * zc("asistencia", asistencia)
        + 0.4 * zc("tutorias", tutorias) + ruido["rendimiento"]), 2))
    beca = fijar("beca", (ruido["beca"] < logistica(0.0 + (-1 - 0.7 * zc("nivel_socio", nivel_socio)
                                                          + 0.9 * zc("puntaje_ingreso", puntaje)))).astype(int))
    ruido_nom = np.array(["Norte", "Sur", "Este", "Oeste"])[ruido["ruido_nom"]]
    p_aprueba = logistica(0.0 + (0.3 + 1.1 * zc("rendimiento", rendimiento) + 0.7 * zc("beca", beca)
                                 + 0.6 * zc("satisfaccion", satisfaccion)))
    aprueba = (ruido["aprueba"] < p_aprueba).astype(int)
    datos = pd.DataFrame({
        "edad": edad, "nivel_socio": nivel_socio, "region": np.array(REGIONES)[region_i], "puntaje_ingreso": puntaje,
        "trabajo_dias": trabajo, "horas_estudio": horas, "asistencia": asistencia, "satisfaccion": satisfaccion,
        "tutorias": tutorias, "rendimiento": rendimiento, "beca": beca, "ruido_nom": ruido_nom, "aprueba": aprueba,
    })
    return datos, p_aprueba, c


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    return simular(generar_ruido(n, semilla))[0]


class Verdad:
    """P verdadera de aprobar de una fila del CSV (índice 0..N-1) con unas acciones (do), con su propio ruido y su
    motivación latente. Solo para el dataset B."""

    def __init__(self, n: int = N, semilla: int = SEMILLA) -> None:
        self.ruido = generar_ruido(n, semilla)
        self.datos, self.p_base, self.constantes = simular(self.ruido)

    def antes(self, fila: int) -> float:
        return float(self.p_base[fila])

    def p(self, fila: int, acciones: dict[str, float]) -> float:
        if not acciones:
            return self.antes(fila)
        ruido = {k: v[[fila]] for k, v in self.ruido.items()}
        return float(simular(ruido, {k: float(v) for k, v in acciones.items()}, self.constantes)[1][0])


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
