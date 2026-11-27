"""Pasos del flujo que comparten el servidor de Scotty PC y ``entrenar`` (una sola copia de cada decisión).

Antes de la v0.7 vivían en el servidor (``pcapp_servidor.flujo``, ``flujo_causal`` y ``flujo_prescripcion``);
ahora el servidor los llama desde aquí y ``pcapp_nucleo.entrenamiento`` también, así el entrenamiento sin
interfaz decide exactamente lo mismo que la app.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pcapp_nucleo.artefacto.cargar import mu_efectivo
from pcapp_nucleo.caracterizacion import Caracterizacion, caracterizar
from pcapp_nucleo.exportacion import exportar
from pcapp_nucleo.modelos import TipoHallazgo
from pcapp_nucleo.pc_bootstrap import ResultadoBootstrap, agregar, matriz_spearman
from pcapp_nucleo.pc_config import ConfiguracionPC, configuracion_por_defecto
from pcapp_nucleo.preparacion import DatosPreparados, LimiteColumnas, evaluar_columnas
from pcapp_nucleo.utilidades import a_diccionario_serializable

__all__ = [
    "ErrorDemasiadasColumnas", "cerrar_analisis_pc", "contenido_prescripcion", "diagnosticos_para_modelo",
    "exigir_columnas_permitidas", "grupos_redundantes", "meta_evaluacion", "mu_efectivo", "plantilla_pc",
    "prueba_para_pc",
]


def ahora() -> str:
    """Fecha ISO-8601 en UTC, como la que guarda el servidor."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- Preparación -----------------------------------------------------------------------------------------


class ErrorDemasiadasColumnas(Exception):
    """Hay demasiadas columnas para PC (el servidor responde 409 ``DEMASIADAS_COLUMNAS``)."""

    def __init__(self, limite: LimiteColumnas) -> None:
        super().__init__(limite.mensaje)
        self.limite = limite


def exigir_columnas_permitidas(columnas) -> LimiteColumnas:
    """Límite de columnas para PC; ``bloqueado`` impide la recomendación de prueba y el análisis.

    Raises:
        ErrorDemasiadasColumnas: si el estado es ``bloqueado``.
    """
    limite = evaluar_columnas(columnas)
    if limite.estado == "bloqueado":
        raise ErrorDemasiadasColumnas(limite)
    return limite


def grupos_redundantes(hallazgos: list[Any]) -> list[list[str]]:
    """Columnas de cada hallazgo ``grupo_redundante`` (objetos ``Hallazgo`` o sus diccionarios)."""
    salida = []
    for h in hallazgos:
        tipo = h["tipo"] if isinstance(h, dict) else h.tipo
        if tipo == TipoHallazgo.GRUPO_REDUNDANTE:
            salida.append(list(h["columnas_involucradas"] if isinstance(h, dict) else h.columnas_involucradas))
    return salida


# --- PC ---------------------------------------------------------------------------------------------------


def prueba_para_pc(datos: DatosPreparados, recomendacion: dict[str, Any] | None) -> tuple[str, int | None, str]:
    """(prueba, max_k, motivo) para la plantilla de PC: la de la recomendación vigente si la hay (con su
    ``max_k_sugerido``); si no, la recomendada sin estimar tiempos y sin ``max_k``."""
    if recomendacion is not None:
        return recomendacion["prueba"], recomendacion.get("max_k_sugerido"), "recomendación de prueba vigente"
    from pcapp_nucleo.seleccion_prueba import recomendar_prueba

    return recomendar_prueba(datos, estimar=False).prueba, None, "recomendación sin estimación (no había una vigente)"


def plantilla_pc(datos: DatosPreparados, recomendacion: dict[str, Any] | None) -> ConfiguracionPC:
    """Todas las variables en un nivel y el objetivo al final, con la prueba de ``prueba_para_pc``."""
    prueba, max_k, _ = prueba_para_pc(datos, recomendacion)
    return configuracion_por_defecto(list(datos.train.columns), datos.objetivo, prueba, max_k)


def cerrar_analisis_pc(
    carpeta: str | Path, datos: DatosPreparados, configuracion: ConfiguracionPC, resultado: ResultadoBootstrap,
    grupos: list[list[str]],
) -> Caracterizacion:
    """Tras un bootstrap completo: Spearman, agregación, caracterización y ``resultado.json`` en ``carpeta``."""
    spearman = matriz_spearman(datos.train, resultado.variables)
    grafo = agregar(resultado, datos, configuracion, spearman)
    caracterizacion = caracterizar(grafo, resultado, configuracion.modificables, grupos)
    exportar(carpeta, configuracion, datos.receta, resultado, grafo, caracterizacion, spearman)
    return caracterizacion


# --- Modelo causal ----------------------------------------------------------------------------------------


def diagnosticos_para_modelo(recomendacion: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Diagnósticos de monotonía para el modelo causal: los de la recomendación vigente, o ninguno."""
    if recomendacion is None:
        return []
    return list(recomendacion.get("diagnosticos", []))


# --- Prescripción -----------------------------------------------------------------------------------------


def contenido_prescripcion(modelo, configuracion, train) -> dict[str, Any]:
    """``prescripcion.json`` recién guardado (sin calibrar): configuración, modelo ligado y referencia."""
    from pcapp_nucleo.prescripcion import ajustar_referencia

    referencia = ajustar_referencia(train, modelo.objetivo, modelo.binario)
    return {
        "configuracion": a_diccionario_serializable(configuracion),
        "modelo_causal": {"huella": modelo.datos["huella"], "version_resultado": modelo.datos["resultado_pc"]["version"]},
        "referencia": a_diccionario_serializable(referencia),
        "calibracion": None,
        "semilla": modelo.semilla,
        "guardada_en": ahora(),
    }


def con_calibracion(contenido: dict[str, Any], calibracion) -> dict[str, Any]:
    return {**contenido, "calibracion": {**a_diccionario_serializable(calibracion), "calibrada_en": ahora()}}


def meta_evaluacion(numero: int, evaluacion, mu: float, configuracion, modelo) -> dict[str, Any]:
    """``meta.json`` de una evaluación del prescriptor."""
    return {
        "numero": numero, "casos": evaluacion.casos, "mu": mu, "optimizador": configuracion.optimizador,
        "tasa_exito": evaluacion.tasa_exito, "huella_modelo": modelo.datos["huella"], "creado_en": ahora(),
    }
