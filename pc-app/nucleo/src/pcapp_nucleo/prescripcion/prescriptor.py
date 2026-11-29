"""Prescripción de un caso: acciones, logro, contribuciones, marcas y explicación.

Si el objetivo no se puede alcanzar con las restricciones, se devuelve la mejor solución posible
(la que más se acerca, sin penalizar el costo), cuánto falta y qué restricciones lo impiden.
Un caso que ya cumple el objetivo no recibe ninguna acción.
"""

from __future__ import annotations

import json
import zlib
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from pcapp_nucleo.causal.configuracion import decimal
from pcapp_nucleo.causal.contrafactuales import (
    AvisoContrafactual, Caso, PasoTraza, ValorContrafactual, contrafactual_preparado,
)
from pcapp_nucleo.causal.modelo import INTERMEDIA, ModeloCausal
from pcapp_nucleo.causal.unidades import ORDINAL
from pcapp_nucleo.prescripcion.configuracion import BAJAR, ConfiguracionPrescripcion, SUBIR, es_meta_por_defecto
from pcapp_nucleo.prescripcion.evidencia import EvidenciaVecinos, IndiceVecinos, evidencia_caso, valores_de_columnas
from pcapp_nucleo.prescripcion.optimizadores import (
    Optimizador, Solucion, crear_optimizador, optimizar_caso, sin_arranques_aleatorios, terminar,
)
from pcapp_nucleo.prescripcion.problema import CAMBIO_MAXIMO, DIRECCION, LIMITE, ProblemaPrescripcion
from pcapp_nucleo.prescripcion.referencia import ModeloReferencia
from pcapp_nucleo.prescripcion.rejilla import comprobar_rejilla

PASO_RELAJACION = 0.05
# Cambio (en la escala normalizada) por debajo del cual fijar una intermedia es «mantenerla».
UMBRAL_MANTENER = 1e-4
ESTADOS_PERMITIDOS = "estados_permitidos"
MENSAJES_RESTRICCION = {
    LIMITE: "está en su límite absoluto",
    CAMBIO_MAXIMO: "está en su cambio máximo",
    DIRECCION: "solo se permite moverla en la otra dirección",
    ESTADOS_PERMITIDOS: "el valor que ayudaría no está entre los permitidos",
}


@dataclass(frozen=True)
class AccionPrescrita:
    variable: str
    tipo: str  # "continua" | "discreta"
    antes: Any
    despues: Any
    antes_numerico: float | None
    despues_numerico: float | None
    cambio: float | None
    contribucion: float
    restriccion_activa: str | None = None
    extrapolacion: bool = False
    # Intervenir una intermedia con un cambio despreciable equivale a mantenerla constante:
    # corta el efecto que le llegaría de las demás acciones.
    mantener: bool = False


@dataclass(frozen=True)
class RestriccionActiva:
    variable: str
    restriccion: str
    mensaje: str


@dataclass(frozen=True)
class ResultadoPrescripcion:
    caso: dict[str, Any]
    objetivo: str
    medida: str
    direccion: str
    clase_positiva: int
    deseado: float
    antes: float
    despues: float
    alcanzado: bool
    ya_cumple: bool
    falta: float
    acciones: list[AccionPrescrita]
    sin_cambio: list[str]
    restricciones_activas: list[RestriccionActiva]
    extrapolacion: bool
    aproximado: bool
    requiere_revision: bool
    referencia: dict[str, Any]
    explicacion: str
    costo_total: float
    optimizador: str
    mu: float
    segundos: float
    traza: list[PasoTraza] = field(default_factory=list)
    valores: list[ValorContrafactual] = field(default_factory=list)
    avisos: list[AvisoContrafactual] = field(default_factory=list)
    evidencia: EvidenciaVecinos | None = None
    # El objetivo solo se alcanzaría con valores intermedios (fuera de la rejilla de ``paso``).
    solo_con_cambios_intermedios: bool = False
    # Reglas v0.7 (formato 4): meta pedida y efectiva, predicción y si alcanza cada una (ver ``_metas``);
    # ``None`` con las reglas anteriores.
    metas: dict[str, Any] | None = None


