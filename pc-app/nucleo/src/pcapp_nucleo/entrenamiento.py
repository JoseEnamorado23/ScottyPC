"""Entrenamiento sin interfaz: de un dataset a un artefacto ``.scotty`` con las mismas decisiones que la app.

``entrenar(datos, decisiones, politicas, opciones, progreso, cancelar)`` recorre las 10 etapas del flujo
de Scotty PC (carga, revisión, preparación, selección de prueba, PC, modelo causal, configuración de la
prescripción, calibración de μ, evaluación del prescriptor y exportación) llamando a las mismas funciones
del núcleo que usa el servidor (``pcapp_nucleo.etapas``).

Lo que en la app decide una persona aquí lo deciden ``decisiones`` (valores explícitos) o ``politicas``
(reglas explícitas). Nada se elige en silencio: cada valor elegido sin un humano queda en el
**registro de decisiones** (``registro_decisiones.json`` del artefacto de formato 4) con qué se decidió,
por qué, la alternativa y si conviene revisarlo (advertencia). Ver ``docs/entrenar_sin_interfaz.md``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pandas as pd

from pcapp_nucleo.artefacto import formato as f
from pcapp_nucleo.recursos import RESERVA_MB, calcular_procesos
from pcapp_nucleo.utilidades import a_diccionario_serializable

ETAPAS = (
    "carga", "revision", "preparacion", "seleccion_prueba", "pc", "modelo_causal",
    "configuracion_prescripcion", "calibracion", "evaluacion", "exportacion",
)
SUPUESTOS_POLITICAS = ("aceptar_y_registrar", "exigir_confirmacion")
ARISTAS_POLITICAS = ("fallar", "por_ajuste")
# Lo que declara quien confirma los supuestos de una variable prescriptiva (los mismos textos que la app).
TEXTOS_SUPUESTOS = {
    "modificable_por_decision": "Se puede modificar mediante una decisión real",
    "medida_antes_del_resultado": "Se mide antes del resultado",
    "no_define_el_objetivo": "No es parte de la definición del objetivo",
}
CLAVES_DECISIONES = {
    "objetivo", "hoja", "preparacion", "esquema", "conocimiento_previo", "pc", "modelo_causal", "prescripcion",
    "politicas", "opciones",
}

Progreso = Callable[[str, float, str], None]


# --- Errores -------------------------------------------------------------------------------------------------


class ErrorEntrenamiento(Exception):
    """El entrenamiento no puede seguir; el mensaje dice qué falta y qué hacer."""

    def __init__(self, mensaje: str, etapa: str | None = None, detalle: Any = None) -> None:
        super().__init__(mensaje)
        self.etapa = etapa
        self.detalle = detalle
        # Si el error ocurre en el modelo causal: el grafo de PC (``resultado.json``) para diagnosticarlo.
        self.grafo: dict[str, Any] | None = None


class ErrorPolitica(ErrorEntrenamiento):
    """Falta una decisión que la política exige que sea explícita."""


class EntrenamientoCancelado(Exception):
    """Se activó la cancelación; no queda ningún archivo parcial."""


# --- Políticas y opciones --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PoliticasEntrenamiento:
    """Reglas para lo que en la app decide una persona.

    - ``modificables``: variables que una decisión real puede cambiar (obligatorio, no vacío; en la app
      se marcan a mano).
    - ``clases_positivas``: si el objetivo tiene más de dos clases, cuáles forman la clase positiva
      (obligatorio en ese caso; nunca se agrupa en silencio).
    - ``supuestos``: ``exigir_confirmacion`` (las variables prescriptivas deben venir en
      ``prescripcion.supuestos_confirmados``) o ``aceptar_y_registrar`` (se aceptan y cada una queda en el registro).
    - ``aristas_sin_orientar``: ``fallar`` (como la app: hay que orientarlas a mano) o ``por_ajuste``
      (``pcapp_nucleo.orientacion_ajuste``).
    """

    modificables: list[str]
    clases_positivas: list[Any] | None = None
    supuestos: str = "exigir_confirmacion"
    aristas_sin_orientar: str = "fallar"


@dataclass(frozen=True)
class OpcionesEntrenamiento:
    """Opciones que no cambian el resultado (salvo ``evaluar``, que solo añade la evaluación)."""

    max_procesos: int | None = None
    reserva_mb: int = RESERVA_MB
    # La recomendación de prueba estima el tiempo del bootstrap, como la app por defecto: con chisq y un
    # bootstrap lento sugiere max_k (cambia el grafo). False lo omite (más rápido, sin max_k sugerido).
    estimar_tiempo: bool = True
    evaluar: bool = True  # evaluación del prescriptor sobre test (la incluye el artefacto)
    # "rapida" (por defecto desde la v0.7): muestra estratificada de hasta 200 casos de test, solo la prescripción
    # base. "completa": todos los casos, con comparador de métodos, sensibilidades y los dos optimizadores.
    evaluacion: str = "rapida"
    nombre: str | None = None  # nombre del proyecto en el manifest
    # Hasta qué etapa llegar (para validar el descubrimiento sin prescribir): ``None`` (todas, con artefacto),
    # ``"pc"`` o ``"modelo_causal"``. Sin artefacto: ``ResultadoEntrenamiento.ruta`` es ``None``.
    hasta: str | None = None


@dataclass
class ResultadoEntrenamiento:
    ruta: Path | None
    registro: f.RegistroDecisiones
    metricas: dict[str, Any]
    advertencias_exportacion: list[f.AdvertenciaManifest]
    comparacion: dict[str, Any] | None
    segundos_por_etapa: dict[str, float] = field(default_factory=dict)
    # El grafo final de PC (``resultado.json``, ya con las orientaciones automáticas), la recomendación de prueba y
    # los datos preparados: para validar el descubrimiento (no van al artefacto).
    grafo: dict[str, Any] | None = None
    recomendacion: dict[str, Any] | None = None
    preparados: Any = None
    # Con ``opciones.hasta = "modelo_causal"``: el modelo causal construido (su diccionario), para validar.
    modelo_causal: dict[str, Any] | None = None


def politicas_desde_diccionario(datos: Any) -> PoliticasEntrenamiento:
    if not isinstance(datos, dict):
        raise ErrorPolitica("Faltan las políticas: 'politicas' debe ser un objeto con al menos 'modificables'.")
    desconocidas = sorted(set(datos) - {"modificables", "clases_positivas", "supuestos", "aristas_sin_orientar"})
    if desconocidas:
        raise ErrorPolitica(f"Políticas desconocidas: {', '.join(desconocidas)}.")
    return PoliticasEntrenamiento(
        modificables=list(datos.get("modificables") or []),
        clases_positivas=list(datos["clases_positivas"]) if datos.get("clases_positivas") is not None else None,
        supuestos=datos.get("supuestos", "exigir_confirmacion"),
        aristas_sin_orientar=datos.get("aristas_sin_orientar", "fallar"),
    )


HASTA = (None, "pc", "modelo_causal")


def opciones_desde_diccionario(datos: Any) -> OpcionesEntrenamiento:
    datos = datos or {}
    desconocidas = sorted(set(datos) - set(OpcionesEntrenamiento.__dataclass_fields__))
    if desconocidas:
        raise ErrorEntrenamiento(f"Opciones desconocidas: {', '.join(desconocidas)}.")
    opciones = OpcionesEntrenamiento(**datos)
    if opciones.hasta not in HASTA:
        raise ErrorEntrenamiento(f"opciones.hasta debe ser null, 'pc' o 'modelo_causal' (vale {opciones.hasta!r}).")
    if opciones.evaluacion not in ("rapida", "completa"):
        raise ErrorEntrenamiento(f"opciones.evaluacion debe ser 'rapida' o 'completa' (vale {opciones.evaluacion!r}).")
    return opciones


def _validar_politicas(p: PoliticasEntrenamiento) -> None:
    if p.supuestos not in SUPUESTOS_POLITICAS:
        raise ErrorPolitica(f"politicas.supuestos debe ser uno de: {', '.join(SUPUESTOS_POLITICAS)} (vale '{p.supuestos}').")
    if p.aristas_sin_orientar not in ARISTAS_POLITICAS:
        raise ErrorPolitica(
            f"politicas.aristas_sin_orientar debe ser uno de: {', '.join(ARISTAS_POLITICAS)} (vale '{p.aristas_sin_orientar}')."
        )
    if not p.modificables:
        raise ErrorPolitica(
            "politicas.modificables está vacía: indique explícitamente qué variables puede cambiar una decisión real "
            "(nunca se eligen automáticamente)."
        )


# --- Registro --------------------------------------------------------------------------------------------------


class _Registro:
    def __init__(self, politicas: PoliticasEntrenamiento) -> None:
        self.politicas = a_diccionario_serializable(politicas)
        self.decisiones: list[f.DecisionRegistrada] = []

    def anotar(self, etapa: str, clave: str, valor: Any, motivo: str, alternativa: Any = None, advertencia: bool = False) -> None:
        self.decisiones.append(f.DecisionRegistrada(
            etapa, clave, a_diccionario_serializable(valor), motivo, a_diccionario_serializable(alternativa), advertencia,
        ))

    def final(self) -> f.RegistroDecisiones:
        return f.RegistroDecisiones(self.politicas, list(self.decisiones))


# --- Registro de la selección de prueba -----------------------------------------------------------------------


def _anotar_estimacion(registro: _Registro, recomendacion: dict[str, Any], estimar: bool) -> None:
    """La estimación de tiempo del bootstrap (o que no se hizo), que decide si se sugiere max_k."""
    if not estimar:
        registro.anotar(
            "seleccion_prueba", "estimacion_tiempo", None,
            "No se estimó el tiempo (opciones.estimar_tiempo = false): sin estimación la recomendación nunca sugiere "
            "max_k, y la app, que estima por defecto, podría limitarlo y dar otro grafo.",
            alternativa="estimar_tiempo = true", advertencia=True,
        )
        return
    valor = {clave: recomendacion.get(clave) for clave in (
        "tiempo_por_ejecucion_s", "tiempo_estimado_bootstrap_s", "estimacion_completa", "tiempo_estimado_bootstrap_max_k_s")}
    registro.anotar("seleccion_prueba", "estimacion_tiempo", valor,
                    recomendacion.get("nota_tiempo") or "Tiempo estimado del bootstrap con la configuración por defecto.")


def _anotar_max_k(registro: _Registro, recomendacion: dict[str, Any], max_k: int | None, estimar: bool) -> None:
    if max_k is not None:
        registro.anotar(
            "pc", "max_k", max_k,
            recomendacion.get("nota_tiempo") or f"max_k = {max_k} sugerido por la recomendación de prueba.",
            alternativa=None, advertencia=True,  # el grafo puede conservar aristas que solo se eliminan con conjuntos mayores
        )
    elif estimar:
        registro.anotar("pc", "max_k", None, "Sin límite de condicionamiento: el tiempo estimado del bootstrap no lo requiere.")
    else:
        registro.anotar("pc", "max_k", None, "Sin límite de condicionamiento: no se estimó el tiempo, así que no se sugiere max_k.")


# --- Conocimiento previo ---------------------------------------------------------------------------------------


def _con_conocimiento_previo(decisiones_usuario, datos: Any):
    """``conocimiento_previo`` de las decisiones (columnas originales) dentro de las decisiones de preparación."""
    from pcapp_nucleo.conocimiento import ErrorConocimiento, conocimiento_desde_diccionario

    if datos is None:
        return decisiones_usuario
    if decisiones_usuario.conocimiento_previo is not None:
        raise ErrorEntrenamiento("El conocimiento previo viene dos veces: en 'conocimiento_previo' y en "
                                 "'preparacion.decisiones'. Déjelo en uno solo.", "preparacion")
    try:
        return replace(decisiones_usuario, conocimiento_previo=conocimiento_desde_diccionario(datos))
    except ErrorConocimiento as error:
        raise ErrorEntrenamiento(f"El conocimiento previo no es válido: {error}", "preparacion") from error


def _anotar_conocimiento(registro: _Registro, preparados, pc) -> None:
    """Valida el conocimiento previo antes del bootstrap y deja en el registro cada regla con sus aristas."""
    from pcapp_nucleo.pc_bootstrap import conocimiento_para_pc
    from pcapp_nucleo.pc_config import ErrorConfiguracionPC

    try:
        efectivo = conocimiento_para_pc(preparados, pc)
    except ErrorConfiguracionPC as error:
        raise ErrorEntrenamiento(f"El conocimiento previo no se puede aplicar: {error}", "pc") from error
    for regla in efectivo.reglas:
        clave = "objetivo" if regla.regla == "objetivo" else f"{regla.regla}:{regla.sujeto}"
        nombre = "aristas_obligatorias" if regla.regla == "obligatoria" else "aristas_prohibidas"
        derivada = regla.regla in ("objetivo", "inmutable", "categorias")
        registro.anotar("pc", f"conocimiento:{clave}", {"regla": regla.regla, "derivada": derivada, nombre: regla.aristas},
                        regla.motivo + (" Regla automática: se aplica en cada corrida del bootstrap." if derivada else
                                        " Se aplica en cada corrida del bootstrap."))
    if efectivo.ignoradas:
        registro.anotar("pc", "conocimiento:ignoradas", efectivo.ignoradas,
                        "Estas columnas del conocimiento previo no llegan a PC (están excluidas): sus reglas no se "
                        "aplican.", advertencia=True)


# --- Ejecutor perezoso ------------------------------------------------------------------------------------------


class _GrupoPerezoso(Executor):
    """Grupo de procesos que se crea en el primer ``submit`` (solo si alguna etapa va en paralelo)."""

    def __init__(self, procesos: int) -> None:
        self.procesos = procesos
        self._grupo = None

    def submit(self, fn, /, *args, **kwargs) -> Future:
        if self._grupo is None:
            from pcapp_nucleo.pc_bootstrap import crear_grupo_procesos

            self._grupo = crear_grupo_procesos(self.procesos)
        return self._grupo.submit(fn, *args, **kwargs)

    def cerrar(self, terminar: bool = False) -> None:
        if self._grupo is None:
            return
        if terminar:
            from pcapp_nucleo.pc_bootstrap import _terminar_procesos

            _terminar_procesos(self._grupo)
        else:
            self._grupo.shutdown(wait=True, cancel_futures=True)
        self._grupo = None


# --- Auxiliares ------------------------------------------------------------------------------------------------


def _mezclar(base: Any, cambios: Any) -> Any:
    """Mezcla recursiva de diccionarios (``cambios`` gana; las listas se reemplazan)."""
    if isinstance(base, dict) and isinstance(cambios, dict):
        return {**base, **{k: _mezclar(base.get(k), v) for k, v in cambios.items()}}
    return cambios


def _sha256_json(contenido: Any) -> str:
    return hashlib.sha256(json.dumps(contenido, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _clases_objetivo(informe) -> list[Any] | None:
    from pcapp_nucleo.modelos import TipoHallazgo

    for h in informe.hallazgos:
        if h.tipo == TipoHallazgo.DISTRIBUCION_OBJETIVO:
            clases = [c["valor"] for c in h.evidencia.get("distribucion", [])]
            return clases if len(clases) > 2 else None
    return None


def _decisiones_preparacion(informe, objetivo: str, preparacion: dict[str, Any], politicas: PoliticasEntrenamiento,
                            registro: _Registro):
    """``DecisionesUsuario`` desde ``preparacion.decisiones`` (completas, como las guarda la app) o desde
    ``preparacion.elecciones`` (acción por hallazgo; el resto, la sugerida, que se registra)."""
    from pcapp_nucleo.plantilla import ErrorEleccion, aplicar_elecciones
    from pcapp_nucleo.preparacion import Codificacion, ErrorPreparacion, decisiones_desde_diccionario

    desconocidas = sorted(set(preparacion) - {"decisiones", "elecciones", "separacion"})
    if desconocidas:
        raise ErrorEntrenamiento(f"Claves desconocidas en 'preparacion': {', '.join(desconocidas)}.", "preparacion")
    if "decisiones" in preparacion and "elecciones" in preparacion:
        raise ErrorEntrenamiento("Use 'preparacion.decisiones' o 'preparacion.elecciones', no ambas.", "preparacion")
    explicitas = "decisiones" in preparacion
    try:
        if explicitas:
            decisiones = decisiones_desde_diccionario(preparacion["decisiones"])
        else:
            elecciones = dict(preparacion.get("elecciones") or {})
            decisiones = aplicar_elecciones(informe, elecciones)
            for h in informe.hallazgos:
                if h.identificador in elecciones:
                    continue
                accion = decisiones.acciones_hallazgos[h.identificador]
                if len(accion.opciones) <= 1:
                    continue  # informativo: no hay nada que elegir
                otras = [o for o in accion.opciones if o != accion.accion]
                registro.anotar(
                    "preparacion", f"hallazgo:{h.identificador}", accion.accion,
                    f"Acción sugerida para '{h.tipo}' en {', '.join(h.columnas_involucradas)} (sin elección explícita)."
                    + (" La app pide confirmarla." if accion.requiere_confirmacion else ""),
                    otras, advertencia=accion.requiere_confirmacion,
                )
    except (ErrorEleccion, ErrorPreparacion) as error:
        raise ErrorEntrenamiento(f"Las decisiones de preparación no son válidas: {error}", "preparacion") from error

    clases = _clases_objetivo(informe)
    if clases is not None:
        actual = decisiones.codificaciones.get(objetivo)
        if politicas.clases_positivas is not None:
            por_texto = {str(c): c for c in clases}
            ajenas = [c for c in politicas.clases_positivas if str(c) not in por_texto]
            positivas = {str(c) for c in politicas.clases_positivas}
            if ajenas or not positivas or positivas == set(por_texto):
                raise ErrorPolitica(
                    f"politicas.clases_positivas debe ser un subconjunto propio y no vacío de las clases de '{objetivo}': "
                    f"{', '.join(map(str, clases))}" + (f" (no existen: {', '.join(map(str, ajenas))})" if ajenas else "") + ".",
                    "preparacion", {"clases": clases},
                )
            grupos = {str(c): 1 if str(c) in positivas else 0 for c in clases}
            codificaciones = {**decisiones.codificaciones, objetivo: Codificacion("agrupacion", grupos=grupos)}
            decisiones = replace(decisiones, codificaciones=codificaciones)
        elif not (explicitas and actual is not None and actual.tipo == "agrupacion"):
            raise ErrorPolitica(
                f"El objetivo '{objetivo}' tiene {len(clases)} clases: {', '.join(map(str, clases))}. Indique cuáles forman "
                "la clase positiva en politicas.clases_positivas (no se agrupan en silencio).",
                "preparacion", {"clases": clases},
            )
    return decisiones


def _aplicar_esquema(df: pd.DataFrame, objetivo: str, informe, decisiones_usuario, esquema_json: Any,
                     preparacion: dict[str, Any], registro: _Registro):
    """Sugerencia de esquema (``pcapp_nucleo.esquema``) sobre las decisiones de preparación.

    ``esquema`` = ``{"politica": "aplicar_confianza_alta" | "exigir_todo" | null, "decisiones": {columna:
    tratamiento}, "ordenes": {columna: [valores]}}``. Sin política solo se excluyen los identificadores y datos
    personales (siempre, salvo decisión explícita). Con ``preparacion.decisiones`` (completas, como las guarda la
    app) no se cambia nada: solo se registra como advertencia cada columna de identidad que quede incluida."""
    from pcapp_nucleo.esquema import (
        ErrorEsquema, OpcionesEsquema, TIPOS_IDENTIDAD, aplicar_esquema, columnas_decididas_en_hallazgos,
        logaritmos_elegidos, sugerir_esquema,
    )

    esquema_json = esquema_json or {}
    if not isinstance(esquema_json, dict):
        raise ErrorEntrenamiento("'esquema' debe ser un objeto.", "preparacion")
    desconocidas = sorted(set(esquema_json) - {"politica", "decisiones", "ordenes"})
    if desconocidas:
        raise ErrorEntrenamiento(f"Claves desconocidas en 'esquema': {', '.join(desconocidas)}.", "preparacion")
    sugerido = sugerir_esquema(df, OpcionesEsquema(objetivo=objetivo))
    explicitas = "decisiones" in preparacion
    if explicitas:
        if esquema_json.get("politica") or esquema_json.get("decisiones") or esquema_json.get("ordenes"):
            raise ErrorEntrenamiento("Con 'preparacion.decisiones' (completas) no se usa 'esquema': las decisiones ya "
                                     "dicen qué hacer con cada columna.", "preparacion")
        for c in sugerido.columnas:
            if c.tipo in TIPOS_IDENTIDAD and c.nombre != objetivo and c.nombre not in decisiones_usuario.columnas_excluidas:
                registro.anotar("preparacion", f"esquema:{c.nombre}", "incluida",
                                f"Parece {c.tipo} ({c.confianza}) y está incluida por decisión explícita. "
                                + " ".join(c.motivos), "excluir", advertencia=True)
        _anotar_origenes(registro, df, objetivo, decisiones_usuario, {c: ORIGEN_EXPLICITO for c in map(str, df.columns)})
        return decisiones_usuario

    if not esquema_json.get("politica"):
        registro.anotar("preparacion", "esquema:politica", None,
                        "El decisiones.json no trae 'esquema.politica': se mantiene el comportamiento anterior (solo se "
                        "excluyen identificadores y datos personales; el resto de columnas queda como lo dejan los "
                        "hallazgos). La app y 'pcapp plantilla' usan 'aplicar_confianza_alta'.",
                        ["aplicar_confianza_alta", "exigir_todo"], advertencia=True)
    elecciones = dict(preparacion.get("elecciones") or {})
    try:
        resultado = aplicar_esquema(
            decisiones_usuario, sugerido, df, objetivo, elecciones=esquema_json.get("decisiones") or {},
            ordenes=esquema_json.get("ordenes") or {}, politica=esquema_json.get("politica"),
            logaritmos_explicitos=logaritmos_elegidos(informe, elecciones),
            columnas_decididas=columnas_decididas_en_hallazgos(informe, elecciones),
        )
    except ErrorEsquema as error:
        if error.pendientes:
            raise ErrorPolitica(str(error), "preparacion", {
                "pendientes": [{"columna": c.nombre, "tipo": c.tipo, "confianza": c.confianza,
                                "pregunta": c.pregunta.texto if c.pregunta else None,
                                "opciones": [o.valor for o in c.pregunta.opciones] if c.pregunta else []}
                               for c in error.pendientes]}) from error
        raise ErrorEntrenamiento(f"El esquema no es válido: {error}", "preparacion") from error
    for a in resultado.aplicadas:
        c = a.sugerida
        if a.origen == "explicita" and a.columna not in resultado.identidad_incluida:
            continue
        valor = {"tipo": c.tipo, "confianza": c.confianza, "tratamiento": a.tratamiento}
        if a.columna in resultado.identidad_incluida:
            registro.anotar("preparacion", f"esquema:{a.columna}", valor,
                            f"Incluida por decisión explícita aunque parece {c.tipo}. " + " ".join(c.motivos),
                            "excluir", advertencia=True)
            continue
        motivo = " ".join(c.motivos) + (f" {a.nota}" if a.nota else "")
        if a.origen == "identidad":
            motivo = "Identidad o dato personal: se excluye siempre salvo decisión explícita. " + motivo
        otras = [o.valor for o in c.pregunta.opciones if o.valor != a.tratamiento] if c.pregunta else None
        registro.anotar("preparacion", f"esquema:{a.columna}", valor, motivo, otras, advertencia=a.nota is not None)
    _anotar_agrupaciones(registro, df, sugerido, resultado.decisiones)
    for columna in resultado.logaritmos_quitados:
        c = sugerido.columna(columna)
        registro.anotar("preparacion", f"logaritmo:{columna}", "sin_logaritmo",
                        f"La columna no es una cantidad con confianza alta ({c.tipo}, {c.confianza}): no se le aplica "
                        "el logaritmo sugerido por la asimetría.", "aplicar_logaritmo")
    for c in sugerido.columnas:
        codigos = [f for f in c.faltantes_detectados if f.valor != "(vacío)"]
        if codigos and c.nombre not in resultado.decisiones.columnas_excluidas:
            registro.anotar("preparacion", f"faltantes:{c.nombre}", [f.valor for f in codigos],
                            " ".join(f"'{f.valor}' ({f.conteo}): {f.motivo}" for f in codigos)
                            + " No se convierten en faltantes automáticamente.", None, advertencia=True)
    explicitas_esquema = set(esquema_json.get("decisiones") or {})
    decididas = columnas_decididas_en_hallazgos(informe, elecciones)
    origenes: dict[str, Any] = {}
    for a in resultado.aplicadas:
        if a.origen in ("sugerencia", "identidad"):
            origenes[a.columna] = (ORIGEN_AUTOMATICO, a.sugerida.confianza)
    for columna in map(str, df.columns):
        if columna in explicitas_esquema or columna in decididas:
            origenes[columna] = ORIGEN_EXPLICITO
    _anotar_origenes(registro, df, objetivo, resultado.decisiones, origenes)
    return resultado.decisiones


# De dónde salió el tratamiento de cada columna (``preparacion/origen:<columna>`` en el registro).
ORIGEN_EXPLICITO = "preparacion_explicita"    # lo decidió una persona (decisiones, esquema.decisiones o un hallazgo)
ORIGEN_AUTOMATICO = "esquema_automatico"      # lo decidió el sistema con la sugerencia de esquema (y su confianza)
ORIGEN_REVISION = "revision_automatica"       # sin política de esquema: la acción sugerida por la revisión


def tratamiento_resuelto(decisiones, columna: str) -> str:
    """El tratamiento con que queda una columna en unas ``DecisionesUsuario``."""
    if columna in decisiones.columnas_excluidas:
        return "excluir"
    if columna in decisiones.columnas_fecha_disponibles:
        return "fecha"
    codificacion = decisiones.codificaciones.get(columna)
    return codificacion.tipo if codificacion is not None else "numerica"


def _anotar_agrupaciones(registro: _Registro, df: pd.DataFrame, sugerido, decisiones) -> None:
    """Mapeo de cada columna con ``agrupar_raras`` y, si el presupuesto de columnas de PC cambió la sugerencia
    (menos categorías o excluir), su motivo; también cuando la decisión fue explícita."""
    from .preparacion import agrupacion_de_raras

    for c in sugerido.columnas:
        presupuesto = [m for m in c.motivos if m.startswith("Presupuesto de columnas")]
        codificacion = decisiones.codificaciones.get(c.nombre)
        if codificacion is not None and codificacion.tipo == "agrupar_raras":
            g = agrupacion_de_raras(df[c.nombre], codificacion)
            registro.anotar(
                "preparacion", f"agrupacion:{c.nombre}",
                {"conservadas": g["categorias"], "otras": g["otras"], "agrupadas": g["agrupadas"]},
                f"'{c.nombre}' conserva {len(g['categorias'])} categorías ({', '.join(map(str, g['categorias']))}); "
                f"las otras {len(g['agrupadas'])} van a «{g['otras']}», la referencia del one-hot. "
                + " ".join(presupuesto), ["one_hot", "excluir"])
        elif presupuesto and c.nombre in decisiones.columnas_excluidas:
            registro.anotar("preparacion", f"presupuesto:{c.nombre}", "excluir", " ".join(presupuesto),
                            ["agrupar_raras"])


def _anotar_posible_fuga(registro: _Registro, columnas: Any, disponibles: list[str], objetivo: str) -> None:
    """``pc.posible_fuga``: columnas que pueden medirse después del resultado (al final del período). No cambian el
    análisis; cada una queda en el registro como advertencia (la fase 4 las muestra en el resumen de calidad)."""
    if columnas is None:
        return
    if not isinstance(columnas, list) or not all(isinstance(c, str) for c in columnas):
        raise ErrorEntrenamiento("'pc.posible_fuga' debe ser una lista de nombres de columna.", "pc")
    desconocidas = [c for c in columnas if c not in disponibles]
    if desconocidas:
        raise ErrorEntrenamiento(f"'pc.posible_fuga' menciona columnas que no existen: {', '.join(desconocidas)}.", "pc")
    if objetivo in columnas:
        raise ErrorEntrenamiento("'pc.posible_fuga' no puede incluir el objetivo.", "pc")
    for columna in dict.fromkeys(columnas):
        registro.anotar("pc", f"posible_fuga:{columna}", True,
                        f"'{columna}' puede medirse al final del período, después del resultado: posible fuga temporal. "
                        "Sigue en el modelo; revise si se conoce antes de decidir.", advertencia=True)


def _anotar_origenes(registro: _Registro, df: pd.DataFrame, objetivo: str, decisiones, origenes: dict[str, Any]) -> None:
    """Una entrada por columna (menos el objetivo): quién decidió su tratamiento (una persona o el sistema)."""
    for columna in map(str, df.columns):
        if columna == objetivo:
            continue
        origen = origenes.get(columna, ORIGEN_REVISION)
        origen, confianza = origen if isinstance(origen, tuple) else (origen, None)
        tratamiento = tratamiento_resuelto(decisiones, columna)
        if origen == ORIGEN_EXPLICITO:
            motivo = f"'{columna}': {tratamiento}, decidido por una persona en las decisiones de preparación."
        elif origen == ORIGEN_AUTOMATICO:
            motivo = (f"'{columna}': {tratamiento}, decidido por el sistema con la sugerencia de esquema "
                      f"(confianza {confianza}).")
        else:
            motivo = (f"'{columna}': {tratamiento}, decidido por el sistema con la acción sugerida por la revisión "
                      "(sin política de esquema).")
        registro.anotar("preparacion", f"origen:{columna}",
                        {"origen": origen, "tratamiento": tratamiento, "confianza": confianza}, motivo)


def _modificables_validos(datos, modificables: list[str]) -> None:
    disponibles = set(datos.train.columns) - {datos.objetivo}
    for c in datos.columnas:
        original = c.parametros.get("columna_original")
        if original and c.nombre != datos.objetivo:
            disponibles.add(original)
    ajenas = [m for m in modificables if m not in disponibles]
    if ajenas:
        raise ErrorPolitica(
            f"politicas.modificables tiene variables que no existen tras la preparación: {', '.join(ajenas)}. "
            f"Disponibles: {', '.join(sorted(disponibles))}.", "preparacion",
        )


def _configuracion_prescripcion(modelo, politicas: PoliticasEntrenamiento, cambios: dict[str, Any], registro: _Registro):
    from pcapp_nucleo.prescripcion import (
        ErrorConfiguracionPrescripcion, completar, configuracion_desde_diccionario, configuracion_por_defecto,
        confirmar_supuestos, variables_congeladas, variables_prescriptivas,
    )

    desconocidas = sorted(set(cambios) - {"configuracion", "supuestos_confirmados"})
    if desconocidas:
        raise ErrorEntrenamiento(f"Claves desconocidas en 'prescripcion': {', '.join(desconocidas)}.", "configuracion_prescripcion")
    base = a_diccionario_serializable(configuracion_por_defecto(modelo, politicas.modificables))
    explicita = cambios.get("configuracion") or {}
    try:
        configuracion = completar(modelo, configuracion_desde_diccionario(_mezclar(base, explicita)))
    except ErrorConfiguracionPrescripcion as error:
        raise ErrorEntrenamiento(f"La configuración de la prescripción no es válida: {error}", "configuracion_prescripcion",
                                 a_diccionario_serializable(error.problemas)) from error
    prescriptivas = variables_prescriptivas(modelo, configuracion.modificables).prescriptivas
    if not prescriptivas:
        raise ErrorEntrenamiento(
            "Ninguna de las variables modificables es ancestro del objetivo en el modelo causal: no hay nada que prescribir.",
            "configuracion_prescripcion",
        )
    # Valores por defecto que nadie fijó.
    _anotar_reglas(registro, modelo, configuracion, explicita)
    acciones_explicitas = explicita.get("acciones") or {}
    for v in prescriptivas:
        if v not in acciones_explicitas:
            registro.anotar("configuracion_prescripcion", f"accion:{v}", base["acciones"].get(v),
                            _motivo_accion(modelo, configuracion, v))
    if "objetivo" not in explicita:
        registro.anotar("configuracion_prescripcion", "objetivo", base["objetivo"],
                        "Meta por defecto: el umbral de decisión del modelo ± 0,1 (la clase de interés es la 1; se baja "
                        "su probabilidad si es la minoritaria y se sube si no). Es la meta pedida.")
    if "mu" not in explicita:
        registro.anotar("configuracion_prescripcion", "mu", base["mu"], "μ automático: se calibra en train.")
    for v, motivo in variables_congeladas(modelo, configuracion).items():
        registro.anotar("configuracion_prescripcion", f"congelada:{v}", True,
                        f"«{v}» no se puede mover: {motivo}. Nunca aparecerá en las recomendaciones.", advertencia=True)

    confirmadas = cambios.get("supuestos_confirmados")
    if politicas.supuestos == "exigir_confirmacion":
        faltan = [v for v in prescriptivas if v not in (confirmadas or [])]
        if faltan:
            raise ErrorPolitica(
                "Faltan confirmar los supuestos de las variables prescriptivas: " + ", ".join(faltan) + ". Para cada una, "
                "quien conoce los datos declara: " + "; ".join(TEXTOS_SUPUESTOS.values()) + ". Inclúyalas en "
                "prescripcion.supuestos_confirmados o use la política supuestos = 'aceptar_y_registrar'.",
                "configuracion_prescripcion", {"variables": faltan},
            )
        configuracion = confirmar_supuestos(configuracion, prescriptivas)
    else:
        aceptadas = [v for v in prescriptivas if v not in (confirmadas or [])]
        configuracion = confirmar_supuestos(configuracion, prescriptivas)
        for v in aceptadas:
            registro.anotar(
                "configuracion_prescripcion", f"supuestos:{v}", True,
                "Aceptados por la política 'aceptar_y_registrar' sin confirmación humana: " + "; ".join(TEXTOS_SUPUESTOS.values()) + ".",
                alternativa=False, advertencia=True,
            )
    return configuracion


def _expandir_niveles(registro: _Registro, niveles: Any, preparados, columnas_originales: list[str]) -> list[list[str]]:
    """``pc.niveles`` con nombres de columnas originales → variables de PC (con lo expandido en el registro)."""
    from pcapp_nucleo.conocimiento import origenes_de_metadatos
    from pcapp_nucleo.pc_config import ErrorConfiguracionPC, expandir_niveles

    if not isinstance(niveles, list) or not all(isinstance(n, list) for n in niveles):
        raise ErrorEntrenamiento("'pc.niveles' debe ser una lista de listas de nombres de columna.", "pc")
    try:
        expandidos = expandir_niveles(
            niveles, [str(c) for c in preparados.train.columns], origenes_de_metadatos(preparados.columnas),
            preparados.objetivo, columnas_originales,
        )
    except ErrorConfiguracionPC as error:
        raise ErrorEntrenamiento(f"Los niveles temporales no son válidos: {error}", "pc") from error
    registro.anotar("pc", "niveles", expandidos.niveles,
                    f"Niveles temporales de las decisiones ({len(expandidos.niveles)} niveles): una variable de un nivel "
                    "posterior no puede causar una de un nivel anterior.")
    for original, derivadas in expandidos.expansiones.items():
        registro.anotar("pc", f"niveles:{original}", derivadas,
                        f"«{original}» se preparó como {len(derivadas)} variables; todas van en el mismo nivel.")
    if expandidos.excluidas:
        registro.anotar("pc", "niveles:excluidas", expandidos.excluidas,
                        "Columnas mencionadas en los niveles que no entraron al análisis: se ignoran.", advertencia=True)
    if expandidos.objetivo_agregado:
        registro.anotar("pc", "niveles:objetivo", preparados.objetivo,
                        "El objetivo no estaba en ningún nivel: se agregó en un nivel final.")
    return expandidos.niveles


def _anotar_corridas(registro: _Registro, resultado) -> None:
    """Corridas del bootstrap descartadas y con columnas quitadas (con sus columnas)."""
    columnas = sorted({c for a in resultado.corridas_ajustadas for c in a.columnas})
    descartadas = len(resultado.corridas_fallidas)
    ajustadas = len(resultado.corridas_ajustadas)
    valor = {
        "total": resultado.corridas_totales, "validas": resultado.corridas_validas, "descartadas": descartadas,
        "con_columnas_quitadas": ajustadas, "columnas": columnas,
        "motivos_descarte": sorted({f.motivo for f in resultado.corridas_fallidas})[:5],
    }
    if descartadas or ajustadas:
        texto = (f"{resultado.corridas_validas} de {resultado.corridas_totales} corridas válidas"
                 + (f"; {descartadas} descartadas" if descartadas else "")
                 + (f"; en {ajustadas} se dejaron fuera columnas constantes o colineales en su submuestra "
                    f"({', '.join(columnas)}), que en esas corridas no tienen aristas" if ajustadas else "") + ".")
    else:
        texto = f"Las {resultado.corridas_totales} corridas fueron válidas, sin quitar columnas."
    registro.anotar("pc", "corridas", valor, texto, advertencia=bool(descartadas))


def _anotar_reglas(registro: _Registro, modelo, configuracion, explicita: dict[str, Any]) -> None:
    """Qué reglas de prescripción se usaron, el margen de seguridad (con su motivo) y si se aplica a la meta."""
    from pcapp_nucleo.prescripcion import MARGEN_SEGURIDAD, es_meta_por_defecto

    if configuracion.v07:
        registro.anotar("configuracion_prescripcion", "reglas", configuracion.reglas,
                        "Reglas de prescripción de la v0.7: cambio máximo de al menos un paso, μ adaptativo, éxito con "
                        "margen numérico y meta efectiva con margen de seguridad.", "v0.6")
    else:
        registro.anotar("configuracion_prescripcion", "reglas", configuracion.reglas,
                        "Reglas de prescripción anteriores a la v0.7 (pedidas en las decisiones).", "v0.7", advertencia=True)
    if configuracion.v07 and "margen_seguridad" not in explicita:
        registro.anotar(
            "configuracion_prescripcion", "margen_seguridad", configuracion.margen_seguridad,
            f"Margen de seguridad δ = {MARGEN_SEGURIDAD:g} (valor PROVISIONAL, pendiente de confirmar con el asesor). Las "
            "estimaciones suponen que no hay confusores sin medir; para cubrir ese riesgo el sistema apunta a una meta "
            "efectiva = min(meta pedida + δ, techo) y, si no la alcanza, a la pedida (y lo marca). Contra la verdad, con "
            "un confusor latente: en el sintético de permanencia (meta 0,80) el éxito verdadero pasó de 37,8 % con δ = 0 "
            "a 48,3 % con δ = 0,10, y en el banco B de 6,2 % a 30,5 %; con δ = 0,15 ya no mejoraba.",
        )
    if configuracion.v07 and configuracion.margen_seguridad > 0:
        if es_meta_por_defecto(modelo, configuracion.objetivo):
            registro.anotar(
                "configuracion_prescripcion", "margen_aplicado", 0.0,
                "La meta es la de por defecto (umbral de decisión ± 0,1, o mediana + 0,1·rango si el objetivo es "
                "continuo), que ya incluye un margen respecto del umbral: no se le suma δ y la meta efectiva es la "
                "pedida. δ solo se aplica a una meta fijada explícitamente.",
                configuracion.margen_seguridad,
            )
        else:
            registro.anotar(
                "configuracion_prescripcion", "margen_aplicado", configuracion.margen_seguridad,
                f"La meta se fijó explícitamente ({configuracion.objetivo.valor:g}): se apunta a una meta efectiva con "
                f"δ = {configuracion.margen_seguridad:g} (recortada al techo) y, si no se alcanza, a la pedida.",
                0.0,
            )


def _motivo_accion(modelo, configuracion, variable: str) -> str:
    from pcapp_nucleo.prescripcion.configuracion import salto_minimo

    if not configuracion.v07:
        return "Restricciones por defecto de la acción (ninguna explícita en las decisiones)."
    a = configuracion.acciones.get(variable)
    if a is None or a.cambio_maximo is None:
        return "Restricciones por defecto de la acción (ninguna explícita en las decisiones): sin límites de cambio."
    salto = salto_minimo(modelo, variable, a.paso)
    motivo = ("Restricciones por defecto (ninguna explícita): el rango de train como límites y un cambio máximo del 25 % "
              "del rango")
    if salto and a.cambio_maximo <= salto + 1e-9:
        motivo += (f", subido a {a.cambio_maximo:g} para permitir al menos un paso (el 25 % del rango era menor que un "
                   "paso y la variable habría quedado congelada)")
    return motivo + "."


def _etapa_modelo_causal(contenido: dict[str, Any], preparados, politicas: PoliticasEntrenamiento,
                         recomendacion: dict[str, Any], decisiones: dict[str, Any], registro: _Registro, avance, cancelar):
    """Etapa 6: orienta (política ``aristas_sin_orientar``), comprueba la aplicabilidad y construye el modelo causal.

    Devuelve ``(contenido, modelo_json, evaluacion_modelo, version)``; ``contenido`` es el ``resultado.json`` final."""
    from pcapp_nucleo import etapas
    from pcapp_nucleo.causal import (
        ConstruccionCancelada, ContextoResultado, ErrorConfiguracionCausal, ErrorModeloCausal, construir_modelo,
        configuracion_desde_diccionario as causal_desde_diccionario, evaluar_aplicabilidad,
    )
    from pcapp_nucleo.causal.aplicabilidad import BLOQUEANTE
    from pcapp_nucleo.causal.subgrafo import subgrafo_objetivo
    from pcapp_nucleo.reagregacion import ErrorReagregacion, reagregar

    objetivo = preparados.objetivo
    version = 1
    bloqueantes = [p for p in evaluar_aplicabilidad(contenido, preparados) if p.severidad == BLOQUEANTE]
    if any(p.codigo == "ARISTA_SIN_ORIENTAR" for p in bloqueantes):
        sin_orientar = subgrafo_objetivo(contenido["variables"], contenido["aristas"], objetivo).sin_orientar
        if politicas.aristas_sin_orientar == "fallar":
            raise ErrorPolitica(
                "PC dejó aristas sin orientar en el subgrafo del objetivo: "
                + ", ".join(f"{a} — {b}" for a, b in sin_orientar)
                + ". Oriéntelas (conocimiento previo) o use la política aristas_sin_orientar = 'por_ajuste'.",
                "modelo_causal", {"aristas": sin_orientar},
            )
        from pcapp_nucleo.orientacion_ajuste import ErrorOrientacion, orientar_por_ajuste

        try:
            orientaciones = orientar_por_ajuste(contenido, preparados.train, objetivo, politicas.modificables)
            contenido = reagregar(
                contenido, contenido["agregacion"]["umbral_frecuencia"],
                [*contenido["agregacion"].get("orientaciones_manuales", []), *(o.a_orientacion_manual() for o in orientaciones)],
            ).contenido
        except (ErrorOrientacion, ErrorReagregacion) as error:
            raise ErrorEntrenamiento(f"No se pudieron orientar las aristas: {error}", "modelo_causal") from error
        version = 2  # como en la app: orientar crea una versión nueva del resultado de PC
        for o in orientaciones:
            motivo = "Orientada automáticamente: " + o.motivo
            if o.en_camino_modificable:
                motivo += " Está en un camino de una variable modificable al objetivo: revísela."
            registro.anotar("modelo_causal", f"orientacion:{o.origen}->{o.destino}",
                            {"origen": o.origen, "destino": o.destino, "diferencia_bic": o.diferencia_bic},
                            motivo, {"origen": o.destino, "destino": o.origen}, o.advertencia)
        bloqueantes = [p for p in evaluar_aplicabilidad(contenido, preparados) if p.severidad == BLOQUEANTE]
    if bloqueantes:
        error = ErrorEntrenamiento(
            "El grafo no admite un modelo causal: " + " ".join(p.mensaje for p in bloqueantes), "modelo_causal",
            a_diccionario_serializable(bloqueantes),
        )
        error.grafo = contenido
        raise error
    try:
        configuracion_causal = causal_desde_diccionario(decisiones["modelo_causal"]) if decisiones.get("modelo_causal") else None
    except ErrorConfiguracionCausal as error:
        raise ErrorEntrenamiento(f"La configuración del modelo causal no es válida: {error}", "modelo_causal") from error
    try:
        modelo_json, evaluacion_modelo = construir_modelo(
            contenido, preparados, etapas.diagnosticos_para_modelo(recomendacion), configuracion_causal,
            ContextoResultado(version, _sha256_json(contenido)),
            progreso=lambda h, t, _m: avance(h, t, "Mecanismo"), cancelacion=cancelar,
        )
    except ConstruccionCancelada as error:
        raise EntrenamientoCancelado() from error
    except ErrorModeloCausal as error:
        fallo = ErrorEntrenamiento(f"No se pudo construir el modelo causal: {error}", "modelo_causal")
        fallo.grafo = contenido
        raise fallo from error
    return contenido, modelo_json, evaluacion_modelo, version


# --- Entrenamiento ---------------------------------------------------------------------------------------------


def entrenar(
    datos: str | Path | pd.DataFrame,
    decisiones: dict[str, Any],
    politicas: PoliticasEntrenamiento | dict[str, Any] | None = None,
    opciones: OpcionesEntrenamiento | dict[str, Any] | None = None,
    progreso: Progreso | None = None,
    cancelar: Any = None,
    salida: str | Path | None = None,
) -> ResultadoEntrenamiento:
    """Entrena de punta a punta y exporta el artefacto ``.scotty`` (formato 4) en ``salida``.

    ``decisiones``: el contenido de ``decisiones.json`` (ver ``docs/entrenar_sin_interfaz.md``). ``politicas`` y
    ``opciones`` pueden venir aparte o dentro de ``decisiones`` (claves ``politicas`` y ``opciones``).
    ``progreso(etapa, avance_0_a_1, mensaje)`` se llama al empezar y terminar cada etapa, tras cada corrida del
    bootstrap y tras cada bloque de casos de la calibración y de la evaluación. ``cancelar`` es un objeto con
    ``is_set()`` (p. ej. ``threading.Event``): se revisa entre etapas, entre corridas y entre bloques.

    Raises:
        ErrorPolitica: falta una decisión explícita (clases positivas, modificables, supuestos).
        ErrorEntrenamiento: una etapa no puede completarse (el mensaje dice cuál y por qué).
        EntrenamientoCancelado: se canceló; no queda ningún archivo parcial.
    """
    from pcapp_nucleo import etapas

    if not isinstance(decisiones, dict):
        raise ErrorEntrenamiento("Las decisiones deben ser un objeto JSON.")
    desconocidas = sorted(set(decisiones) - CLAVES_DECISIONES)
    if desconocidas:
        raise ErrorEntrenamiento(f"Claves desconocidas en las decisiones: {', '.join(desconocidas)}.")
    if politicas is None:
        politicas = decisiones.get("politicas")
    politicas = politicas if isinstance(politicas, PoliticasEntrenamiento) else politicas_desde_diccionario(politicas)
    if opciones is None:
        opciones = decisiones.get("opciones")
    opciones = opciones if isinstance(opciones, OpcionesEntrenamiento) else opciones_desde_diccionario(opciones)
    if opciones.hasta not in HASTA:
        raise ErrorEntrenamiento(f"opciones.hasta debe ser null, 'pc' o 'modelo_causal' (vale {opciones.hasta!r}).")
    _validar_politicas(politicas)
    objetivo = decisiones.get("objetivo")
    if not objetivo:
        raise ErrorEntrenamiento("Falta 'objetivo' en las decisiones.")
    if salida is None and opciones.hasta is None:
        raise ErrorEntrenamiento("Falta la ruta de salida del artefacto.")

    avisar = progreso or (lambda *_: None)
    registro = _Registro(politicas)
    tiempos: dict[str, float] = {}
    inicio_etapa = [0.0]
    actual = [ETAPAS[0]]

    def cancelado() -> bool:
        return cancelar is not None and cancelar.is_set()

    def comprobar() -> None:
        if cancelado():
            raise EntrenamientoCancelado()

    def empezar(etapa: str, mensaje: str) -> None:
        comprobar()
        actual[0], inicio_etapa[0] = etapa, time.perf_counter()
        avisar(etapa, 0.0, mensaje)

    def terminar(mensaje: str) -> None:
        tiempos[actual[0]] = round(time.perf_counter() - inicio_etapa[0], 3)
        avisar(actual[0], 1.0, mensaje)

    def avance(hechos: int, total: int, texto: str) -> None:
        avisar(actual[0], (hechos / total) if total else 1.0, f"{texto} {hechos}/{total}")

    temporal = Path(tempfile.mkdtemp(prefix="scotty_entrenar_"))
    calculo = calcular_procesos(opciones.max_procesos, opciones.reserva_mb)
    grupo = _GrupoPerezoso(calculo.procesos) if calculo.procesos > 1 else None
    registro.anotar("recursos", "procesos", calculo.procesos, calculo.motivo)
    terminado_bien = False
    try:
        # 1. Carga ---------------------------------------------------------------------------------------
        from pcapp_nucleo.carga import ErrorCarga, cargar_dataset
        from pcapp_nucleo.preparacion import OrigenDatos, calcular_sha256

        empezar("carga", "Cargando el dataset")
        if isinstance(datos, pd.DataFrame):
            df, origen = datos.copy(), OrigenDatos(archivo="datos", hoja=decisiones.get("hoja"), sha256=None)
            archivo = "datos"
        else:
            ruta = Path(datos).expanduser()
            try:
                df = cargar_dataset(ruta, hoja=decisiones.get("hoja"))
            except (ErrorCarga, OSError) as error:
                raise ErrorEntrenamiento(f"No se puede leer el dataset: {error}", "carga") from error
            origen = OrigenDatos(archivo=ruta.name, hoja=decisiones.get("hoja"), sha256=calcular_sha256(ruta))
            archivo = ruta.name
        if objetivo not in df.columns:
            raise ErrorEntrenamiento(f"El objetivo '{objetivo}' no es una columna del dataset.", "carga")
        terminar(f"{len(df)} filas, {df.shape[1]} columnas")

        # 2. Revisión ------------------------------------------------------------------------------------
        from pcapp_nucleo.analisis import analizar_dataset

        empezar("revision", "Revisando el dataset")
        analisis = analizar_dataset(df, objetivo)
        if not analisis.valido:
            errores = [f"{p.codigo}: {p.mensaje}" for p in analisis.validacion.errores]
            raise ErrorEntrenamiento("El dataset no es válido: " + "; ".join(errores), "revision", errores)
        informe = analisis.informe
        terminar(f"{len(informe.hallazgos)} hallazgos")

        # 3. Preparación ---------------------------------------------------------------------------------
        from pcapp_nucleo.preparacion import (
            ErrorPreparacion, preparar, receta_a_diccionario, separacion_desde_diccionario, separacion_sugerida,
        )

        empezar("preparacion", "Aplicando las decisiones de preparación")
        preparacion = decisiones.get("preparacion") or {}
        decisiones_usuario = _decisiones_preparacion(informe, objetivo, preparacion, politicas, registro)
        decisiones_usuario = _aplicar_esquema(df, objetivo, informe, decisiones_usuario, decisiones.get("esquema"),
                                              preparacion, registro)
        decisiones_usuario = _con_conocimiento_previo(decisiones_usuario, decisiones.get("conocimiento_previo"))
        if preparacion.get("separacion") is not None:
            separacion = separacion_desde_diccionario(preparacion["separacion"])
        else:
            separacion = separacion_sugerida(decisiones_usuario)
            registro.anotar("preparacion", "separacion", separacion, "Separación sugerida por las decisiones (la misma que propone la app).")
        try:
            preparados = preparar(df, objetivo, decisiones_usuario, origen=origen, separacion=separacion)
        except ErrorPreparacion as error:
            raise ErrorEntrenamiento(f"La preparación falló: {error}", "preparacion") from error
        try:
            etapas.exigir_columnas_permitidas(preparados.columnas)
        except etapas.ErrorDemasiadasColumnas as error:
            raise ErrorEntrenamiento(error.limite.mensaje, "preparacion", {"columnas": error.limite.columnas}) from error
        _modificables_validos(preparados, politicas.modificables)
        terminar(f"{len(preparados.train)} filas de train, {len(preparados.test)} de test")

        # 4. Selección de prueba ---------------------------------------------------------------------------
        from pcapp_nucleo.seleccion_prueba import recomendar_prueba

        empezar("seleccion_prueba", "Recomendando la prueba de independencia")
        recomendacion = a_diccionario_serializable(recomendar_prueba(preparados, estimar=opciones.estimar_tiempo))
        _anotar_estimacion(registro, recomendacion, opciones.estimar_tiempo)
        terminar(f"Prueba recomendada: {recomendacion['prueba']}")

        # 5. PC ------------------------------------------------------------------------------------------
        from pcapp_nucleo.pc_bootstrap import ejecutar_bootstrap
        from pcapp_nucleo.pc_config import (
            ErrorConfiguracionPC, configuracion_desde_diccionario as pc_desde_diccionario, problemas_configuracion as problemas_pc,
        )

        empezar("pc", "Configurando PC")
        plantilla = a_diccionario_serializable(etapas.plantilla_pc(preparados, recomendacion))
        cambios_pc = dict(decisiones.get("pc") or {})
        _anotar_posible_fuga(registro, cambios_pc.pop("posible_fuga", None), [str(c) for c in df.columns], objetivo)
        for clave in ("procesos", "modificables"):
            if clave in cambios_pc:
                raise ErrorEntrenamiento(
                    f"'pc.{clave}' no se fija en las decisiones: "
                    + ("use opciones.max_procesos." if clave == "procesos" else "use politicas.modificables."), "pc",
                )
        if "prueba" not in cambios_pc:
            motivos = [m["texto"] for m in recomendacion.get("motivos", []) if m.get("decisivo")]
            alternativas = [a.get("prueba") for a in recomendacion.get("alternativas", [])]
            registro.anotar("pc", "prueba", plantilla["prueba"], "Recomendación de prueba vigente. " + " ".join(motivos), alternativas)
        if "max_k" not in cambios_pc:
            _anotar_max_k(registro, recomendacion, plantilla["max_k"], opciones.estimar_tiempo)
        if "niveles" in cambios_pc:
            cambios_pc["niveles"] = _expandir_niveles(registro, cambios_pc["niveles"], preparados, [str(c) for c in df.columns])
        try:
            pc = pc_desde_diccionario({
                **plantilla, **cambios_pc, "modificables": list(politicas.modificables), "procesos": calculo.procesos,
            })
        except ErrorConfiguracionPC as error:
            raise ErrorEntrenamiento(f"La configuración de PC no es válida: {error}", "pc") from error
        errores_pc = problemas_pc(pc, list(preparados.train.columns), objetivo)
        if errores_pc:
            raise ErrorEntrenamiento("La configuración de PC no es válida: " + "; ".join(e.mensaje for e in errores_pc), "pc")
        _anotar_conocimiento(registro, preparados, pc)

        def progreso_pc(hechas: int, total: int, _segundos: float) -> None:
            avance(hechas, total, "Corrida")

        resultado_pc = ejecutar_bootstrap(preparados, pc, progreso=progreso_pc, cancelacion=cancelar, ejecutor=grupo)
        comprobar()
        if not resultado_pc.completo:
            raise ErrorEntrenamiento(
                f"El bootstrap no terminó: {resultado_pc.corridas_completadas} de {resultado_pc.corridas_totales} corridas.", "pc",
            )
        if resultado_pc.ejecucion is not None:
            registro.anotar("pc", "modo_ejecucion", resultado_pc.ejecucion.modo_usado, resultado_pc.ejecucion.motivo)
        _anotar_corridas(registro, resultado_pc)
        carpeta_pc = temporal / "pc"
        carpeta_pc.mkdir()
        caracterizacion = etapas.cerrar_analisis_pc(
            carpeta_pc, preparados, pc, resultado_pc, etapas.grupos_redundantes(informe.hallazgos),
        )
        contenido = json.loads((carpeta_pc / "resultado.json").read_text(encoding="utf-8"))
        terminar(caracterizacion.mensaje)

        def parcial(modelo_json: dict[str, Any] | None = None) -> ResultadoEntrenamiento:
            metricas = {
                "filas_train": len(preparados.train), "filas_test": len(preparados.test), "prueba": pc.prueba,
                "max_k": pc.max_k, "aristas": len(contenido["aristas"]), "procesos": calculo.procesos,
                "mecanismos": len(modelo_json["mecanismos"]) if modelo_json is not None else None,
            }
            return ResultadoEntrenamiento(None, registro.final(), metricas, [], None, tiempos, contenido, recomendacion,
                                          preparados, modelo_json)

        if opciones.hasta == "pc":
            terminado_bien = True
            return parcial()

        # 6. Modelo causal -------------------------------------------------------------------------------
        from pcapp_nucleo.causal import modelo_desde_diccionario
        from pcapp_nucleo.causal.aplicabilidad import BLOQUEANTE

        empezar("modelo_causal", "Comprobando si el grafo admite un modelo causal")
        try:
            contenido, modelo_json, evaluacion_modelo, version = _etapa_modelo_causal(
                contenido, preparados, politicas, recomendacion, decisiones, registro, avance, cancelar)
        except ErrorEntrenamiento as error:
            error.grafo = error.grafo or contenido
            raise
        modelo = modelo_desde_diccionario(modelo_json, preparados.train)
        terminar(f"{len(modelo_json['mecanismos'])} mecanismos")
        if opciones.hasta == "modelo_causal":
            terminado_bien = True
            return parcial(modelo_json)

        # 7. Configuración de la prescripción -----------------------------------------------------------
        from pcapp_nucleo.prescripcion import evaluar_prescribibilidad, problemas_configuracion

        empezar("configuracion_prescripcion", "Configurando la prescripción")
        configuracion = _configuracion_prescripcion(modelo, politicas, decisiones.get("prescripcion") or {}, registro)
        errores = problemas_configuracion(modelo, configuracion)
        if errores:
            raise ErrorEntrenamiento(
                "La configuración de la prescripción no es válida: " + "; ".join(f"{e.campo}: {e.mensaje}" for e in errores),
                "configuracion_prescripcion", a_diccionario_serializable(errores),
            )
        bloq = [p for p in evaluar_prescribibilidad(modelo, configuracion) if p.severidad == BLOQUEANTE]
        if bloq:
            raise ErrorEntrenamiento("No se puede prescribir: " + " ".join(p.mensaje for p in bloq), "configuracion_prescripcion")
        contenido_prescripcion = etapas.contenido_prescripcion(modelo, configuracion, preparados.train)
        terminar(f"{len(configuracion.acciones)} variables prescriptivas")

        # 8. Calibración de μ ------------------------------------------------------------------------------
        from pcapp_nucleo.prescripcion import CalibracionCancelada, calibrar_mu

        empezar("calibracion", "Calibrando μ en train")
        mu, origen_mu = etapas.mu_efectivo(contenido_prescripcion)
        if origen_mu == "automatico":
            try:
                calibracion = calibrar_mu(
                    modelo, preparados.train, configuracion, progreso=lambda h, t: avance(h, t, "Caso"),
                    cancelacion=cancelar, ejecutor=grupo,
                )
            except CalibracionCancelada as error:
                raise EntrenamientoCancelado() from error
            contenido_prescripcion = etapas.con_calibracion(contenido_prescripcion, calibracion)
            mu = calibracion.mu
            if calibracion.motivo is not None:  # reglas v0.7
                registro.anotar(
                    "calibracion", "mu", mu, calibracion.motivo + (f" {calibracion.advertencia}" if calibracion.advertencia else ""),
                    [p.mu for p in calibracion.rejilla if p.mu != mu], advertencia=bool(calibracion.advertencia),
                )
                for i, texto in enumerate(calibracion.ampliaciones or []):
                    registro.anotar("calibracion", f"ampliacion:{i + 1}", None, texto)
            else:
                registro.anotar(
                    "calibracion", "mu", mu,
                    f"El mayor μ de la rejilla con éxito ≥ {100 * calibracion.exito_requerido:.0f} % de los {calibracion.alcanzables} "
                    "casos alcanzables de train." if not calibracion.advertencia else calibracion.advertencia,
                    [p.mu for p in calibracion.rejilla if p.mu != mu], advertencia=bool(calibracion.advertencia),
                )
            terminar(f"μ = {mu:g}")
        else:
            terminar(f"μ fijado en las decisiones: {mu:g}")

        # 9. Evaluación del prescriptor ------------------------------------------------------------------
        from pcapp_nucleo.prescripcion import LoteCancelado, evaluar_prescriptor, referencia_desde_diccionario

        evaluaciones = []
        evaluacion = None
        empezar("evaluacion", "Evaluando el prescriptor en test")
        if opciones.evaluar:
            try:
                evaluacion = evaluar_prescriptor(
                    modelo, preparados.test, configuracion, mu, referencia_desde_diccionario(contenido_prescripcion["referencia"]),
                    progreso=lambda h, t: avance(h, t, "Caso"), cancelacion=cancelar, ejecutor=grupo, train=preparados.train,
                    modo=opciones.evaluacion,
                )
            except LoteCancelado as error:
                raise EntrenamientoCancelado() from error
            if opciones.evaluacion == "rapida":
                registro.anotar(
                    "evaluacion", "modo", "rapida",
                    f"Evaluación rápida: {evaluacion.casos} casos de test (muestra estratificada por la distancia a la meta, "
                    f"de {evaluacion.casos_no_cumplen} que no la cumplen); solo la prescripción base. El comparador de "
                    "métodos y las sensibilidades quedan para la evaluación completa (opciones.evaluacion = 'completa').",
                    "completa",
                )
            meta = etapas.meta_evaluacion(1, evaluacion, mu, configuracion, modelo)
            evaluaciones.append((meta, a_diccionario_serializable(evaluacion)))
            terminar(f"Éxito en el {100 * evaluacion.tasa_exito:.1f} % de {evaluacion.casos} casos")
        else:
            terminar("Sin evaluación (opciones.evaluar = false)")
        if grupo is not None:
            grupo.cerrar()

        # 10. Exportación ----------------------------------------------------------------------------------
        from pcapp_nucleo.artefacto.exportar import (
            ErrorExportacion, ExportacionCancelada, ProyectoParaExportar, exportar_artefacto_completo,
        )

        empezar("exportacion", "Exportando el artefacto")
        final = registro.final()
        proyecto = ProyectoParaExportar(
            id=hashlib.sha256(f"{archivo}|{origen.sha256}|{objetivo}".encode()).hexdigest()[:32],
            nombre=opciones.nombre or Path(archivo).stem, archivo_original=archivo,
            receta=receta_a_diccionario(preparados.receta), modelo_causal=modelo_json, evaluacion_modelo=evaluacion_modelo,
            prescripcion=contenido_prescripcion, original=df, evaluaciones=evaluaciones, registro_decisiones=final,
        )
        try:
            exportado = exportar_artefacto_completo(
                proyecto, Path(salida), progreso=lambda h, t, m: avisar("exportacion", h / t if t else 1.0, m), cancelacion=cancelar,
                # El golden y su verificación, repartidos entre los procesos; la comparación informativa con el flujo
                # de Scotty PC solo con la evaluación completa.
                ejecutor=grupo, comparar=opciones.evaluacion == "completa",
            )
        except ExportacionCancelada as error:
            raise EntrenamientoCancelado() from error
        except ErrorExportacion as error:
            raise ErrorEntrenamiento(f"La exportación falló: {error}", "exportacion") from error
        terminar(f"Artefacto en {exportado.ruta}")
        test = (evaluacion_modelo.get("evaluacion_objetivo") or {}).get("test") or {}
        metricas = {
            "filas_train": len(preparados.train), "filas_test": len(preparados.test),
            "prueba": pc.prueba, "aristas": len(contenido["aristas"]), "mecanismos": len(modelo_json["mecanismos"]),
            "modelo_test": test, "mu": mu, "procesos": calculo.procesos,
            "tasa_exito_prescriptor": evaluacion.tasa_exito if evaluacion is not None else None,
            "casos_evaluados": evaluacion.casos if evaluacion is not None else None,
            "evaluacion": opciones.evaluacion if evaluacion is not None else None,
            "calidad": exportado.calidad,
        }
        terminado_bien = True
        return ResultadoEntrenamiento(exportado.ruta, final, metricas, exportado.advertencias, exportado.comparacion, tiempos)
    finally:
        if grupo is not None:
            grupo.cerrar(terminar=not terminado_bien)
        shutil.rmtree(temporal, ignore_errors=True)
