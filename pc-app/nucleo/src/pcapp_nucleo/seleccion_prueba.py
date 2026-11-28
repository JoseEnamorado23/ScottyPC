"""Selección de la prueba de independencia condicional para PC.

``recomendar_prueba`` usa SOLO el conjunto de entrenamiento de unos
``DatosPreparados`` y devuelve una ``RecomendacionPrueba`` con la prueba
sugerida, el motivo, la evidencia por variable, las alternativas y el tiempo
estimado. Es una sugerencia: el usuario siempre puede elegir otra prueba.

Reglas (v0.7, validadas con el banco de validación ``pc-app/datasets_sinteticos/banco_v07``; la
recomendación informa TODAS las que aplican y decide la primera):

1. Quedan faltantes → ``mv_fisherz``.
2. TODAS las variables (y el objetivo) son discretas —binarias, one-hot, indicadores u ordinales de hasta
   ``MAXIMO_NIVELES_DISCRETOS`` niveles—, hay al menos un par de ellas con dependencia **no monótona** (ver
   abajo) y con un condicionante quedan al menos ``esperado_minimo_por_celda`` filas esperadas por celda →
   ``chisq`` (sin discretizar nada).
3. En otro caso → ``fisherz``. Una variable continua con relación no monótona con el objetivo se informa
   (motivo no decisivo), pero ya no lleva a chisq: discretizar en quintiles pierde más potencia de la que
   gana (banco v0.7: datasets c y permanencia).

Par no monótono: dos discretas (al menos una con 3 o más niveles) dependientes según χ² (p <
``alfa_no_monotonia``) cuya correlación de Spearman explica poco de esa dependencia (|ρ| <
``proporcion_monotona`` · V de Cramér): una relación en U, que fisherz (lineal sobre los códigos) no ve.

``max_k`` (v0.7) se decide solo con propiedades de los datos, igual en cualquier máquina: con chisq, el mayor k
(como mucho ``max_k_maximo_chisq``) con al menos ``esperado_minimo_por_celda`` filas esperadas por celda,
n / L^(k+2), siendo L la media geométrica de los niveles; con fisherz y mv_fisherz, sin límite. El tiempo
estimado se calcula solo para informar.

No linealidad: cada variable continua se divide en sextiles (límites de
entrenamiento) y se calcula la tasa (objetivo binario) o la media
(multiclase o continuo) del objetivo en cada intervalo. La dependencia por
intervalos es significativa si p < ``alfa_no_linealidad`` (chi-cuadrado
sobre la tabla intervalos × clases, o Kruskal-Wallis si el objetivo es
continuo). La variable se marca "no monótona" si, además:

- la curva sube y baja: tiene un extremo interior cuya subida y bajada
  miden cada una al menos ``proporcion_minima_inversion`` de la amplitud y
  al menos ``efecto_minimo_no_linealidad`` desviaciones estándar del
  objetivo, y ambas son significativas; o
- la correlación de Spearman es débil (``|ρ| < spearman_debil``) mientras
  la amplitud de la curva alcanza ``efecto_minimo_no_linealidad``
  desviaciones estándar (dependencia fuerte).

El tamaño de efecto evita que, con miles de filas, ondulaciones pequeñas
pero significativas se tomen como no linealidad. Los empates en un límite
de cuantil van al intervalo inferior y los intervalos vacíos se descartan.
"""

from __future__ import annotations

import multiprocessing
import time
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from pcapp_nucleo.configuracion import ConfiguracionValidacion
from pcapp_nucleo.modelos import TipoObjetivo
from pcapp_nucleo.niveles import MAXIMO_NIVELES_DISCRETOS
from pcapp_nucleo.preparacion import BINARIA, CONTINUA, INDICADOR, ONE_HOT, ORDINAL, DatosPreparados

FISHERZ, CHISQ, MV_FISHERZ, KCI = "fisherz", "chisq", "mv_fisherz", "kci"

# Motivo de una variable cuya curva sube y baja; el explorador de fórmulas lo reconoce por este texto.
MOTIVO_FORMA_U = "La relación con el objetivo sube y baja (forma de U o de U invertida)."

