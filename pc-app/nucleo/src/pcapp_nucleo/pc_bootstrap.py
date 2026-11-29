"""PC con bootstrap y agregación de las aristas.

``ejecutar_bootstrap`` repite PC sobre submuestras del conjunto de
entrenamiento y acumula, por par de variables, cuántas corridas dieron
i→j, j→i o i—j. ``agregar`` convierte esas cuentas en el grafo final.

Reproducibilidad: la corrida ``k`` usa un generador derivado solo de
``(semilla, k)`` mediante ``numpy.random.SeedSequence`` y PC es determinista
(``stable=True``); como las matrices son sumas de enteros, el resultado no
depende del número de procesos, del orden de ejecución ni de si el análisis
se reanudó desde un punto de control.

Cancelación: ``cancelacion`` es cualquier objeto con ``is_set()`` (p. ej. un
``threading.Event``). Con un proceso, se atiende entre corridas; en paralelo,
se cancelan las corridas pendientes y se terminan los procesos con corridas
en curso (PC no puede interrumpirse desde dentro). El resultado parcial solo
incluye las corridas terminadas y se marca ``completo=False``.
"""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing
import os
import signal
import time
import warnings
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Executor, ProcessPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import pandas as pd
from scipy import stats

from pcapp_nucleo.pc_config import (
    ConfiguracionPC,
    ErrorConfiguracionPC,
    OrientacionManual,
    nivel_por_variable,
    validar_configuracion,
)
from pcapp_nucleo.preparacion import CONTINUA, DatosPreparados
from pcapp_nucleo.seleccion_prueba import discretizar, tipos_para_prueba
from pcapp_nucleo.utilidades import a_diccionario_serializable

VERSION_PUNTO_CONTROL = 2  # 2 (v0.7): corridas con columnas quitadas
_INTERVALOS_CHISQ = 5

Progreso = Callable[[int, int, float], None]
"""callback(corridas_completadas, corridas_totales, segundos_transcurridos)."""


class Cancelacion(Protocol):
    def is_set(self) -> bool: ...


# --- Resultados ------------------------------------------------------------------------------


@dataclass(frozen=True)
class CorridaFallida:
    corrida: int
    motivo: str


@dataclass(frozen=True)
class CorridaAjustada:
    """Corrida en la que se dejaron fuera columnas constantes o colineales en su submuestra (desde la v0.7; antes se
    descartaba). Esas columnas no tienen aristas en esa corrida."""

    corrida: int
    columnas: list[str]
    motivo: str


@dataclass(frozen=True)
class ProgresoBootstrap:
    """Avance del bootstrap tras cada corrida (para ``progreso_detallado``).

    ``completadas`` incluye las fallidas y las de sesiones anteriores al
    reanudar (``completadas_al_inicio``); ``segundos`` también acumula el
    tiempo previo, mientras que ``segundos_esta_sesion`` sirve para estimar el
    tiempo restante con el ritmo actual.
    """

    completadas: int
    total: int
    fallidas: int
    segundos: float
    completadas_al_inicio: int = 0
    segundos_esta_sesion: float = 0.0


@dataclass(frozen=True)
class EjecucionBootstrap:
    """Cómo se ejecutaron las corridas y por qué (no afecta al resultado)."""

    modo_solicitado: str
    modo_usado: str  # "secuencial" | "paralelo"
    procesos: int
    motivo: str
    segundos_primera_corrida: float | None = None
    segundos_segunda_corrida: float | None = None
    segundos_estimados_restantes: float | None = None


@dataclass(frozen=True)
class ResultadoBootstrap:
    """Cuentas acumuladas del bootstrap.

    ``dirigidas[i][j]``: corridas con i→j. ``sin_orientar[i][j]`` (simétrica):
    corridas con i—j; incluye las aristas bidireccionales (conflictos de
    orientación), cuyo total se informa en ``bidireccionales``.
    """

    variables: list[str]
    objetivo: str
    corridas_totales: int
    corridas_completadas: int
    corridas_validas: int
    corridas_fallidas: list[CorridaFallida]
    completo: bool
    dirigidas: list[list[int]]
    sin_orientar: list[list[int]]
    bidireccionales: int
    tiempo_s: float
    limites_discretizacion: dict[str, list[float]] = field(default_factory=dict)
    ejecucion: EjecucionBootstrap | None = None
    # Conocimiento previo aplicado en cada corrida (``conocimiento.ConocimientoEfectivo`` como diccionario).
    conocimiento: dict[str, Any] | None = None
    # Corridas válidas en las que se quitaron columnas constantes o colineales de su submuestra (v0.7).
    corridas_ajustadas: list[CorridaAjustada] = field(default_factory=list)


@dataclass(frozen=True)
class AristaAgregada:
    """Arista aceptada. Las frecuencias son fracciones de las corridas válidas;
    ``frecuencia_origen_destino`` y ``frecuencia_destino_origen`` se refieren a
    ``origen`` y ``destino`` tal como aparecen en la arista."""

    origen: str
    destino: str
    tipo: str  # "dirigida" | "sin_orientar" | "manual"
    frecuencia_total: float
    frecuencia_origen_destino: float
    frecuencia_destino_origen: float
    frecuencia_sin_orientar: float
    spearman: float | None
    signo: int
    justificacion: str | None = None


@dataclass(frozen=True)
class GrafoAgregado:
    variables: list[str]
    objetivo: str
    umbral_frecuencia: float
    corridas_validas: int
    aristas: list[AristaAgregada]
    ciclos: list[list[str]]
    advertencias: list[str] = field(default_factory=list)


# --- Datos para PC ------------------------------------------------------------------------------


