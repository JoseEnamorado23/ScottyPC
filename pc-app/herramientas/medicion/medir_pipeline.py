"""Medición de tiempo y memoria del pipeline completo de Scotty PC SIN interfaz (CSV → .scotty).

Llama directamente al núcleo (``pcapp_nucleo``), no al servidor. Cada corrida (dataset × tamaño)
se ejecuta en un subproceso *trabajador*; el proceso *orquestador* lo vigila:

- muestrea cada 100 ms la RSS del trabajador y la de todo su árbol (procesos de PC y de la
  prescripción incluidos) y la memoria libre del sistema;
- atribuye cada muestra a la etapa en curso (el trabajador anuncia el inicio y el fin de cada etapa
  por su salida estándar, una línea JSON por evento);
- aborta la corrida (termina el árbol) si el árbol supera ``--limite-rss-mb`` o si el sistema queda
  con menos de ``--minimo-libre-mb`` libres, o si una etapa supera ``--limite-etapa-s``, y registra
  en qué etapa se cortó y con cuánta memoria.

Los resultados solo contienen cifras agregadas (tiempos, memoria, número de variables, prueba,
códigos de problemas); nunca filas de datos. Los archivos intermedios (resultado de PC, .scotty)
van a una carpeta temporal FUERA del repositorio y se borran al terminar cada corrida.

Configuración: la de la aplicación por defecto (100 corridas de bootstrap). Lo que la aplicación
deja al usuario y no tiene valor por defecto se resuelve así, y queda registrado en el resultado:

- decisiones: las acciones sugeridas por el núcleo (``generar_plantilla``); si el objetivo tiene más
  de dos clases, se agrupa con la agrupación propuesta por el núcleo (sin ella el modelo causal se
  bloquea por objetivo multiclase);
- modificables: todas las variables (la configuración por defecto no marca ninguna y la prescripción
  se bloquearía);
- supuestos de la prescripción: confirmados para todas las prescriptivas;
- aristas sin orientar que bloquean el modelo causal: se orientan con una heurística SOLO DE
  MEDICIÓN (hacia el objetivo si lo tocan; si no, en la dirección dirigida más frecuente en el
  bootstrap; empate: orden alfabético). No es una recomendación.

Uso (desde pc-app/, con el entorno del núcleo):

    nucleo/.venv/Scripts/python.exe herramientas/medicion/medir_pipeline.py \
        --corrida factores:completo --corrida dropout:500 [--procesos 1] [--sin-estimar]

``--procesos 1`` (por defecto) ejecuta todo en un proceso. Con ``--procesos N`` PC usa su modo
adaptativo con hasta N procesos y la calibración y la evaluación reparten bloques entre N procesos
(como el servidor).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

AQUI = Path(__file__).resolve().parent
PC_APP = AQUI.parents[1]
DATOS_WEB = Path(r"C:\Users\PC\Desktop\DatosWeb")

DATASETS = {
    "dropout": {"archivo": "DropOut.csv", "carpeta": "datosweb", "objetivo": "Target"},
    "factores": {"archivo": "ResearchInformation3_listo.csv", "carpeta": "datosweb", "objetivo": "Clase"},
    "xapi": {"archivo": "xAPI-Edu-Data.csv", "carpeta": "datosweb", "objetivo": "Class"},
    "permanencia": {
        "archivo": "permanencia_ucc.csv",
        "carpeta": str(PC_APP / "datasets_sinteticos" / "permanencia_ucc" / "salidas"),
        "objetivo": "permanece",
    },
}

ETAPAS = (
    "carga", "revision", "decisiones_preparacion", "seleccion_prueba", "pc_bootstrap", "modelo_causal",
    "contrafactuales", "prescripcion_calibracion", "evaluacion", "exportacion",
)
MB = 2 ** 20


def ruta_dataset(nombre: str, datos_web: Path) -> Path:
    d = DATASETS[nombre]
    carpeta = datos_web if d["carpeta"] == "datosweb" else Path(d["carpeta"])
    return carpeta / d["archivo"]


# =============================================================================================
# Trabajador: ejecuta el pipeline y anuncia las etapas
# =============================================================================================


def _emitir(**evento: Any) -> None:
    print(json.dumps(evento, default=str), flush=True)


class _Etapa:
    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        self.extra: dict[str, Any] = {}

    def __enter__(self) -> "_Etapa":
        self.inicio = time.perf_counter()
        _emitir(evento="inicio", etapa=self.nombre)
        return self

    def __exit__(self, tipo, valor, traza) -> bool:
        segundos = time.perf_counter() - self.inicio
        if tipo is None:
            _emitir(evento="fin", etapa=self.nombre, segundos=round(segundos, 3), **self.extra)
        else:
            _emitir(
                evento="error", etapa=self.nombre, segundos=round(segundos, 3),
                error=f"{tipo.__name__}: {str(valor)[:400]}", **self.extra,
            )
        return False


def _progreso(etapa: str):
    ultimo = [0.0]

    def avisar(hechos: int, total: int, *_: Any) -> None:
        ahora = time.perf_counter()
        if ahora - ultimo[0] >= 2.0 or hechos == total:
            ultimo[0] = ahora
            _emitir(evento="progreso", etapa=etapa, hechos=int(hechos), total=int(total))

    return avisar


def _orientar_para_medir(contenido: dict[str, Any], objetivo: str, sin_orientar: list[tuple[str, str]]) -> list[dict]:
    """Heurística SOLO de medición para desbloquear el modelo causal (ver el docstring del módulo)."""
    por_par = {frozenset((a["origen"], a["destino"])): a for a in contenido["aristas"]}
    orientaciones = []
    for a, b in sin_orientar:
        arista = por_par[frozenset((a, b))]
        if objetivo in (a, b):
            origen = b if a == objetivo else a
            destino = objetivo
        elif arista["frecuencia_origen_destino"] > arista["frecuencia_destino_origen"]:
            origen, destino = arista["origen"], arista["destino"]
        elif arista["frecuencia_destino_origen"] > arista["frecuencia_origen_destino"]:
            origen, destino = arista["destino"], arista["origen"]
        else:
            origen, destino = sorted((a, b))
        orientaciones.append({"origen": origen, "destino": destino, "justificacion": "Heurística de medición (no es una recomendación)."})
    return orientaciones


def trabajador(args: argparse.Namespace) -> int:
    import numpy as np
    import pandas as pd

    from pcapp_nucleo.analisis import analizar_dataset
    from pcapp_nucleo.carga import cargar_dataset
    from pcapp_nucleo.modelos import TipoHallazgo
    from pcapp_nucleo.plantilla import aplicar_elecciones, generar_plantilla
    from pcapp_nucleo.preparacion import (
        OrigenDatos, calcular_sha256, evaluar_columnas, preparar, receta_a_diccionario, separacion_sugerida,
    )
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    nombre, filas = args.dataset, args.filas
    objetivo = DATASETS[nombre]["objetivo"]
    ruta = ruta_dataset(nombre, Path(args.datos_web))
    temporal = Path(args.temporal)
    temporal.mkdir(parents=True, exist_ok=True)
    if args.procesos == 0:  # la regla de pcapp_nucleo.recursos (con el tope SCOTTY_LIMITE_MEMORIA_MB del orquestador)
        from pcapp_nucleo.recursos import calcular_procesos

        calculo = calcular_procesos()
        procesos = calculo.procesos
        _emitir(evento="procesos", procesos=procesos, motivo=calculo.motivo)
    else:
        procesos = max(1, args.procesos)
    pool = None

    with _Etapa("carga") as e:
        df = cargar_dataset(ruta)
        e.extra["filas_archivo"] = int(len(df))
        if filas is not None and filas < len(df):
            df = df.sample(n=filas, random_state=42).sort_index()
        e.extra.update(filas=int(len(df)), columnas=int(df.shape[1]))

    with _Etapa("revision") as e:
        resultado = analizar_dataset(df, objetivo)
        e.extra["valido"] = bool(resultado.valido)
        if not resultado.valido:
            e.extra["errores"] = [p.codigo for p in resultado.validacion.errores]
    if not resultado.valido:
        _emitir(evento="bloqueado", etapa="revision", motivo="DATASET_NO_VALIDO")
        return 0
    informe = resultado.informe
    e.extra["hallazgos"] = len(informe.hallazgos)

    with _Etapa("decisiones_preparacion") as e:
        elecciones = {}
        for h in informe.hallazgos:
            if h.tipo == TipoHallazgo.DISTRIBUCION_OBJETIVO and len(h.evidencia.get("distribucion", [])) > 2:
                elecciones[h.identificador] = "agrupar_clases"
        decisiones = aplicar_elecciones(informe, elecciones) if elecciones else generar_plantilla(informe)
        e.extra["objetivo_agrupado"] = bool(elecciones)
        e.extra["requieren_confirmacion"] = sum(1 for a in decisiones.acciones_hallazgos.values() if a.requiere_confirmacion)
        origen = OrigenDatos(archivo=ruta.name, hoja=None, sha256=calcular_sha256(ruta))
        datos = preparar(df, objetivo, decisiones, origen=origen, separacion=separacion_sugerida(decisiones))
        limite = evaluar_columnas(datos.columnas)
        e.extra.update(
            filas_train=int(len(datos.train)), filas_test=int(len(datos.test)),
            variables=int(datos.train.shape[1] - 1), limite_columnas=limite.estado,
            tipos_finales=dict(pd.Series([m.tipo_final for m in datos.columnas if m.nombre != objetivo]).value_counts().astype(int)),
            excluidas=len(decisiones.columnas_excluidas),
        )

    from pcapp_nucleo.seleccion_prueba import recomendar_prueba

    with _Etapa("seleccion_prueba") as e:
        recomendacion = recomendar_prueba(datos, estimar=not args.sin_estimar)
        e.extra.update(
            prueba=recomendacion.prueba, max_k_sugerido=recomendacion.max_k_sugerido,
            motivos=[{"prueba": m.prueba, "decisivo": m.decisivo, "texto": m.texto[:300]} for m in recomendacion.motivos],
            proporcion_categoricas=recomendacion.proporcion_categoricas,
            no_monotonas=len(recomendacion.variables_no_monotonas), estimacion=not args.sin_estimar,
            tiempo_estimado_bootstrap_s=recomendacion.tiempo_estimado_bootstrap_s,
        )

    from dataclasses import replace

    from pcapp_nucleo.caracterizacion import caracterizar
    from pcapp_nucleo.causal import ContextoResultado, construir_modelo, evaluar_aplicabilidad, modelo_desde_diccionario
    from pcapp_nucleo.causal.aplicabilidad import BLOQUEANTE
    from pcapp_nucleo.exportacion import exportar
    from pcapp_nucleo.pc_bootstrap import agregar, crear_grupo_procesos, ejecutar_bootstrap, matriz_spearman
    from pcapp_nucleo.pc_config import configuracion_por_defecto as pc_por_defecto
    from pcapp_nucleo.reagregacion import reagregar

    variables = [c for c in datos.train.columns if c != objetivo]
    with _Etapa("pc_bootstrap") as e:
        pc = pc_por_defecto(list(datos.train.columns), objetivo, recomendacion.prueba, recomendacion.max_k_sugerido)
        pc = replace(pc, modificables=variables, procesos=procesos, corridas_bootstrap=args.corridas,
                     modo_ejecucion="secuencial" if procesos == 1 else "adaptativo")
        bootstrap = ejecutar_bootstrap(datos, pc, progreso=_progreso("pc_bootstrap"))
        spearman = matriz_spearman(datos.train, bootstrap.variables)
        grafo = agregar(bootstrap, datos, pc, spearman)
        grupos = [h.columnas_involucradas for h in informe.hallazgos if h.tipo == TipoHallazgo.GRUPO_REDUNDANTE]
        caracterizacion = caracterizar(grafo, bootstrap, pc.modificables, grupos)
        carpeta_pc = temporal / "pc"
        carpeta_pc.mkdir(exist_ok=True)
        exportar(carpeta_pc, pc, datos.receta, bootstrap, grafo, caracterizacion, spearman)
        contenido = json.loads((carpeta_pc / "resultado.json").read_text(encoding="utf-8"))
        tipos = pd.Series([a.tipo for a in grafo.aristas]).value_counts().to_dict() if grafo.aristas else {}
        e.extra.update(
            prueba=pc.prueba, max_k=pc.max_k, corridas=pc.corridas_bootstrap, validas=bootstrap.corridas_validas,
            fallidas=len(bootstrap.corridas_fallidas), modo=bootstrap.ejecucion.modo_usado if bootstrap.ejecucion else None,
            procesos_usados=bootstrap.ejecucion.procesos if bootstrap.ejecucion else 1,
            aristas=len(grafo.aristas), tipos_aristas={k: int(v) for k, v in tipos.items()}, ciclos=len(grafo.ciclos),
            causas_directas=sum(1 for v in caracterizacion.variables if v.categoria == "causa_directa"),
        )

    if args.hasta_pc:
        _emitir(evento="completo")
        return 0

    # Aplicabilidad del modelo causal (y, si hace falta, la heurística de medición).
    problemas = evaluar_aplicabilidad(contenido, datos)
    bloqueantes = sorted({p.codigo for p in problemas if p.severidad == BLOQUEANTE})
    resolucion: dict[str, Any] = {"bloqueantes_iniciales": bloqueantes, "orientaciones_heuristicas": 0}
    if bloqueantes == ["ARISTA_SIN_ORIENTAR"]:
        from pcapp_nucleo.causal.subgrafo import subgrafo_objetivo

        sub = subgrafo_objetivo(contenido["variables"], contenido["aristas"], objetivo)
        orientaciones = _orientar_para_medir(contenido, objetivo, sub.sin_orientar)
        contenido = reagregar(contenido, contenido["agregacion"]["umbral_frecuencia"], orientaciones).contenido
        resolucion["orientaciones_heuristicas"] = len(orientaciones)
        problemas = evaluar_aplicabilidad(contenido, datos)
        bloqueantes = sorted({p.codigo for p in problemas if p.severidad == BLOQUEANTE})
    resolucion["bloqueantes_finales"] = bloqueantes
    _emitir(evento="aplicabilidad", **resolucion)
    if bloqueantes:
        _emitir(evento="bloqueado", etapa="modelo_causal", motivo=",".join(bloqueantes))
        return 0

    sha_resultado = hashlib.sha256(json.dumps(contenido, sort_keys=True).encode("utf-8")).hexdigest()
    diagnosticos = a_diccionario_serializable(recomendacion.diagnosticos)
    with _Etapa("modelo_causal") as e:
        modelo_json, evaluacion_modelo = construir_modelo(
            contenido, datos, diagnosticos, contexto=ContextoResultado(1, sha_resultado), progreso=_progreso("modelo_causal"),
        )
        modelo = modelo_desde_diccionario(modelo_json, datos.train)
        e.extra.update(
            mecanismos=len(modelo_json["mecanismos"]), ancestros=len(modelo.ancestros),
            familias=dict(pd.Series([m["familia"] for m in modelo_json["mecanismos"].values()]).value_counts().astype(int)),
            auc_test=(evaluacion_modelo["evaluacion_objetivo"]["test"] or {}).get("auc"),
        )

    from pcapp_nucleo.causal import Intervencion, caso_desde_test, contrafactual, descripcion_variables

    with _Etapa("contrafactuales") as e:
        controles = descripcion_variables(modelo)
        numericos = [c for c in controles if c["control"] in ("numerica", "ordinal") and c.get("minimo") is not None]
        casos = list(datos.test.index[: args.casos_contrafactuales])
        hechos = errores = 0
        primer_error = None
        for indice in casos:
            try:
                caso = caso_desde_test(modelo, datos.test, int(indice))
                if numericos:
                    c = numericos[0]
                    delta = 1 if c["control"] == "ordinal" else (0.1 * (float(c["maximo"]) - float(c["minimo"])) or 1.0)
                    intervencion = Intervencion(c["nombre"], "desplazar", delta)
                else:
                    c = controles[0]
                    intervencion = Intervencion(c["nombre"], "fijar", (c.get("categorias") or [None])[-1])
                contrafactual(modelo, caso, [intervencion])
                hechos += 1
            except Exception as error:  # noqa: BLE001 - se cuenta, no se detiene la medición
                errores += 1
                primer_error = primer_error or f"{type(error).__name__}: {str(error)[:200]}"
        e.extra.update(casos=hechos, errores=errores, primer_error=primer_error)

    from pcapp_nucleo.prescripcion import (
        ajustar_referencia, calibrar_mu, configuracion_por_defecto, confirmar_supuestos, evaluar_prescribibilidad,
        evaluar_prescriptor, problemas_configuracion,
    )
    from pcapp_nucleo.prescripcion.problema import ProblemaPrescripcion

    if procesos > 1:
        pool = crear_grupo_procesos(procesos)
    try:
        with _Etapa("prescripcion_calibracion") as e:
            configuracion = configuracion_por_defecto(modelo, variables)
            configuracion = confirmar_supuestos(configuracion, list(configuracion.acciones))
            errores_conf = problemas_configuracion(modelo, configuracion)
            bloq = sorted({p.codigo for p in evaluar_prescribibilidad(modelo, configuracion) if p.severidad == BLOQUEANTE})
            e.extra.update(prescriptivas=len(configuracion.acciones), errores_configuracion=len(errores_conf), bloqueantes=bloq)
            # Acciones efectivas en un caso de test: cuántas prescriptivas quedan congeladas con los valores por defecto.
            caso0 = caso_desde_test(modelo, datos.test, int(datos.test.index[0]))
            problema0 = ProblemaPrescripcion(modelo, caso0, configuracion, 0.0)
            efectivas = {a.nombre for a in problema0.continuas if not (a.lo == 0 and a.hi == 0)} | {a.nombre for a in problema0.discretas}
            congeladas = sorted(set(configuracion.acciones) - efectivas)
            from pcapp_nucleo.prescripcion.rejilla import _tramo

            sin_paso = [
                a.nombre for i, a in enumerate(problema0.continuas)
                if a.paso is not None and _tramo(problema0, i, 1).maximo == 0 and _tramo(problema0, i, -1).maximo == 0
            ]
            e.extra.update(acciones_congeladas_caso0=len(congeladas), acciones_sin_paso_posible_caso0=len(sin_paso))
            if bloq or errores_conf:
                raise RuntimeError(f"Prescripción bloqueada: {bloq or [p.campo for p in errores_conf]}")
            referencia = ajustar_referencia(datos.train, modelo.objetivo, modelo.binario)
            calibracion = calibrar_mu(modelo, datos.train, configuracion, progreso=_progreso("prescripcion_calibracion"), ejecutor=pool)
            e.extra.update(
                mu=calibracion.mu, casos_calibracion=calibracion.casos, alcanzables=calibracion.alcanzables,
                ya_cumplen=calibracion.casos_que_ya_cumplen, advertencia=bool(calibracion.advertencia),
                rejilla=[{"mu": p.mu, "tasa": p.tasa_exito} for p in calibracion.rejilla],
            )

        meta_eval, eval_dict = None, None
        if not args.sin_evaluacion:
            with _Etapa("evaluacion") as e:
                evaluacion = evaluar_prescriptor(
                    modelo, datos.test, configuracion, calibracion.mu, referencia,
                    progreso=_progreso("evaluacion"), ejecutor=pool, train=datos.train,
                )
                eval_dict = a_diccionario_serializable(evaluacion)
                meta_eval = {
                    "numero": 1, "casos": evaluacion.casos, "mu": calibracion.mu, "optimizador": configuracion.optimizador,
                    "tasa_exito": evaluacion.tasa_exito, "huella_modelo": modelo_json["huella"],
                    "creado_en": datetime.now().isoformat(timespec="seconds"),
                }
                e.extra.update(
                    casos=evaluacion.casos, tasa_exito=round(evaluacion.tasa_exito, 4),
                    requiere_revision_pct=round(evaluacion.porcentaje_requiere_revision, 2),
                )
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)

    from pcapp_nucleo.artefacto.exportar import ProyectoParaExportar, exportar_artefacto_completo

    with _Etapa("exportacion") as e:
        prescripcion = {
            "configuracion": a_diccionario_serializable(configuracion),
            "modelo_causal": {"huella": modelo_json["huella"], "version_resultado": 1},
            "referencia": a_diccionario_serializable(referencia),
            "calibracion": {**a_diccionario_serializable(calibracion), "calibrada_en": datetime.now().isoformat(timespec="seconds")},
            "semilla": modelo.semilla,
            "guardada_en": datetime.now().isoformat(timespec="seconds"),
        }
        proyecto = ProyectoParaExportar(
            id="m" * 32, nombre=f"medicion_{nombre}_{len(df)}", archivo_original=ruta.name,
            receta=receta_a_diccionario(datos.receta), modelo_causal=modelo_json, evaluacion_modelo=evaluacion_modelo,
            prescripcion=prescripcion, original=df,
            evaluaciones=[(meta_eval, eval_dict)] if meta_eval else [],
        )
        salida = exportar_artefacto_completo(proyecto, temporal / f"medicion_{nombre}.scotty", progreso=_progreso("exportacion"))
        e.extra.update(bytes=salida.ruta.stat().st_size, advertencias=[a.codigo for a in salida.advertencias])
        salida.ruta.unlink(missing_ok=True)

    _emitir(evento="completo")
    return 0


# =============================================================================================
# Orquestador: lanza el trabajador, muestrea la memoria y aplica los límites
# =============================================================================================


@dataclass
class _Estado:
    etapa: str | None = None
    inicio_etapa: float = 0.0
    picos: dict[str, dict[str, float]] = field(default_factory=dict)
    eventos: list[dict[str, Any]] = field(default_factory=list)
    abortado: dict[str, Any] | None = None
    min_libre_mb: float = float("inf")
    progreso: dict[str, Any] = field(default_factory=dict)


def _arbol_rss(proceso: psutil.Process) -> tuple[float, float, int]:
    propio = proceso.memory_info().rss
    total, hijos = propio, 0
    for hijo in proceso.children(recursive=True):
        try:
            total += hijo.memory_info().rss
            hijos += 1
        except psutil.Error:
            pass
    return propio / MB, total / MB, hijos


def _terminar_arbol(proceso: psutil.Process) -> None:
    try:
        hijos = proceso.children(recursive=True)
    except psutil.Error:
        hijos = []
    for p in [*hijos, proceso]:
        try:
            p.kill()
        except psutil.Error:
            pass


def ejecutar_corrida(dataset: str, filas: int | None, args: argparse.Namespace) -> dict[str, Any]:
    temporal = Path(tempfile.mkdtemp(prefix="scotty_medicion_", dir=args.temporal_base))
    comando = [
        sys.executable, str(Path(__file__).resolve()), "--trabajador", "--dataset", dataset,
        "--procesos", str(args.procesos), "--corridas", str(args.corridas), "--datos-web", args.datos_web,
        "--temporal", str(temporal), "--casos-contrafactuales", str(args.casos_contrafactuales),
    ]
    if filas is not None:
        comando += ["--filas", str(filas)]
    if args.sin_estimar:
        comando.append("--sin-estimar")
    if args.sin_evaluacion:
        comando.append("--sin-evaluacion")
    if args.hasta_pc:
        comando.append("--hasta-pc")
    entorno = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    if args.procesos == 0:  # la regla de procesos ve el mismo tope que aplica el orquestador
        entorno["SCOTTY_LIMITE_MEMORIA_MB"] = str(args.limite_rss_mb)
    inicio = time.perf_counter()
    hijo = subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(PC_APP), env=entorno,
                            text=True, encoding="utf-8", errors="replace")
    proceso = psutil.Process(hijo.pid)
    estado = _Estado()
    candado = threading.Lock()
    errores_stderr: list[str] = []

    def leer() -> None:
        for linea in hijo.stdout:
            linea = linea.strip()
            if not linea.startswith("{"):
                continue
            try:
                evento = json.loads(linea)
            except json.JSONDecodeError:
                continue
            with candado:
                if evento.get("evento") == "inicio":
                    print(f"    [{datetime.now():%H:%M:%S}] etapa {evento['etapa']}", flush=True)
                    estado.etapa, estado.inicio_etapa = evento["etapa"], time.perf_counter()
                    estado.picos.setdefault(evento["etapa"], {"rss_propio_mb": 0.0, "rss_arbol_mb": 0.0, "procesos_max": 0})
                elif evento.get("evento") == "progreso":
                    estado.progreso[evento["etapa"]] = {"hechos": evento["hechos"], "total": evento["total"],
                                                        "segundos": round(time.perf_counter() - estado.inicio_etapa, 1)}
                    continue
                elif evento.get("evento") in ("fin", "error"):
                    estado.etapa = None
                estado.eventos.append(evento)

    def leer_errores() -> None:
        for linea in hijo.stderr:
            errores_stderr.append(linea.rstrip())
            del errores_stderr[:-40]

    hilos = [threading.Thread(target=leer, daemon=True), threading.Thread(target=leer_errores, daemon=True)]
    for h in hilos:
        h.start()
    while hijo.poll() is None:
        try:
            propio, arbol, n = _arbol_rss(proceso)
        except psutil.Error:
            break
        libre = psutil.virtual_memory().available / MB
        with candado:
            estado.min_libre_mb = min(estado.min_libre_mb, libre)
            etapa = estado.etapa
            if etapa is not None:
                pico = estado.picos[etapa]
                pico["rss_propio_mb"] = max(pico["rss_propio_mb"], propio)
                pico["rss_arbol_mb"] = max(pico["rss_arbol_mb"], arbol)
                pico["procesos_max"] = max(pico["procesos_max"], n + 1)
            motivo = None
            if arbol > args.limite_rss_mb:
                motivo = f"RSS del árbol {arbol:.0f} MB > límite {args.limite_rss_mb} MB"
            elif libre < args.minimo_libre_mb:
                motivo = f"memoria libre del sistema {libre:.0f} MB < mínimo {args.minimo_libre_mb} MB"
            elif etapa is not None and time.perf_counter() - estado.inicio_etapa > args.limite_etapa_s:
                motivo = f"la etapa superó {args.limite_etapa_s} s"
            if motivo:
                estado.abortado = {
                    "etapa": etapa, "motivo": motivo, "rss_propio_mb": round(propio), "rss_arbol_mb": round(arbol),
                    "libre_sistema_mb": round(libre), "segundos_en_etapa": round(time.perf_counter() - estado.inicio_etapa, 1),
                    "progreso_etapa": estado.progreso.get(etapa),
                }
        if estado.abortado:
            _terminar_arbol(proceso)
            break
        time.sleep(args.intervalo_s)
    hijo.wait()
    for h in hilos:
        h.join(timeout=5)
    shutil.rmtree(temporal, ignore_errors=True)

    etapas = []
    for evento in estado.eventos:
        if evento.get("evento") in ("fin", "error"):
            nombre = evento["etapa"]
            extra = {k: v for k, v in evento.items() if k not in ("evento", "etapa", "segundos")}
            etapas.append({"etapa": nombre, "estado": "ok" if evento["evento"] == "fin" else "error",
                           "segundos": evento["segundos"], **{k: round(v) if isinstance(v, float) else v for k, v in estado.picos.get(nombre, {}).items()},
                           "detalle": extra})
    if estado.abortado and estado.abortado["etapa"]:
        nombre = estado.abortado["etapa"]
        etapas.append({"etapa": nombre, "estado": "abortada", "segundos": estado.abortado["segundos_en_etapa"],
                       **{k: round(v) for k, v in estado.picos.get(nombre, {}).items()}, "detalle": {}})
    otros = [e for e in estado.eventos if e.get("evento") in ("bloqueado", "aplicabilidad", "completo")]
    return {
        "dataset": dataset, "filas_pedidas": filas or "completo", "procesos": args.procesos,
        "segundos_totales": round(time.perf_counter() - inicio, 1), "codigo_salida": hijo.returncode,
        "completo": any(e.get("evento") == "completo" for e in otros), "abortado": estado.abortado,
        "bloqueado": next((e for e in otros if e.get("evento") == "bloqueado"), None),
        "aplicabilidad": next((e for e in otros if e.get("evento") == "aplicabilidad"), None),
        "memoria_libre_minima_mb": round(estado.min_libre_mb), "etapas": etapas,
        "stderr_final": [l for l in errores_stderr if "Traceback" in l or "Error" in l][-5:],
    }


def _tabla(corridas: list[dict[str, Any]]) -> str:
    lineas = ["| Dataset | Filas | Etapa | Estado | Tiempo (s) | Pico RSS proceso (MB) | Pico RSS árbol (MB) | Procesos |",
              "|---|---|---|---|---:|---:|---:|---:|"]
    for c in corridas:
        for e in c["etapas"]:
            lineas.append(
                f"| {c['dataset']} | {c['filas_pedidas']} | {e['etapa']} | {e['estado']} | {e['segundos']:.1f} | "
                f"{e.get('rss_propio_mb', '—')} | {e.get('rss_arbol_mb', '—')} | {e.get('procesos_max', '—')} |"
            )
    return "\n".join(lineas)


def orquestador(args: argparse.Namespace) -> int:
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    marca = datetime.now().strftime("%Y%m%d-%H%M%S")
    archivo = salida / f"medicion_{marca}{('_' + args.etiqueta) if args.etiqueta else ''}.json"
    resultados = {
        "inicio": marca, "procesos": args.procesos, "corridas_bootstrap": args.corridas,
        "estimacion_tiempo": not args.sin_estimar, "limites": {"rss_mb": args.limite_rss_mb, "libre_mb": args.minimo_libre_mb,
                                                               "etapa_s": args.limite_etapa_s},
        "equipo": {"cpu": os.cpu_count(), "ram_total_mb": round(psutil.virtual_memory().total / MB)},
        "corridas": [],
    }
    for especificacion in args.corrida:
        dataset, _, tamano = especificacion.partition(":")
        filas = None if tamano in ("", "completo") else int(tamano)
        libre = psutil.virtual_memory().available / MB
        print(f"[{datetime.now():%H:%M:%S}] {dataset}:{tamano or 'completo'} (libre {libre:.0f} MB)", flush=True)
        if libre < args.minimo_libre_mb + 200:
            resultados["corridas"].append({"dataset": dataset, "filas_pedidas": tamano, "omitida": f"solo {libre:.0f} MB libres"})
            continue
        corrida = ejecutar_corrida(dataset, filas, args)
        resultados["corridas"].append(corrida)
        resumen = corrida["abortado"] or corrida["bloqueado"] or ("completa" if corrida["completo"] else corrida["stderr_final"])
        print(f"    → {corrida['segundos_totales']} s · {resumen}", flush=True)
        archivo.write_text(json.dumps(resultados, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    archivo.with_suffix(".md").write_text(_tabla([c for c in resultados["corridas"] if "etapas" in c]) + "\n", encoding="utf-8")
    print(f"Resultados: {archivo}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--corrida", action="append", default=[], help="dataset:filas (dropout:500, factores:completo...).")
    p.add_argument("--procesos", type=int, default=1, help="0 = la regla de memoria de pcapp_nucleo.recursos.")
    p.add_argument("--hasta-pc", action="store_true", help="Detenerse tras la etapa de PC.")
    p.add_argument("--corridas", type=int, default=100, help="Corridas de bootstrap (por defecto 100).")
    p.add_argument("--sin-estimar", action="store_true", help="No estimar el tiempo de PC en la selección de prueba.")
    p.add_argument("--sin-evaluacion", action="store_true", help="Omitir la evaluación del prescriptor.")
    p.add_argument("--casos-contrafactuales", type=int, default=20)
    p.add_argument("--limite-rss-mb", type=int, default=2560)
    p.add_argument("--minimo-libre-mb", type=int, default=800)
    p.add_argument("--limite-etapa-s", type=int, default=3600)
    p.add_argument("--intervalo-s", type=float, default=0.1)
    p.add_argument("--datos-web", default=str(DATOS_WEB))
    p.add_argument("--temporal-base", default=tempfile.gettempdir(), help="Carpeta FUERA del repositorio.")
    p.add_argument("--salida", default=str(AQUI / "resultados"))
    p.add_argument("--etiqueta", default="")
    # Modo trabajador (lo usa el orquestador).
    p.add_argument("--trabajador", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--dataset", help=argparse.SUPPRESS)
    p.add_argument("--filas", type=int, help=argparse.SUPPRESS)
    p.add_argument("--temporal", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.trabajador:
        return trabajador(args)
    if not args.corrida:
        p.error("indique al menos una --corrida")
    return orquestador(args)


if __name__ == "__main__":
    sys.exit(main())