def semilla_de_caso(modelo: ModeloCausal, caso: Caso, por_valores: bool = False) -> np.random.SeedSequence:
    """Semilla derivada de la del modelo y del caso (índice de la fila o sus valores).

    Con ``por_valores`` ignora el índice y usa solo los valores del caso: así una fila nueva (cuyo
    índice es su posición en el archivo subido, sin significado) obtiene siempre la misma
    prescripción, venga en la posición que venga."""
    if caso.indice is not None and not por_valores:
        clave = int(caso.indice)
    else:
        texto = json.dumps({k: (None if v != v else round(v, 12)) for k, v in sorted(caso.valores.items())})
        clave = zlib.crc32(texto.encode("utf-8"))
    return np.random.SeedSequence([int(modelo.semilla), clave])


# --- Formato -----------------------------------------------------------------------------------


def numero(valor: float) -> str:
    if valor is None:
        return "—"
    absoluto = abs(valor)
    if 0 < absoluto < 0.01:  # cambios pequeños: dos cifras significativas en vez de «0»
        return decimal(valor, ".2g")
    decimales = 0 if absoluto >= 100 else 1 if absoluto >= 10 else 2
    texto = decimal(valor, f".{decimales}f")
    return texto.rstrip("0").rstrip(",") if "," in texto else texto


def _etiqueta(valor: Any) -> str:
    return numero(valor) if isinstance(valor, (int, float)) and not isinstance(valor, bool) else str(valor)


def _lista(partes: list[str]) -> str:
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]


def _frase_accion(a: AccionPrescrita) -> str:
    if a.mantener:
        return f"Mantener {a.variable} en {_etiqueta(a.antes)} (sin que cambie por las demás acciones)"
    if a.tipo == "continua" and a.cambio is not None:
        verbo = "Aumentar" if a.cambio > 0 else "Reducir"
        signo = "+" if a.cambio > 0 else "−"
        return f"{verbo} {a.variable} de {_etiqueta(a.antes)} a {_etiqueta(a.despues)} ({signo}{numero(abs(a.cambio))})"
    return f"Cambiar {a.variable} de {_etiqueta(a.antes)} a {_etiqueta(a.despues)}"


def explicar(r: ResultadoPrescripcion) -> str:
    cantidad = f"la probabilidad de {r.objetivo}={r.clase_positiva}" if r.medida == "probabilidad" else f"el valor esperado de {r.objetivo}"
    formato = (lambda x: decimal(x, ".2f")) if r.medida == "probabilidad" else numero
    comparador = "≤" if r.direccion == BAJAR else "≥"
    if r.ya_cumple:
        return (
            f"El caso ya cumple el objetivo ({cantidad} es {formato(r.antes)} {comparador} {formato(r.deseado)}): "
            "no se prescribe ningún cambio."
        )
    if not r.acciones:
        texto = f"Ninguna acción permitida mejora {cantidad} ({formato(r.antes)}); el objetivo ({formato(r.deseado)}) no es alcanzable."
    else:
        frases = [_frase_accion(a) for a in r.acciones]
        primera = frases[0]
        resto = [f[0].lower() + f[1:] for f in frases[1:]]
        verbo = "baja" if r.despues < r.antes else "sube"
        texto = f"{_lista([primera, *resto])}. Con esto, {cantidad} {verbo} de {formato(r.antes)} a {formato(r.despues)}."
        if not r.alcanzado:
            texto += f" No alcanza el objetivo ({formato(r.deseado)}): faltan {formato(r.falta)}."
    if r.solo_con_cambios_intermedios:
        texto += (
            " Alcanzable solo con cambios intermedios: con valores sin restricción de paso se alcanzaría, "
            "pero no con los valores permitidos."
        )
    if not r.alcanzado and r.restricciones_activas:
        texto += " Lo impiden: " + "; ".join(f"{x.variable} {x.mensaje}" for x in r.restricciones_activas) + "."
    return texto