def matriz_para_pc(
    datos: DatosPreparados, configuracion: ConfiguracionPC
) -> tuple[np.ndarray, list[str], dict[str, list[float]]]:
    """Matriz de entrenamiento (variables en el orden del train) y límites de
    discretización. Con ``chisq`` las variables continuas (y un objetivo
    continuo) se discretizan en quintiles calculados con train."""
    train = datos.train
    variables = [str(c) for c in train.columns]
    faltantes = [c for c in variables if train[c].isna().any()]
    if faltantes and configuracion.prueba != "mv_fisherz":
        raise ErrorConfiguracionPC(
            f"La prueba {configuracion.prueba} no admite faltantes y quedan en: "
            f"{', '.join(faltantes)}. Use mv_fisherz o impútelos en la preparación."
        )
    limites: dict[str, list[float]] = {}
    if configuracion.prueba == "chisq":
        tipos = tipos_para_prueba(datos)
        continuas = [c for c in variables if tipos.get(c) == CONTINUA]
        if datos.tipo_objetivo == "continuo":
            continuas.append(datos.objetivo)
        train, limites = discretizar(train, continuas, _INTERVALOS_CHISQ)
    return train[variables].to_numpy(dtype=float), variables, limites


def prohibiciones_por_niveles(configuracion: ConfiguracionPC) -> list[tuple[str, str]]:
    """Pares (a, b) prohibidos como a→b: ``a`` está en un nivel posterior a ``b``."""
    nivel = nivel_por_variable(configuracion)
    return [(a, b) for a in nivel for b in nivel if nivel[a] > nivel[b]]


def categorias_one_hot(columnas) -> dict[str, list[str]]:
    """Columna original → sus columnas one-hot (no los indicadores de faltante, que no son categorías)."""
    from pcapp_nucleo.preparacion import ONE_HOT

    grupos: dict[str, list[str]] = {}
    for c in columnas:
        if c.tipo_final == ONE_HOT and "columna_original" in (c.parametros or {}):
            grupos.setdefault(str(c.parametros["columna_original"]), []).append(str(c.nombre))
    return grupos


def conocimiento_para_pc(datos: DatosPreparados, configuracion: ConfiguracionPC):
    """El conocimiento previo de las decisiones traducido a las variables de PC, con las reglas automáticas
    (el objetivo no causa nada; los inmutables no tienen causas). Ver ``pcapp_nucleo.conocimiento``.

    Raises:
        ErrorConfiguracionPC: si el conocimiento es contradictorio (el mensaje dice qué regla choca con cuál).
    """
    from pcapp_nucleo.conocimiento import ErrorConocimiento, derivar, origenes_de_metadatos

    declarado = datos.receta.decisiones.conocimiento_previo
    mencionadas = [] if declarado is None else [
        *declarado.inmutables, *(c for a in [*declarado.prohibidas, *declarado.obligatorias] for c in (a.origen, a.destino))]
    try:
        return derivar(declarado, [str(c) for c in datos.train.columns], origenes_de_metadatos(datos.columnas),
                       datos.objetivo, prohibiciones_por_niveles(configuracion), mencionadas,
                       categorias_one_hot(datos.columnas))
    except ErrorConocimiento as error:
        raise ErrorConfiguracionPC(str(error)) from error


def _con_conocimiento(prohibidos, obligatorias):
    """``BackgroundKnowledge`` con búsquedas por nombre en conjuntos (causal-learn recorre listas en cada consulta,
    lento con cientos de pares; y exige el tipo exacto, así que no se puede subclasear)."""
    from causallearn.graph.GraphNode import GraphNode
    from causallearn.utils.PCUtils.BackgroundKnowledge import BackgroundKnowledge

    conocimiento = BackgroundKnowledge()
    for a, b in prohibidos:
        conocimiento.add_forbidden_by_node(GraphNode(a), GraphNode(b))
    for a, b in obligatorias:
        conocimiento.add_required_by_node(GraphNode(a), GraphNode(b))
    prohibidos_set = {(a, b) for a, b in prohibidos}
    obligatorias_set = {(a, b) for a, b in obligatorias}
    conocimiento.is_forbidden = lambda n1, n2: (n1.get_name(), n2.get_name()) in prohibidos_set
    conocimiento.is_required = lambda n1, n2: (n1.get_name(), n2.get_name()) in obligatorias_set
    return conocimiento


# --- Una corrida -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _ResultadoCorrida:
    corrida: int
    dirigidas: np.ndarray | None
    sin_orientar: np.ndarray | None
    bidireccionales: int
    fallo: str | None
    quitadas: tuple[str, ...] = ()
    motivo_quitadas: str | None = None


def submuestra(n: int, fraccion: float, semilla: int, corrida: int) -> np.ndarray:
    """Índices (ordenados) de la submuestra sin reemplazo de la corrida ``corrida``."""
    generador = np.random.default_rng(np.random.SeedSequence([semilla, corrida]))
    tamano = min(n, max(2, int(round(n * fraccion))))
    return np.sort(generador.choice(n, size=tamano, replace=False))


# Rango numérico de la matriz de correlación: una columna cuyo residuo (tras proyectarla sobre las anteriores, en el
# orden del pivoteo de QR) es menor que esta fracción de su norma se considera combinación lineal de las demás.
TOLERANCIA_COLINEALIDAD = 1e-8


def _constantes(datos: np.ndarray, variables: list[str]) -> list[str]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        dispersion = np.nanstd(datos, axis=0)
    return [v for v, d in zip(variables, dispersion) if not d > 0]


def columnas_colineales(datos: np.ndarray, variables: list[str], protegida: str | None = None) -> list[str]:
    """Columnas que son combinación lineal de las demás (las que hacen singular la matriz de correlación). QR con
    pivoteo sobre los datos estandarizados (filas completas); ``protegida`` (el objetivo) se pone primero para que
    nunca sea la que se quita."""
    from scipy.linalg import qr

    completas = datos[~np.isnan(datos).any(axis=1)]
    if len(completas) < 2:
        return []
    z = (completas - completas.mean(axis=0)) / completas.std(axis=0)
    orden = list(range(len(variables)))
    if protegida in variables:
        orden.remove(variables.index(protegida))
        orden.insert(0, variables.index(protegida))
    z = z[:, orden]
    _, r, pivote = qr(z, mode="economic", pivoting=True)
    diagonal = np.abs(np.diag(r))
    rango = int(np.sum(diagonal > TOLERANCIA_COLINEALIDAD * max(diagonal[0], 1e-300))) if len(diagonal) else 0
    dependientes = [variables[orden[j]] for j in pivote[rango:]]
    if protegida in dependientes:  # el pivoteo eligió el objetivo: se quita, en cambio, la última de las demás
        dependientes.remove(protegida)
        dependientes.append(variables[orden[pivote[rango - 1]]])
    return sorted(dependientes, key=variables.index)


