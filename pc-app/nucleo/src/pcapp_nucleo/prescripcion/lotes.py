"""Prescripción por lotes y evaluación del prescriptor sobre test.

Ambos reparten los casos en bloques (opcionalmente entre procesos, con ``ejecutor``); el
resultado de cada caso no depende de los demás, así que es idéntico en paralelo y en secuencial.

La evaluación es INTERNA: mide qué haría el prescriptor según el modelo causal, no el efecto real
de las intervenciones. Con ``train`` añade dos pruebas que no dependen solo del modelo: la evidencia
de vecinos (resultado observado de los casos parecidos con las acciones prescritas) y el comparador
con otros métodos (``comparador.py``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import binomtest

from pcapp_nucleo.causal.contrafactuales import caso_desde_test
from pcapp_nucleo.causal.modelo import ModeloCausal, modelo_desde_diccionario
from pcapp_nucleo.prescripcion.configuracion import (
    GENETICO, GRADIENTE, ConfiguracionPrescripcion, configuracion_desde_diccionario, rango_original, salto_minimo,
)
from pcapp_nucleo.prescripcion.comparador import (
    TEXTO_COMPARADOR, MetodoComparado, ResumenEvidencia, comparar_caso, medias_exitosos, resumir_comparador,
    resumir_evidencia,
)
from pcapp_nucleo.prescripcion.evidencia import IndiceVecinos, construir_indice
from pcapp_nucleo.prescripcion.optimizadores import crear_optimizador
from pcapp_nucleo.prescripcion.prescriptor import ResultadoPrescripcion, prescribir_caso, prescribir_con_solucion
from pcapp_nucleo.prescripcion.problema import ProblemaPrescripcion
from pcapp_nucleo.prescripcion.referencia import ModeloReferencia, referencia_desde_diccionario
from pcapp_nucleo.recursos import ejecutar_en_ventana
from pcapp_nucleo.utilidades import a_diccionario_serializable

CASOS_POR_BLOQUE = 20
FRACCIONES_CAMBIO_MAXIMO = (0.10, 0.25, 0.40)
FACTORES_MU = (0.5, 1.0, 2.0)
TEXTO_EVALUACION_INTERNA = (
    "Esta es una evaluación INTERNA: indica qué lograría el prescriptor según el modelo causal, suponiendo "
    "que el modelo es correcto. No mide el efecto real de las intervenciones; para eso hace falta una "
    "validación experimental o un seguimiento de los casos."
)


class LoteCancelado(Exception):
    pass


def _en_bloques(
    funcion: Callable[..., list[Any]], argumentos: tuple, filas: pd.DataFrame, ejecutor: Executor | None,
    progreso: Callable[[int, int], None] | None, cancelacion: Any,
) -> list[Any]:
    avisar = progreso or (lambda *_: None)
    bloques = [filas.iloc[i:i + CASOS_POR_BLOQUE] for i in range(0, len(filas), CASOS_POR_BLOQUE)]
    resultados: list[list[Any] | None] = [None] * len(bloques)
    hechos = 0
    if ejecutor is None:
        for i, bloque in enumerate(bloques):
            if cancelacion is not None and cancelacion.is_set():
                raise LoteCancelado()
            resultados[i] = funcion(*argumentos, bloque)
            hechos += len(bloque)
            avisar(hechos, len(filas))
    else:
        def terminado(i: int, resultado: list[Any]) -> None:
            nonlocal hechos
            resultados[i] = resultado
            hechos += len(bloques[i])
            avisar(hechos, len(filas))

        completo = ejecutar_en_ventana(
            ejecutor, funcion, [(*argumentos, bloque) for bloque in bloques], terminado,
            lambda: cancelacion is not None and cancelacion.is_set(),
        )
        if not completo:
            raise LoteCancelado()
    return [r for bloque in resultados for r in bloque]


def _materializar(modelo, configuracion, referencia):
    if isinstance(modelo, dict):
        modelo = modelo_desde_diccionario(modelo)
    if isinstance(configuracion, dict):
        configuracion = configuracion_desde_diccionario(configuracion)
    if isinstance(referencia, dict):
        referencia = referencia_desde_diccionario(referencia)
    return modelo, configuracion, referencia


def _argumentos(modelo, configuracion, referencia, ejecutor) -> tuple:
    """En paralelo se envían diccionarios (se reconstruyen en cada proceso)."""
    if ejecutor is None:
        return modelo, configuracion, referencia
    return modelo.datos, a_diccionario_serializable(configuracion), a_diccionario_serializable(referencia)


# --- Lote ------------------------------------------------------------------------------------


def _lote_bloque(
    modelo, configuracion, referencia, mu: float, vecinos: IndiceVecinos | None, filas: pd.DataFrame
) -> list[dict[str, Any]]:
    modelo, configuracion, referencia = _materializar(modelo, configuracion, referencia)
    salida = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        resultado = prescribir_caso(modelo, caso, configuracion, mu, referencia, filas.loc[[indice]], vecinos=vecinos)
        salida.append(a_diccionario_serializable(resultado))
    return salida


def prescribir_lote(
    modelo: ModeloCausal, filas: pd.DataFrame, configuracion: ConfiguracionPrescripcion, mu: float,
    referencia: ModeloReferencia | None, progreso=None, cancelacion=None, ejecutor: Executor | None = None,
    train: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    """Prescripción de cada fila (preparada; el índice identifica el caso). Devuelve los resultados
    serializados, en el orden de ``filas``. Con ``train``, cada resultado trae su evidencia de vecinos."""
    filas = filas.drop(columns=[modelo.objetivo], errors="ignore")
    vecinos = construir_indice(modelo, train, configuracion) if train is not None else None
    argumentos = (*_argumentos(modelo, configuracion, referencia, ejecutor), mu, vecinos)
    return _en_bloques(_lote_bloque, argumentos, filas, ejecutor, progreso, cancelacion)


def que_no_cumplen(modelo: ModeloCausal, filas: pd.DataFrame, configuracion: ConfiguracionPrescripcion) -> pd.DataFrame:
    """Filas cuyo valor predicho sin intervenir NO cumple el objetivo."""
    conservar = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        problema = ProblemaPrescripcion(modelo, caso, configuracion, 0.0)
        if not problema.alcanza_pedida(float(problema.p([np.zeros(problema.k)], [problema.actual])[0])):
            conservar.append(indice)
    return filas.loc[conservar]


# --- Evaluación ------------------------------------------------------------------------------


def _con_cambio_maximo(modelo: ModeloCausal, c: ConfiguracionPrescripcion, fraccion: float) -> ConfiguracionPrescripcion:
    acciones = {}
    for v, a in c.acciones.items():
        rango = rango_original(modelo, v)
        cambio = fraccion * (rango[1] - rango[0]) if rango else None
        if cambio is not None and c.v07:  # con las reglas v0.7, al menos un paso (como el valor por defecto)
            cambio = max(cambio, salto_minimo(modelo, v, a.paso))
        acciones[v] = replace(a, cambio_maximo=cambio) if rango else a
    return replace(c, acciones=acciones)


def _resumen_caso(r: ResultadoPrescripcion, segundos: float) -> dict[str, Any]:
    resumen = {
        "alcanzado": r.alcanzado, "costo": r.costo_total, "segundos": segundos,
        "requiere_revision": r.requiere_revision, "extrapolacion": r.extrapolacion,
        "cambios": {a.variable: a.cambio for a in r.acciones},
        "acciones_usadas": len(r.acciones), "acciones_posibles": len(r.acciones) + len(r.sin_cambio),
    }
    if r.metas is not None:
        resumen["alcanza_meta_efectiva"] = r.metas["alcanza_meta_efectiva"]
        resumen["cae_a_meta_pedida"] = r.metas["cae_a_meta_pedida"]
    return resumen


def _evaluacion_rapida_bloque(
    modelo, configuracion, referencia, mu: float, vecinos: IndiceVecinos | None, filas: pd.DataFrame
) -> list[dict[str, Any]]:
    """Solo la prescripción base de cada caso (sin comparador, sensibilidades ni el otro optimizador)."""
    modelo, configuracion, referencia = _materializar(modelo, configuracion, referencia)
    optimizador = crear_optimizador(configuracion.optimizador, configuracion)
    salida = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        t = time.perf_counter()
        r = prescribir_caso(modelo, caso, configuracion, mu, referencia, filas.loc[[indice]], optimizador)
        salida.append({"indice": int(indice), "base": _resumen_caso(r, time.perf_counter() - t)})
    return salida


def _evaluacion_bloque(
    modelo, configuracion, referencia, mu: float, vecinos: IndiceVecinos | None, filas: pd.DataFrame
) -> list[dict[str, Any]]:
    modelo, configuracion, referencia = _materializar(modelo, configuracion, referencia)
    medias = medias_exitosos(vecinos) if vecinos is not None else None
    variantes: dict[str, tuple[ConfiguracionPrescripcion, float, str]] = {
        "base": (configuracion, mu, configuracion.optimizador),
    }
    for fraccion in FRACCIONES_CAMBIO_MAXIMO:
        variantes[f"cambio_maximo_{fraccion:.2f}"] = (_con_cambio_maximo(modelo, configuracion, fraccion), mu, configuracion.optimizador)
    for factor in FACTORES_MU:
        variantes[f"mu_x{factor:g}"] = (configuracion, mu * factor, configuracion.optimizador)
    for nombre in (GRADIENTE, GENETICO):
        variantes[f"optimizador_{nombre}"] = (configuracion, mu, nombre)
    salida = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        fila = filas.loc[[indice]]
        registro = {"indice": int(indice)}
        cache: dict[tuple, dict[str, Any]] = {}
        # Variante base: también da la solución para el comparador (mismo problema, sin repetir).
        problema = ProblemaPrescripcion(modelo, caso, configuracion, mu)
        optimizador_base = crear_optimizador(configuracion.optimizador, configuracion)
        t = time.perf_counter()
        r, solucion = prescribir_con_solucion(modelo, caso, configuracion, mu, referencia, fila, optimizador_base, problema)
        cache[(id(configuracion), mu, configuracion.optimizador)] = _resumen_caso(r, time.perf_counter() - t)
        registro["comparador"] = comparar_caso(
            modelo, caso, configuracion, problema, solucion, referencia, fila, vecinos, medias, optimizador_base,
        )
        for nombre, (c, m, optimizador) in variantes.items():
            clave = (id(c), m, optimizador)
            if clave not in cache:
                t = time.perf_counter()
                r = prescribir_caso(modelo, caso, c, m, referencia, fila, crear_optimizador(optimizador, c))
                cache[clave] = _resumen_caso(r, time.perf_counter() - t)
            registro[nombre] = cache[clave]
        salida.append(registro)
    return salida


@dataclass(frozen=True)
class ComparacionOptimizadores:
    optimizador: str
    tasa_exito: float
    costo_medio: float
    segundos_medios: float


@dataclass(frozen=True)
class EvaluacionPrescriptor:
    casos: int
    tasa_exito: float
    no_alcanzables: int
    cambio_medio: dict[str, dict[str, float]]
    porcentaje_acciones_en_cero: float
    porcentaje_requiere_revision: float
    porcentaje_extrapolacion: float
    sensibilidad_cambio_maximo: list[dict[str, Any]]
    sensibilidad_mu: list[dict[str, Any]]
    comparacion_optimizadores: list[ComparacionOptimizadores]
    mcnemar: dict[str, Any]
    mu: float
    texto: str = TEXTO_EVALUACION_INTERNA
    evidencia_vecinos: ResumenEvidencia | None = None
    comparador: list[MetodoComparado] = field(default_factory=list)
    texto_comparador: str = TEXTO_COMPARADOR
    # --- Desde la v0.7 (con valor por defecto: las evaluaciones guardadas antes siguen leyéndose) ---
    modo: str = "completa"  # "rapida": muestra estratificada, solo la prescripción base
    casos_no_cumplen: int | None = None  # casos de test que no cumplen la meta (de ellos sale la muestra)
    costo_medio: float | None = None  # de las prescripciones que alcanzan la meta
    porcentaje_sin_accion: float | None = None  # casos sin ninguna acción (ninguna mejora posible con las restricciones)
    tasa_meta_efectiva: float | None = None  # reglas v0.7: casos que alcanzan también la meta efectiva
    porcentaje_cae_meta_pedida: float | None = None  # reglas v0.7: la efectiva no se alcanzó y se usó la pedida


def _tasa(registros, variante) -> float:
    return float(np.mean([r[variante]["alcanzado"] for r in registros])) if registros else 0.0


def _costo(registros, variante) -> float:
    return float(np.mean([r[variante]["costo"] for r in registros])) if registros else 0.0


# Evaluación rápida: hasta 200 casos de test que no cumplen la meta, estratificados por la distancia a la meta. Con
# 200 casos el error estándar de una tasa de éxito es ≤ 3,5 pp (≈ 1,5 pp cerca del 95 %); en el banco la tasa y el
# costo medio quedan cerca de los de la evaluación completa (ver docs/entrenar_sin_interfaz.md).
CASOS_EVALUACION_RAPIDA = 200
RAPIDA, COMPLETA = "rapida", "completa"
MODOS_EVALUACION = (RAPIDA, COMPLETA)


def _muestra_rapida(
    modelo: ModeloCausal, filas: pd.DataFrame, configuracion: ConfiguracionPrescripcion, casos: int,
) -> tuple[pd.DataFrame, int]:
    """(muestra estratificada de los casos que no cumplen la meta, cuántos no la cumplen)."""
    from pcapp_nucleo.prescripcion.calibracion import _brechas_bloque, submuestra_estratificada

    brechas = [(i, b) for i, cumple, b in _brechas_bloque(modelo, configuracion, filas) if not cumple]
    return filas.loc[submuestra_estratificada(brechas, casos, modelo.semilla)], len(brechas)


def evaluar_prescriptor(
    modelo: ModeloCausal, test: pd.DataFrame, configuracion: ConfiguracionPrescripcion, mu: float,
    referencia: ModeloReferencia | None, progreso=None, cancelacion=None, ejecutor: Executor | None = None,
    train: pd.DataFrame | None = None, modo: str = COMPLETA, casos_rapida: int = CASOS_EVALUACION_RAPIDA,
) -> EvaluacionPrescriptor:
    """Evalúa sobre los casos de test que no cumplen el objetivo (sin reajustar nada). ``train``
    (con el objetivo) habilita la evidencia de vecinos y el comparador con otros métodos.

    ``modo = "rapida"``: una muestra estratificada de ``casos_rapida`` casos y solo la prescripción base (éxito,
    costo y cambio por acción); sin comparador, sensibilidades ni comparación de optimizadores."""
    if modo not in MODOS_EVALUACION:
        raise ValueError(f"modo debe ser 'rapida' o 'completa' (vale {modo!r}).")
    sin_objetivo = test.drop(columns=[modelo.objetivo], errors="ignore")
    if modo == RAPIDA:
        casos, no_cumplen = _muestra_rapida(modelo, sin_objetivo, configuracion, casos_rapida)
        argumentos = (*_argumentos(modelo, configuracion, referencia, ejecutor), mu, None)
        registros = _en_bloques(_evaluacion_rapida_bloque, argumentos, casos, ejecutor, progreso, cancelacion)
        return _resumir_rapida(modelo, configuracion, mu, registros, no_cumplen)
    casos = que_no_cumplen(modelo, sin_objetivo, configuracion)
    vecinos = construir_indice(modelo, train, configuracion) if train is not None else None
    argumentos = (*_argumentos(modelo, configuracion, referencia, ejecutor), mu, vecinos)
    registros = _en_bloques(_evaluacion_bloque, argumentos, casos, ejecutor, progreso, cancelacion)
    return _resumir_completa(modelo, configuracion, mu, registros, vecinos, _comunes(configuracion, registros, COMPLETA, len(casos)))


def _comunes(configuracion, registros, modo: str, no_cumplen: int) -> dict[str, Any]:
    base = [r["base"] for r in registros]
    exitosos = [r["costo"] for r in base if r["alcanzado"]]
    v07 = configuracion.v07 and bool(base)
    return {
        "modo": modo, "casos_no_cumplen": no_cumplen,
        "costo_medio": float(np.mean(exitosos)) if exitosos else None,
        "porcentaje_sin_accion": 100.0 * float(np.mean([r["acciones_usadas"] == 0 for r in base])) if base else 0.0,
        "tasa_meta_efectiva": float(np.mean([r.get("alcanza_meta_efectiva", False) for r in base])) if v07 else None,
        "porcentaje_cae_meta_pedida": 100.0 * float(np.mean([r.get("cae_a_meta_pedida", False) for r in base])) if v07 else None,
    }


def _cambio_medio(modelo, configuracion, base) -> dict[str, dict[str, float]]:
    cambios: dict[str, list[float]] = {}
    for r in base:
        for variable, cambio in r["cambios"].items():
            if cambio is not None:
                cambios.setdefault(variable, []).append(cambio)
    rangos = {v: rango_original(modelo, v) for v in configuracion.acciones}
    return {
        v: {
            "cambio_medio": float(np.mean(x)), "cambio_absoluto_medio": float(np.mean(np.abs(x))),
            "usos": len(x), "rango_train": (rangos[v][1] - rangos[v][0]) if rangos.get(v) else None,
        }
        for v, x in cambios.items()
    }


def _en_cero(base) -> float:
    posibles = sum(r["acciones_posibles"] for r in base)
    usadas = sum(r["acciones_usadas"] for r in base)
    return 100.0 * (1 - usadas / posibles) if posibles else 100.0


def _resumir_rapida(modelo, configuracion, mu, registros, no_cumplen: int) -> EvaluacionPrescriptor:
    base = [r["base"] for r in registros]
    return EvaluacionPrescriptor(
        casos=len(registros), tasa_exito=_tasa(registros, "base"), no_alcanzables=sum(1 for r in base if not r["alcanzado"]),
        cambio_medio=_cambio_medio(modelo, configuracion, base), porcentaje_acciones_en_cero=_en_cero(base),
        porcentaje_requiere_revision=100.0 * float(np.mean([r["requiere_revision"] for r in base])) if base else 0.0,
        porcentaje_extrapolacion=100.0 * float(np.mean([r["extrapolacion"] for r in base])) if base else 0.0,
        sensibilidad_cambio_maximo=[], sensibilidad_mu=[], comparacion_optimizadores=[], mcnemar={}, mu=mu,
        **_comunes(configuracion, registros, RAPIDA, no_cumplen),
    )


def _resumir_completa(modelo, configuracion, mu, registros, vecinos, extra) -> EvaluacionPrescriptor:
    comparador = [r["comparador"] for r in registros]
    base = [r["base"] for r in registros]
    cambios: dict[str, list[float]] = {}
    for r in base:
        for variable, cambio in r["cambios"].items():
            if cambio is not None:
                cambios.setdefault(variable, []).append(cambio)
    posibles = sum(r["acciones_posibles"] for r in base)
    usadas = sum(r["acciones_usadas"] for r in base)
    rangos = {v: rango_original(modelo, v) for v in configuracion.acciones}
    sensibilidad_cambio = [
        {
            "fraccion_rango": f, "tasa_exito": _tasa(registros, f"cambio_maximo_{f:.2f}"),
            "costo_medio": _costo(registros, f"cambio_maximo_{f:.2f}"),
        }
        for f in FRACCIONES_CAMBIO_MAXIMO
    ]
    sensibilidad_mu = [
        {"mu": mu * f, "factor": f, "tasa_exito": _tasa(registros, f"mu_x{f:g}"), "costo_medio": _costo(registros, f"mu_x{f:g}")}
        for f in FACTORES_MU
    ]
    comparacion = [
        ComparacionOptimizadores(
            nombre, _tasa(registros, f"optimizador_{nombre}"), _costo(registros, f"optimizador_{nombre}"),
            float(np.mean([r[f"optimizador_{nombre}"]["segundos"] for r in registros])) if registros else 0.0,
        )
        for nombre in (GRADIENTE, GENETICO)
    ]
    solo_gradiente = sum(1 for r in registros if r[f"optimizador_{GRADIENTE}"]["alcanzado"] and not r[f"optimizador_{GENETICO}"]["alcanzado"])
    solo_genetico = sum(1 for r in registros if r[f"optimizador_{GENETICO}"]["alcanzado"] and not r[f"optimizador_{GRADIENTE}"]["alcanzado"])
    discordantes = solo_gradiente + solo_genetico
    p = float(binomtest(min(solo_gradiente, solo_genetico), discordantes, 0.5).pvalue) if discordantes else 1.0
    return EvaluacionPrescriptor(
        casos=len(registros),
        tasa_exito=_tasa(registros, "base"),
        no_alcanzables=sum(1 for r in base if not r["alcanzado"]),
        cambio_medio={
            v: {
                "cambio_medio": float(np.mean(x)), "cambio_absoluto_medio": float(np.mean(np.abs(x))),
                "usos": len(x), "rango_train": (rangos[v][1] - rangos[v][0]) if rangos.get(v) else None,
            }
            for v, x in cambios.items()
        },
        porcentaje_acciones_en_cero=100.0 * (1 - usadas / posibles) if posibles else 100.0,
        porcentaje_requiere_revision=100.0 * float(np.mean([r["requiere_revision"] for r in base])) if base else 0.0,
        porcentaje_extrapolacion=100.0 * float(np.mean([r["extrapolacion"] for r in base])) if base else 0.0,
        sensibilidad_cambio_maximo=sensibilidad_cambio,
        sensibilidad_mu=sensibilidad_mu,
        comparacion_optimizadores=comparacion,
        mcnemar={"solo_gradiente": solo_gradiente, "solo_genetico": solo_genetico, "p_valor": p,
                 "prueba": "McNemar exacta (binomial sobre los pares discordantes)"},
        mu=mu,
        evidencia_vecinos=resumir_evidencia(comparador, vecinos),
        comparador=resumir_comparador(comparador, vecinos),
        **extra,
    )