_VENTAJAS_DESVENTAJAS = {
    FISHERZ: (
        "Muy rápida y con buena potencia si las relaciones son lineales.",
        "Supone relaciones lineales y datos aproximadamente normales; puede omitir relaciones "
        "no monótonas; no admite faltantes.",
    ),
    CHISQ: (
        "No supone linealidad; adecuada para variables categóricas o discretizadas.",
        "Discretizar pierde información; necesita muchas filas por celda y se vuelve lenta con "
        "muchas variables de condicionamiento.",
    ),
    MV_FISHERZ: (
        "Admite faltantes sin imputar (usa en cada prueba las filas completas).",
        "Supone relaciones lineales; con muchos faltantes cada prueba usa menos filas.",
    ),
    KCI: (
        "Detecta dependencias no lineales generales sin discretizar.",
        "Mucho más lenta; práctica solo con pocas filas y pocas variables.",
    ),
}


@dataclass(frozen=True)
class DiagnosticoVariable:
    """Evidencia de la forma de la relación entre una variable y el objetivo."""

    nombre: str
    tipo_final: str
    spearman: float | None = None
    p_intervalos: float | None = None
    limites_intervalos: list[float] = field(default_factory=list)
    valores_por_intervalo: list[float] = field(default_factory=list)
    filas_por_intervalo: list[int] = field(default_factory=list)
    medida: str | None = None
    amplitud_en_desviaciones: float | None = None
    monotona: bool | None = None
    motivo: str | None = None


@dataclass(frozen=True)
class AlternativaPrueba:
    prueba: str
    ventajas: str
    desventajas: str


@dataclass(frozen=True)
class MotivoPrueba:
    """Una razón a favor de una prueba. ``decisivo``: la que decidió la recomendación."""

    prueba: str
    texto: str
    decisivo: bool = False


@dataclass(frozen=True)
class ParNoMonotono:
    """Dos variables discretas dependientes cuya correlación de Spearman explica poco de la dependencia."""

    variable_a: str
    variable_b: str
    v_cramer: float
    spearman: float
    p_chi2: float


@dataclass(frozen=True)
class RecomendacionPrueba:
    """Prueba sugerida para PC, con su justificación y el tiempo estimado."""

    prueba: str
    motivo: str
    discretizacion: str | None
    variables_no_monotonas: list[str]
    faltantes_restantes: dict[str, int]
    proporcion_categoricas: float
    filas_train: int
    variables: int
    diagnosticos: list[DiagnosticoVariable]
    alternativas: list[AlternativaPrueba]
    limites_discretizacion: dict[str, list[float]] = field(default_factory=dict)
    tiempo_por_ejecucion_s: float | None = None
    tiempo_estimado_bootstrap_s: float | None = None
    estimacion_completa: bool = False
    max_k_sugerido: int | None = None
    tiempo_estimado_bootstrap_max_k_s: float | None = None
    nota_tiempo: str | None = None
    # Todos los motivos que aplican (``motivo`` es el decisivo, el primero).
    motivos: list[MotivoPrueba] = field(default_factory=list)
    # v0.7: por qué ese max_k (en lenguaje llano) y la evidencia de la regla de prueba.
    motivo_max_k: str | None = None
    todas_discretas: bool = False
    pares_no_monotonos: list[ParNoMonotono] = field(default_factory=list)
    niveles_medios: float | None = None
    esperado_por_celda_k1: float | None = None


# --- Diagnóstico de no linealidad ----------------------------------------------------------


def _limites_cuantiles(valores: np.ndarray, intervalos: int) -> list[float]:
    """Límites interiores de los cuantiles (sin repetidos)."""
    cuantiles = np.quantile(valores, np.linspace(0, 1, intervalos + 1)[1:-1])
    return [float(c) for c in np.unique(cuantiles)]


def _intervalo(valores: np.ndarray, limites: list[float]) -> np.ndarray:
    """Intervalo de cada valor; un valor igual a un límite va al intervalo inferior."""
    return np.searchsorted(np.asarray(limites), valores, side="left")