def _pc(datos, variables, configuracion, conocimiento):
    from causallearn.search.ConstraintBased.PC import pc

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pc(
            datos, configuracion.alpha, configuracion.prueba, stable=True,
            background_knowledge=conocimiento, verbose=False, show_progress=False,
            node_names=variables, max_k=configuracion.max_k,
        )


def ejecutar_corrida(
    matriz: np.ndarray,
    variables: list[str],
    prohibidos: list[tuple[str, str]],
    configuracion: ConfiguracionPC,
    corrida: int,
    obligatorias: list[tuple[str, str]] | tuple = (),
    objetivo: str | None = None,
) -> _ResultadoCorrida:
    """Ejecuta PC sobre la submuestra de la corrida ``corrida`` (función pura). ``prohibidos`` y ``obligatorias``
    son el conocimiento previo (pares de nombres), aplicado dentro de PC.

    Si en la submuestra hay columnas constantes, o la matriz de correlación es singular (columnas colineales), esas
    columnas se dejan fuera **solo en esta corrida** (no tienen aristas en ella) y la corrida sigue siendo válida;
    queda en ``quitadas``. Solo se descarta si el objetivo es constante o PC falla por otro motivo."""
    datos = matriz[submuestra(len(matriz), configuracion.fraccion_submuestra, configuracion.semilla, corrida)]
    quitadas: list[str] = []
    motivos: list[str] = []
    constantes = _constantes(datos, variables)
    if objetivo is not None and objetivo in constantes:
        return _ResultadoCorrida(corrida, None, None, 0, f"el objetivo es constante en la submuestra ({objetivo})")
    if constantes:
        quitadas += constantes
        motivos.append(f"constante en la submuestra: {', '.join(constantes)}")
    conocimiento = _con_conocimiento(prohibidos, obligatorias) if prohibidos or obligatorias else None
    for intento in range(2):
        usadas = [v for v in variables if v not in quitadas]
        if len(usadas) < 2:
            return _ResultadoCorrida(corrida, None, None, 0, "quedan menos de dos columnas no constantes en la submuestra")
        indices = [variables.index(v) for v in usadas]
        try:
            grafo = _pc(datos[:, indices], usadas, configuracion, conocimiento)
            break
        except Exception as error:  # noqa: BLE001 - cualquier otro fallo de PC descarta la corrida
            singular = "singular" in str(error).lower()
            colineales = columnas_colineales(datos[:, indices], usadas, objetivo) if singular and intento == 0 else []
            if not colineales:
                return _ResultadoCorrida(corrida, None, None, 0, f"{type(error).__name__}: {error}")
            quitadas += colineales
            motivos.append(f"colineal con otras columnas en la submuestra: {', '.join(colineales)}")
    n = len(variables)
    g = np.zeros((n, n), dtype=int)
    g[np.ix_(indices, indices)] = np.asarray(grafo.G.graph)
    dirigidas = ((g == -1) & (g.T == 1)).astype(np.int64)
    sin_orientar = ((g == -1) & (g.T == -1)).astype(np.int64)
    bidireccional = ((g == 1) & (g.T == 1)).astype(np.int64)
    return _ResultadoCorrida(
        corrida, dirigidas, sin_orientar + bidireccional, int(np.triu(bidireccional, 1).sum()), None,
        tuple(sorted(quitadas, key=variables.index)), "; ".join(motivos) or None,
    )


# --- Trabajadores en paralelo ------------------------------------------------------------------------

_TRABAJADOR: dict[str, Any] = {}


def _inicializar_trabajador(matriz, variables, prohibidos, configuracion, obligatorias=(), objetivo=None) -> None:
    # Ctrl+C lo gestiona el proceso principal (activa la cancelación).
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _TRABAJADOR.update(matriz=matriz, variables=variables, prohibidos=prohibidos, configuracion=configuracion,
                       obligatorias=obligatorias, objetivo=objetivo)


def _corrida_en_trabajador(corrida: int) -> _ResultadoCorrida:
    return ejecutar_corrida(
        _TRABAJADOR["matriz"], _TRABAJADOR["variables"], _TRABAJADOR["prohibidos"],
        _TRABAJADOR["configuracion"], corrida, _TRABAJADOR["obligatorias"], _TRABAJADOR.get("objetivo"),
    )


def _ignorar_interrupcion() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def crear_grupo_procesos(procesos: int) -> ProcessPoolExecutor:
    """Grupo de procesos para reutilizar entre análisis (``ejecutor`` de
    ``ejecutar_bootstrap``): contexto ``spawn`` y Ctrl+C ignorado en los
    procesos de trabajo. Quien lo crea es responsable de cerrarlo."""
    return ProcessPoolExecutor(
        max_workers=procesos,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_ignorar_interrupcion,
    )


def _terminar_procesos(ejecutor: ProcessPoolExecutor) -> None:
    """Termina los procesos de trabajo aunque tengan corridas en curso."""
    if hasattr(ejecutor, "terminate_workers"):  # Python >= 3.14
        ejecutor.terminate_workers()
        return
    for proceso in list(getattr(ejecutor, "_processes", {}).values()):
        proceso.terminate()
    ejecutor.shutdown(wait=False, cancel_futures=True)


# --- Estado acumulado y puntos de control -------------------------------------------------------------


