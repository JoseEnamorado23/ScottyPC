"""Política ``por_ajuste``: orienta las aristas que PC deja sin orientar según el ajuste en train.

Para cada arista sin orientar ``a — b`` del subgrafo del objetivo (en orden alfabético del par, y
recalculando el subgrafo tras cada orientación, porque orientar una arista puede incorporar otras):

1. Se descartan las direcciones que crean un ciclo con las aristas ya dirigidas o que contradicen
   los niveles de la configuración de PC (``a`` en un nivel posterior a ``b`` prohíbe ``a → b``).
2. Si quedan las dos, se compara el **BIC** del modelo estructural local con cada dirección:
   ``BIC(b | padres(b) ∪ {a}) + BIC(a | padres(a))`` frente a ``BIC(a | padres(a) ∪ {b}) + BIC(b | padres(b))``,
   y se elige la de menor BIC.

Por qué el BIC: el puntaje es descomponible por nodo (solo cambian las familias de ``a`` y ``b``), es el
criterio estándar de la búsqueda por puntaje (GES) y penaliza los parámetros. Las dos direcciones
añaden un solo coeficiente, así que aquí equivale a comparar la log-verosimilitud; el BIC deja el
criterio bien definido si una familia tiene más parámetros que la otra.

Familias (aproximan el modelo estructural sin ajustar los GAM, para que sea rápido y determinista):
una variable con dos valores es **logística**; las demás, **lineal gaussiana**. Todas las
comparaciones de una arista usan las mismas filas de train (las completas en las columnas
involucradas), para que los BIC sean comparables.

Empates: en un modelo lineal gaussiano, dos grafos Markov-equivalentes tienen exactamente el mismo
puntaje, así que el empate es esperable (p. ej. dos variables continuas sin otros padres). Si la
diferencia es menor que ``TOLERANCIA_EMPATE`` se desempata, en este orden, por la frecuencia de cada
dirección en el bootstrap y, si también empata, por orden alfabético; y la decisión queda como
advertencia: los datos no distinguen la dirección.

Una arista orientada así que queda en un camino de una variable modificable al objetivo también es
advertencia: de ella depende el efecto que el prescriptor atribuye a una intervención. Una arista entre dos
inmutables nunca es advertencia (ninguna variable accionable llega a ellas).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

from pcapp_nucleo.causal.subgrafo import subgrafo_objetivo

TOLERANCIA_EMPATE = 1e-6  # diferencia de BIC relativa a max(1, |BIC|)


class ErrorOrientacion(ValueError):
    """Una arista no se puede orientar sin crear un ciclo ni contradecir los niveles."""


@dataclass(frozen=True)
class OrientacionPorAjuste:
    origen: str
    destino: str
    bic_elegida: float | None
    bic_alternativa: float | None
    diferencia_bic: float | None  # alternativa − elegida (≥ 0); None si una dirección era imposible
    motivo: str
    empate: bool
    en_camino_modificable: bool
    filas: int
    entre_inmutables: bool = False  # las dos son inmutables: no está en un camino accionable → objetivo

    @property
    def advertencia(self) -> bool:
        return (self.empate or self.en_camino_modificable) and not self.entre_inmutables

    def a_orientacion_manual(self) -> dict[str, Any]:
        return {"origen": self.origen, "destino": self.destino, "justificacion": "Orientada automáticamente (por_ajuste): " + self.motivo}


# --- Puntaje -----------------------------------------------------------------------------------------


def _bic_nodo(y: np.ndarray, X: np.ndarray) -> float:
    """BIC de ``y`` dado ``X`` (sin intercepto en X): logística si ``y`` tiene dos valores, si no lineal gaussiana."""
    n = len(y)
    valores = np.unique(y)
    if len(valores) == 2:
        from sklearn.linear_model import LogisticRegression

        binaria = (y == valores[1]).astype(float)
        if X.shape[1] == 0:
            p = np.full(n, binaria.mean())
        else:
            modelo = LogisticRegression(C=1e6, max_iter=2000, solver="lbfgs")
            modelo.fit(X, binaria)
            p = modelo.predict_proba(X)[:, 1]
        p = np.clip(p, 1e-12, 1 - 1e-12)
        log_verosimilitud = float(np.sum(binaria * np.log(p) + (1 - binaria) * np.log(1 - p)))
        parametros = X.shape[1] + 1
    else:
        diseno = np.column_stack([np.ones(n), X])
        coeficientes, *_ = np.linalg.lstsq(diseno, y, rcond=None)
        residuos = y - diseno @ coeficientes
        varianza = max(float(np.mean(residuos ** 2)), 1e-12)
        log_verosimilitud = -0.5 * n * (math.log(2 * math.pi * varianza) + 1)
        parametros = X.shape[1] + 2
    return -2 * log_verosimilitud + parametros * math.log(n)


def _bic_familia(datos: pd.DataFrame, nodo: str, padres: list[str]) -> float:
    return _bic_nodo(datos[nodo].to_numpy(dtype=float), datos[sorted(padres)].to_numpy(dtype=float))


# --- Orientación ------------------------------------------------------------------------------------


def _frecuencias(arista: dict[str, Any], origen: str) -> float:
    if arista["origen"] == origen:
        return float(arista.get("frecuencia_origen_destino") or 0.0)
    return float(arista.get("frecuencia_destino_origen") or 0.0)


def orientar_por_ajuste(
    contenido: dict[str, Any], train: pd.DataFrame, objetivo: str, modificables: list[str],
) -> list[OrientacionPorAjuste]:
    """Orientaciones para todas las aristas sin orientar del subgrafo del objetivo (ver el módulo).

    ``contenido`` es un ``resultado.json``; no se modifica. El resultado se aplica con ``reagregar``.

    Raises:
        ErrorOrientacion: si una arista no admite ninguna dirección.
    """
    from pcapp_nucleo.pc_bootstrap import prohibiciones_por_niveles
    from pcapp_nucleo.pc_config import configuracion_desde_diccionario

    prohibidas = set(prohibiciones_por_niveles(configuracion_desde_diccionario(contenido["configuracion"])))
    conocimiento = contenido.get("conocimiento") or {}
    prohibidas_conocimiento = {tuple(p) for p in conocimiento.get("prohibidas", [])} - prohibidas
    aristas = [dict(a) for a in contenido["aristas"]]
    por_par = {frozenset((a["origen"], a["destino"])): a for a in aristas}
    variables = list(contenido["variables"])
    decididas: list[OrientacionPorAjuste] = []
    while True:
        sub = subgrafo_objetivo(variables, aristas, objetivo)
        pendientes = sorted(tuple(sorted(par)) for par in sub.sin_orientar)
        if not pendientes:
            break
        a, b = pendientes[0]
        arista = por_par[frozenset((a, b))]
        dirigido = nx.DiGraph()
        dirigido.add_nodes_from(variables)
        dirigido.add_edges_from((x["origen"], x["destino"]) for x in aristas if x["tipo"] != "sin_orientar")

        def imposible(origen: str, destino: str) -> str | None:
            if (origen, destino) in prohibidas:
                return f"{origen} → {destino} contradice los niveles de la configuración de PC"
            if (origen, destino) in prohibidas_conocimiento:
                return f"{origen} → {destino} está prohibida por el conocimiento previo"
            if nx.has_path(dirigido, destino, origen):
                return f"{origen} → {destino} crearía un ciclo"
            return None

        motivos = {(a, b): imposible(a, b), (b, a): imposible(b, a)}
        posibles = [d for d, m in motivos.items() if m is None]
        if not posibles:
            raise ErrorOrientacion(
                f"La arista {a} — {b} no se puede orientar automáticamente: {motivos[(a, b)]} y {motivos[(b, a)]}. "
                "Oriéntela a mano o revise los niveles."
            )
        padres = {v: sorted(dirigido.predecessors(v)) for v in (a, b)}
        columnas = sorted({a, b, *padres[a], *padres[b]})
        filas = train[columnas].dropna()
        if len(posibles) == 1:
            origen, destino = posibles[0]
            descartada = (destino, origen)
            elegida = OrientacionPorAjuste(
                origen, destino, None, None, None, f"la dirección contraria es imposible ({motivos[descartada]}).",
                False, False, len(filas),
            )
        else:
            bic = {
                (a, b): _bic_familia(filas, b, padres[b] + [a]) + _bic_familia(filas, a, padres[a]),
                (b, a): _bic_familia(filas, a, padres[a] + [b]) + _bic_familia(filas, b, padres[b]),
            }
            diferencia = bic[(b, a)] - bic[(a, b)]
            empate = abs(diferencia) <= TOLERANCIA_EMPATE * max(1.0, abs(bic[(a, b)]))
            if empate:
                fa, fb = _frecuencias(arista, a), _frecuencias(arista, b)
                origen, destino = (a, b) if fa >= fb else (b, a)  # a < b: con frecuencias iguales gana el orden alfabético
                criterio = (
                    f"frecuencia en el bootstrap ({max(fa, fb):.2f} frente a {min(fa, fb):.2f})" if fa != fb
                    else "orden alfabético"
                )
                motivo = (
                    f"empate de BIC ({bic[(a, b)]:.3f} en ambas direcciones): los datos no distinguen la dirección; "
                    f"se desempató por {criterio}."
                )
            else:
                origen, destino = (a, b) if diferencia > 0 else (b, a)
                motivo = (
                    f"BIC {bic[(origen, destino)]:.3f} frente a {bic[(destino, origen)]:.3f} con la dirección contraria "
                    f"(diferencia {abs(diferencia):.3f}, {len(filas)} filas de train)."
                )
            elegida = OrientacionPorAjuste(
                origen, destino, bic[(origen, destino)], bic[(destino, origen)], abs(diferencia), motivo, empate, False,
                len(filas),
            )
        arista.update(origen=elegida.origen, destino=elegida.destino, tipo="dirigida")
        decididas.append(elegida)

    # Advertencia si la arista queda en un camino modificable → objetivo (con todas las orientaciones puestas).
    final = nx.DiGraph()
    final.add_nodes_from(variables)
    final.add_edges_from((x["origen"], x["destino"]) for x in aristas if x["tipo"] != "sin_orientar")
    llegan = nx.ancestors(final, objetivo) | {objetivo} if objetivo in final else {objetivo}
    inmutables = {p[1] for r in conocimiento.get("reglas", []) if r.get("regla") == "inmutable" for p in r["aristas"]}
    salida = []
    for o in decididas:
        alcanzado = {m for m in modificables if m in final and (m == o.origen or nx.has_path(final, m, o.origen))}
        en_camino = bool(alcanzado) and o.destino in llegan
        entre = o.origen in inmutables and o.destino in inmutables
        salida.append(OrientacionPorAjuste(**{**o.__dict__, "en_camino_modificable": en_camino and not entre,
                                              "entre_inmutables": entre}))
    return salida