# --- Prescripción --------------------------------------------------------------------------------


def _fijadas(problema: ProblemaPrescripcion, s: Solucion) -> tuple[dict[str, float], dict[str, str]]:
    fijadas, nombres = {}, {}
    for i, a in enumerate(problema.continuas):
        if s.d[i] != 0:
            fijadas[a.columna] = a.x0 + s.d[i] * a.escala
            nombres[a.columna] = a.nombre
    for j, a in enumerate(problema.discretas):
        if s.estado[j] != a.actual:
            for c in a.columnas:
                fijadas[c] = a.estados[s.estado[j]][c]
                nombres[c] = a.nombre
    return fijadas, nombres


def _en_rejilla(a, v: ValorContrafactual) -> tuple[Any, float | None, float | None]:
    """Valor propuesto sin el ruido de coma flotante de la conversión: si la acción tiene rejilla,
    el valor exacto k·paso (``comprobar_rejilla`` ya garantizó que está en ella)."""
    if a.paso is None or v.despues_numerico is None or not isinstance(v.despues, (int, float)):
        return v.despues, v.despues_numerico, v.cambio
    exacto = float(round(round(v.despues_numerico / a.paso) * a.paso, 10))
    cambio = None if v.antes_numerico is None else exacto - v.antes_numerico
    es_etiqueta = abs(float(v.despues) - v.despues_numerico) > 1e-6 * max(1.0, abs(v.despues_numerico))
    return (v.despues if es_etiqueta else exacto), exacto, cambio  # una ordinal conserva su etiqueta


def _exacta(problema: ProblemaPrescripcion, s: Solucion) -> float:
    return float(problema.p([s.d], [s.estado])[0])


def _logro(problema: ProblemaPrescripcion, p: np.ndarray) -> np.ndarray:
    return p if problema.direccion == SUBIR else -p


def _a_medida(modelo: ModeloCausal, p: float) -> float:
    return p if modelo.binario else modelo.unidades.a_original_numerico(modelo.objetivo, p)


def _restricciones_activas(problema: ProblemaPrescripcion, s: Solucion) -> list[RestriccionActiva]:
    """Restricciones que, relajadas un poco, acercarían el caso al objetivo."""
    base = float(problema.brecha(np.array([_exacta(problema, s)]))[0])
    activas: list[RestriccionActiva] = []
    candidatos, motivos = [], []
    for i, a in enumerate(problema.continuas):
        for lado, tope, motivo in ((1, a.hi, a.motivo_hi), (-1, a.lo, a.motivo_lo)):
            if motivo and abs(s.d[i] - tope) < 1e-9:
                d = s.d.copy()
                d[i] = tope + lado * PASO_RELAJACION
                candidatos.append((d, s.estado, None))
                motivos.append((a.nombre, motivo))
    D, E = problema.matrices([c[0] for c in candidatos], [c[1] for c in candidatos])
    if len(D):
        brechas = problema.brecha(problema.p(D, E))
        for (nombre, motivo), brecha in zip(motivos, brechas):
            if brecha < base - 1e-9:
                activas.append(RestriccionActiva(nombre, motivo, MENSAJES_RESTRICCION[motivo]))
    fijadas_base, _ = _fijadas(problema, s)
    for a in problema.discretas:
        for excluido in a.excluidos:
            fijadas = {**fijadas_base, **excluido}
            valores = {c: (np.array([v]), np.array([True])) for c, v in fijadas.items()}
            p = problema.a_clase(problema.evaluador.objetivo(valores, 1))
            if float(problema.brecha(p)[0]) < base - 1e-9:
                activas.append(RestriccionActiva(a.nombre, ESTADOS_PERMITIDOS, MENSAJES_RESTRICCION[ESTADOS_PERMITIDOS]))
                break
    vistas, unicas = set(), []
    for r in activas:
        if (r.variable, r.restriccion) not in vistas:
            vistas.add((r.variable, r.restriccion))
            unicas.append(r)
    return unicas