def _diferencia_significativa(
    grupo_a: np.ndarray, grupo_b: np.ndarray, binario: bool, alfa: float
) -> bool:
    if len(grupo_a) < 2 or len(grupo_b) < 2:
        return False
    if binario:
        tabla = np.array([[grupo_a.sum(), len(grupo_a) - grupo_a.sum()],
                          [grupo_b.sum(), len(grupo_b) - grupo_b.sum()]])
        if (tabla.sum(axis=0) == 0).any():
            return False
        return float(stats.chi2_contingency(tabla)[1]) < alfa
    return float(stats.mannwhitneyu(grupo_a, grupo_b).pvalue) < alfa


def _sube_y_baja(
    curva: np.ndarray, grupos: list[np.ndarray], binario: bool, escala: float,
    configuracion: ConfiguracionValidacion,
) -> bool:
    """¿Hay un máximo (o mínimo) interior con subida y bajada relevantes y significativas?"""
    amplitud = float(curva.max() - curva.min())
    if amplitud == 0:
        return False
    minimo_tramo = max(
        configuracion.proporcion_minima_inversion * amplitud,
        configuracion.efecto_minimo_no_linealidad * escala,
    )
    for signo in (1, -1):
        valores = signo * curva
        j = int(np.argmax(valores))
        if j == 0 or j == len(curva) - 1:
            continue
        izquierda = int(np.argmin(valores[:j]))
        derecha = j + 1 + int(np.argmin(valores[j + 1:]))
        tramos = (valores[j] - valores[izquierda], valores[j] - valores[derecha])
        if min(tramos) < minimo_tramo:
            continue
        alfa = configuracion.alfa_no_linealidad
        if _diferencia_significativa(grupos[j], grupos[izquierda], binario, alfa) and (
            _diferencia_significativa(grupos[j], grupos[derecha], binario, alfa)
        ):
            return True
    return False


def diagnosticar_variable(
    nombre: str,
    x: pd.Series,
    y: pd.Series,
    tipo_objetivo: str | None,
    configuracion: ConfiguracionValidacion,
) -> DiagnosticoVariable:
    """Forma de la relación entre una variable continua ``x`` y el objetivo ``y``."""
    completas = (x.notna() & y.notna()).to_numpy()
    xv, yv = x.to_numpy(dtype=float)[completas], y.to_numpy(dtype=float)[completas]
    limites = _limites_cuantiles(xv, configuracion.intervalos_no_linealidad)
    if len(limites) + 1 < 4:
        return DiagnosticoVariable(nombre, CONTINUA, motivo="Pocos valores distintos para evaluar la forma.")
    # Intervalos no vacíos, renumerados 0, 1, ...
    presentes, intervalos = np.unique(_intervalo(xv, limites), return_inverse=True)
    if len(presentes) < 4:
        return DiagnosticoVariable(nombre, CONTINUA, motivo="Pocos valores distintos para evaluar la forma.")
    binario = tipo_objetivo == TipoObjetivo.BINARIO
    if binario:
        yv = (yv == yv.max()).astype(float)
    grupos = [yv[intervalos == k] for k in range(len(presentes))]
    curva = np.array([g.mean() for g in grupos])
    escala = float(np.std(yv))
    amplitud = float(curva.max() - curva.min())
    if tipo_objetivo in (TipoObjetivo.BINARIO, TipoObjetivo.MULTICLASE):
        p = float(stats.chi2_contingency(pd.crosstab(intervalos, yv).to_numpy())[1])
    else:
        p = float(stats.kruskal(*grupos).pvalue)
    rho = float(stats.spearmanr(xv, yv)[0])
    dependiente = p < configuracion.alfa_no_linealidad and escala > 0
    fuerte = dependiente and amplitud >= configuracion.efecto_minimo_no_linealidad * escala
    motivo = None
    if dependiente and _sube_y_baja(curva, grupos, binario, escala, configuracion):
        motivo = MOTIVO_FORMA_U
    elif fuerte and abs(rho) < configuracion.spearman_debil:
        motivo = (
            f"La dependencia por intervalos es significativa pero la correlación de Spearman "
            f"es débil (ρ = {rho:.3f})."
        )
    return DiagnosticoVariable(
        nombre=nombre,
        tipo_final=CONTINUA,
        spearman=round(rho, 4),
        p_intervalos=p,
        limites_intervalos=[limites[k] for k in presentes[:-1]] if len(limites) else [],
        valores_por_intervalo=[round(float(v), 4) for v in curva],
        filas_por_intervalo=[int(len(g)) for g in grupos],
        medida="tasa de la clase positiva" if binario else "media del objetivo",
        amplitud_en_desviaciones=round(amplitud / escala, 4) if escala > 0 else None,
        monotona=motivo is None,
        motivo=motivo,
    )