class _Estado:
    def __init__(self, n: int) -> None:
        self.dirigidas = np.zeros((n, n), dtype=np.int64)
        self.sin_orientar = np.zeros((n, n), dtype=np.int64)
        self.bidireccionales = 0
        self.completadas: set[int] = set()
        self.fallidas: dict[int, str] = {}
        self.ajustadas: dict[int, tuple[list[str], str]] = {}
        self.tiempo_previo = 0.0

    def sumar(self, resultado: _ResultadoCorrida) -> None:
        self.completadas.add(resultado.corrida)
        if resultado.fallo is not None:
            self.fallidas[resultado.corrida] = resultado.fallo
            return
        self.dirigidas += resultado.dirigidas
        self.sin_orientar += resultado.sin_orientar
        self.bidireccionales += resultado.bidireccionales
        if resultado.quitadas:
            self.ajustadas[resultado.corrida] = (list(resultado.quitadas), resultado.motivo_quitadas or "")


def firma_analisis(
    configuracion: ConfiguracionPC, datos: DatosPreparados, matriz: np.ndarray, variables: list[str],
    conocimiento: dict[str, Any] | None = None,
) -> str:
    """Huella de todo lo que determina el resultado (no incluye ``procesos``). ``conocimiento``: las prohibidas
    y obligatorias que no salen de los niveles (si no hay, la huella es la de antes de la v0.7)."""
    relevante = a_diccionario_serializable(configuracion)
    for campo in (
        "procesos", "punto_control_cada", "modificables", "orientaciones_manuales",
        "modo_ejecucion", "umbral_paralelo_s",
    ):
        relevante.pop(campo, None)
    firmado = {"configuracion": relevante, "origen": datos.receta.origen.sha256, "variables": variables}
    if conocimiento:
        firmado["conocimiento"] = conocimiento
    contenido = json.dumps(firmado, sort_keys=True).encode("utf-8")
    resumen = hashlib.sha256(contenido)
    resumen.update(np.ascontiguousarray(matriz).tobytes())
    return resumen.hexdigest()


def _guardar_punto_control(ruta: Path, estado: _Estado, firma: str, variables: list[str],
                           total: int, tiempo: float, limites: dict[str, list[float]]) -> None:
    contenido = {
        "version": VERSION_PUNTO_CONTROL,
        "firma": firma,
        "variables": variables,
        "corridas_totales": total,
        "corridas_completadas": sorted(estado.completadas),
        "corridas_fallidas": [{"corrida": k, "motivo": m} for k, m in sorted(estado.fallidas.items())],
        "corridas_ajustadas": [{"corrida": k, "columnas": c, "motivo": m} for k, (c, m) in sorted(estado.ajustadas.items())],
        "dirigidas": estado.dirigidas.tolist(),
        "sin_orientar": estado.sin_orientar.tolist(),
        "bidireccionales": estado.bidireccionales,
        "tiempo_acumulado_s": tiempo,
        "limites_discretizacion": limites,
    }
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(contenido), encoding="utf-8")
    os.replace(temporal, ruta)


def _cargar_punto_control(ruta: Path, firma: str, n: int) -> _Estado:
    try:
        contenido = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ErrorConfiguracionPC(f"No se pudo leer el punto de control '{ruta}': {error}.") from error
    if contenido.get("version") != VERSION_PUNTO_CONTROL or contenido.get("firma") != firma:
        raise ErrorConfiguracionPC(
            "El punto de control no corresponde a esta configuración o a estos datos; no se "
            "puede reanudar. Ejecute el análisis desde el principio."
        )
    estado = _Estado(n)
    estado.dirigidas = np.asarray(contenido["dirigidas"], dtype=np.int64)
    estado.sin_orientar = np.asarray(contenido["sin_orientar"], dtype=np.int64)
    estado.bidireccionales = int(contenido["bidireccionales"])
    estado.completadas = set(contenido["corridas_completadas"])
    estado.fallidas = {f["corrida"]: f["motivo"] for f in contenido["corridas_fallidas"]}
    estado.ajustadas = {a["corrida"]: (a["columnas"], a["motivo"]) for a in contenido.get("corridas_ajustadas", [])}
    estado.tiempo_previo = float(contenido["tiempo_acumulado_s"])
    return estado


# --- Bootstrap ------------------------------------------------------------------------------------------


