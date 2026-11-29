"""Calibración automática de μ (peso de la intervención mínima), solo con train.

Sobre los casos de train que NO cumplen el objetivo, se elige el μ más grande de la rejilla con
el que al menos ``exito_calibracion`` (95 %) de esos casos alcanza el objetivo. Si ningún μ lo
consigue, se usa el más pequeño y se advierte.

La tasa se calcula sobre los casos **alcanzables**: los que alcanzan el objetivo con μ = 0 (sin
penalizar el costo), dentro de los límites, el cambio máximo y la dirección permitidos. Un caso
que no se puede alcanzar con ningún μ no dice nada sobre μ; se cuenta aparte.

Para que no tarde demasiado:
- la abducción de cada caso se hace una sola vez y se reutiliza para todos los μ;
- cada caso resuelve primero con μ = 0 y después la rejilla de menor a mayor μ, arrancando desde
  su solución con el μ anterior (un solo arranque, sin puntos aleatorios);
- los casos se reparten en bloques entre procesos (``ejecutor``). Como la cadena de cada caso no
  depende de los demás, el resultado es idéntico en paralelo y en secuencial.

La prescripción final usa multiarranque, y el informe lo indica.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from pcapp_nucleo.causal.configuracion import decimal
from pcapp_nucleo.causal.contrafactuales import caso_desde_test
from pcapp_nucleo.causal.modelo import ModeloCausal
from pcapp_nucleo.prescripcion.configuracion import ConfiguracionPrescripcion, configuracion_desde_diccionario
from pcapp_nucleo.prescripcion.optimizadores import GradienteProximal, optimizar_caso
from pcapp_nucleo.prescripcion.prescriptor import semilla_de_caso
from pcapp_nucleo.prescripcion.problema import ProblemaPrescripcion
from pcapp_nucleo.recursos import ejecutar_en_ventana
from pcapp_nucleo.utilidades import a_diccionario_serializable

NOTA_CALIBRACION = (
    "La calibración usa solo casos de entrenamiento y un solo arranque por caso (el valor actual, o la "
    "solución obtenida con el μ anterior de la rejilla); la prescripción final usa multiarranque. La tasa de "
    "éxito se calcula sobre los casos alcanzables (los que alcanzan el objetivo sin penalizar el costo, "
    "dentro de las restricciones)."
)
CASOS_POR_BLOQUE = 25


class CalibracionCancelada(Exception):
    pass


@dataclass(frozen=True)
class PuntoRejilla:
    mu: float
    tasa_exito: float | None
    exitos: int
    evaluados: int
    # Reglas v0.7: costo medio de las soluciones exitosas con este μ (la curva μ–éxito–costo del portal).
    costo_medio: float | None = None


@dataclass(frozen=True)
class CalibracionMu:
    mu: float
    rejilla: list[PuntoRejilla]
    casos: int
    alcanzables: int
    no_alcanzables: int
    casos_que_ya_cumplen: int
    exito_requerido: float
    advertencia: str | None
    nota: str = NOTA_CALIBRACION
    # --- Reglas v0.7 (``None`` con las anteriores) ---
    reglas: str | None = None
    casos_no_cumplen_train: int | None = None  # de los que sale la submuestra estratificada
    tolerancia_meseta: float | None = None
    exito_maximo: float | None = None
    meseta: list[float] | None = None  # [μ menor, μ mayor] con éxito ≥ máximo − tolerancia
    borde: str | None = None  # "inferior" | "superior" si el elegido sigue en un extremo tras ampliar la rejilla
    ampliaciones: list[str] | None = None  # cada ampliación de la rejilla, en lenguaje claro
    motivo: str | None = None  # por qué se eligió este μ, en lenguaje claro


def _calibrar_bloque(
    modelo: ModeloCausal | dict[str, Any], configuracion: ConfiguracionPrescripcion | dict[str, Any],
    filas: pd.DataFrame, rejilla: list[float],
) -> list[tuple[bool, bool, list[bool]]]:
    """Para cada fila: (ya cumple, alcanzable con μ = 0, éxito con cada μ de la rejilla)."""
    if isinstance(modelo, dict):
        from pcapp_nucleo.causal.modelo import modelo_desde_diccionario

        modelo = modelo_desde_diccionario(modelo)
    if isinstance(configuracion, dict):
        configuracion = configuracion_desde_diccionario(configuracion)
    optimizador = GradienteProximal.desde(configuracion, arranques_aleatorios=0)
    salida = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        problema = ProblemaPrescripcion(modelo, caso, configuracion, 0.0)
        if problema.alcanzado(float(problema.p([np.zeros(problema.k)], [problema.actual])[0])):
            salida.append((True, False, []))
            continue
        semilla = semilla_de_caso(modelo, caso)
        solucion, _ = optimizar_caso(problema, optimizador, semilla)
        alcanzable = problema.alcanzado(float(problema.p([solucion.d], [solucion.estado])[0]))
        exitos = []
        if alcanzable:
            for mu in rejilla:
                con_mu = problema.con_mu(mu)
                solucion, _ = optimizar_caso(con_mu, optimizador, semilla, solucion)
                exitos.append(con_mu.alcanzado(float(con_mu.p([solucion.d], [solucion.estado])[0])))
        salida.append((False, alcanzable, exitos))
    return salida


# --- Reglas v0.7 ---------------------------------------------------------------------------------------------
# Meseta de máximo éxito: los μ con éxito ≥ máximo − 2 puntos porcentuales. Con 300 casos el error estándar de una
# tasa cerca del 95 % es ≈ 1,3 pp, y como todos los μ se evalúan sobre los mismos casos las diferencias tienen aún
# menos ruido: 2 pp separa una caída real de una fluctuación sin exigir el máximo exacto.
TOLERANCIA_MESETA = 0.02
# Submuestra estratificada de casos de train que no cumplen la meta (ver docs: el μ elegido coincide o queda a un
# punto de la rejilla del de todos los casos en el banco y permanencia).
CASOS_CALIBRACION = 300
ESTRATOS_CALIBRACION = 5
# Ampliación de la rejilla cuando el elegido cae en un extremo: de una década (3 puntos) cada vez, hasta 3 veces.
PUNTOS_POR_DECADA = 3
MAXIMAS_AMPLIACIONES = 3
NOTA_CALIBRACION_V07 = (
    "La calibración usa una submuestra estratificada (por la distancia a la meta) de hasta 300 casos de entrenamiento "
    "que no cumplen la meta y un solo arranque por caso; la prescripción final usa multiarranque. Se elige el mayor μ "
    "cuyo éxito queda a no más de 2 puntos del máximo; si el elegido cae en un extremo, la rejilla se amplía. La tasa "
    "de éxito se calcula sobre los casos alcanzables (los que alcanzan la meta efectiva sin penalizar el costo)."
)


def _materializar(modelo, configuracion):
    if isinstance(modelo, dict):
        from pcapp_nucleo.causal.modelo import modelo_desde_diccionario

        modelo = modelo_desde_diccionario(modelo)
    if isinstance(configuracion, dict):
        configuracion = configuracion_desde_diccionario(configuracion)
    return modelo, configuracion


def _brechas_bloque(modelo, configuracion, filas: pd.DataFrame) -> list[tuple[int, bool, float]]:
    """Para cada fila: (índice, cumple la meta pedida sin intervenir, brecha inicial respecto de la efectiva)."""
    modelo, configuracion = _materializar(modelo, configuracion)
    salida = []
    for indice in filas.index:
        problema = ProblemaPrescripcion(modelo, caso_desde_test(modelo, filas, int(indice)), configuracion, 0.0)
        p = float(problema.p([np.zeros(problema.k)], [problema.actual])[0])
        salida.append((int(indice), problema.alcanza_pedida(p), float(problema.brecha(np.array([p]))[0])))
    return salida


def _cadena_bloque(modelo, configuracion, rejilla: list[float], filas: pd.DataFrame) -> list[tuple[bool, list[bool], list[float]]]:
    """Para cada fila (que no cumple): (alcanzable con μ = 0, éxito y costo con cada μ de la rejilla ascendente)."""
    modelo, configuracion = _materializar(modelo, configuracion)
    optimizador = GradienteProximal.desde(configuracion, arranques_aleatorios=0)
    salida = []
    for indice in filas.index:
        caso = caso_desde_test(modelo, filas, int(indice))
        problema = ProblemaPrescripcion(modelo, caso, configuracion, 0.0)
        semilla = semilla_de_caso(modelo, caso)
        solucion, _ = optimizar_caso(problema, optimizador, semilla)
        alcanzable = problema.alcanzado(float(problema.p([solucion.d], [solucion.estado])[0]))
        exitos, costos = [], []
        if alcanzable:
            for mu in rejilla:
                con_mu = problema.con_mu(mu)
                solucion, _ = optimizar_caso(con_mu, optimizador, semilla, solucion)
                exitos.append(con_mu.alcanzado(float(con_mu.p([solucion.d], [solucion.estado])[0])))
                costos.append(float(problema.con_mu(1.0).penalizacion(*problema.matrices([solucion.d], [solucion.estado]))[0]))
        salida.append((alcanzable, exitos, costos))
    return salida


def _en_bloques(funcion, argumentos: tuple, filas: pd.DataFrame, ejecutor, cancelacion, avisar) -> list[Any]:
    bloques = [filas.iloc[i:i + CASOS_POR_BLOQUE] for i in range(0, len(filas), CASOS_POR_BLOQUE)]
    resultados: list[Any] = [None] * len(bloques)
    hechos = 0
    if ejecutor is None:
        for i, bloque in enumerate(bloques):
            if cancelacion is not None and cancelacion.is_set():
                raise CalibracionCancelada()
            resultados[i] = funcion(*argumentos, bloque)
            hechos += len(bloque)
            avisar(hechos)
    else:
        def terminado(i: int, resultado: Any) -> None:
            nonlocal hechos
            resultados[i] = resultado
            hechos += len(bloques[i])
            avisar(hechos)

        completo = ejecutar_en_ventana(
            ejecutor, funcion, [(*argumentos, b) for b in bloques], terminado,
            lambda: cancelacion is not None and cancelacion.is_set(),
        )
        if not completo:
            raise CalibracionCancelada()
    return [r for bloque in resultados for r in bloque]


def submuestra_estratificada(
    brechas: list[tuple[int, float]], tamano: int, semilla: int, estratos: int = ESTRATOS_CALIBRACION,
) -> list[int]:
    """Índices de una submuestra de a lo sumo ``tamano`` casos, estratificada por la brecha inicial (quintiles: los
    casos cercanos a la meta y los lejanos quedan en su proporción). Determinista con ``semilla``."""
    if len(brechas) <= tamano:
        return sorted(i for i, _ in brechas)
    orden = sorted(brechas, key=lambda x: (x[1], x[0]))
    grupos = np.array_split(np.arange(len(orden)), estratos)
    rng = np.random.default_rng(np.random.SeedSequence([int(semilla), 4077]))
    cupos = [int(round(tamano * len(g) / len(orden))) for g in grupos]
    cupos[-1] += tamano - sum(cupos)
    elegidos: list[int] = []
    for grupo, cupo in zip(grupos, cupos):
        tomar = rng.choice(grupo, size=min(max(cupo, 0), len(grupo)), replace=False)
        elegidos.extend(orden[int(j)][0] for j in tomar)
    return sorted(elegidos)


def _decada(desde: float, hacia: int) -> list[float]:
    """Una década de puntos más allá de ``desde`` (hacia = −1 abajo, +1 arriba), sin incluirlo."""
    return [float(np.round(desde * 10 ** (hacia * k / PUNTOS_POR_DECADA), 10)) for k in range(1, PUNTOS_POR_DECADA + 1)]


def _calibrar_v07(
    modelo: ModeloCausal, train: pd.DataFrame, configuracion: ConfiguracionPrescripcion, progreso, cancelacion, ejecutor,
    casos_calibracion: int = CASOS_CALIBRACION,
) -> CalibracionMu:
    avisar = progreso or (lambda *_: None)
    paralelo = ejecutor is not None
    modelo_arg = modelo.datos if paralelo else modelo
    config_arg = a_diccionario_serializable(configuracion) if paralelo else configuracion
    filas = train.drop(columns=[modelo.objetivo], errors="ignore")
    # Avance: la selección de casos cuenta como una pasada por train y cada evaluación de la rejilla, una por la muestra.
    estimado = len(filas) + min(casos_calibracion, len(filas))
    avance = {"base": 0, "total": estimado}
    aviso = lambda hechos: avisar(min(avance["base"] + hechos, avance["total"]), avance["total"])  # noqa: E731

    brechas = _en_bloques(_brechas_bloque, (modelo_arg, config_arg), filas, ejecutor, cancelacion, aviso)
    ya_cumplen = sum(1 for _, cumple, _ in brechas if cumple)
    no_cumplen = [(i, b) for i, cumple, b in brechas if not cumple]
    sub = filas.loc[submuestra_estratificada(no_cumplen, casos_calibracion, modelo.semilla)]
    avance.update(base=len(filas), total=len(filas) + len(sub))

    resultados: dict[float, tuple[int, float | None]] = {}  # μ → (éxitos, costo medio de los exitosos)
    estado = {"alcanzables": 0}

    def evaluar(rejilla: list[float]) -> None:
        if not rejilla or sub.empty:
            return
        rejilla = sorted(rejilla)
        filas_cadena = _en_bloques(_cadena_bloque, (modelo_arg, config_arg, rejilla), sub, ejecutor, cancelacion, aviso)
        avance.update(base=avance["total"], total=avance["total"] + len(sub))
        validas = [r for r in filas_cadena if r[0]]
        estado["alcanzables"] = len(validas)
        for j, mu in enumerate(rejilla):
            costos = [r[2][j] for r in validas if r[1][j]]
            resultados[mu] = (sum(r[1][j] for r in validas), float(np.mean(costos)) if costos else None)

    rejilla = sorted({float(m) for m in configuracion.rejilla_mu})
    evaluar(rejilla)
    n = estado["alcanzables"]

    def elegir() -> tuple[float, float, list[float]]:
        tasas = {mu: e / n for mu, (e, _) in resultados.items()}
        maximo = max(tasas.values())
        meseta = sorted(mu for mu, t in tasas.items() if t >= maximo - TOLERANCIA_MESETA - 1e-12)
        return max(meseta), maximo, meseta

    ampliaciones: list[str] = []
    borde = None
    if n:
        for _ in range(MAXIMAS_AMPLIACIONES):
            elegido, _, _ = elegir()
            mus = sorted(resultados)
            if elegido == mus[-1]:
                nuevos = _decada(mus[-1], +1)
                ampliaciones.append(
                    f"El μ elegido ({decimal(elegido, 'g')}) era el mayor de la rejilla: se agregan "
                    f"{', '.join(decimal(m, 'g') for m in nuevos)}."
                )
            elif elegido == mus[0]:
                nuevos = _decada(mus[0], -1)
                ampliaciones.append(
                    f"El μ elegido ({decimal(elegido, 'g')}) era el menor de la rejilla (el éxito cae con μ mayores): "
                    f"se agregan {', '.join(decimal(m, 'g') for m in nuevos)}."
                )
            else:
                break
            evaluar(sorted(set(nuevos) - set(resultados)))
        elegido, maximo, meseta = elegir()
        mus = sorted(resultados)
        borde = "superior" if elegido == mus[-1] else "inferior" if elegido == mus[0] else None
    puntos = [PuntoRejilla(mu, (e / n) if n else None, e, n, c) for mu, (e, c) in sorted(resultados.items())]
    advertencia = None
    if n == 0:
        elegido, maximo, meseta = rejilla[0], 0.0, []
        advertencia = (
            "Ningún caso de entrenamiento que no cumple la meta la puede alcanzar con estas restricciones: "
            f"se usa el μ más pequeño ({decimal(elegido, 'g')}). Revise la meta y las restricciones."
        )
        motivo = advertencia
    else:
        motivo = (
            f"El mayor μ con éxito a no más de {100 * TOLERANCIA_MESETA:.0f} puntos del máximo ({100 * maximo:.1f} %) en los "
            f"{n} casos alcanzables de una submuestra estratificada de {len(sub)} (de {len(no_cumplen)} casos de train que "
            "no cumplen la meta)."
        )
        if maximo < configuracion.exito_calibracion - 1e-12:
            advertencia = (
                f"Con ningún μ alcanza la meta al menos el {100 * configuracion.exito_calibracion:.0f} % de los casos "
                f"alcanzables (el máximo es {100 * maximo:.1f} %): se usa el mayor μ de máximo éxito ({decimal(elegido, 'g')})."
            )
        if borde is not None:
            texto = (
                f"El μ elegido sigue en el borde {borde} de la rejilla tras ampliarla {len(ampliaciones)} veces: "
                "en ese rango el éxito no depende de μ."
            )
            advertencia = f"{advertencia} {texto}" if advertencia else texto
    return CalibracionMu(
        elegido, puntos, len(no_cumplen), n, len(sub) - n, ya_cumplen, configuracion.exito_calibracion, advertencia,
        NOTA_CALIBRACION_V07, reglas="v0.7", casos_no_cumplen_train=len(no_cumplen), tolerancia_meseta=TOLERANCIA_MESETA,
        exito_maximo=maximo, meseta=[meseta[0], meseta[-1]] if meseta else None, borde=borde, ampliaciones=ampliaciones,
        motivo=motivo,
    )


def calibrar_mu(
    modelo: ModeloCausal,
    train: pd.DataFrame,
    configuracion: ConfiguracionPrescripcion,
    progreso: Callable[[int, int], None] | None = None,
    cancelacion: Any = None,
    ejecutor: Executor | None = None,
) -> CalibracionMu:
    """``train`` son las filas preparadas de ENTRENAMIENTO (nunca test). Con las reglas v0.7, ver ``_calibrar_v07``."""
    if configuracion.v07:
        return _calibrar_v07(modelo, train, configuracion, progreso, cancelacion, ejecutor)
    avisar = progreso or (lambda *_: None)
    rejilla = sorted(float(m) for m in configuracion.rejilla_mu)
    bloques = [train.iloc[i:i + CASOS_POR_BLOQUE] for i in range(0, len(train), CASOS_POR_BLOQUE)]
    resultados: list[list[tuple[bool, bool, list[bool]]] | None] = [None] * len(bloques)
    hechos = 0
    if ejecutor is None:
        for i, bloque in enumerate(bloques):
            if cancelacion is not None and cancelacion.is_set():
                raise CalibracionCancelada()
            resultados[i] = _calibrar_bloque(modelo, configuracion, bloque, rejilla)
            hechos += len(bloque)
            avisar(hechos, len(train))
    else:
        modelo_json, configuracion_json = modelo.datos, a_diccionario_serializable(configuracion)
        def terminado(i: int, resultado: list[tuple[bool, bool, list[bool]]]) -> None:
            nonlocal hechos
            resultados[i] = resultado
            hechos += len(bloques[i])
            avisar(hechos, len(train))

        completo = ejecutar_en_ventana(
            ejecutor, _calibrar_bloque, [(modelo_json, configuracion_json, b, rejilla) for b in bloques], terminado,
            lambda: cancelacion is not None and cancelacion.is_set(),
        )
        if not completo:
            raise CalibracionCancelada()

    filas = [r for bloque in resultados for r in bloque]
    ya_cumplen = sum(1 for cumple, _, _ in filas if cumple)
    casos = [r for r in filas if not r[0]]
    alcanzables = [r[2] for r in casos if r[1]]
    n = len(alcanzables)
    puntos = [
        PuntoRejilla(mu, (sum(e[j] for e in alcanzables) / n) if n else None, sum(e[j] for e in alcanzables), n)
        for j, mu in enumerate(rejilla)
    ]
    validos = [p for p in puntos if n and p.exitos >= configuracion.exito_calibracion * n - 1e-9]
    advertencia = None
    if n == 0:
        elegido = rejilla[0]
        advertencia = (
            "Ningún caso de entrenamiento que no cumple el objetivo lo puede alcanzar con estas restricciones: "
            f"se usa el μ más pequeño ({decimal(rejilla[0], 'g')}). Revise el objetivo deseado y las restricciones."
        )
    elif validos:
        elegido = max(p.mu for p in validos)
    else:
        elegido = rejilla[0]
        advertencia = (
            f"Con ningún μ de la rejilla alcanza el objetivo al menos el {100 * configuracion.exito_calibracion:.0f} % "
            f"de los casos alcanzables: se usa el más pequeño ({decimal(rejilla[0], 'g')})."
        )
    return CalibracionMu(
        elegido, puntos, len(casos), n, len(casos) - n, ya_cumplen, configuracion.exito_calibracion, advertencia,
    )