# --- Estimación del tiempo ---------------------------------------------------------------------


def discretizar(
    train: pd.DataFrame, columnas: list[str], intervalos: int
) -> tuple[pd.DataFrame, dict[str, list[float]]]:
    """Discretiza columnas en cuantiles de entrenamiento (códigos 0, 1, ...)."""
    resultado = train.copy()
    limites = {}
    for columna in columnas:
        valores = train[columna].to_numpy(dtype=float)
        presentes = valores[~np.isnan(valores)]
        limites[columna] = _limites_cuantiles(presentes, intervalos)
        codigos = _intervalo(valores, limites[columna]).astype(float)
        codigos[np.isnan(valores)] = np.nan
        resultado[columna] = codigos
    return resultado, limites


def _trabajador_pc(
    matriz: np.ndarray, prueba: str, alfa: float, max_k: int | None, cola: Any
) -> None:
    from causallearn.search.ConstraintBased.PC import pc

    inicio = time.perf_counter()
    pc(matriz, alfa, prueba, show_progress=False, verbose=False, max_k=max_k)
    cola.put(time.perf_counter() - inicio)


def _medir_pc(
    matriz: np.ndarray, prueba: str, alfa: float, limite: float, max_k: int | None = None
) -> float | None:
    """Segundos de una ejecución de PC en un subproceso; ``None`` si supera ``limite``."""
    contexto = multiprocessing.get_context("spawn")
    cola = contexto.Queue()
    proceso = contexto.Process(
        target=_trabajador_pc, args=(matriz, prueba, alfa, max_k, cola)
    )
    proceso.start()
    proceso.join(limite)
    if proceso.is_alive():
        proceso.terminate()
        proceso.join()
        return None
    return float(cola.get()) if proceso.exitcode == 0 and not cola.empty() else None


def estimar_tiempo(
    matriz: np.ndarray,
    prueba: str,
    configuracion: ConfiguracionValidacion,
    semilla: int,
    ejecuciones: int | None = None,
    max_k: int | None = None,
) -> tuple[float | None, bool]:
    """Tiempo medio de PC sobre submuestras del entrenamiento y si todas terminaron."""
    rng = np.random.default_rng(semilla)
    tamano = max(2, int(len(matriz) * configuracion.fraccion_submuestra_tiempo))
    tiempos = []
    for _ in range(ejecuciones or configuracion.ejecuciones_estimacion_tiempo):
        filas = np.sort(rng.choice(len(matriz), size=tamano, replace=False))
        segundos = _medir_pc(
            matriz[filas], prueba, configuracion.alfa_pc,
            configuracion.segundos_limite_por_ejecucion, max_k,
        )
        if segundos is None:
            return None, False
        tiempos.append(segundos)
    return float(np.mean(tiempos)), True


def formatear_duracion(segundos: float) -> str:
    """Texto legible para una duración en segundos."""
    if segundos < 10:
        return f"{segundos:.2f} s"
    if segundos < 90:
        return f"{segundos:.0f} s"
    if segundos < 5400:
        return f"{segundos / 60:.0f} min"
    return f"{segundos / 3600:.1f} h"