def _contribuciones(problema: ProblemaPrescripcion, s: Solucion) -> dict[str, float]:
    """Cuánto baja el logro si se quita solo esa acción (con las demás aplicadas)."""
    filas, nombres = [], []
    for i, a in enumerate(problema.continuas):
        if s.d[i] != 0:
            d = s.d.copy()
            d[i] = 0.0
            filas.append((d, s.estado))
            nombres.append(a.nombre)
    for j, a in enumerate(problema.discretas):
        if s.estado[j] != a.actual:
            estado = list(s.estado)
            estado[j] = a.actual
            filas.append((s.d.copy(), tuple(estado)))
            nombres.append(a.nombre)
    if not filas:
        return {}
    D, E = problema.matrices([f[0] for f in filas], [f[1] for f in filas])
    modelo = problema.modelo
    completo = _a_medida(modelo, _exacta(problema, s))
    sin = [_a_medida(modelo, float(p)) for p in problema.p(D, E)]
    signo = 1.0 if problema.direccion == SUBIR else -1.0
    return {n: signo * (completo - x) for n, x in zip(nombres, sin)}


def _perfil_referencia(
    problema: ProblemaPrescripcion, fila: pd.DataFrame | None, fijadas: dict[str, float], referencia: ModeloReferencia
) -> pd.DataFrame:
    """Todas las variables tras la intervención: el subgrafo propagado y el resto como en el caso."""
    modelo = problema.modelo
    base = fila.copy() if fila is not None else pd.DataFrame([dict(zip(referencia.columnas, referencia.medianas))])
    valores = {c: (np.array([v]), np.array([True])) for c, v in fijadas.items()}
    propagados = problema.evaluador.valores(valores, 1)
    for v in modelo.variables:
        if v != modelo.objetivo:
            base[v] = float(propagados[v].mean())
    return base


def _resolver_meta(
    problema: ProblemaPrescripcion, optimizador: Optimizador, semilla: np.random.SeedSequence
) -> tuple[Solucion, float]:
    """Solución para la meta del problema; si no se alcanza con el costo, la que más se acerca sin penalizarlo."""
    solucion, segundos = optimizar_caso(problema, optimizador, semilla)
    if not problema.alcanzado(_exacta(problema, solucion)):
        # Mejor solución posible: sin penalizar el costo.
        sin_costo = problema.con_mu(0.0)
        alternativa, extra = optimizar_caso(sin_costo, optimizador, semilla, solucion)
        segundos += extra
        if problema.brecha(np.array([_exacta(problema, alternativa)]))[0] < problema.brecha(
            np.array([_exacta(problema, solucion)])
        )[0] - 1e-12:
            solucion = alternativa
    return solucion, segundos


def resolver(
    problema: ProblemaPrescripcion, optimizador: Optimizador, semilla: np.random.SeedSequence
) -> tuple[Solucion, bool, float]:
    """(solución, ya cumple, segundos). Si el objetivo no se alcanza con el costo, devuelve la
    solución que más se acerca sin penalizarlo."""
    solucion, ya_cumple, segundos, _ = resolver_con_meta(problema, optimizador, semilla)
    return solucion, ya_cumple, segundos


# Caída a la meta pedida (v0.7): primero desde la solución de la meta efectiva (pulir o arranque en caliente) y solo si
# no la alcanza, desde cero. ``False``: siempre desde cero (para validar que el éxito no cambia; ver validar_fase4).
CAIDA_EN_CALIENTE = True


def _costo(problema: ProblemaPrescripcion, solucion: Solucion) -> float:
    """Costo de una solución (sin μ)."""
    sin_mu = problema.con_mu(1.0)
    return float(sin_mu.penalizacion(np.atleast_2d(solucion.d), np.atleast_2d(np.asarray(solucion.estado)))[0])