def ejecutar_bootstrap(
    datos: DatosPreparados,
    configuracion: ConfiguracionPC,
    progreso: Progreso | None = None,
    cancelacion: Cancelacion | None = None,
    punto_control: str | Path | None = None,
    reanudar: bool = False,
    progreso_detallado: Callable[[ProgresoBootstrap], None] | None = None,
    ejecutor: Executor | None = None,
    al_decidir_modo: Callable[[str, int], None] | None = None,
) -> ResultadoBootstrap:
    """Ejecuta PC en ``corridas_bootstrap`` submuestras del conjunto de entrenamiento.

    Args:
        progreso: se llama al terminar cada corrida con (completadas, total, segundos).
        progreso_detallado: como ``progreso``, pero recibe un ``ProgresoBootstrap``
            que incluye también las corridas fallidas.
        ejecutor: grupo de procesos externo (p. ej. de ``crear_grupo_procesos``) para
            reutilizarlo entre análisis y evitar el costo de arrancar procesos. Solo
            se usa si el análisis va en paralelo; no se cierra ni se terminan sus
            procesos. El resultado es idéntico con o sin él.
        cancelacion: objeto con ``is_set()``; al activarse se devuelve el resultado parcial.
        punto_control: archivo donde guardar el estado cada ``punto_control_cada``
            corridas y al cancelar; se borra al terminar con éxito.
        reanudar: continuar desde ``punto_control`` si existe.
        al_decidir_modo: se llama con (modo, procesos) cuando se sabe cómo se
            ejecutarán las corridas: ``"midiendo"`` (modo adaptativo, mientras se
            miden las primeras corridas), ``"secuencial"`` o ``"paralelo"``.

    Raises:
        ErrorConfiguracionPC: si la configuración no es válida para los datos o el
            punto de control no corresponde a este análisis.
    """
    variables_train = [str(c) for c in datos.train.columns]
    validar_configuracion(configuracion, variables_train, datos.objetivo)
    matriz, variables, limites = matriz_para_pc(datos, configuracion)
    por_niveles = prohibiciones_por_niveles(configuracion)
    efectivo = conocimiento_para_pc(datos, configuracion)
    nuevas = sorted({tuple(p) for p in efectivo.prohibidas} - set(por_niveles))
    prohibidos = [*por_niveles, *nuevas]
    obligatorias = [tuple(p) for p in efectivo.obligatorias]
    extra = {"prohibidas": [list(p) for p in nuevas], "obligatorias": [list(p) for p in obligatorias]}
    firma = firma_analisis(configuracion, datos, matriz, variables, extra if nuevas or obligatorias else None)
    total = configuracion.corridas_bootstrap
    ruta = Path(punto_control) if punto_control is not None else None
    if reanudar and ruta is not None and ruta.exists():
        estado = _cargar_punto_control(ruta, firma, len(variables))
    else:
        estado = _Estado(len(variables))
    pendientes = [k for k in range(total) if k not in estado.completadas]
    completadas_al_inicio = len(estado.completadas)
    inicio = time.perf_counter()

    def transcurrido() -> float:
        return estado.tiempo_previo + time.perf_counter() - inicio

    def guardar() -> None:
        if ruta is not None:
            _guardar_punto_control(ruta, estado, firma, variables, total, transcurrido(), limites)

    def registrar(resultado: _ResultadoCorrida) -> None:
        estado.sumar(resultado)
        if progreso is not None:
            progreso(len(estado.completadas), total, transcurrido())
        if progreso_detallado is not None:
            progreso_detallado(
                ProgresoBootstrap(
                    completadas=len(estado.completadas),
                    total=total,
                    fallidas=len(estado.fallidas),
                    segundos=transcurrido(),
                    completadas_al_inicio=completadas_al_inicio,
                    segundos_esta_sesion=time.perf_counter() - inicio,
                )
            )
        if len(estado.completadas) % configuracion.punto_control_cada == 0 and len(estado.completadas) < total:
            guardar()

    def cancelado() -> bool:
        return cancelacion is not None and cancelacion.is_set()

    def secuencial(corridas: list[int]) -> None:
        for corrida in corridas:
            if cancelado():
                break
            registrar(ejecutar_corrida(matriz, variables, prohibidos, configuracion, corrida, obligatorias, datos.objetivo))

    ejecucion = _decidir_y_ejecutar(
        configuracion, pendientes, secuencial,
        lambda corridas: _en_paralelo(
            matriz, variables, prohibidos, configuracion, corridas, registrar, cancelado, ejecutor, obligatorias,
            datos.objetivo,
        ),
        cancelado,
        al_decidir_modo,
    )

    completo = len(estado.completadas) == total
    if ruta is not None:
        if completo:
            ruta.unlink(missing_ok=True)
        else:
            guardar()
    return ResultadoBootstrap(
        variables=variables,
        objetivo=datos.objetivo,
        corridas_totales=total,
        corridas_completadas=len(estado.completadas),
        corridas_validas=len(estado.completadas) - len(estado.fallidas),
        corridas_fallidas=[CorridaFallida(k, m) for k, m in sorted(estado.fallidas.items())],
        completo=completo,
        dirigidas=estado.dirigidas.tolist(),
        sin_orientar=estado.sin_orientar.tolist(),
        bidireccionales=estado.bidireccionales,
        tiempo_s=round(transcurrido(), 3),
        limites_discretizacion=limites,
        ejecucion=ejecucion,
        conocimiento=efectivo.a_diccionario(),
        corridas_ajustadas=[CorridaAjustada(k, c, m) for k, (c, m) in sorted(estado.ajustadas.items())],
    )


def _decidir_y_ejecutar(
    configuracion: ConfiguracionPC,
    pendientes: list[int],
    secuencial: Callable[[list[int]], None],
    paralelo: Callable[[list[int]], None],
    cancelado: Callable[[], bool],
    al_decidir_modo: Callable[[str, int], None] | None = None,
) -> EjecucionBootstrap:
    """Ejecuta las corridas pendientes en el modo configurado y explica la elección.

    En modo adaptativo, la primera corrida se ejecuta en este proceso y se
    mide; el resto va en paralelo solo si su tiempo estimado supera
    ``umbral_paralelo_s``.
    """
    solicitado = configuracion.modo_ejecucion
    procesos = configuracion.procesos

    def avisar(modo: str, n: int) -> None:
        if al_decidir_modo is not None:
            al_decidir_modo(modo, n)

    def en_secuencial(corridas: list[int]) -> None:
        avisar("secuencial", 1)
        secuencial(corridas)

    def en_paralelo(corridas: list[int]) -> None:
        avisar("paralelo", procesos)
        paralelo(corridas)

    def registro(usado: str, motivo: str, **tiempos: float | None) -> EjecucionBootstrap:
        return EjecucionBootstrap(
            solicitado, usado, procesos if usado == "paralelo" else 1, motivo, **tiempos
        )

    if len(pendientes) <= 1:
        en_secuencial(pendientes)
        return registro("secuencial", "Como mucho quedaba una corrida pendiente.")
    if procesos == 1:
        en_secuencial(pendientes)
        return registro("secuencial", "Se configuró un solo proceso.")
    if solicitado == "secuencial":
        en_secuencial(pendientes)
        return registro("secuencial", "Modo secuencial forzado en la configuración.")
    if solicitado == "paralelo":
        en_paralelo(pendientes)
        return registro("paralelo", f"Modo paralelo forzado en la configuración ({procesos} procesos).")

    def medir(corrida: int) -> float:
        inicio = time.perf_counter()
        secuencial([corrida])
        return time.perf_counter() - inicio

    umbral = configuracion.umbral_paralelo_s
    avisar("midiendo", 1)
    primera = medir(pendientes[0])
    tiempos: dict[str, float | None] = {"segundos_primera_corrida": round(primera, 3)}
    restantes = pendientes[1:]
    referencia = primera
    # La primera corrida incluye costos de arranque (importaciones, cachés) que
    # pueden multiplicar su duración; si con ella se superaría el umbral, se mide
    # una segunda corrida y se usa la más rápida.
    if not cancelado() and primera * len(restantes) > umbral and len(restantes) > 1:
        segunda = medir(restantes[0])
        tiempos["segundos_segunda_corrida"] = round(segunda, 3)
        restantes = restantes[1:]
        referencia = min(primera, segunda)
    if cancelado():
        return registro("secuencial", "Cancelado durante las corridas de medición.", **tiempos)
    estimado = referencia * len(restantes)
    tiempos["segundos_estimados_restantes"] = round(estimado, 1)
    medicion = f"Cada corrida tarda unos {referencia:.2f} s; las {len(restantes)} restantes tardarían unos {estimado:.0f} s en secuencial"
    if estimado > umbral:
        en_paralelo(restantes)
        return registro(
            "paralelo",
            f"{medicion}, más que el umbral de {umbral:g} s, así que se repartieron entre "
            f"{procesos} procesos.",
            **tiempos,
        )
    en_secuencial(restantes)
    return registro(
        "secuencial",
        f"{medicion}, sin superar el umbral de {umbral:g} s, así que no compensaba el costo de "
        "abrir procesos.",
        **tiempos,
    )


