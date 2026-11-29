"""Problema de prescripción de un caso: acciones, restricciones y función objetivo.

Escala normalizada: una acción continua se mueve en d = (x − x₀) / rango de train (unidades
preparadas), así que el costo por unidad es comparable entre variables. Las acciones discretas
(binarias, ordinales con pocos niveles y categorías one-hot como grupo) eligen uno de sus
estados permitidos; cambiar de estado cuesta su costo.

    pérdida = max(0, brecha)² + μ · (Σ costo_i · |d_i| + Σ costo_j · [estado_j ≠ actual_j])

con brecha = deseado − p (subir) o p − deseado (bajar), dividida por el rango del objetivo si es
continuo. p sale de la propagación completa por el grafo con la abducción del caso.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace
from collections.abc import Callable
from typing import Any

import numpy as np
from scipy.special import expit

from pcapp_nucleo.causal.contrafactuales import Abduccion, Caso, abducir
from pcapp_nucleo.causal.modelo import BINARIA, OBJETIVO, RAIZ, ModeloCausal
from pcapp_nucleo.causal.unidades import CATEGORICA, NUMERICA, ORDINAL, ErrorUnidades
from pcapp_nucleo.prescripcion.configuracion import (
    AMBAS, BAJAR, MAXIMO_NIVELES_DISCRETOS, SUBIR, ConfiguracionAccion, ConfiguracionPrescripcion, _igual,
    columnas_de, migrar_limites, variables_prescriptivas,
)

MAXIMO_COMBINACIONES = 16
LIMITE, CAMBIO_MAXIMO, DIRECCION = "limite", "cambio_maximo", "direccion"


class EvaluadorCaso:
    """Propagación vectorizada: evalúa muchas combinaciones de acciones en una sola llamada.

    ``fijadas``: columna → (valores (m,), máscara (m,)); donde la máscara es falsa la columna no
    se interviene. Con ``suave`` las intermedias binarias usan σ((η + U)/τ) en vez de
    1[η + U > 0] (para que el gradiente no sea cero); el resultado final se evalúa siempre exacto.
    """

    def __init__(
        self, modelo: ModeloCausal, abduccion: Abduccion, tau: float, acciones: list[str] | None = None
    ) -> None:
        self.modelo, self.abduccion, self.tau = modelo, abduccion, tau
        self.evaluaciones = 0
        # Solo cambian las columnas intervenibles y sus descendientes; el resto conserva su
        # valor factual (no hace falta recalcular sus mecanismos).
        self.afectables = set(modelo.variables) if acciones is None else _descendientes(modelo, acciones)

    def _factual(self, v: str, m: int, suave: bool) -> np.ndarray:
        # Una variable que no puede cambiar conserva su valor exacto también en la versión suave:
        # el suavizado solo hace falta donde pasa el efecto de una acción.
        return np.broadcast_to(self.abduccion.antes[v], (m, self.abduccion.muestras))

    def valores(
        self, fijadas: dict[str, tuple[np.ndarray, np.ndarray]], m: int, suave: bool = False
    ) -> dict[str, np.ndarray]:
        modelo, abd = self.modelo, self.abduccion
        S = abd.muestras
        valores: dict[str, np.ndarray] = {}
        for v in modelo.variables:
            rol = modelo.info_variables[v]["rol"]
            factual = None if v in self.afectables else self._factual(v, m, suave)
            if rol == RAIZ:
                actual = np.broadcast_to(abd.antes[v], (m, S))
            elif factual is not None:
                actual = factual
            else:
                X = np.column_stack([valores[p].reshape(-1) for p in modelo.padres[v]])
                mecanismo = modelo.mecanismos[v]
                if rol == OBJETIVO:
                    actual = mecanismo.media(X).reshape(m, S)
                else:
                    eta = mecanismo.eta(X).reshape(m, S) + abd.residuos[v]
                    if modelo.tipo(v) == BINARIA:
                        actual = expit(eta / self.tau) if suave else (eta > 0).astype(float)
                    else:
                        actual = eta
            if v in fijadas:
                fijos, mascara = fijadas[v]
                actual = np.where(mascara[:, None], fijos[:, None], actual)
            valores[v] = actual
        self.evaluaciones += m
        return valores

    def objetivo(self, fijadas, m: int, suave: bool = False) -> np.ndarray:
        return self.valores(fijadas, m, suave)[self.modelo.objetivo].mean(axis=1)


def _descendientes(modelo: ModeloCausal, columnas: list[str]) -> set[str]:
    """Columnas y todo lo que depende de ellas dentro del subgrafo."""
    afectables = set(columnas)
    for v in modelo.variables:  # orden topológico
        if any(p in afectables for p in modelo.padres[v]):
            afectables.add(v)
    return afectables


@dataclass
class AccionContinua:
    nombre: str
    columna: str
    x0: float
    escala: float
    lo: float
    hi: float
    costo: float
    motivo_lo: str | None = None
    motivo_hi: str | None = None
    # Rejilla de valores permitidos k·paso en unidades originales (en las ordinales, en código);
    # ``None`` = continua libre. ``a_original`` y ``a_preparada`` convierten entre la escala
    # preparada y la rejilla (inversas entre sí).
    paso: float | None = None
    a_original: Callable[[float], float] | None = None
    a_preparada: Callable[[float], float] | None = None


@dataclass
class AccionDiscreta:
    nombre: str
    columnas: list[str]
    estados: list[dict[str, float]]
    etiquetas: list[Any]
    actual: int
    costo: float
    excluidos: list[dict[str, float]] = field(default_factory=list)  # estados no permitidos


def _preparado(modelo: ModeloCausal, columna: str, valor: float, respaldo: float) -> float:
    try:
        return modelo.unidades.a_preparada(columna, valor)
    except ErrorUnidades:
        return respaldo


def _accion_ordinal(
    modelo: ModeloCausal, nombre: str, x0: float, escala: float, a: ConfiguracionAccion,
    bajos: list[tuple[float, str]], altos: list[tuple[float, str]],
) -> AccionContinua:
    """Acción continua de una ordinal con muchos niveles; ``bajos`` y ``altos`` ya están en códigos."""
    u = modelo.unidades
    bajo = max(bajos, key=lambda b: b[0])
    alto = min(altos, key=lambda b: b[0])
    lo = (u.a_preparada_numerica(nombre, bajo[0]) - x0) / escala
    hi = (u.a_preparada_numerica(nombre, alto[0]) - x0) / escala
    if lo > hi:  # restricciones incompatibles: la variable no puede cambiar
        lo = hi = 0.0
    paso = float(a.paso) if a.paso is not None else None
    return AccionContinua(
        nombre, nombre, x0, escala, lo, hi, a.costo, bajo[1], alto[1], paso,
        lambda xp: u.a_original_numerico(nombre, xp), lambda xo: u.a_preparada_numerica(nombre, xo),
    )


def _accion_continua(
    modelo: ModeloCausal, nombre: str, x0: float, a: ConfiguracionAccion
) -> AccionContinua:
    info = modelo.info_variables[nombre]
    escala = max(info["maximo"] - info["minimo"], 1e-12)
    u = modelo.unidades
    x0o = u.a_original_numerico(nombre, x0)
    bajos, altos = [], []
    if u.control(nombre) == ORDINAL:
        # Límites, cambio máximo y dirección están en valores originales; aquí se pasan (una sola vez)
        # a los códigos de los niveles permitidos, que son los extremos de la acción.
        codigos = [c for _, c in u.niveles_ordinal(nombre)]
        limites = u.niveles_permitidos(nombre, a.minimo, a.maximo)
        bajos.append((min(limites) if limites else max(codigos) + 1.0, LIMITE))
        altos.append((max(limites) if limites else min(codigos) - 1.0, LIMITE))
        if a.cambio_maximo is not None:
            cercanos = u.niveles_permitidos(nombre, centro=x0o, radio=a.cambio_maximo)
            if cercanos:
                bajos.append((min(cercanos), CAMBIO_MAXIMO))
                altos.append((max(cercanos), CAMBIO_MAXIMO))
        if a.direccion in (SUBIR, BAJAR):
            hacia = u.niveles_permitidos(nombre, centro=x0o, sentido=a.direccion)
            if hacia:
                bajos.append((min(hacia), DIRECCION))
                altos.append((max(hacia), DIRECCION))
        return _accion_ordinal(modelo, nombre, x0, escala, a, bajos, altos)
    if a.minimo is not None:
        bajos.append((a.minimo, LIMITE))
    if a.maximo is not None:
        altos.append((a.maximo, LIMITE))
    if a.cambio_maximo is not None:
        bajos.append((x0o - a.cambio_maximo, CAMBIO_MAXIMO))
        altos.append((x0o + a.cambio_maximo, CAMBIO_MAXIMO))
    if a.direccion == SUBIR:
        bajos.append((x0o, DIRECCION))
    elif a.direccion == BAJAR:
        altos.append((x0o, DIRECCION))
    bajo = max(bajos, key=lambda b: b[0]) if bajos else (None, None)
    alto = min(altos, key=lambda b: b[0]) if altos else (None, None)
    lo = (_preparado(modelo, nombre, bajo[0], x0) - x0) / escala if bajo[0] is not None else -10.0
    hi = (_preparado(modelo, nombre, alto[0], x0) - x0) / escala if alto[0] is not None else 10.0
    if lo > hi:  # restricciones incompatibles: la variable no puede cambiar
        lo = hi = 0.0
    paso = float(a.paso) if a.paso is not None else None
    return AccionContinua(
        nombre, nombre, x0, escala, lo, hi, a.costo, bajo[1], alto[1], paso,
        lambda xp: u.a_original_numerico(nombre, xp), lambda xo: u.a_preparada_numerica(nombre, xo),
    )


def _codigo_preparado(modelo: ModeloCausal, columna: str, etiqueta: Any) -> float:
    return modelo.unidades.a_preparada(columna, etiqueta)


def _accion_discreta(
    modelo: ModeloCausal, nombre: str, caso_valores: dict[str, float], a: ConfiguracionAccion
) -> AccionDiscreta | None:
    u = modelo.unidades
    permitidos = a.estados_permitidos
    if nombre in u.grupos:
        columnas = columnas_de(modelo, nombre)
        grupo = u.grupos[nombre]
        actual_valores = {c: caso_valores.get(c, 0.0) for c in columnas}
        todos = [(cat, {c: x for c, x in u.dummies_de_categoria(nombre, cat).items() if c in columnas}) for cat in grupo.categorias]
    else:
        columnas = [nombre]
        x0 = caso_valores[nombre]
        etiquetas = u.describir(nombre).categorias or [0, 1]
        todos = [(e, {nombre: _codigo_preparado(modelo, nombre, e)}) for e in etiquetas]
        actual_valores = {nombre: x0}
        codigos = {i: u.codigo(nombre, e) for i, (e, _) in enumerate(todos)}
        codigo_actual = u.a_original_numerico(nombre, x0)
        if u.control(nombre) == ORDINAL:
            # límites, cambio máximo y dirección en valores originales (ver Unidades.niveles_permitidos)
            valor = {i: u.valor_de_codigo(nombre, codigos[i]) for i in codigos}
            valor_actual = u.valor_de_codigo(nombre, codigo_actual)
            tol = lambda x: 1e-9 * max(1.0, abs(x))  # noqa: E731
            if a.cambio_maximo is not None:
                todos = [t for i, t in enumerate(todos) if abs(valor[i] - valor_actual) <= a.cambio_maximo + tol(valor[i])]
                valor = {i: u.valor_de_codigo(nombre, u.codigo(nombre, e)) for i, (e, _) in enumerate(todos)}
            if a.direccion == SUBIR:
                todos = [t for i, t in enumerate(todos) if valor[i] >= valor_actual - tol(valor[i])]
            elif a.direccion == BAJAR:
                todos = [t for i, t in enumerate(todos) if valor[i] <= valor_actual + tol(valor[i])]
            valor = {i: u.valor_de_codigo(nombre, u.codigo(nombre, e)) for i, (e, _) in enumerate(todos)}
            if a.minimo is not None or a.maximo is not None:
                todos = [
                    t for i, t in enumerate(todos)
                    if (a.minimo is None or valor[i] >= a.minimo - tol(valor[i]))
                    and (a.maximo is None or valor[i] <= a.maximo + tol(valor[i]))
                ] or todos
        elif a.direccion == SUBIR:
            codigos = {i: u.codigo(nombre, e) for i, (e, _) in enumerate(todos)}
            todos = [t for i, t in enumerate(todos) if codigos[i] >= codigo_actual - 1e-9]
        elif a.direccion == BAJAR:
            codigos = {i: u.codigo(nombre, e) for i, (e, _) in enumerate(todos)}
            todos = [t for i, t in enumerate(todos) if codigos[i] <= codigo_actual + 1e-9]
    actual = next((i for i, (_, vals) in enumerate(todos) if all(abs(vals[c] - actual_valores[c]) < 1e-9 for c in columnas)), None)
    estados = [vals for _, vals in todos]
    etiquetas = [e for e, _ in todos]
    if actual is None:  # el valor actual no está entre los estados (p. ej. fuera de los límites)
        estados.insert(0, dict(actual_valores))
        etiquetas.insert(0, None)
        actual = 0
    excluidos = []
    if permitidos is not None:
        conservar = [i for i, e in enumerate(etiquetas) if i == actual or any(_igual(e, p) for p in permitidos)]
        excluidos = [estados[i] for i in range(len(estados)) if i not in conservar]
        estados = [estados[i] for i in conservar]
        etiquetas = [etiquetas[i] for i in conservar]
        actual = conservar.index(actual)
    if len(estados) < 2:
        return None
    return AccionDiscreta(nombre, columnas, estados, etiquetas, actual, a.costo, excluidos)


def es_discreta(modelo: ModeloCausal, nombre: str) -> bool:
    u = modelo.unidades
    if nombre in u.grupos:
        return True
    control = u.control(nombre)
    if control == CATEGORICA:
        return True
    if control == ORDINAL:
        return len(u.mapeo(nombre) or []) <= MAXIMO_NIVELES_DISCRETOS
    return modelo.tipo(nombre) == BINARIA


class ProblemaPrescripcion:
    def __init__(
        self, modelo: ModeloCausal, caso: Caso, configuracion: ConfiguracionPrescripcion, mu: float,
        abduccion: Abduccion | None = None,
    ) -> None:
        configuracion, _ = migrar_limites(modelo, configuracion)  # límites de ordinales en valores originales
        self.modelo, self.caso, self.configuracion, self.mu = modelo, caso, configuracion, float(mu)
        self.abduccion = abduccion or abducir(modelo, caso)
        valores_caso = {c: float(np.mean(self.abduccion.antes[c])) for c in modelo.variables if c != modelo.objetivo}
        self.continuas: list[AccionContinua] = []
        self.discretas: list[AccionDiscreta] = []
        for nombre in variables_prescriptivas(modelo, configuracion.modificables).prescriptivas:
            accion = configuracion.acciones.get(nombre) or ConfiguracionAccion(nombre)
            if not accion.permitida:
                continue
            if es_discreta(modelo, nombre):
                discreta = _accion_discreta(modelo, nombre, valores_caso, accion)
                if discreta is not None:
                    self.discretas.append(discreta)
            else:
                self.continuas.append(_accion_continua(modelo, nombre, valores_caso[nombre], accion))
        columnas_acciones = [a.columna for a in self.continuas] + [c for a in self.discretas for c in a.columnas]
        self.evaluador = EvaluadorCaso(modelo, self.abduccion, configuracion.tau_suavizado, columnas_acciones)
        self.lo =np.array([a.lo for a in self.continuas])
        self.hi = np.array([a.hi for a in self.continuas])
        self.costos = np.array([a.costo for a in self.continuas])
        self.actual = tuple(a.actual for a in self.discretas)
        objetivo = configuracion.objetivo
        self.direccion = objetivo.direccion  # explícita (la elige el usuario), sin heurística
        # Binario: p es la probabilidad de la clase de interés (clase_positiva).
        self.clase_positiva = int(objetivo.clase_positiva) if modelo.binario else 1
        self.v07 = configuracion.v07
        if modelo.binario:
            self.deseado, self.escala_objetivo = float(objetivo.valor), 1.0
        else:
            info = modelo.info_variables[modelo.objetivo]
            self.deseado = modelo.unidades.a_preparada(modelo.objetivo, objetivo.valor)
            self.escala_objetivo = max(info["maximo"] - info["minimo"], 1e-12)
        # Meta pedida (la de la configuración) y meta efectiva (la que se optimiza). Son iguales salvo con las reglas
        # v0.7 y un margen de seguridad δ > 0: entonces efectiva = min(pedida + δ, techo) (o max(pedida − δ, piso)).
        self.deseado_pedido = self.deseado
        # Con la meta por defecto no hay δ: ya incluye un margen respecto del umbral (``margen_aplicado``).
        from pcapp_nucleo.prescripcion.configuracion import margen_aplicado

        self.margen = margen_aplicado(modelo, configuracion)
        if self.margen > 0:
            self.deseado = meta_efectiva(modelo, self.deseado, self.direccion, self.margen)
        self.tolerancia_exito = TOLERANCIA_EXITO if self.v07 else TOLERANCIA_EXITO_V06

    # --- Espacio de acciones -----------------------------------------------------------------

    @property
    def k(self) -> int:
        return len(self.continuas)

    def combinaciones(self) -> list[tuple[int, ...]] | None:
        """Todas las combinaciones de estados discretos, o ``None`` si son más de 16."""
        total = math.prod(len(a.estados) for a in self.discretas) if self.discretas else 1
        if total > MAXIMO_COMBINACIONES:
            return None
        return list(itertools.product(*[range(len(a.estados)) for a in self.discretas]))

    def proyectar(self, D: np.ndarray) -> np.ndarray:
        return np.clip(D, self.lo, self.hi)

    def con_mu(self, mu: float) -> ProblemaPrescripcion:
        copia = object.__new__(type(self))
        copia.__dict__.update(self.__dict__)
        copia.mu = float(mu)
        return copia

    def con_meta_pedida(self) -> ProblemaPrescripcion:
        """El mismo problema optimizando la meta pedida (la caída cuando la efectiva no se alcanza)."""
        copia = self.con_mu(self.mu)
        copia.deseado = self.deseado_pedido
        return copia

    @property
    def con_margen(self) -> bool:
        """La meta efectiva es distinta de la pedida."""
        return abs(self.deseado - self.deseado_pedido) > 1e-15

    # --- Evaluación --------------------------------------------------------------------------

    def fijadas(self, D: np.ndarray, estados: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        m = D.shape[0]
        fijadas: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for i, a in enumerate(self.continuas):
            fijadas[a.columna] = (a.x0 + D[:, i] * a.escala, D[:, i] != 0)
        for j, a in enumerate(self.discretas):
            cambia = estados[:, j] != a.actual
            for c in a.columnas:
                valores = np.array([a.estados[e][c] for e in estados[:, j]]) if m else np.zeros(0)
                fijadas[c] = (valores, cambia)
        return fijadas

    def matrices(self, D: Any, estados: Any) -> tuple[np.ndarray, np.ndarray]:
        """Acciones como matrices (m, k) y (m, discretas), aunque alguna dimensión sea 0."""
        if isinstance(estados, np.ndarray) and estados.ndim == 2:
            m = estados.shape[0]
        elif isinstance(D, np.ndarray) and D.ndim == 2:
            m = D.shape[0]
        else:
            m = len(estados)  # listas de filas (una por candidato)
        return (
            np.asarray(D, dtype=float).reshape(m, self.k),
            np.asarray(estados, dtype=int).reshape(m, len(self.discretas)),
        )

    def a_clase(self, p1: np.ndarray) -> np.ndarray:
        """Probabilidad de la clase 1 (la del modelo) → probabilidad de la clase de interés."""
        return p1 if self.clase_positiva == 1 else 1.0 - p1

    def p(self, D: np.ndarray, estados: np.ndarray, suave: bool = False) -> np.ndarray:
        D, estados = self.matrices(D, estados)
        return self.a_clase(self.evaluador.objetivo(self.fijadas(D, estados), D.shape[0], suave))

    def brecha(self, p: np.ndarray) -> np.ndarray:
        diferencia = (self.deseado - p) if self.direccion == SUBIR else (p - self.deseado)
        return diferencia / self.escala_objetivo

    def penalizacion(self, D: np.ndarray, estados: np.ndarray) -> np.ndarray:
        continua = np.abs(D) @ self.costos if self.k else np.zeros(D.shape[0])
        discreta = sum(
            (estados[:, j] != a.actual) * a.costo for j, a in enumerate(self.discretas)
        ) if self.discretas else 0.0
        return self.mu * (continua + discreta)

    def parte_suave(self, p: np.ndarray) -> np.ndarray:
        """Término de la brecha de la pérdida.

        v0.6: max(0, brecha)². Su gradiente (2·brecha·∂p/∂d) se anula cerca del umbral y el umbral proximal
        μ·costo deja la acción en cero: los casos cercanos a la meta no recibían ninguna acción con μ > 0.
        v0.7: max(0, brecha + tolerancia), lineal: el gradiente es ∂p/∂d aunque falte muy poco, y una acción se
        usa si su efecto por unidad de costo supera μ (μ es el precio máximo de la mejora)."""
        brecha = self.brecha(p)
        if self.v07:
            return np.maximum(0.0, brecha + self.tolerancia_exito)
        return np.maximum(0.0, brecha) ** 2

    def perdida(self, D: np.ndarray, estados: np.ndarray, suave: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """(pérdida, p) de cada fila."""
        D, estados = self.matrices(D, estados)
        p = self.p(D, estados, suave)
        return self.parte_suave(p) + self.penalizacion(D, estados), p

    def alcanzado(self, p: float) -> bool:
        """Alcanza la meta que se optimiza (la efectiva). v0.7: la supera por la tolerancia de éxito."""
        return float(self.brecha(np.array([p]))[0]) <= -self.tolerancia_exito if self.v07 else (
            float(self.brecha(np.array([p]))[0]) <= TOLERANCIA_EXITO_V06
        )

    def alcanza_pedida(self, p: float) -> bool:
        """Alcanza la meta pedida (con la misma tolerancia)."""
        diferencia = (self.deseado_pedido - p) if self.direccion == SUBIR else (p - self.deseado_pedido)
        brecha = diferencia / self.escala_objetivo
        return brecha <= -self.tolerancia_exito if self.v07 else brecha <= TOLERANCIA_EXITO_V06


# Éxito con margen numérico (reglas v0.7): la predicción debe superar la meta por 1e-4 (en probabilidad, o en
# fracción del rango de un objetivo continuo). Es 100 veces más que la diferencia entre plataformas que admite el
# golden en `despues` (≈ 1e-6 por la amplificación de 1 ULP) y 100 veces menos que una centésima de probabilidad:
# ninguna solución cuenta como éxito por estar justo en la frontera. v0.6: brecha ≤ 1e-12 (en la frontera).
TOLERANCIA_EXITO = 1e-4
TOLERANCIA_EXITO_V06 = 1e-12


def meta_efectiva(modelo: ModeloCausal, deseado: float, direccion: str, margen: float) -> float:
    """Meta efectiva en unidades preparadas: la pedida desplazada por δ hacia la mejora, sin pasar del techo
    (0,99 en probabilidad; percentil 99 de train en un objetivo continuo) ni del piso (0,01; percentil 1). Si la
    meta pedida ya está más allá del techo, la efectiva es la pedida."""
    from pcapp_nucleo.prescripcion.configuracion import TECHO_PROBABILIDAD

    if modelo.binario:
        techo, piso, desplazamiento = TECHO_PROBABILIDAD, 1.0 - TECHO_PROBABILIDAD, margen
    else:
        info = modelo.info_variables[modelo.objetivo]
        techo = info.get("percentil_99", info["maximo"])
        piso = info.get("percentil_01", info["minimo"])
        desplazamiento = margen * (info["maximo"] - info["minimo"])
    if direccion == SUBIR:
        return max(deseado, min(deseado + desplazamiento, techo))
    return min(deseado, max(deseado - desplazamiento, piso))
