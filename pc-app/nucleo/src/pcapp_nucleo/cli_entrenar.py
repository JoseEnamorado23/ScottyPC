"""Comando ``entrenar``: de un CSV a un artefacto ``.scotty`` sin interfaz (``pcapp_nucleo.entrenamiento``)."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import TextIO

from pcapp_nucleo.cli_comun import SALIDA_CORRECTA, SALIDA_ERROR, SEPARADOR, error

SALIDA_CANCELADO = 130


def ejecutar_entrenar(
    csv: Path, ruta_decisiones: Path, salida: Path, max_procesos: int | None = None, sin_evaluacion: bool = False,
    sin_estimacion: bool = False, evaluacion: str | None = None,
) -> int:
    """Entrena con las decisiones de ``ruta_decisiones`` y escribe el artefacto en ``salida``. Ctrl+C cancela
    sin dejar archivos a medias."""
    from pcapp_nucleo.entrenamiento import ETAPAS, EntrenamientoCancelado, ErrorEntrenamiento, entrenar, opciones_desde_diccionario

    try:
        decisiones = json.loads(ruta_decisiones.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as problema:
        error(f"Error: no se pueden leer las decisiones '{ruta_decisiones}': {problema}")
        return SALIDA_ERROR
    if not isinstance(decisiones, dict):
        error("Error: las decisiones deben ser un objeto JSON.")
        return SALIDA_ERROR
    opciones = dict(decisiones.get("opciones") or {})
    if max_procesos is not None:
        opciones["max_procesos"] = max_procesos
    if sin_evaluacion:
        opciones["evaluar"] = False
    if sin_estimacion:
        opciones["estimar_tiempo"] = False
    if evaluacion is not None:
        opciones["evaluacion"] = evaluacion

    ultimo = {"etapa": None, "momento": 0.0}

    def progreso(etapa: str, avance: float, mensaje: str) -> None:
        ahora = time.monotonic()
        # Una línea al empezar y terminar cada etapa; en medio, como mucho una por segundo.
        if avance in (0.0, 1.0) or etapa != ultimo["etapa"] or ahora - ultimo["momento"] >= 1.0:
            numero = ETAPAS.index(etapa) + 1 if etapa in ETAPAS else 0
            print(f"[{numero}/{len(ETAPAS)} {etapa}] {100 * avance:5.1f} % {mensaje}", file=sys.stderr, flush=True)
            ultimo.update(etapa=etapa, momento=ahora)

    cancelar = threading.Event()
    try:
        resultado = entrenar(
            csv, decisiones, opciones=opciones_desde_diccionario(opciones), progreso=progreso, cancelar=cancelar, salida=salida,
        )
    except KeyboardInterrupt:
        cancelar.set()
        error("Cancelado: no se escribió ningún artefacto.")
        return SALIDA_CANCELADO
    except EntrenamientoCancelado:
        error("Cancelado: no se escribió ningún artefacto.")
        return SALIDA_CANCELADO
    except ErrorEntrenamiento as problema:
        etapa = f" (etapa {problema.etapa})" if problema.etapa else ""
        error(f"Error{etapa}: {problema}")
        return SALIDA_ERROR

    m = resultado.metricas
    lineas = ["", SEPARADOR, "ENTRENAMIENTO COMPLETADO", SEPARADOR, "", f"Artefacto: {resultado.ruta}",
              f"Procesos: {m['procesos']}", f"Prueba de PC: {m['prueba']}", f"μ: {m['mu']:g}"]
    if m.get("tasa_exito_prescriptor") is not None:
        lineas.append(f"Éxito del prescriptor en test: {100 * m['tasa_exito_prescriptor']:.1f} % de {m['casos_evaluados']} casos"
                      + (" (evaluación rápida)" if m.get("evaluacion") == "rapida" else ""))
    if m.get("calidad"):
        calidad = m["calidad"]
        lineas.append(f"Calidad: {calidad['nivel'].upper()}")
        lineas += [f"  - [{motivo['severidad']}] {motivo['texto']}" for motivo in calidad["motivos"]]
    lineas += ["", "Tiempo por etapa:"] + [f"- {e}: {s:.1f} s" for e, s in resultado.segundos_por_etapa.items()]
    advertencias = resultado.registro.advertencias
    lineas += ["", f"Decisiones automáticas registradas: {len(resultado.registro.decisiones)} ({len(advertencias)} para revisar)"]
    lineas += [f"- [{d.etapa}] {d.clave}: {d.motivo}" for d in advertencias]
    if resultado.advertencias_exportacion:
        lineas += ["", "Advertencias del artefacto:"] + [f"- {a.mensaje}" for a in resultado.advertencias_exportacion]
    imprimir("\n".join(lineas))
    return SALIDA_CORRECTA


def imprimir(texto: str, archivo: TextIO | None = None) -> None:
    """``print`` que no falla en una consola que no puede codificar un carácter (cp1252 de Windows y «μ»):
    lo escribe escapado (``\\u03bc``), como Python ya hace en la salida de error. Cuando se imprime el
    resumen, el artefacto ya está escrito: un carácter no puede convertir el entrenamiento en un error."""
    archivo = archivo if archivo is not None else sys.stdout
    try:
        print(texto, file=archivo)
    except UnicodeEncodeError:
        codificacion = getattr(archivo, "encoding", None) or "ascii"
        print(texto.encode(codificacion, "backslashreplace").decode(codificacion), file=archivo)