def _en_paralelo(
    matriz: np.ndarray,
    variables: list[str],
    prohibidos: list[tuple[str, str]],
    configuracion: ConfiguracionPC,
    pendientes: list[int],
    registrar: Callable[[_ResultadoCorrida], None],
    cancelado: Callable[[], bool],
    externo: Executor | None = None,
    obligatorias: list[tuple[str, str]] | tuple = (),
    objetivo: str | None = None,
) -> None:
    """Como mucho ``procesos`` corridas en vuelo; revisa la cancelación cada 0,5 s.

    Con un ejecutor ``externo`` cada tarea lleva sus datos (los procesos no se
    inicializan con este análisis) y, al cancelar, solo se descartan las
    tareas pendientes: los procesos no se terminan porque no son de esta función.
    """
    procesos = min(configuracion.procesos, len(pendientes))
    if externo is not None:
        ejecutor = externo

        def tarea(corrida: int):
            return ejecutor.submit(ejecutar_corrida, matriz, variables, prohibidos, configuracion, corrida, obligatorias, objetivo)
    else:
        ejecutor = ProcessPoolExecutor(
            max_workers=procesos,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_inicializar_trabajador,
            initargs=(matriz, variables, prohibidos, configuracion, obligatorias, objetivo),
        )

        def tarea(corrida: int):
            return ejecutor.submit(_corrida_en_trabajador, corrida)

    siguientes = iter(pendientes)
    en_vuelo: dict[Any, int] = {}

    def enviar() -> None:
        while len(en_vuelo) < procesos:
            corrida = next(siguientes, None)
            if corrida is None:
                return
            en_vuelo[tarea(corrida)] = corrida

    terminado = False
    try:
        enviar()
        while en_vuelo:
            if cancelado():
                if externo is None:
                    _terminar_procesos(ejecutor)
                    terminado = True
                else:
                    for futuro in en_vuelo:
                        futuro.cancel()
                return
            listos, _ = wait(en_vuelo, timeout=0.5, return_when=FIRST_COMPLETED)
            for futuro in listos:
                del en_vuelo[futuro]
                registrar(futuro.result())
            if not cancelado():
                enviar()
    finally:
        if externo is None and not terminado:
            ejecutor.shutdown(wait=True, cancel_futures=True)


# --- Agregación ---------------------------------------------------------------------------------


def _spearman(train: pd.DataFrame, a: str, b: str) -> float | None:
    completas = train[[a, b]].dropna()
    if len(completas) < 3 or completas[a].nunique() < 2 or completas[b].nunique() < 2:
        return None
    rho = float(stats.spearmanr(completas[a], completas[b])[0])
    return None if math.isnan(rho) else round(rho, 4)


def matriz_spearman(train: pd.DataFrame, variables: list[str]) -> list[list[float | None]]:
    """ρ de Spearman de todos los pares (con los datos de entrenamiento; ``None`` si no se
    puede calcular). Se guarda en ``resultado.json`` para reagregar sin los datos."""
    matriz: list[list[float | None]] = [[None] * len(variables) for _ in variables]
    for i in range(len(variables)):
        for j in range(i + 1, len(variables)):
            matriz[i][j] = matriz[j][i] = _spearman(train, variables[i], variables[j])
    return matriz


def agregar(
    resultado: ResultadoBootstrap,
    datos: DatosPreparados,
    configuracion: ConfiguracionPC,
    spearman: list[list[float | None]] | None = None,
) -> GrafoAgregado:
    """Aristas aceptadas, orientación mayoritaria, orientaciones manuales, signo y ciclos.

    Una arista se acepta si i→j + j→i + i—j aparece en al menos
    ``umbral_frecuencia`` de las corridas válidas. Su orientación es la más
    frecuente de las tres; ante un empate queda sin orientar. Las
    orientaciones manuales solo se aplican a aristas aceptadas sin orientar.

    ``spearman``: matriz de ``matriz_spearman`` si ya se calculó.
    """
    if spearman is None:
        spearman = matriz_spearman(datos.train, resultado.variables)
    return agregar_cuentas(
        resultado, configuracion.umbral_frecuencia, configuracion.orientaciones_manuales, spearman,
        prohibiciones_por_niveles(configuracion),
    )