def resolver_con_meta(
    problema: ProblemaPrescripcion, optimizador: Optimizador, semilla: np.random.SeedSequence
) -> tuple[Solucion, bool, float, bool]:
    """Como ``resolver``, y si se cayó a la meta pedida (reglas v0.7 con margen).

    Un caso «ya cumple» si alcanza la meta pedida sin intervenir. Si no, se optimiza la meta efectiva; si no se
    alcanza, se intenta la pedida (la caída queda marcada); si tampoco, la mejor solución posible para la efectiva."""
    ceros = Solucion(np.zeros(problema.k), problema.actual, 0.0, 0.0)
    if problema.alcanza_pedida(_exacta(problema, ceros)):
        return ceros, True, 0.0, False
    solucion, segundos = _resolver_meta(problema, optimizador, semilla)
    if problema.alcanzado(_exacta(problema, solucion)) or not problema.con_margen:
        return solucion, False, segundos, False
    pedida = problema.con_meta_pedida()
    if CAIDA_EN_CALIENTE:
        t = time.perf_counter()
        if pedida.alcanzado(_exacta(pedida, solucion)):
            # La mejor solución para la efectiva ya alcanza la pedida: se pule y se recorta hacia la pedida. Pulir no
            # basta si la solución quedó muy por debajo de la meta (p. ej. la de costo sin penalizar): un descenso en
            # caliente, sin arranques al azar, la devuelve a la frontera. Se queda la más barata que alcanza la pedida.
            pulida = terminar(pedida, solucion)
            caliente, _ = optimizar_caso(pedida, sin_arranques_aleatorios(optimizador), semilla, solucion)
            segundos += time.perf_counter() - t
            candidatas = [s for s in (caliente, pulida) if pedida.alcanzado(_exacta(pedida, s))]
            mejor = min(candidatas, key=lambda s: _costo(pedida, s)) if candidatas else solucion
            return mejor, False, segundos, True
        # Arranque en caliente desde esa solución, sin arranques al azar.
        caliente, extra = optimizar_caso(pedida, sin_arranques_aleatorios(optimizador), semilla, solucion)
        segundos += extra
        if pedida.alcanzado(_exacta(pedida, caliente)):
            return caliente, False, segundos, True
        # Sin reoptimizar desde cero: ``solucion`` ya es la mejor posible para la efectiva (sin penalizar el costo si
        # no la alcanzó), así que si ni ella ni el arranque en caliente alcanzan la pedida, se da por inalcanzable.
        return solucion, False, segundos, False
    # Desde cero (como hasta la v0.7 fase 4; ``CAIDA_EN_CALIENTE = False``, solo para validar).
    alternativa, extra = _resolver_meta(pedida, optimizador, semilla)
    segundos += extra
    if pedida.alcanzado(_exacta(pedida, alternativa)):
        return alternativa, False, segundos, True
    return solucion, False, segundos, False


def fijadas_de(problema: ProblemaPrescripcion, solucion: Solucion) -> dict[str, float]:
    """Columnas preparadas que la solución cambia, con su nuevo valor."""
    return _fijadas(problema, solucion)[0]


def valores_actuales(problema: ProblemaPrescripcion) -> dict[str, float]:
    """Valores preparados del caso antes de intervenir (las variables del modelo)."""
    modelo = problema.modelo
    return valores_de_columnas(problema.abduccion.antes, [v for v in modelo.variables if v != modelo.objetivo])


def prescribir_caso(
    modelo: ModeloCausal,
    caso: Caso,
    configuracion: ConfiguracionPrescripcion,
    mu: float,
    referencia: ModeloReferencia | None = None,
    fila: pd.DataFrame | None = None,
    optimizador: Optimizador | None = None,
    problema: ProblemaPrescripcion | None = None,
    vecinos: IndiceVecinos | None = None,
    semilla_por_valores: bool = False,
) -> ResultadoPrescripcion:
    """Prescripción de ``caso`` con ``mu``. ``fila`` (todas las columnas preparadas del caso)
    permite evaluar el modelo de referencia sobre el perfil propagado; ``vecinos`` (train), la
    evidencia de los casos parecidos. ``semilla_por_valores``: ver ``semilla_de_caso``."""
    return prescribir_con_solucion(
        modelo, caso, configuracion, mu, referencia, fila, optimizador, problema, vecinos, semilla_por_valores
    )[0]


