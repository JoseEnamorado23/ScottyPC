"""Configuración del análisis PC con bootstrap.

``ConfiguracionPC`` es serializable a JSON y se guarda junto a la receta.
Los ``niveles`` expresan el conocimiento mínimo del usuario: nada de un nivel
posterior puede causar algo de un nivel anterior.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any

PRUEBAS_PC = ("fisherz", "mv_fisherz", "chisq", "kci")
MODOS_EJECUCION = ("adaptativo", "secuencial", "paralelo")


class ErrorConfiguracionPC(Exception):
    """Configuración no válida para los datos, con un mensaje para el usuario."""


def _procesos_por_defecto() -> int:
    """Núcleos − 1, limitado por la memoria disponible (``pcapp_nucleo.recursos.calcular_procesos``)."""
    from pcapp_nucleo.recursos import calcular_procesos

    return calcular_procesos().procesos


@dataclass(frozen=True)
class OrientacionManual:
    """Orientación impuesta por el usuario a una arista que PC deja sin orientar."""

    origen: str
    destino: str
    justificacion: str = ""


@dataclass(frozen=True)
class ConfiguracionPC:
    """Parámetros de PC con bootstrap.

    - ``umbral_frecuencia``: fracción mínima de corridas válidas en que debe
      aparecer una arista (en cualquier orientación) para aceptarla.
    - ``procesos``: procesos en paralelo; no cambia el resultado.
    - ``modo_ejecucion``: ``"adaptativo"`` mide la primera corrida y usa
      procesos solo si el tiempo estimado del resto supera
      ``umbral_paralelo_s`` (abrir procesos tiene un costo fijo de varios
      segundos); ``"secuencial"`` y ``"paralelo"`` fuerzan el modo. Ninguno
      cambia el resultado.
    - ``punto_control_cada``: cada cuántas corridas se guarda un punto de
      control (si se indicó un archivo).
    - ``nombres_niveles``: títulos opcionales de los niveles.
    """

    prueba: str = "fisherz"
    alpha: float = 0.05
    corridas_bootstrap: int = 100
    fraccion_submuestra: float = 0.8
    umbral_frecuencia: float = 0.6
    max_k: int | None = None
    semilla: int = 42
    procesos: int = field(default_factory=_procesos_por_defecto)
    niveles: list[list[str]] = field(default_factory=list)
    modificables: list[str] = field(default_factory=list)
    orientaciones_manuales: list[OrientacionManual] = field(default_factory=list)
    punto_control_cada: int = 10
    modo_ejecucion: str = "adaptativo"
    umbral_paralelo_s: float = 30.0
    # Títulos opcionales de los niveles (misma longitud que niveles). Solo presentación:
    # se usan como títulos de las columnas en grafo.png.
    nombres_niveles: list[str] | None = None


def nivel_por_variable(configuracion: ConfiguracionPC) -> dict[str, int]:
    return {v: i for i, nivel in enumerate(configuracion.niveles) for v in nivel}


def configuracion_por_defecto(
    variables: list[str], objetivo: str, prueba: str = "fisherz", max_k: int | None = None
) -> ConfiguracionPC:
    """Todas las variables en un nivel y el objetivo en un nivel posterior."""
    return ConfiguracionPC(
        prueba=prueba,
        max_k=max_k,
        niveles=[[v for v in variables if v != objetivo], [objetivo]],
    )


@dataclass(frozen=True)
class NivelesExpandidos:
    """Niveles escritos con nombres de columnas originales, traducidos a las variables de PC."""

    niveles: list[list[str]]
    expansiones: dict[str, list[str]]  # columna original → sus variables de PC (solo las que cambian de nombre)
    excluidas: list[str]  # columnas originales mencionadas que no entraron al análisis (se ignoran)
    objetivo_agregado: bool  # el objetivo no estaba en ningún nivel y se puso en uno final


def expandir_niveles(
    niveles: list[list[str]], variables: list[str], origenes: dict[str, str], objetivo: str,
    columnas_originales: list[str] | None = None,
) -> NivelesExpandidos:
    """Traduce ``niveles`` escritos con columnas **originales** a las variables de PC: una columna que la preparación
    convirtió en varias (indicadoras de una nominal, indicador de faltante) se reemplaza por todas ellas en el mismo
    nivel. Un nombre que ya es una variable de PC se deja igual (así los niveles de antes siguen valiendo). Si el
    objetivo no aparece, se agrega en un nivel final.

    Raises:
        ErrorConfiguracionPC: si un nombre no es ni variable de PC ni columna del dataset, o si quedan variables sin
            nivel (se nombran por su columna original).
    """
    por_original: dict[str, list[str]] = {}
    for v in variables:
        por_original.setdefault(origenes.get(v, v), []).append(v)
    originales = set(columnas_originales or [])
    salida: list[list[str]] = []
    expansiones: dict[str, list[str]] = {}
    excluidas: list[str] = []
    desconocidas: list[str] = []
    # Una variable de PC escrita tal cual en algún nivel se queda donde se escribió (no la arrastra su original).
    explicitas = {str(n) for nivel in niveles for n in nivel if str(n) in variables}
    for nivel in niveles:
        nuevo: list[str] = []
        for nombre in nivel:
            nombre = str(nombre)
            if nombre in por_original:
                destino = [v for v in por_original[nombre] if v == nombre or v not in explicitas]
            elif nombre in variables:
                destino = [nombre]
            elif nombre in originales:
                excluidas.append(nombre)
                continue
            else:
                desconocidas.append(nombre)
                continue
            if destino != [nombre]:
                expansiones[nombre] = list(destino)
            nuevo.extend(v for v in destino if v not in nuevo)
        salida.append(nuevo)
    if desconocidas:
        raise ErrorConfiguracionPC(
            "Los niveles mencionan columnas que no existen en los datos: " + ", ".join(sorted(set(desconocidas))) + "."
        )
    salida = [n for n in salida if n]
    ubicadas = {v for n in salida for v in n}
    objetivo_agregado = objetivo not in ubicadas
    if objetivo_agregado:
        salida.append([objetivo])
        ubicadas.add(objetivo)
    faltan = sorted({origenes.get(v, v) for v in variables if v not in ubicadas})
    if faltan:
        raise ErrorConfiguracionPC(
            "Estas columnas no están en ningún nivel (cada columna del análisis debe estar en uno): " + ", ".join(faltan) + "."
        )
    return NivelesExpandidos(salida, expansiones, sorted(set(excluidas)), objetivo_agregado)


def configuracion_desde_diccionario(datos: Any) -> ConfiguracionPC:
    """Construye ``ConfiguracionPC`` desde un diccionario (p. ej. leído de JSON)."""
    if not isinstance(datos, dict):
        raise ErrorConfiguracionPC("La configuración de PC debe ser un objeto JSON.")
    nombres = {f.name for f in fields(ConfiguracionPC)}
    desconocidos = sorted(set(datos) - nombres)
    if desconocidos:
        raise ErrorConfiguracionPC(
            f"La configuración de PC contiene campos desconocidos: {', '.join(desconocidos)}."
        )
    orientaciones = []
    for i, valor in enumerate(datos.get("orientaciones_manuales", [])):
        try:
            orientaciones.append(OrientacionManual(**valor))
        except TypeError as error:
            raise ErrorConfiguracionPC(f"La orientación manual {i + 1} no es válida: {error}.") from error
    try:
        return ConfiguracionPC(**{**datos, "orientaciones_manuales": orientaciones})
    except TypeError as error:
        raise ErrorConfiguracionPC(f"La configuración de PC no es válida: {error}.") from error


@dataclass(frozen=True)
class ProblemaConfiguracion:
    """Error o advertencia de la configuración; ``campo`` es la ruta del campo en el JSON."""

    campo: str
    mensaje: str


def problemas_configuracion(
    configuracion: ConfiguracionPC, variables: list[str], objetivo: str
) -> list[ProblemaConfiguracion]:
    """Todos los errores de la configuración frente a las variables del conjunto de
    entrenamiento (lista vacía si es válida)."""
    c = configuracion
    problemas: list[ProblemaConfiguracion] = []

    def error(campo: str, mensaje: str) -> None:
        problemas.append(ProblemaConfiguracion(campo, mensaje))

    if c.prueba not in PRUEBAS_PC:
        error("prueba", f"Prueba no válida: {c.prueba!r}. Opciones: {', '.join(PRUEBAS_PC)}.")
    comprobaciones = [
        ("alpha", 0 < c.alpha < 1, "alpha debe estar entre 0 y 1."),
        ("corridas_bootstrap", c.corridas_bootstrap >= 1, "corridas_bootstrap debe ser al menos 1."),
        ("fraccion_submuestra", 0 < c.fraccion_submuestra <= 1, "fraccion_submuestra debe estar entre 0 y 1."),
        ("umbral_frecuencia", 0 < c.umbral_frecuencia <= 1, "umbral_frecuencia debe estar entre 0 y 1."),
        ("max_k", c.max_k is None or c.max_k >= 0, "max_k debe ser null o un entero no negativo."),
        ("procesos", c.procesos >= 1, "procesos debe ser al menos 1."),
        ("punto_control_cada", c.punto_control_cada >= 1, "punto_control_cada debe ser al menos 1."),
        (
            "modo_ejecucion",
            c.modo_ejecucion in MODOS_EJECUCION,
            f"Modo de ejecución no válido: {c.modo_ejecucion!r}. Opciones: {', '.join(MODOS_EJECUCION)}.",
        ),
        ("umbral_paralelo_s", c.umbral_paralelo_s >= 0, "umbral_paralelo_s no puede ser negativo."),
    ]
    for campo, valido, mensaje in comprobaciones:
        if not valido:
            error(campo, mensaje)

    en_niveles = [v for nivel in c.niveles for v in nivel]
    repetidas = sorted({v for v in en_niveles if en_niveles.count(v) > 1})
    if repetidas:
        error("niveles", f"Estas variables aparecen en más de un nivel: {', '.join(repetidas)}.")
    desconocidas = sorted(set(en_niveles) - set(variables))
    if desconocidas:
        error(
            "niveles",
            "Los niveles mencionan variables que no están en los datos preparados: "
            f"{', '.join(desconocidas)}.",
        )
    ausentes = [v for v in variables if v not in en_niveles]
    if objetivo in ausentes:
        error("niveles", f"El objetivo '{objetivo}' debe estar en algún nivel.")
    otras_ausentes = [v for v in ausentes if v != objetivo]
    if otras_ausentes:
        error(
            "niveles",
            f"Cada variable debe estar en exactamente un nivel; faltan: {', '.join(otras_ausentes)}.",
        )
    for i, nivel in enumerate(c.niveles):
        if not nivel:
            error(f"niveles.{i}", f"El nivel {i + 1} está vacío: agregue variables o elimínelo.")

    if c.nombres_niveles is not None:
        if len(c.nombres_niveles) != len(c.niveles):
            error(
                "nombres_niveles",
                f"Hay {len(c.nombres_niveles)} nombres para {len(c.niveles)} niveles.",
            )
        for i, nombre in enumerate(c.nombres_niveles):
            if not isinstance(nombre, str) or not nombre.strip():
                error(f"nombres_niveles.{i}", f"El nombre del nivel {i + 1} no puede estar vacío.")

    candidatas = set(variables) - {objetivo}
    fuera = sorted(set(c.modificables) - candidatas)
    if fuera:
        error(
            "modificables",
            "Las variables modificables deben ser variables de los datos distintas del "
            f"objetivo: {', '.join(fuera)}.",
        )

    nivel = nivel_por_variable(c)
    for i, orientacion in enumerate(c.orientaciones_manuales):
        desconocido = [e for e in (orientacion.origen, orientacion.destino) if e not in nivel]
        if desconocido:
            error(
                f"orientaciones_manuales.{i}",
                f"La orientación manual menciona una variable desconocida: '{desconocido[0]}'.",
            )
        elif nivel[orientacion.origen] > nivel[orientacion.destino]:
            error(
                f"orientaciones_manuales.{i}",
                f"La orientación manual {orientacion.origen} → {orientacion.destino} contradice "
                "los niveles: una variable de un nivel posterior no puede causar una de un nivel "
                "anterior.",
            )
    return problemas


def advertencias_configuracion(
    configuracion: ConfiguracionPC, objetivo: str
) -> list[ProblemaConfiguracion]:
    """Situaciones válidas pero probablemente no deseadas."""
    advertencias = []
    nivel = nivel_por_variable(configuracion)
    if objetivo in nivel:
        posteriores = [v for v, n in nivel.items() if n > nivel[objetivo]]
        if posteriores:
            advertencias.append(ProblemaConfiguracion(
                "niveles",
                f"El objetivo '{objetivo}' no está en el último nivel: {', '.join(posteriores)} "
                "no podrán ser causas del objetivo, solo consecuencias.",
            ))
    return advertencias


def validar_configuracion(
    configuracion: ConfiguracionPC, variables: list[str], objetivo: str
) -> None:
    """Comprueba la configuración frente a las variables del conjunto de entrenamiento.

    Raises:
        ErrorConfiguracionPC: con el primer problema, en español.
    """
    problemas = problemas_configuracion(configuracion, variables, objetivo)
    if problemas:
        raise ErrorConfiguracionPC(problemas[0].mensaje)