def agregar_cuentas(
    resultado: ResultadoBootstrap,
    umbral_frecuencia: float,
    orientaciones_manuales: list[OrientacionManual],
    spearman: list[list[float | None]],
    prohibidas_niveles: list[tuple[str, str]] | tuple = (),
) -> GrafoAgregado:
    """``agregar`` a partir de las cuentas y de la matriz de Spearman, sin los datos
    (lo usa también la reagregación con otro umbral u otras orientaciones).

    Si el resultado trae conocimiento previo (análisis de la v0.7 en adelante), el grafo final lo respeta siempre
    (``_aplicar_conocimiento``): ``prohibidas_niveles`` son los pares que prohíben los niveles de la configuración."""
    variables = resultado.variables
    validas = resultado.corridas_validas
    advertencias = []
    if not resultado.completo:
        advertencias.append(
            f"Resultado parcial: {resultado.corridas_completadas} de "
            f"{resultado.corridas_totales} corridas."
        )
    if resultado.corridas_fallidas:
        advertencias.append(
            f"{len(resultado.corridas_fallidas)} corridas fallaron y se descartaron; las "
            f"frecuencias se calculan sobre {validas} corridas válidas."
        )
    if resultado.corridas_ajustadas:
        columnas = sorted({c for a in resultado.corridas_ajustadas for c in a.columnas})
        advertencias.append(
            f"En {len(resultado.corridas_ajustadas)} corridas se dejaron fuera columnas constantes o colineales en su "
            f"submuestra ({', '.join(columnas)}); en esas corridas no tienen aristas."
        )
    if resultado.bidireccionales:
        advertencias.append(
            f"Hubo {resultado.bidireccionales} conflictos de orientación (aristas "
            "bidireccionales); se contaron como aristas sin orientar."
        )
    if validas == 0:
        advertencias.append("No hubo corridas válidas: no se puede construir el grafo.")
        return GrafoAgregado(variables, resultado.objetivo, umbral_frecuencia, 0, [], [], advertencias)

    dirigidas = np.asarray(resultado.dirigidas)
    sin_orientar = np.asarray(resultado.sin_orientar)
    minimo = umbral_frecuencia * validas - 1e-9
    aristas: dict[frozenset[str], AristaAgregada] = {}
    for i in range(len(variables)):
        for j in range(i + 1, len(variables)):
            ij, ji, u = int(dirigidas[i, j]), int(dirigidas[j, i]), int(sin_orientar[i, j])
            if ij + ji + u < minimo:
                continue
            if ij > max(ji, u):
                origen, destino, tipo, directa, inversa = i, j, "dirigida", ij, ji
            elif ji > max(ij, u):
                origen, destino, tipo, directa, inversa = j, i, "dirigida", ji, ij
            else:
                origen, destino, tipo, directa, inversa = i, j, "sin_orientar", ij, ji
            rho = spearman[origen][destino]
            aristas[frozenset((variables[i], variables[j]))] = AristaAgregada(
                origen=variables[origen],
                destino=variables[destino],
                tipo=tipo,
                frecuencia_total=round((ij + ji + u) / validas, 4),
                frecuencia_origen_destino=round(directa / validas, 4),
                frecuencia_destino_origen=round(inversa / validas, 4),
                frecuencia_sin_orientar=round(u / validas, 4),
                spearman=rho,
                signo=0 if rho is None else int(np.sign(rho)),
            )

    if resultado.conocimiento is not None:
        # Antes de las orientaciones manuales: una flecha que forma un ciclo queda sin orientar y se puede orientar
        # a mano (o por ajuste, que llega como orientación manual).
        _romper_ciclos(aristas, variables, advertencias)
    for manual in orientaciones_manuales:
        clave = frozenset((manual.origen, manual.destino))
        arista = aristas.get(clave)
        if arista is None:
            advertencias.append(
                f"Orientación manual {manual.origen} → {manual.destino} no aplicada: la arista no "
                "fue aceptada."
            )
        elif arista.tipo != "sin_orientar":
            advertencias.append(
                f"Orientación manual {manual.origen} → {manual.destino} no aplicada: PC ya orientó "
                f"la arista como {arista.origen} → {arista.destino}."
            )
        else:
            invertir = arista.origen != manual.origen
            aristas[clave] = AristaAgregada(
                origen=manual.origen,
                destino=manual.destino,
                tipo="manual",
                frecuencia_total=arista.frecuencia_total,
                frecuencia_origen_destino=arista.frecuencia_destino_origen if invertir else arista.frecuencia_origen_destino,
                frecuencia_destino_origen=arista.frecuencia_origen_destino if invertir else arista.frecuencia_destino_origen,
                frecuencia_sin_orientar=arista.frecuencia_sin_orientar,
                spearman=arista.spearman,
                signo=arista.signo,
                justificacion=manual.justificacion,
            )

    if resultado.conocimiento is not None:  # análisis de la v0.7 en adelante (los anteriores se agregan igual que antes)
        _aplicar_conocimiento(aristas, resultado, prohibidas_niveles, spearman, advertencias)
        _romper_ciclos(aristas, variables, advertencias)  # por si el conocimiento previo cerró un ciclo
    orden = {v: k for k, v in enumerate(variables)}
    lista = sorted(aristas.values(), key=lambda a: (orden[a.origen], orden[a.destino]))
    ciclos = ciclos_dirigidos(lista)
    if ciclos:
        advertencias.append(
            f"El grafo dirigido tiene {len(ciclos)} ciclo(s); revise las orientaciones "
            "(no se corrigen automáticamente)."
        )
    return GrafoAgregado(variables, resultado.objetivo, umbral_frecuencia, validas, lista, ciclos, advertencias)