def prescribir_con_solucion(
    modelo: ModeloCausal,
    caso: Caso,
    configuracion: ConfiguracionPrescripcion,
    mu: float,
    referencia: ModeloReferencia | None = None,
    fila: pd.DataFrame | None = None,
    optimizador: Optimizador | None = None,
    problema: ProblemaPrescripcion | None = None,
    vecinos: IndiceVecinos | None = None,
    semilla_por_valores: bool = False,
) -> tuple[ResultadoPrescripcion, Solucion]:
    """Como ``prescribir_caso``, devolviendo también la solución (d y estados) del optimizador."""
    optimizador = optimizador or crear_optimizador(configuracion.optimizador, configuracion)
    problema = problema or ProblemaPrescripcion(modelo, caso, configuracion, mu)
    semilla = semilla_de_caso(modelo, caso, semilla_por_valores)
    p_antes = _exacta(problema, Solucion(np.zeros(problema.k), problema.actual, 0.0, 0.0))
    solucion, ya_cumple, segundos, cae_a_pedida = resolver_con_meta(problema, optimizador, semilla)
    comprobar_rejilla(problema, solucion.d)  # nunca un valor fuera de la rejilla (error interno)
    p_despues = _exacta(problema, solucion)
    # «alcanzado» es siempre la meta PEDIDA (la que ve la persona); la efectiva va aparte (reglas v0.7).
    alcanzado = problema.alcanza_pedida(p_despues)
    alcanza_efectiva = problema.alcanzado(p_despues)
    fijadas, nombres = _fijadas(problema, solucion)
    contrafactual = contrafactual_preparado(modelo, caso, fijadas, nombres, problema.abduccion)
    restricciones = [] if alcanzado or ya_cumple else _restricciones_activas(problema, solucion)
    por_restriccion = {r.variable: r.restriccion for r in restricciones}
    contribuciones = _contribuciones(problema, solucion)

    valores = {v.variable: v for v in contrafactual.valores}
    acciones, sin_cambio = [], []
    for i, a in enumerate(problema.continuas):
        if solucion.d[i] == 0:
            sin_cambio.append(a.nombre)
            continue
        v = valores[a.columna]
        mantener = abs(solucion.d[i]) < UMBRAL_MANTENER and modelo.info_variables[a.columna]["rol"] == INTERMEDIA
        despues, despues_numerico, cambio = _en_rejilla(a, v)
        antes_numerico = v.antes_numerico
        if modelo.unidades.control(a.columna) == ORDINAL and despues_numerico is not None and antes_numerico is not None:
            # valores originales (no códigos): así el cambio es comparable con el cambio máximo configurado
            antes_numerico = modelo.unidades.valor_de_codigo(a.columna, antes_numerico)
            despues_numerico = modelo.unidades.valor_de_codigo(a.columna, despues_numerico)
            cambio = despues_numerico - antes_numerico
        acciones.append(AccionPrescrita(
            a.nombre, "continua", v.antes, despues, antes_numerico, despues_numerico, cambio,
            contribuciones.get(a.nombre, 0.0), por_restriccion.get(a.nombre), v.extrapolacion, mantener,
        ))
    for j, a in enumerate(problema.discretas):
        if solucion.estado[j] == a.actual:
            sin_cambio.append(a.nombre)
            continue
        antes, despues = a.etiquetas[a.actual], a.etiquetas[solucion.estado[j]]
        acciones.append(AccionPrescrita(
            a.nombre, "discreta", antes, despues, None, None, None, contribuciones.get(a.nombre, 0.0),
            por_restriccion.get(a.nombre), False,
        ))
    acciones.sort(key=lambda x: -x.contribucion)
    sin_cambio.extend(sorted(
        n for n in (configuracion.acciones or {}) if not configuracion.acciones[n].permitida and n not in sin_cambio
    ))

    antes_medida, despues_medida = _a_medida(modelo, p_antes), _a_medida(modelo, p_despues)
    deseado = configuracion.objetivo.valor
    falta = 0.0 if alcanzado else abs(deseado - despues_medida)
    requiere_revision, datos_referencia = False, {}
    if referencia is not None:
        perfil = _perfil_referencia(problema, fila, fijadas, referencia)
        p_ref = float(problema.a_clase(referencia.predecir(perfil))[0])
        alcanzado_ref = problema.alcanza_pedida(p_ref)
        requiere_revision = alcanzado_ref != (alcanzado or ya_cumple)
        datos_referencia = {"despues": _a_medida(modelo, p_ref), "alcanzado": alcanzado_ref}
    costo = float(problema.con_mu(1.0).penalizacion(*problema.matrices([solucion.d], [solucion.estado]))[0])
    evidencia = (
        evidencia_caso(vecinos, valores_actuales(problema), fijadas, modelo.objetivo, problema.clase_positiva)
        if vecinos is not None else None
    )
    resultado = ResultadoPrescripcion(
        caso={"origen": caso.origen, "indice": caso.indice},
        objetivo=modelo.objetivo,
        medida="probabilidad" if modelo.binario else "valor",
        direccion=configuracion.objetivo.direccion,
        clase_positiva=problema.clase_positiva,
        deseado=deseado,
        antes=antes_medida,
        despues=despues_medida,
        alcanzado=alcanzado or ya_cumple,
        ya_cumple=ya_cumple,
        falta=falta,
        acciones=acciones,
        sin_cambio=sin_cambio,
        restricciones_activas=restricciones,
        extrapolacion=any(a.extrapolacion for a in acciones) or contrafactual.extrapolacion,
        aproximado=contrafactual.aproximado,
        requiere_revision=requiere_revision,
        referencia=datos_referencia,
        explicacion="",
        costo_total=costo,
        optimizador=optimizador.nombre,
        mu=problema.mu,
        segundos=round(segundos, 4),
        traza=contrafactual.traza,
        valores=contrafactual.valores,
        avisos=contrafactual.avisos,
        evidencia=evidencia,
        solo_con_cambios_intermedios=bool(solucion.solo_relajada and not (alcanzado or ya_cumple)),
        metas=_metas(problema, p_antes, p_despues, alcanzado or ya_cumple, alcanza_efectiva, cae_a_pedida)
        if problema.v07 else None,
    )
    return _con_explicacion(resultado), solucion