def tipos_para_prueba(datos: DatosPreparados) -> dict[str, str]:
    """Tipo de cada columna a efectos de la prueba de independencia.

    Una ordinal con más de ``MAXIMO_NIVELES_DISCRETOS`` niveles se trata como numérica (continua)
    por su código: como categórica daría tablas dispersas con chisq. Sigue siendo ordinal en la
    receta y en la prescripción.
    """
    tipos = {m.nombre: m.tipo_final for m in datos.columnas}
    for columna, tipo in tipos.items():
        if tipo == ORDINAL and columna in datos.train.columns and datos.train[columna].nunique() > MAXIMO_NIVELES_DISCRETOS:
            tipos[columna] = CONTINUA
    return tipos


# --- Regla de prueba y max_k (v0.7) -------------------------------------------------------------


def _es_discreta(tipo: str | None) -> bool:
    return tipo in (BINARIA, ORDINAL, ONE_HOT, INDICADOR)


def pares_no_monotonos(
    train: pd.DataFrame, discretas: list[str], configuracion: ConfiguracionValidacion
) -> list[ParNoMonotono]:
    """Pares de discretas con dependencia no monótona (ver el docstring del módulo), en orden estable."""
    niveles = {c: int(train[c].nunique()) for c in discretas}
    salida = []
    for i, a in enumerate(discretas):
        for b in discretas[i + 1:]:
            if max(niveles[a], niveles[b]) < 3 or min(niveles[a], niveles[b]) < 2:
                continue
            tabla = pd.crosstab(train[a], train[b]).to_numpy()
            chi2, p, _, _ = stats.chi2_contingency(tabla)
            if not p < configuracion.alfa_no_monotonia:
                continue
            cramer = float(np.sqrt(chi2 / (tabla.sum() * (min(tabla.shape) - 1))))
            rho = abs(float(stats.spearmanr(train[a], train[b])[0]))
            if rho < configuracion.proporcion_monotona * cramer:
                salida.append(ParNoMonotono(a, b, round(cramer, 4), round(rho, 4), float(p)))
    return salida


def niveles_medios(train: pd.DataFrame, columnas: list[str]) -> float:
    """Media geométrica del número de niveles (el tamaño típico de un lado de una tabla de contingencia)."""
    return float(np.exp(np.mean(np.log([max(int(train[c].nunique()), 1) for c in columnas]))))


def esperado_por_celda(filas: int, niveles: float, k: int) -> float:
    """Filas esperadas por celda en una prueba χ² de dos variables con k condicionantes: n / L^(k+2)."""
    return filas / niveles ** (k + 2)


def max_k_chisq(filas: int, niveles: float, configuracion: ConfiguracionValidacion) -> int:
    """El mayor k (1..max_k_maximo_chisq) con suficientes filas esperadas por celda (0 si ni con k = 1)."""
    k = 0
    while (k < configuracion.max_k_maximo_chisq
           and esperado_por_celda(filas, niveles, k + 1) >= configuracion.esperado_minimo_por_celda):
        k += 1
    return k


# --- Recomendación ------------------------------------------------------------------------------


