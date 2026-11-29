"""Configuración de la prescripción (serializable) y variables prescriptivas.

Una variable es **prescriptiva** si es a la vez ancestro del objetivo en el modelo causal y
modificable según la lista de la prescripción (que empieza con las modificables de la
configuración de PC). Las dummies one-hot se tratan como su categoría (grupo).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from typing import Any

import numpy as np

from pcapp_nucleo.causal.modelo import ModeloCausal
from pcapp_nucleo.causal.unidades import CATEGORICA, GRUPO, NUMERICA, ORDINAL
from pcapp_nucleo.pc_config import ProblemaConfiguracion
from pcapp_nucleo.niveles import MAXIMO_NIVELES_DISCRETOS  # noqa: F401  (se reexporta)

SUBIR, BAJAR, AMBAS = "subir", "bajar", "ambas"
DIRECCIONES_OBJETIVO = (SUBIR, BAJAR)
CLASES_POSITIVAS = (0, 1)
DIRECCIONES_ACCION = (SUBIR, BAJAR, AMBAS)
GRADIENTE, GENETICO = "gradiente_proximal", "genetico"
OPTIMIZADORES = (GRADIENTE, GENETICO)
AUTOMATICO = "automatico"
REJILLA_MU = tuple(float(v) for v in np.round(np.logspace(-3, -1, 9), 6))
MARGEN_OBJETIVO = 0.1
FRACCION_CAMBIO_MAXIMO = 0.25

# --- Reglas de la prescripción ------------------------------------------------------------------
# «v0.6»: el comportamiento de los artefactos de formato 1 a 3 y de las configuraciones guardadas antes de la
# v0.7 (sin el campo ``reglas``): se conserva exactamente. «v0.7»: las reglas del modo automático (fase 4),
# solo en configuraciones nuevas (``configuracion_por_defecto``) y en el formato 4 del artefacto.
REGLAS_V06, REGLAS_V07 = "v0.6", "v0.7"
REGLAS = (REGLAS_V06, REGLAS_V07)
# Margen de seguridad δ por defecto (PROVISIONAL hasta que lo confirme el asesor): la meta efectiva es
# min(meta pedida + δ, techo). Contra la verdad, con un confusor latente (v0.7 fase 4, ``docs/diagnostico_v07.md``):
# permanencia con meta 0,80, éxito verdadero 37,8 % con δ = 0 y 48,3 % con δ = 0,10; banco B, 6,2 % y 30,5 %. Con
# δ = 0,15 ya no mejora y casi la mitad de los casos cae a la meta pedida.
# Solo se aplica a una meta fijada explícitamente: la meta por defecto (umbral ± MARGEN_OBJETIVO) ya incluye un
# margen respecto del umbral de decisión (``margen_aplicado``).
MARGEN_SEGURIDAD = 0.10
# Techo de la meta efectiva en un objetivo binario (el mismo recorte que ``objetivo_por_defecto``).
TECHO_PROBABILIDAD = 0.99
# Rejilla inicial de μ de las reglas v0.7 (se amplía sola si el μ elegido queda en un borde; ver calibracion).
# Con la pérdida lineal, μ es el «precio» máximo de un punto de probabilidad por unidad de cambio normalizada:
# del orden de la pendiente ∂p/∂d, entre 10⁻³ y 1.
REJILLA_MU_V07 = tuple(float(v) for v in np.round(np.logspace(-3, 0, 10), 6))


@dataclass(frozen=True)
class ObjetivoDeseado:
    """``valor``: probabilidad de ``clase_positiva`` (objetivo binario) o valor en unidades originales.

    La dirección y la clase de interés las decide el usuario; ``objetivo_por_defecto`` solo
    las sugiere. ``clase_positiva`` (0 o 1) solo se usa con objetivo binario.
    """

    direccion: str
    valor: float
    clase_positiva: int = 1


@dataclass(frozen=True)
class ConfiguracionAccion:
    """Restricciones de una variable prescriptiva (unidades originales).

    ``estados_permitidos`` (binarias, ordinales discretas y categorías): valores a los que se
    permite pasar; ``None`` = todos. La dirección solo se aplica a las numéricas, ordinales y
    binarias (subir = pasar a un valor mayor). ``paso``: ver el campo.

    En las ordinales, ``minimo``, ``maximo`` y ``cambio_maximo`` están en valores originales: la
    etiqueta del nivel si todas son números (créditos 14, 15, …) o su posición 0, 1, … si no lo son.
    """

    variable: str
    permitida: bool = True
    direccion: str = AMBAS
    minimo: float | None = None
    maximo: float | None = None
    cambio_maximo: float | None = None
    costo: float = 1.0
    estados_permitidos: list[Any] | None = None
    # Resolución de las acciones continuas (y de las ordinales con más de MAXIMO_NIVELES_DISCRETOS
    # niveles), en unidades originales; en las ordinales, en niveles (1 = el nivel siguiente). La
    # prescripción solo propone valores en la rejilla k·paso. ``None`` = continua libre.
    paso: float | None = None


@dataclass(frozen=True)
class Supuestos:
    """Declaración que el usuario confirma para cada variable prescriptiva."""

    modificable_por_decision: bool = False
    medida_antes_del_resultado: bool = False
    no_define_el_objetivo: bool = False
    confirmado_en: str | None = None

    @property
    def confirmados(self) -> bool:
        return (
            self.modificable_por_decision and self.medida_antes_del_resultado and self.no_define_el_objetivo
            and bool(self.confirmado_en)
        )


@dataclass(frozen=True)
class ConfiguracionPrescripcion:
    modificables: list[str]
    objetivo: ObjetivoDeseado
    acciones: dict[str, ConfiguracionAccion]
    supuestos: dict[str, Supuestos] = field(default_factory=dict)
    mu: Any = AUTOMATICO
    optimizador: str = GRADIENTE
    rejilla_mu: list[float] = field(default_factory=lambda: list(REJILLA_MU))
    exito_calibracion: float = 0.95
    arranques_aleatorios: int = 4
    iteraciones_maximas: int = 300
    tolerancia: float = 1e-8
    tau_suavizado: float = 0.25
    poblacion: int = 40
    generaciones: int = 60
    alfa_blx: float = 0.5
    probabilidad_mutacion: float = 0.2
    elite: int = 2
    # En qué unidades están los límites de las ordinales. Las configuraciones guardadas antes de
    # existir este campo los tienen en códigos («codigo»); ``migrar_limites`` los pasa a valores
    # originales sin cambiar su significado.
    unidades_limites: str = "original"
    # Reglas con las que se prescribe (ver REGLAS_V06 / REGLAS_V07). Una configuración sin el campo es «v0.6».
    reglas: str = REGLAS_V06
    # δ: margen de seguridad sobre la meta pedida (solo con las reglas v0.7). En un objetivo binario, en
    # probabilidad; en uno continuo, como fracción del rango de train del objetivo.
    margen_seguridad: float = 0.0

    @property
    def v07(self) -> bool:
        return self.reglas == REGLAS_V07


@dataclass(frozen=True)
class VariablesPrescriptivas:
    prescriptivas: list[str]
    sin_camino: list[str]
    desconocidas: list[str]


def nombre_control(modelo: ModeloCausal, variable: str) -> str:
    """Nombre del control de una columna (la categoría si es una dummy one-hot)."""
    return modelo.unidades.grupo_de.get(variable, variable)


def variables_prescriptivas(modelo: ModeloCausal, modificables: list[str]) -> VariablesPrescriptivas:
    ancestros = {nombre_control(modelo, v) for v in modelo.ancestros}
    conocidas = {nombre_control(modelo, v) for v in [*modelo.variables, *modelo.fuera, *modelo.descendientes_objetivo]}
    prescriptivas, sin_camino, desconocidas = [], [], []
    for variable in dict.fromkeys(nombre_control(modelo, m) for m in modificables):
        if variable == modelo.objetivo:
            sin_camino.append(variable)
        elif variable in ancestros:
            prescriptivas.append(variable)
        elif variable in conocidas or variable in modelo.unidades.grupos:
            sin_camino.append(variable)
        else:
            desconocidas.append(variable)
    orden = {nombre_control(modelo, v): i for i, v in enumerate(modelo.variables)}
    return VariablesPrescriptivas(sorted(prescriptivas, key=lambda v: orden.get(v, 0)), sin_camino, desconocidas)


def columnas_de(modelo: ModeloCausal, variable: str) -> list[str]:
    """Columnas del modelo que controla una variable prescriptiva."""
    if variable in modelo.unidades.grupos:
        return [c for c in modelo.unidades.grupos[variable].columnas if c in modelo.info_variables]
    return [variable]


def rango_original(modelo: ModeloCausal, variable: str) -> tuple[float, float] | None:
    """Rango de train en unidades originales (numéricas y ordinales; en estas, el valor original de
    su primer y último nivel)."""
    if variable not in modelo.info_variables or modelo.unidades.control(variable) not in (NUMERICA, ORDINAL):
        return None
    info = modelo.info_variables[variable]
    if modelo.unidades.control(variable) == ORDINAL:
        valores = [v for v, _ in modelo.unidades.niveles_ordinal(variable)]
        return (min(valores), max(valores)) if valores else None
    return (
        modelo.unidades.a_original_numerico(variable, info["minimo"]),
        modelo.unidades.a_original_numerico(variable, info["maximo"]),
    )


def accion_por_defecto(modelo: ModeloCausal, variable: str, reglas: str = REGLAS_V06) -> ConfiguracionAccion:
    rango = rango_original(modelo, variable)
    if rango is None:
        return ConfiguracionAccion(variable)
    bajo, alto = rango
    paso = paso_por_defecto(modelo, variable)
    cambio = FRACCION_CAMBIO_MAXIMO * (alto - bajo)
    if reglas == REGLAS_V07:
        cambio = max(cambio, salto_minimo(modelo, variable, paso))
    return ConfiguracionAccion(variable, minimo=bajo, maximo=alto, cambio_maximo=round(cambio, 10), paso=paso)


def _valores_ordinal(modelo: ModeloCausal, variable: str) -> list[float]:
    """Valores originales de los niveles de una ordinal, en orden de nivel."""
    return [v for v, _ in sorted(modelo.unidades.niveles_ordinal(variable), key=lambda n: n[1])]


def salto_minimo(modelo: ModeloCausal, variable: str, paso: float | None) -> float:
    """Cambio que garantiza al menos un paso desde cualquier valor (reglas v0.7).

    Ordinal: el mayor salto entre dos niveles consecutivos (con niveles equiespaciados, un nivel). Numérica con
    ``paso``: un paso. Continua libre: 0 (no hay rejilla que la congele). Con el 25 % del rango esto da, en
    pasos, ``max(1, piso(0,25 · (niveles − 1)))``: el mismo 25 % de siempre donde cabe un paso entero y uno solo
    donde antes no cabía ninguno (Asistencia 0–3: 0,75 → 1; Preparación 0–2: 0,5 → 1)."""
    if modelo.unidades.control(variable) == ORDINAL:
        valores = _valores_ordinal(modelo, variable)
        saltos = [abs(b - a) for a, b in zip(valores, valores[1:])]
        return max(saltos) if saltos else 0.0
    return float(paso) if paso else 0.0


def variables_congeladas(modelo: ModeloCausal, c: ConfiguracionPrescripcion) -> dict[str, str]:
    """Variables prescriptivas permitidas que no se pueden mover desde ningún valor: variable → motivo en lenguaje
    claro. Una variable congelada nunca aparece en las recomendaciones; con las reglas v0.7 el valor por defecto no
    congela ninguna (ver ``salto_minimo``), así que solo pasa con límites puestos a mano."""
    salida: dict[str, str] = {}
    for v in variables_prescriptivas(modelo, c.modificables).prescriptivas:
        a = c.acciones.get(v)
        if a is None or not a.permitida:
            continue
        control = modelo.unidades.control(v) if v not in modelo.unidades.grupos else GRUPO
        if a.minimo is not None and a.maximo is not None and a.maximo - a.minimo <= 1e-12 and control in (NUMERICA, ORDINAL):
            salida[v] = f"el mínimo y el máximo son iguales ({a.minimo:g}): no hay a dónde moverla"
            continue
        if a.cambio_maximo is None:
            continue
        if control == ORDINAL:
            valores = _valores_ordinal(modelo, v)
            saltos = [abs(y - x) for x, y in zip(valores, valores[1:])]
            if saltos and a.cambio_maximo < min(saltos) - 1e-9:
                salida[v] = (
                    f"el cambio máximo ({a.cambio_maximo:g}) es menor que la distancia entre dos niveles "
                    f"({min(saltos):g}): no puede pasar a ningún otro nivel"
                )
        elif control == NUMERICA and a.paso and a.cambio_maximo < a.paso - 1e-9:
            salida[v] = f"el cambio máximo ({a.cambio_maximo:g}) es menor que un paso ({a.paso:g}): no puede cambiar"
    return salida


def paso_por_defecto(modelo: ModeloCausal, variable: str) -> float | None:
    """1 si la variable solo toma enteros en train; un nivel (1) en las ordinales; ``None`` (continua
    libre) en otro caso."""
    control = modelo.unidades.control(variable)
    if control == ORDINAL:
        return 1.0
    if control == NUMERICA and modelo.info_variables.get(variable, {}).get("entero"):
        return 1.0
    return None


def objetivo_por_defecto(modelo: ModeloCausal) -> ObjetivoDeseado:
    """Valor inicial SUGERIDO (el usuario lo confirma o lo cambia; nada lo fuerza).

    Binario: la clase de interés es la 1; la dirección sugerida es bajar su probabilidad si es
    la minoritaria (suele ser el evento adverso) y subirla si no, con el umbral de decisión ± 0,1.
    La distribución de clases no dice qué es deseable (p. ej. «aprobado» minoritario se quiere
    subir), por eso es solo una sugerencia."""
    if modelo.binario:
        # La mediana de un objetivo 0/1 es 0 si la clase 1 es la minoritaria.
        minoritaria = modelo.info_variables[modelo.objetivo]["mediana"] < 0.5
        direccion = BAJAR if minoritaria else SUBIR
        umbral = modelo.umbral_decision if modelo.umbral_decision is not None else 0.5
        valor = umbral - MARGEN_OBJETIVO if direccion == BAJAR else umbral + MARGEN_OBJETIVO
        return ObjetivoDeseado(direccion, float(np.clip(round(valor, 6), 0.01, 0.99)))
    info = modelo.info_variables[modelo.objetivo]
    mediana = modelo.unidades.a_original_numerico(modelo.objetivo, info["mediana"])
    rango = modelo.unidades.a_original_numerico(modelo.objetivo, info["maximo"]) - modelo.unidades.a_original_numerico(
        modelo.objetivo, info["minimo"]
    )
    return ObjetivoDeseado(SUBIR, float(mediana + MARGEN_OBJETIVO * rango))


def es_meta_por_defecto(modelo: ModeloCausal, objetivo: ObjetivoDeseado) -> bool:
    """La meta es la de ``objetivo_por_defecto`` (misma dirección, clase y valor, a 1e-9 relativo): umbral ± 0,1 en
    un objetivo binario, mediana + 0,1·rango en uno continuo. Una meta escrita a mano con exactamente ese valor
    cuenta como la de por defecto."""
    defecto = objetivo_por_defecto(modelo)
    return (
        objetivo.direccion == defecto.direccion
        and (not modelo.binario or int(objetivo.clase_positiva) == int(defecto.clase_positiva))
        and abs(float(objetivo.valor) - defecto.valor) <= 1e-9 * max(1.0, abs(defecto.valor))
    )


def margen_aplicado(modelo: ModeloCausal, configuracion: ConfiguracionPrescripcion) -> float:
    """δ que de verdad se aplica: el de la configuración (reglas v0.7), salvo con la meta por defecto, que ya incluye
    un margen respecto del umbral (entonces 0)."""
    if not configuracion.v07 or configuracion.margen_seguridad <= 0:
        return 0.0
    return 0.0 if es_meta_por_defecto(modelo, configuracion.objetivo) else float(configuracion.margen_seguridad)


def configuracion_por_defecto(
    modelo: ModeloCausal, modificables: list[str], reglas: str = REGLAS_V07,
) -> ConfiguracionPrescripcion:
    """Configuración nueva, con las reglas vigentes (v0.7). ``reglas = REGLAS_V06`` da la de antes de la v0.7."""
    variables = variables_prescriptivas(modelo, modificables)
    extra: dict[str, Any] = {}
    if reglas == REGLAS_V07:
        extra = {"reglas": REGLAS_V07, "margen_seguridad": MARGEN_SEGURIDAD, "rejilla_mu": list(REJILLA_MU_V07)}
    return ConfiguracionPrescripcion(
        modificables=list(modificables),
        objetivo=objetivo_por_defecto(modelo),
        acciones={v: accion_por_defecto(modelo, v, reglas) for v in variables.prescriptivas},
        supuestos={v: Supuestos() for v in variables.prescriptivas},
        **extra,
    )


def usa_reglas_anteriores(configuracion: ConfiguracionPrescripcion) -> bool:
    """La configuración se guardó antes de la v0.7 (o con sus reglas): la app muestra un aviso discreto."""
    return not configuracion.v07


def actualizar_reglas(modelo: ModeloCausal, configuracion: ConfiguracionPrescripcion) -> ConfiguracionPrescripcion:
    """Pasa una configuración guardada con las reglas anteriores a las v0.7 sin perder lo que fijó una persona:
    conserva el objetivo, las modificables, los supuestos, μ si es manual, el optimizador y cada acción, salvo el
    cambio máximo que era exactamente el valor por defecto anterior (25 % del rango), que pasa al nuevo (al menos
    un paso). Si μ era automático, usa la rejilla nueva; el margen de seguridad toma su valor por defecto."""
    configuracion, _ = migrar_limites(modelo, configuracion)
    if configuracion.v07:
        return configuracion
    acciones = {}
    for v, a in configuracion.acciones.items():
        vieja = accion_por_defecto(modelo, v, REGLAS_V06)
        nueva = accion_por_defecto(modelo, v, REGLAS_V07)
        if a.cambio_maximo is not None and vieja.cambio_maximo is not None and abs(a.cambio_maximo - vieja.cambio_maximo) <= 1e-9:
            a = replace(a, cambio_maximo=nueva.cambio_maximo)
        acciones[v] = a
    cambios: dict[str, Any] = {"reglas": REGLAS_V07, "margen_seguridad": MARGEN_SEGURIDAD, "acciones": acciones}
    if configuracion.mu == AUTOMATICO and list(configuracion.rejilla_mu) == list(REJILLA_MU):
        cambios["rejilla_mu"] = list(REJILLA_MU_V07)
    return replace(configuracion, **cambios)


def completar(modelo: ModeloCausal, configuracion: ConfiguracionPrescripcion) -> ConfiguracionPrescripcion:
    """Añade acciones y supuestos por defecto a las prescriptivas que no los tengan (p. ej. al
    cambiar la lista de modificables) y quita los de variables que ya no lo son. También pasa a
    valores originales los límites de las ordinales de una configuración antigua."""
    configuracion, _ = migrar_limites(modelo, configuracion)
    prescriptivas = variables_prescriptivas(modelo, configuracion.modificables).prescriptivas
    acciones = {
        v: configuracion.acciones.get(v) or accion_por_defecto(modelo, v, configuracion.reglas) for v in prescriptivas
    }
    supuestos = {v: configuracion.supuestos.get(v) or Supuestos() for v in prescriptivas}
    return replace(configuracion, acciones=acciones, supuestos=supuestos)


def confirmar_supuestos(configuracion: ConfiguracionPrescripcion, variables: list[str]) -> ConfiguracionPrescripcion:
    """Marca como confirmada la declaración de ``variables`` con la fecha actual."""
    fecha = datetime.now().isoformat(timespec="seconds")
    supuestos = dict(configuracion.supuestos)
    for v in variables:
        supuestos[v] = Supuestos(True, True, True, fecha)
    return replace(configuracion, supuestos=supuestos)


# --- Límites de las ordinales: de códigos a valores originales ---------------------------------

LIMITES_CODIGO, LIMITES_ORIGINAL = "codigo", "original"


@dataclass(frozen=True)
class AvisoMigracion:
    """Resultado de pasar los límites de una ordinal a valores originales."""

    variable: str
    mensaje: str
    distinta: bool  # True si la configuración migrada no equivale exactamente a la anterior


def migrar_limites(
    modelo: ModeloCausal, configuracion: ConfiguracionPrescripcion
) -> tuple[ConfiguracionPrescripcion, list[AvisoMigracion]]:
    """Pasa de códigos a valores originales los límites de las ordinales de una configuración guardada
    antes de que se escribieran en valores originales, conservando su significado: los mismos niveles
    permitidos, el mismo cambio máximo en niveles y la misma dirección. Avisa de lo que haya
    cambiado (``distinta``) y de lo que solo se reexpresó. Sin efecto si ya está en valores originales."""
    if configuracion.unidades_limites == LIMITES_ORIGINAL:
        return configuracion, []
    u = modelo.unidades
    acciones, avisos = dict(configuracion.acciones), []
    for variable, accion in configuracion.acciones.items():
        if u.control(variable) != ORDINAL:
            continue
        nueva, aviso = _migrar_accion(u, accion)
        acciones[variable] = nueva
        if aviso is not None:
            avisos.append(aviso)
    return replace(configuracion, acciones=acciones, unidades_limites=LIMITES_ORIGINAL), avisos


def _migrar_accion(u, accion: ConfiguracionAccion) -> tuple[ConfiguracionAccion, AvisoMigracion | None]:
    variable = accion.variable
    niveles = u.niveles_ordinal(variable)
    if not niveles or all(abs(v - c) < 1e-12 for v, c in niveles):
        return accion, None  # valor original = código: nada que traducir
    valores = [v for v, _ in niveles]
    ascendente = all(b > a for a, b in zip(valores, valores[1:]))
    descendente = all(b < a for a, b in zip(valores, valores[1:]))
    tol = 1e-9
    permitidos = [
        (v, c) for v, c in niveles
        if (accion.minimo is None or c >= accion.minimo - tol) and (accion.maximo is None or c <= accion.maximo + tol)
    ]
    cambios, distinta = [], False
    minimo, maximo = accion.minimo, accion.maximo
    if (accion.minimo is not None or accion.maximo is not None) and not permitidos:
        distinta = True
        cambios.append("ningún nivel cumplía el mínimo y el máximo; se dejan sin cambios")
    elif permitidos and (minimo is not None or maximo is not None):
        v_bajo, v_alto = min(v for v, _ in permitidos), max(v for v, _ in permitidos)
        if ascendente or descendente:
            minimo = v_bajo if (accion.minimo if ascendente else accion.maximo) is not None else None
            maximo = v_alto if (accion.maximo if ascendente else accion.minimo) is not None else None
        else:  # etiquetas sin orden monótono: se acota al rango de los niveles permitidos
            minimo, maximo = v_bajo, v_alto
            dentro = [c for v, c in niveles if v_bajo - 1e-9 <= v <= v_alto + 1e-9]
            if sorted(dentro) != sorted(c for _, c in permitidos):
                distinta = True
                cambios.append(
                    "las etiquetas no crecen con el orden de los niveles y el rango no reproduce exactamente los niveles permitidos"
                )
        cambios.append(f"límites {_texto_rango(accion.minimo, accion.maximo)} (niveles) → {_texto_rango(minimo, maximo)}")
    cambio = accion.cambio_maximo
    if cambio is not None:
        saltos = [abs(b - a) for a, b in zip(valores, valores[1:])]
        tipico = float(np.median(saltos)) if saltos else 1.0
        cambio = round(cambio * tipico, 10)
        if saltos and max(saltos) - min(saltos) > 1e-9 * max(1.0, max(saltos)):
            distinta = True
            cambios.append(
                f"los niveles no están igualmente espaciados: cambio máximo {accion.cambio_maximo:g} niveles → {cambio:g} "
                "(según el salto típico entre niveles); puede permitir otros niveles que antes"
            )
        else:
            cambios.append(f"cambio máximo {accion.cambio_maximo:g} niveles → {cambio:g}")
    direccion = accion.direccion
    if descendente and direccion in (SUBIR, BAJAR):  # subir era «a un código mayor» = a un valor menor
        direccion = BAJAR if direccion == SUBIR else SUBIR
        cambios.append(f"dirección '{accion.direccion}' → '{direccion}' (el orden de los niveles baja en valor)")
    if not cambios:
        return accion, None
    nueva = replace(accion, minimo=minimo, maximo=maximo, cambio_maximo=cambio, direccion=direccion)
    prefijo = "Revise: " if distinta else "Pasado a valores originales: "
    return nueva, AvisoMigracion(variable, prefijo + "; ".join(cambios) + ".", distinta)


def _texto_rango(minimo: float | None, maximo: float | None) -> str:
    bajo = "" if minimo is None else f"{minimo:g}"
    alto = "" if maximo is None else f"{maximo:g}"
    return f"[{bajo}, {alto}]"


# --- Serialización y validación ---------------------------------------------------------------


class ErrorConfiguracionPrescripcion(ValueError):
    def __init__(self, problemas: list[ProblemaConfiguracion]) -> None:
        super().__init__("; ".join(p.mensaje for p in problemas))
        self.problemas = problemas


def _construir(clase, datos: Any, campo: str, problemas: list[ProblemaConfiguracion]):
    if not isinstance(datos, dict):
        problemas.append(ProblemaConfiguracion(campo, "Debe ser un objeto."))
        return None
    nombres = {f.name for f in fields(clase)}
    desconocidos = sorted(set(datos) - nombres)
    if desconocidos:
        problemas.append(ProblemaConfiguracion(f"{campo}.{desconocidos[0]}" if campo else desconocidos[0], "Campo desconocido."))
        return None
    try:
        return clase(**datos)
    except TypeError as error:
        problemas.append(ProblemaConfiguracion(campo, f"Datos incompletos: {error}."))
        return None


def configuracion_desde_diccionario(datos: dict[str, Any]) -> ConfiguracionPrescripcion:
    """Raises: ErrorConfiguracionPrescripcion con todos los problemas de forma."""
    problemas: list[ProblemaConfiguracion] = []
    datos = dict(datos or {})
    objetivo = _construir(ObjetivoDeseado, datos.get("objetivo"), "objetivo", problemas)
    acciones = {
        v: _construir(ConfiguracionAccion, {"variable": v, **(a or {})}, f"acciones.{v}", problemas)
        for v, a in (datos.get("acciones") or {}).items()
    }
    supuestos = {
        v: _construir(Supuestos, s or {}, f"supuestos.{v}", problemas) for v, s in (datos.get("supuestos") or {}).items()
    }
    resto = {k: v for k, v in datos.items() if k not in ("objetivo", "acciones", "supuestos")}
    resto.setdefault("unidades_limites", LIMITES_CODIGO)  # las configuraciones antiguas no traen el campo
    resto.setdefault("reglas", REGLAS_V06)  # ni las reglas: se prescribe como antes de la v0.7
    if problemas:
        raise ErrorConfiguracionPrescripcion(problemas)
    configuracion = _construir(
        ConfiguracionPrescripcion,
        {**resto, "objetivo": objetivo, "acciones": acciones, "supuestos": supuestos}, "", problemas,
    )
    if problemas:
        raise ErrorConfiguracionPrescripcion(problemas)
    return configuracion


def problemas_configuracion(modelo: ModeloCausal, c: ConfiguracionPrescripcion) -> list[ProblemaConfiguracion]:
    """Errores de contenido (cada uno con su campo)."""
    problemas: list[ProblemaConfiguracion] = []
    if c.objetivo.direccion not in DIRECCIONES_OBJETIVO:
        problemas.append(ProblemaConfiguracion("objetivo.direccion", "Debe ser 'subir' o 'bajar'."))
    if modelo.binario and c.objetivo.clase_positiva not in CLASES_POSITIVAS:
        problemas.append(ProblemaConfiguracion("objetivo.clase_positiva", "Debe ser 0 o 1."))
    if modelo.binario and not 0 < c.objetivo.valor < 1:
        problemas.append(ProblemaConfiguracion("objetivo.valor", "La probabilidad deseada debe estar entre 0 y 1."))
    if c.unidades_limites not in (LIMITES_CODIGO, LIMITES_ORIGINAL):
        problemas.append(ProblemaConfiguracion("unidades_limites", "Debe ser 'codigo' u 'original'."))
    if c.optimizador not in OPTIMIZADORES:
        problemas.append(ProblemaConfiguracion("optimizador", "Debe ser 'gradiente_proximal' o 'genetico'."))
    if c.mu != AUTOMATICO and (not isinstance(c.mu, (int, float)) or isinstance(c.mu, bool) or c.mu < 0):
        problemas.append(ProblemaConfiguracion("mu", "μ debe ser 'automatico' o un número mayor o igual que 0."))
    if not c.rejilla_mu or any(m <= 0 for m in c.rejilla_mu):
        problemas.append(ProblemaConfiguracion("rejilla_mu", "La rejilla de μ necesita valores positivos."))
    if not 0 < c.exito_calibracion <= 1:
        problemas.append(ProblemaConfiguracion("exito_calibracion", "Debe estar entre 0 y 1."))
    if c.reglas not in REGLAS:
        problemas.append(ProblemaConfiguracion("reglas", "Debe ser 'v0.6' o 'v0.7'."))
    if isinstance(c.margen_seguridad, bool) or not isinstance(c.margen_seguridad, (int, float)) or not 0 <= c.margen_seguridad < 1:
        problemas.append(ProblemaConfiguracion("margen_seguridad", "El margen de seguridad debe estar entre 0 y 1."))
    elif c.margen_seguridad > 0 and not c.v07:
        problemas.append(ProblemaConfiguracion("margen_seguridad", "El margen de seguridad solo existe con las reglas 'v0.7'."))
    prescriptivas = set(variables_prescriptivas(modelo, c.modificables).prescriptivas)
    for v, a in c.acciones.items():
        campo = f"acciones.{v}"
        if v not in prescriptivas:
            problemas.append(ProblemaConfiguracion(campo, f"'{v}' no es una variable prescriptiva."))
            continue
        if a.direccion not in DIRECCIONES_ACCION:
            problemas.append(ProblemaConfiguracion(f"{campo}.direccion", "Debe ser 'subir', 'bajar' o 'ambas'."))
        if a.costo is None or a.costo <= 0:
            problemas.append(ProblemaConfiguracion(f"{campo}.costo", "El costo debe ser mayor que 0."))
        if a.minimo is not None and a.maximo is not None and a.minimo > a.maximo:
            problemas.append(ProblemaConfiguracion(f"{campo}.minimo", "El mínimo es mayor que el máximo."))
        if a.cambio_maximo is not None and a.cambio_maximo <= 0:
            problemas.append(ProblemaConfiguracion(f"{campo}.cambio_maximo", "El cambio máximo debe ser mayor que 0."))
        if a.paso is not None and (isinstance(a.paso, bool) or not isinstance(a.paso, (int, float)) or not a.paso > 0):
            problemas.append(ProblemaConfiguracion(f"{campo}.paso", "El paso debe ser un número mayor que 0 (o vacío para una variable continua)."))
        control = modelo.unidades.control(modelo.unidades.grupos[v].columnas[0]) if v in modelo.unidades.grupos else modelo.unidades.control(v)
        if control == ORDINAL and c.unidades_limites == LIMITES_ORIGINAL and (a.minimo is not None or a.maximo is not None):
            if not modelo.unidades.niveles_permitidos(v, a.minimo, a.maximo):
                niveles = [x for x, _ in modelo.unidades.niveles_ordinal(v)]
                problemas.append(ProblemaConfiguracion(
                    f"{campo}.minimo",
                    f"Ningún nivel está entre el mínimo y el máximo; los valores de '{v}' van de {min(niveles):g} a {max(niveles):g}.",
                ))
        if a.estados_permitidos is not None and control in (CATEGORICA, GRUPO, ORDINAL):
            validos = _estados_validos(modelo, v)
            malos = [e for e in a.estados_permitidos if not any(_igual(e, x) for x in validos)]
            if malos:
                problemas.append(ProblemaConfiguracion(
                    f"{campo}.estados_permitidos", f"Valores no válidos: {', '.join(map(str, malos))}.",
                ))
    return problemas


def _igual(a: Any, b: Any) -> bool:
    from pcapp_nucleo.preparacion import _mismo_valor

    return _mismo_valor(a, b)


def _estados_validos(modelo: ModeloCausal, variable: str) -> list[Any]:
    if variable in modelo.unidades.grupos:
        return list(modelo.unidades.grupos[variable].categorias)
    return list(modelo.unidades.describir(variable).categorias)