def _metas(problema: ProblemaPrescripcion, p_antes: float, p_despues: float, alcanza_pedida: bool,
           alcanza_efectiva: bool, cae_a_pedida: bool) -> dict[str, Any]:
    """Meta pedida y efectiva de una prescripción con las reglas v0.7 (en la medida del objetivo)."""
    modelo = problema.modelo
    return {
        "meta_pedida": problema.configuracion.objetivo.valor,
        "meta_efectiva": _a_medida(modelo, problema.deseado),
        # δ aplicado (0 con la meta por defecto, que ya incluye un margen) y si la meta es la de por defecto.
        "margen_seguridad": problema.margen,
        "meta_por_defecto": es_meta_por_defecto(modelo, problema.configuracion.objetivo),
        "prediccion_antes": _a_medida(modelo, p_antes),
        "prediccion": _a_medida(modelo, p_despues),
        "alcanza_meta_pedida": bool(alcanza_pedida),
        "alcanza_meta_efectiva": bool(alcanza_efectiva),
        # La meta efectiva no se pudo alcanzar y la prescripción se calculó para la pedida.
        "cae_a_meta_pedida": bool(cae_a_pedida),
    }


def _con_explicacion(r: ResultadoPrescripcion) -> ResultadoPrescripcion:
    from dataclasses import replace

    return replace(r, explicacion=explicar(r))