def recomendar_prueba(
    datos: DatosPreparados,
    configuracion: ConfiguracionValidacion | None = None,
    estimar: bool = True,
) -> RecomendacionPrueba:
    """Recomienda la prueba de independencia usando solo el entrenamiento."""
    configuracion = configuracion or ConfiguracionValidacion()
    train = datos.train
    objetivo = datos.objetivo
    tipos = tipos_para_prueba(datos)
    variables = [c for c in train.columns if c != objetivo]
    faltantes = {c: int(n) for c, n in train.isna().sum().items() if n}
    categoricas = [v for v in variables if tipos.get(v) in (BINARIA, ORDINAL, ONE_HOT, INDICADOR)]
    proporcion = len(categoricas) / len(variables) if variables else 0.0

    diagnosticos = []
    for variable in variables:
        if tipos.get(variable) == CONTINUA and train[variable].nunique() >= configuracion.intervalos_no_linealidad:
            diagnosticos.append(
                diagnosticar_variable(variable, train[variable], train[objetivo], datos.tipo_objetivo, configuracion)
            )
        else:
            diagnosticos.append(DiagnosticoVariable(variable, tipos.get(variable, CONTINUA)))
    no_monotonas = [d.nombre for d in diagnosticos if d.monotona is False]

    kci_posible = len(train) < configuracion.filas_maximas_kci and len(variables) <= configuracion.variables_maximas_kci
    objetivo_discreto = datos.tipo_objetivo in (TipoObjetivo.BINARIO, TipoObjetivo.MULTICLASE)
    todas_discretas = objetivo_discreto and all(_es_discreta(tipos.get(v)) for v in variables)
    columnas = [*variables, objetivo]
    pares = pares_no_monotonos(train, columnas, configuracion) if todas_discretas and not faltantes else []
    niveles = niveles_medios(train, columnas) if todas_discretas else None
    esperado_k1 = esperado_por_celda(len(train), niveles, 1) if niveles else None
    minimo = configuracion.esperado_minimo_por_celda

    # Todos los motivos que aplican, en el orden de las reglas; decide el primero.
    motivos: list[MotivoPrueba] = []
    if faltantes:
        texto = (
            f"Quedan faltantes después de la preparación en {len(faltantes)} columnas "
            f"({', '.join(faltantes)}); mv_fisherz los maneja sin imputar."
        )
        if no_monotonas:
            texto += (
                " Atención: estas variables tienen una relación no monótona con el objetivo, que "
                f"mv_fisherz (lineal) puede no detectar: {', '.join(no_monotonas)}."
            )
        motivos.append(MotivoPrueba(MV_FISHERZ, texto))
    ejemplos = ", ".join(f"{p.variable_a}–{p.variable_b}" for p in pares[:5]) + (" …" if len(pares) > 5 else "")
    if pares and esperado_k1 is not None and esperado_k1 >= minimo:
        motivos.append(MotivoPrueba(CHISQ, (
            f"Todas las variables son discretas y {len(pares)} pares tienen una relación no monótona (en U), que "
            f"fisherz no detecta: {ejemplos}. Con un condicionante quedan unas {esperado_k1:.0f} filas esperadas por "
            f"celda (mínimo {minimo:g}), suficientes para chi-cuadrado."
        )))
    elif pares:
        motivos.append(MotivoPrueba(FISHERZ, (
            f"Hay relaciones no monótonas entre variables discretas ({ejemplos}), pero con un condicionante "
            f"quedarían unas {esperado_k1:.1f} filas esperadas por celda (mínimo {minimo:g}): demasiado pocas para "
            "chi-cuadrado. Fisher-z puede no detectar esas relaciones."
        )))
    elif todas_discretas and not faltantes:
        motivos.append(MotivoPrueba(FISHERZ, (
            "Todas las variables son discretas, pero sus relaciones son monótonas: Fisher-z sobre los códigos las "
            "detecta con más potencia que chi-cuadrado, que necesita muchas filas por celda."
        )))
    if no_monotonas and not faltantes:
        motivos.append(MotivoPrueba(FISHERZ, (
            "Estas variables continuas tienen una relación no monótona con el objetivo, que una prueba lineal como "
            f"fisherz puede no detectar: {', '.join(no_monotonas)}. Aun así se sugiere fisherz: chi-cuadrado "
            "necesitaría discretizarlas y eso pierde más de lo que gana."
            + (" Con pocas filas y variables, KCI es una alternativa más potente pero mucho más lenta." if kci_posible else "")
        )))
    if not motivos:
        motivos.append(MotivoPrueba(FISHERZ, (
            "No quedan faltantes, hay variables continuas y no se encontraron relaciones no monótonas entre "
            "variables discretas: Fisher-z es rápida y potente en este caso."
        )))
    prueba, motivo = motivos[0].prueba, motivos[0].texto
    motivos = [replace(m, decisivo=i == 0) for i, m in enumerate(motivos)]

    if prueba == CHISQ:
        max_k = max_k_chisq(len(train), niveles, configuracion)
        motivo_max_k = (
            f"max_k = {max_k}: con {len(train)} filas y unos {niveles:.1f} niveles por variable, una prueba con "
            f"{max_k} condicionantes tiene unas {esperado_por_celda(len(train), niveles, max_k):.0f} filas esperadas "
            f"por celda (mínimo {minimo:g})"
            + (f"; con {max_k + 1} quedarían {esperado_por_celda(len(train), niveles, max_k + 1):.1f}."
               if max_k < configuracion.max_k_maximo_chisq else
               f"; no se pasa de {configuracion.max_k_maximo_chisq}, el máximo para chi-cuadrado.")
        )
    else:
        max_k = None
        motivo_max_k = (
            f"Sin límite de condicionamiento: con {prueba} cada prueba usa todas las filas sin dividirlas en celdas y "
            "el banco de validación v0.7 no mostró ganancia por limitarlo."
        )

    discretizacion, limites = None, {}
    matriz = train[[*variables, objetivo]]
    if prueba == CHISQ:
        continuas = [v for v in variables if tipos.get(v) == CONTINUA]
        if datos.tipo_objetivo == TipoObjetivo.CONTINUO:
            continuas.append(objetivo)
        if continuas:  # con la regla v0.7 no ocurre (chisq solo con todo discreto); se conserva por compatibilidad
            matriz, limites = discretizar(matriz, continuas, configuracion.intervalos_chisq)
            discretizacion = "quintiles" if configuracion.intervalos_chisq == 5 else f"{configuracion.intervalos_chisq} cuantiles"

    alternativas = [
        AlternativaPrueba(p, *_VENTAJAS_DESVENTAJAS[p])
        for p in (FISHERZ, CHISQ, MV_FISHERZ) if p != prueba
    ]
    if kci_posible:
        alternativas.append(AlternativaPrueba(KCI, *_VENTAJAS_DESVENTAJAS[KCI]))

    # El tiempo estimado solo informa (v0.7): no decide la prueba ni max_k, que no dependen de la máquina.
    tiempo, completa, total, nota, total_max_k = None, False, None, None, None
    semilla = datos.receta.separacion.semilla
    if estimar:
        tiempo, completa = estimar_tiempo(matriz.to_numpy(dtype=float), prueba, configuracion, semilla, None, max_k)
        if tiempo is not None:
            total = tiempo * configuracion.corridas_bootstrap
            total_max_k = round(total, 1) if max_k is not None else None
            nota = (
                f"Tiempo estimado del bootstrap ({configuracion.corridas_bootstrap} corridas"
                + (f", max_k = {max_k}" if max_k is not None else "") + f"): unos {formatear_duracion(total)}. "
                "Solo informa: no cambia la prueba ni max_k."
            )
        else:
            nota = (
                f"Una ejecución de PC superó {configuracion.segundos_limite_por_ejecucion:.0f} s; "
                f"{configuracion.corridas_bootstrap} corridas de bootstrap tardarían horas. Solo informa: no cambia "
                "la prueba ni max_k."
            )
    return RecomendacionPrueba(
        prueba=prueba,
        motivo=motivo,
        motivos=motivos,
        discretizacion=discretizacion,
        variables_no_monotonas=no_monotonas,
        faltantes_restantes=faltantes,
        proporcion_categoricas=round(proporcion, 4),
        filas_train=int(len(train)),
        variables=len(variables),
        diagnosticos=diagnosticos,
        alternativas=alternativas,
        limites_discretizacion=limites,
        tiempo_por_ejecucion_s=None if tiempo is None else round(tiempo, 3),
        tiempo_estimado_bootstrap_s=None if total is None else round(total, 1),
        estimacion_completa=completa,
        max_k_sugerido=max_k,
        tiempo_estimado_bootstrap_max_k_s=total_max_k,
        nota_tiempo=nota,
        motivo_max_k=motivo_max_k,
        todas_discretas=bool(todas_discretas),
        pares_no_monotonos=pares,
        niveles_medios=None if niveles is None else round(niveles, 3),
        esperado_por_celda_k1=None if esperado_k1 is None else round(esperado_k1, 2),
    )