def _romper_ciclos(aristas: dict[frozenset[str], AristaAgregada], variables: list[str], advertencias: list[str]) -> None:
    """La orientación por mayoría se decide arista por arista y puede formar un ciclo dirigido (con confusores
    latentes, cada flecha gana su mayoría pero juntas no son un DAG). Mientras haya un ciclo, su flecha
    **menos respaldada** (menor diferencia entre las corridas a favor y en contra de su sentido; a igualdad, por el
    orden de las variables) vuelve a quedar sin orientar, con el motivo en su justificación. Las orientaciones
    manuales y las del conocimiento previo no se tocan. Determinista: el mismo resultado en cualquier máquina."""
    import networkx as nx

    orden = {v: k for k, v in enumerate(variables)}
    while True:
        dirigido = nx.DiGraph()
        dirigido.add_nodes_from(variables)
        for arista in sorted(aristas.values(), key=lambda a: (orden[a.origen], orden[a.destino])):
            if arista.tipo != "sin_orientar":
                dirigido.add_edge(arista.origen, arista.destino)
        try:
            ciclo = nx.find_cycle(dirigido)
        except nx.NetworkXNoCycle:
            return
        candidatas = [aristas[frozenset((o, d))] for o, d, *_ in ciclo]
        candidatas = [a for a in candidatas if a.tipo == "dirigida"]
        if not candidatas:
            return  # solo orientaciones manuales o de conocimiento: se avisa abajo como ciclo
        debil = min(candidatas, key=lambda a: (
            a.frecuencia_origen_destino - a.frecuencia_destino_origen, orden[a.origen], orden[a.destino]))
        recorrido = " → ".join([o for o, *_ in ciclo] + [ciclo[0][0]])
        motivo = (
            f"La orientación por mayoría formaba un ciclo ({recorrido}); esta era la flecha menos respaldada del "
            f"ciclo ({100 * debil.frecuencia_origen_destino:.0f} % de las corridas a favor, "
            f"{100 * debil.frecuencia_destino_origen:.0f} % en contra) y quedó sin orientar."
        )
        aristas[frozenset((debil.origen, debil.destino))] = replace(debil, tipo="sin_orientar", justificacion=motivo)
        advertencias.append(f"{debil.origen} — {debil.destino}: {motivo}")


def _aplicar_conocimiento(
    aristas: dict[frozenset[str], AristaAgregada],
    resultado: ResultadoBootstrap,
    prohibidas_niveles: list[tuple[str, str]] | tuple,
    spearman: list[list[float | None]],
    advertencias: list[str],
) -> None:
    """Hace que el grafo agregado respete el conocimiento previo (se modifica ``aristas``).

    Dentro de cada corrida causal-learn ya lo aplica, pero la agregación por mayoría puede dejar sin orientar una
    arista con un sentido prohibido (empates) y el esqueleto de causal-learn no protege las obligatorias. Aquí:

    - una arista prohibida en los dos sentidos se elimina;
    - una arista sin orientar (o orientada a mano) con un sentido prohibido se orienta en el otro;
    - cada arista obligatoria queda en el grafo, orientada como se declaró, aunque no supere el umbral.

    Las aristas que cambian quedan como ``manual`` con la justificación del conocimiento previo.
    """
    conocimiento = resultado.conocimiento or {}
    prohibidas = {tuple(p) for p in conocimiento.get("prohibidas", [])} | {tuple(p) for p in prohibidas_niveles}
    obligatorias = [tuple(p) for p in conocimiento.get("obligatorias", [])]
    if not prohibidas and not obligatorias:
        return
    variables = resultado.variables
    indice = {v: k for k, v in enumerate(variables)}
    validas = max(resultado.corridas_validas, 1)
    dirigidas = np.asarray(resultado.dirigidas)
    sin_orientar = np.asarray(resultado.sin_orientar)

    def con_sentido(origen: str, destino: str, justificacion: str) -> AristaAgregada:
        i, j = indice[origen], indice[destino]
        ij, ji, u = int(dirigidas[i, j]), int(dirigidas[j, i]), int(sin_orientar[i, j])
        rho = spearman[i][j]
        return AristaAgregada(
            origen=origen, destino=destino, tipo="manual", frecuencia_total=round((ij + ji + u) / validas, 4),
            frecuencia_origen_destino=round(ij / validas, 4), frecuencia_destino_origen=round(ji / validas, 4),
            frecuencia_sin_orientar=round(u / validas, 4), spearman=rho, signo=0 if rho is None else int(np.sign(rho)),
            justificacion=justificacion,
        )

    for clave, arista in list(aristas.items()):
        a, b = arista.origen, arista.destino
        ab, ba = (a, b) in prohibidas, (b, a) in prohibidas
        if ab and ba:
            del aristas[clave]
            advertencias.append(f"La arista {a} — {b} se eliminó: el conocimiento previo prohíbe los dos sentidos.")
        elif ab:
            if arista.tipo == "manual" and arista.justificacion:
                advertencias.append(f"La orientación manual {a} → {b} contradice el conocimiento previo: se invirtió.")
            aristas[clave] = con_sentido(b, a, f"Conocimiento previo: {a} → {b} está prohibida.")
        elif ba and arista.tipo == "sin_orientar":
            aristas[clave] = con_sentido(a, b, f"Conocimiento previo: {b} → {a} está prohibida.")
    for a, b in obligatorias:
        clave = frozenset((a, b))
        actual = aristas.get(clave)
        if actual is not None and actual.tipo != "sin_orientar" and actual.origen == a:
            continue
        frecuencia = con_sentido(a, b, "").frecuencia_total
        justificacion = "Arista obligatoria (conocimiento previo)."
        if actual is None:
            justificacion += f" PC la encontró en el {100 * frecuencia:.0f} % de las corridas (menos que el umbral)."
        aristas[clave] = con_sentido(a, b, justificacion)


def ciclos_dirigidos(aristas: list[AristaAgregada], maximo: int = 20) -> list[list[str]]:
    """Ciclos simples formados por aristas dirigidas o manuales (como mucho ``maximo``)."""
    import networkx as nx

    grafo = nx.DiGraph()
    grafo.add_edges_from((a.origen, a.destino) for a in aristas if a.tipo != "sin_orientar")
    ciclos = []
    for ciclo in nx.simple_cycles(grafo):
        ciclos.append(list(ciclo))
        if len(ciclos) >= maximo:
            break
    return ciclos


def frecuencia_par(resultado: ResultadoBootstrap, a: str, b: str) -> float:
    """Fracción de corridas válidas con una arista entre ``a`` y ``b`` (cualquier orientación)."""
    if resultado.corridas_validas == 0:
        return 0.0
    i, j = resultado.variables.index(a), resultado.variables.index(b)
    cuenta = resultado.dirigidas[i][j] + resultado.dirigidas[j][i] + resultado.sin_orientar[i][j]
    return round(cuenta / resultado.corridas_validas, 4)