# --- Elección del usuario --------------------------------------------------------------------


@dataclass(frozen=True)
class AdvertenciaEleccion:
    """Aviso sobre una prueba o un max_k elegidos. ``nivel``: ``"advertencia"`` si la
    elección contradice los datos, ``"info"`` si solo conviene saberlo."""

    codigo: str
    campo: str
    mensaje: str
    nivel: str = "advertencia"


@dataclass(frozen=True)
class EvaluacionEleccion:
    prueba: str
    max_k: int | None
    advertencias: list[AdvertenciaEleccion]
    # Tiempo estimado de todas las corridas de bootstrap con esta elección (None si no se estimó).
    tiempo_estimado_s: float | None


def evaluar_eleccion(
    recomendacion: RecomendacionPrueba,
    prueba: str,
    max_k: int | None,
    configuracion: ConfiguracionValidacion | None = None,
) -> EvaluacionEleccion:
    """Compara la prueba y el max_k que elige el usuario con lo que indican los datos
    (la recomendación). No cambia la elección: solo advierte."""
    configuracion = configuracion or ConfiguracionValidacion()
    avisos: list[AdvertenciaEleccion] = []
    r = recomendacion

    if r.faltantes_restantes and prueba != MV_FISHERZ:
        avisos.append(AdvertenciaEleccion(
            "FALTANTES_SIN_IMPUTAR", "prueba",
            f"Quedan faltantes sin imputar en {len(r.faltantes_restantes)} columnas "
            f"({', '.join(r.faltantes_restantes)}) y {prueba} no los admite. Use mv_fisherz o "
            "vuelva a Decisiones para imputarlos.",
        ))
    if not r.faltantes_restantes and prueba == MV_FISHERZ:
        avisos.append(AdvertenciaEleccion(
            "SIN_FALTANTES", "prueba",
            "No quedan faltantes: mv_fisherz da lo mismo que fisherz y es más lenta.", "info",
        ))
    if r.variables_no_monotonas and prueba in (FISHERZ, MV_FISHERZ):
        avisos.append(AdvertenciaEleccion(
            "RELACIONES_NO_MONOTONAS", "prueba",
            f"{prueba} supone relaciones lineales y puede no detectar la relación no monótona "
            f"(en U) de: {', '.join(r.variables_no_monotonas)}.",
        ))
    if prueba == FISHERZ and r.proporcion_categoricas > configuracion.proporcion_maxima_categoricas:
        avisos.append(AdvertenciaEleccion(
            "MAYORIA_CATEGORICAS", "prueba",
            f"El {100 * r.proporcion_categoricas:.0f} % de las variables son categóricas o binarias; "
            "fisherz supone variables continuas con relaciones lineales.",
        ))
    if prueba == KCI and (
        r.filas_train >= configuracion.filas_maximas_kci or r.variables > configuracion.variables_maximas_kci
    ):
        avisos.append(AdvertenciaEleccion(
            "KCI_DEMASIADO_LENTA", "prueba",
            f"KCI con {r.filas_train} filas y {r.variables} variables tardaría demasiado; solo es "
            f"práctica con menos de {configuracion.filas_maximas_kci} filas y hasta "
            f"{configuracion.variables_maximas_kci} variables.",
        ))

    tiempo = None
    if prueba == r.prueba:
        if max_k == r.max_k_sugerido:
            tiempo = r.tiempo_estimado_bootstrap_s
        if prueba == CHISQ and r.max_k_sugerido is not None and (max_k is None or max_k > r.max_k_sugerido):
            avisos.append(AdvertenciaEleccion(
                "CHISQ_SIN_MAX_K", "max_k",
                f"Con chisq y max_k = {'sin límite' if max_k is None else max_k}, las pruebas con muchos "
                f"condicionantes tienen muy pocas filas por celda (y tardan mucho). Se sugiere max_k = "
                f"{r.max_k_sugerido}: {r.motivo_max_k or ''}",
            ))
    elif r.tiempo_por_ejecucion_s is not None or r.nota_tiempo:
        avisos.append(AdvertenciaEleccion(
            "TIEMPO_NO_ESTIMADO", "prueba",
            f"El tiempo estimado corresponde a {r.prueba}; con {prueba} puede ser muy distinto.", "info",
        ))
    return EvaluacionEleccion(prueba, max_k, avisos, tiempo)
