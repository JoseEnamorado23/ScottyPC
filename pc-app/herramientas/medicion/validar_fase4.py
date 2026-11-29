"""Validación de la fase 4 de la v0.7: prescripción confiable en modo automático.

Subcomandos (cada uno escribe sus cifras agregadas en un .jsonl; nunca filas de datos):

  preparar CASO...    entrena hasta el modelo causal (como ``pcapp entrenar`` con ``hasta = modelo_causal``) y guarda el
                      modelo y los datos preparados en %TEMP%/scotty_fase4/<caso>/ (fuera del repositorio).
  prescripcion CASO... con el modelo guardado, compara las reglas v0.6 y v0.7: congeladas, μ (y su calibración),
                      éxito según el modelo, casos sin acción (y cuántos tenían una acción factible), costo, caída a la
                      meta pedida y tiempos; v0.7 también: evaluación rápida contra la completa y la calibración en
                      submuestra contra la de todos los casos.
  verdad              curva del margen δ ∈ {0; 0,05; 0,10; 0,15} contra el éxito VERDADERO (do-operador con el ruido de
                      cada fila) en el banco B y en permanencia; y la reproducción del margen de permanencia (v0.6,
                      μ = 0,001, meta 0,80 contra 0,90, sobre el proyecto de la app).
  punta               DropOut completo de punta a punta con ``entrenar`` (por defecto, evaluación rápida): tiempo por etapa
                      y pico de memoria del árbol de procesos; se corta al superar el tope de RAM.
  tabla ARCHIVO...    tablas markdown de los .jsonl.

Casos: banco_a, banco_b, banco_c, banco_d, banco_e (el tamaño mayor de cada uno), permanencia, factores, xapi.
Los datos reales se leen de C:\\Users\\PC\\Desktop\\DatosWeb y nada de ellos se escribe en el repositorio.

Uso (desde pc-app/): nucleo/.venv/Scripts/python.exe herramientas/medicion/validar_fase4.py preparar banco_b
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
AQUI = Path(__file__).resolve().parent
PC_APP = AQUI.parent.parent
BANCO = PC_APP / "datasets_sinteticos" / "banco_v07"
PERMANENCIA = PC_APP / "datasets_sinteticos" / "permanencia_ucc"
DATOS_WEB = Path(r"C:\Users\PC\Desktop\DatosWeb")
TRABAJO = Path(tempfile.gettempdir()) / "scotty_fase4"
RESULTADOS = AQUI / "resultados"
PROYECTO_PERMANENCIA = Path(os.environ.get("APPDATA", "")) / "com.pcapp.escritorio" / "proyectos" / "228461e97e68460f949bc1f9695b8863"
sys.path[:0] = [str(BANCO), str(PERMANENCIA)]

TAMANO_BANCO = {"a": 2000, "b": 3000, "c": 1000, "d": 2000, "e": 3000}
# Decisiones de los datos reales (no hay decisiones de la fase 3 guardadas para estos casos: se eligieron aquí).
REALES = {
    "factores": {
        "archivo": "ResearchInformation3_listo.csv", "objetivo": "Clase",
        "modificables": ["Asistencia", "Preparacion", "Videojuegos", "Ingles", "Extracurriculares"],
    },
    "xapi": {
        "archivo": "xAPI-Edu-Data.csv", "objetivo": "Class", "clases_positivas": ["L"],
        "modificables": ["raisedhands", "VisITedResources", "AnnouncementsView", "Discussion", "StudentAbsenceDays"],
    },
    "dropout": {
        "archivo": "DropOut.csv", "objetivo": "Target", "clases_positivas": ["Dropout"],
        "modificables": [
            "Scholarship holder", "Tuition fees up to date", "Debtor",
            "Curricular units 1st sem (enrolled)", "Curricular units 1st sem (evaluations)",
            "Curricular units 2nd sem (enrolled)", "Curricular units 2nd sem (evaluations)",
        ],
        "posible_fuga": ["Debtor", "Tuition fees up to date"],
    },
}
MARGENES = (0.0, 0.05, 0.10, 0.15)


# --- Utilidades --------------------------------------------------------------------------------------------------


def _anexar(ruta: Path, registro: dict[str, Any]) -> None:
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(a_diccionario_serializable(registro), ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in registro.items() if not isinstance(v, (dict, list))}, ensure_ascii=False), flush=True)


class Memoria:
    """Pico de RSS del árbol de procesos (este y sus hijos), muestreado cada 0,2 s."""

    def __init__(self, tope_mb: float | None = None, al_superar=None) -> None:
        import psutil

        self.proceso = psutil.Process()
        self.pico = 0.0
        self.tope, self.al_superar = tope_mb, al_superar
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._muestrear, daemon=True)

    def actual(self) -> float:
        total = 0
        for p in [self.proceso, *self.proceso.children(recursive=True)]:
            try:
                total += p.memory_info().rss
            except Exception:  # noqa: BLE001 - el proceso pudo terminar
                pass
        return total / 2**20

    def _muestrear(self) -> None:
        while not self._parar.wait(0.2):
            mb = self.actual()
            self.pico = max(self.pico, mb)
            if self.tope is not None and mb > self.tope and self.al_superar is not None:
                self.al_superar(mb)

    def __enter__(self):
        self._hilo.start()
        return self

    def __exit__(self, *_):
        self._parar.set()
        self._hilo.join()


def _grupo(procesos: int):
    from pcapp_nucleo.pc_bootstrap import crear_grupo_procesos

    return crear_grupo_procesos(procesos) if procesos > 1 else None


# --- Decisiones ----------------------------------------------------------------------------------------------------


def _decisiones(caso: str, hasta: str | None = "modelo_causal", procesos: int = 1) -> tuple[Path, dict[str, Any]]:
    opciones = {"max_procesos": procesos, "estimar_tiempo": False, "evaluar": hasta is None, "hasta": hasta}
    if caso.startswith("banco_") or caso == "permanencia":
        import evaluar as banco

        clave = "permanencia_n3000" if caso == "permanencia" else f"{caso[6:]}_n{TAMANO_BANCO[caso[6:]]}"
        csv, verdad = banco.casos()[clave]
        decisiones = banco.decisiones_para(verdad, banco.CONFIGS["nueva"], csv)
        decisiones["opciones"] = opciones
        return csv, decisiones
    from pcapp_nucleo.carga import cargar_dataset
    from pcapp_nucleo.esquema import OpcionesEsquema, sugerir_esquema

    d = REALES[caso]
    csv = DATOS_WEB / d["archivo"]
    sugerido = sugerir_esquema(cargar_dataset(csv), OpcionesEsquema(objetivo=d["objetivo"]))
    decisiones = {
        "objetivo": d["objetivo"],
        "esquema": {"politica": "aplicar_confianza_alta",
                    "decisiones": {c.nombre: c.pregunta.sugerida for c in sugerido.columnas if c.pregunta}},
        "pc": {"posible_fuga": d["posible_fuga"]} if d.get("posible_fuga") else {},
        "politicas": {"modificables": d["modificables"], "clases_positivas": d.get("clases_positivas"),
                      "supuestos": "aceptar_y_registrar", "aristas_sin_orientar": "por_ajuste"},
        "opciones": opciones,
    }
    return csv, decisiones


# --- preparar ------------------------------------------------------------------------------------------------------


def cmd_preparar(casos: list[str], salida: Path) -> None:
    from pcapp_nucleo.entrenamiento import entrenar

    for caso in casos:
        csv, decisiones = _decisiones(caso)
        t = time.perf_counter()
        with Memoria() as memoria:
            r = entrenar(csv, decisiones)
        carpeta = TRABAJO / caso
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "modelo.json").write_text(json.dumps(r.modelo_causal), encoding="utf-8")
        r.preparados.train.to_parquet(carpeta / "train.parquet")
        r.preparados.test.to_parquet(carpeta / "test.parquet")
        info = {"caso": caso, "modificables": decisiones["politicas"]["modificables"], "objetivo": decisiones["objetivo"]}
        (carpeta / "info.json").write_text(json.dumps(info), encoding="utf-8")
        _anexar(salida, {
            "subcomando": "preparar", "caso": caso, "segundos": time.perf_counter() - t, "pico_mb": memoria.pico,
            "segundos_por_etapa": r.segundos_por_etapa, "metricas": r.metricas,
            "advertencias": sum(1 for d in r.registro.decisiones if d.advertencia),
        })


def _cargar(caso: str):
    import pandas as pd

    from pcapp_nucleo.causal import modelo_desde_diccionario

    carpeta = TRABAJO / caso
    train = pd.read_parquet(carpeta / "train.parquet")
    test = pd.read_parquet(carpeta / "test.parquet")
    modelo = modelo_desde_diccionario(json.loads((carpeta / "modelo.json").read_text(encoding="utf-8")), train)
    info = json.loads((carpeta / "info.json").read_text(encoding="utf-8"))
    return modelo, train, test, info


# --- prescripcion --------------------------------------------------------------------------------------------------


def _configuracion(modelo, modificables, reglas: str, margen: float | None = None):
    from pcapp_nucleo.prescripcion import configuracion_por_defecto, confirmar_supuestos

    c = configuracion_por_defecto(modelo, modificables, reglas)
    c = confirmar_supuestos(replace(c, mu="automatico"), list(c.acciones))
    return replace(c, margen_seguridad=margen) if margen is not None else c


def _fuera_de_rejilla(modelo, conf, resultados) -> int:
    """Acciones prescritas sobre una ordinal o numérica con paso que no caen en un valor permitido."""
    from pcapp_nucleo.causal.unidades import ORDINAL
    from pcapp_nucleo.prescripcion.configuracion import _valores_ordinal

    fuera = 0
    for r in resultados:
        for a in r["acciones"]:
            v, x = a["variable"], a.get("despues_numerico")
            if x is None or v not in conf.acciones:
                continue
            if v not in modelo.unidades.grupos and modelo.unidades.control(v) == ORDINAL:
                fuera += not any(abs(x - n) < 1e-6 for n in _valores_ordinal(modelo, v))
            elif conf.acciones[v].paso:
                paso = conf.acciones[v].paso
                fuera += abs(x / paso - round(x / paso)) > 1e-6
    return fuera


def _evaluar(modelo, test, conf, mu, ejecutor) -> dict[str, Any]:
    """Prescripción base de todos los casos de test que no cumplen la meta pedida (la evaluación «completa» sin las
    variantes): éxito según el modelo, costo, sin acción, caída a la pedida y la lista de resultados."""
    from pcapp_nucleo.causal import caso_desde_test
    from pcapp_nucleo.prescripcion import prescribir_caso, prescribir_lote, que_no_cumplen

    sin_objetivo = test.drop(columns=[modelo.objetivo], errors="ignore")
    filas = que_no_cumplen(modelo, sin_objetivo, conf)
    t = time.perf_counter()
    resultados = prescribir_lote(modelo, filas, conf, mu, None, ejecutor=ejecutor)
    segundos = time.perf_counter() - t
    n = len(resultados)
    sin_accion = [r for r in resultados if not r["acciones"]]
    # ¿Tenían una acción factible? Con μ ≈ 0 (solo importa la meta): si así se alcanza la meta pedida, sí la tenían.
    factibles = 0
    for r in sin_accion:
        caso = caso_desde_test(modelo, sin_objetivo, int(r["caso"]["indice"]))
        factibles += bool(prescribir_caso(modelo, caso, conf, 1e-9).alcanzado)
    exitosos = [r["costo_total"] for r in resultados if r["alcanzado"]]
    metas = [r.get("metas") for r in resultados if r.get("metas")]
    return {
        "casos": n, "exito_modelo": float(np.mean([r["alcanzado"] for r in resultados])) if n else None,
        "costo_medio": float(np.mean(exitosos)) if exitosos else None,
        "sin_accion": len(sin_accion), "sin_accion_con_accion_factible": factibles,
        "pct_cae_a_pedida": 100.0 * float(np.mean([m["cae_a_meta_pedida"] for m in metas])) if metas else None,
        "exito_meta_efectiva": float(np.mean([m["alcanza_meta_efectiva"] for m in metas])) if metas else None,
        "fuera_de_rejilla": _fuera_de_rejilla(modelo, conf, resultados), "segundos_evaluacion": segundos,
        "_resultados": resultados,
    }


def cmd_prescripcion(casos: list[str], salida: Path, procesos: int, comparar: bool) -> None:
    from pcapp_nucleo.prescripcion import calibrar_mu, evaluar_prescriptor, variables_congeladas
    from pcapp_nucleo.prescripcion.calibracion import _calibrar_v07

    ejecutor = _grupo(procesos)
    try:
        for caso in casos:
            modelo, train, test, info = _cargar(caso)
            por_reglas: dict[str, dict[str, Any]] = {}
            for reglas in ("v0.6", "v0.7"):
                conf = _configuracion(modelo, info["modificables"], reglas)
                t = time.perf_counter()
                cal = calibrar_mu(modelo, train, conf, ejecutor=ejecutor)
                segundos_cal = time.perf_counter() - t
                ev = _evaluar(modelo, test, conf, cal.mu, ejecutor)
                por_reglas[reglas] = {"conf": conf, "mu": cal.mu, "resultados": ev.pop("_resultados")}
                registro = {
                    "subcomando": "prescripcion", "caso": caso, "reglas": reglas,
                    "prescriptivas": [v for v in conf.acciones if conf.acciones[v].permitida],
                    "congeladas": variables_congeladas(modelo, conf), "mu": cal.mu, "mu_borde": cal.borde,
                    "mu_advertencia": cal.advertencia, "exito_calibracion_max": cal.exito_maximo,
                    "rejilla": [{"mu": p.mu, "exito": p.tasa_exito, "costo": p.costo_medio} for p in cal.rejilla],
                    "segundos_calibracion": segundos_cal, **ev,
                }
                if reglas == "v0.7" and comparar:
                    t = time.perf_counter()
                    rapida = evaluar_prescriptor(modelo, test, conf, cal.mu, None, ejecutor=ejecutor, modo="rapida")
                    registro["rapida"] = {"casos": rapida.casos, "exito": rapida.tasa_exito, "costo_medio": rapida.costo_medio,
                                          "segundos": time.perf_counter() - t}
                    t = time.perf_counter()
                    completa = _calibrar_v07(modelo, train, conf, None, None, ejecutor, casos_calibracion=10**9)
                    registro["calibracion_completa"] = {"mu": completa.mu, "casos": completa.casos,
                                                        "segundos": time.perf_counter() - t}
                _anexar(salida, registro)
            # Casos que cambian de una regla a otra (punto 3): sin acción con v0.6 y con acción con v0.7, etc.
            v6 = {r["caso"]["indice"]: r for r in por_reglas["v0.6"]["resultados"]}
            v7 = {r["caso"]["indice"]: r for r in por_reglas["v0.7"]["resultados"]}
            comunes = set(v6) & set(v7)
            _anexar(salida, {
                "subcomando": "cambios", "caso": caso, "comunes": len(comunes),
                "sin_accion_v06_con_accion_v07": sum(1 for i in comunes if not v6[i]["acciones"] and v7[i]["acciones"]),
                "con_accion_v06_sin_accion_v07": sum(1 for i in comunes if v6[i]["acciones"] and not v7[i]["acciones"]),
                "no_alcanza_v06_alcanza_v07": sum(1 for i in comunes if not v6[i]["alcanzado"] and v7[i]["alcanzado"]),
                "alcanza_v06_no_alcanza_v07": sum(1 for i in comunes if v6[i]["alcanzado"] and not v7[i]["alcanzado"]),
                "solo_v06": len(set(v6) - set(v7)), "solo_v07": len(set(v7) - set(v6)),
            })
    finally:
        if ejecutor is not None:
            ejecutor.shutdown()


# --- caida ---------------------------------------------------------------------------------------------------------


def _modo_caida(caliente: bool) -> None:
    """Inicializador de los procesos: caída a la pedida en caliente (lo vigente) o desde cero (lo anterior)."""
    from pcapp_nucleo.prescripcion import prescriptor

    prescriptor.CAIDA_EN_CALIENTE = caliente


def _meta_explicita(modelo, conf, extra: float):
    """La meta por defecto, ``extra`` más exigente (explícita: con δ)."""
    from pcapp_nucleo.prescripcion import ObjetivoDeseado, objetivo_por_defecto

    d = objetivo_por_defecto(modelo)
    if modelo.binario:
        valor = d.valor - extra if d.direccion == "bajar" else d.valor + extra
    else:
        info = modelo.info_variables[modelo.objetivo]
        rango = modelo.unidades.a_original_numerico(modelo.objetivo, info["maximo"]) - modelo.unidades.a_original_numerico(
            modelo.objetivo, info["minimo"])
        valor = d.valor + extra * rango
    return replace(conf, objetivo=ObjetivoDeseado(d.direccion, float(valor), d.clase_positiva))


def cmd_caida(casos: list[str], salida: Path, procesos: int, extra: float = 0.05) -> None:
    """B: caída a la meta pedida en caliente contra desde cero, con la misma meta explícita y el mismo μ. Cada modo
    en su propio grupo de procesos (el modo se fija al iniciar cada proceso)."""
    from concurrent.futures import ProcessPoolExecutor

    from pcapp_nucleo.prescripcion import calibrar_mu, prescribir_lote, que_no_cumplen

    for caso in casos:
        modelo, train, test, info = _cargar(caso)
        conf = _meta_explicita(modelo, _configuracion(modelo, info["modificables"], "v0.7"), extra)
        grupo = _grupo(procesos)
        try:
            mu = calibrar_mu(modelo, train, conf, ejecutor=grupo).mu
        finally:
            if grupo is not None:
                grupo.shutdown()
        filas = que_no_cumplen(modelo, test.drop(columns=[modelo.objetivo], errors="ignore"), conf)
        por_modo = {}
        for caliente in (True, False):
            t = time.perf_counter()
            with ProcessPoolExecutor(procesos, initializer=_modo_caida, initargs=(caliente,)) as ejecutor:
                resultados = prescribir_lote(modelo, filas, conf, mu, None, ejecutor=ejecutor)
            por_modo[caliente] = {"resultados": {r["caso"]["indice"]: r for r in resultados},
                                  "segundos": time.perf_counter() - t}
        for caliente, d in por_modo.items():
            rs = list(d["resultados"].values())
            exitosos = [r["costo_total"] for r in rs if r["alcanzado"]]
            caidas = [r for r in rs if r["metas"]["cae_a_meta_pedida"]]
            _anexar(salida, {
                "subcomando": "caida", "caso": caso, "modo": "caliente" if caliente else "desde_cero", "mu": mu,
                "meta_pedida": conf.objetivo.valor, "casos": len(rs),
                "exito": float(np.mean([r["alcanzado"] for r in rs])),
                "exito_meta_efectiva": float(np.mean([r["metas"]["alcanza_meta_efectiva"] for r in rs])),
                "costo_medio": float(np.mean(exitosos)) if exitosos else None,
                "caen_a_pedida": len(caidas),
                "costo_medio_caidas": float(np.mean([r["costo_total"] for r in caidas if r["alcanzado"]])) if caidas else None,
                "segundos": d["segundos"], "segundos_medios_caidas": float(np.mean([r["segundos"] for r in caidas])) if caidas else None,
            })
        a, b = por_modo[True]["resultados"], por_modo[False]["resultados"]
        _anexar(salida, {
            "subcomando": "caida_acuerdo", "caso": caso, "casos": len(a),
            "mismo_alcanzado": sum(a[i]["alcanzado"] == b[i]["alcanzado"] for i in a),
            "solo_caliente_alcanza": sum(a[i]["alcanzado"] and not b[i]["alcanzado"] for i in a),
            "solo_desde_cero_alcanza": sum(b[i]["alcanzado"] and not a[i]["alcanzado"] for i in a),
            "misma_caida": sum(a[i]["metas"]["cae_a_meta_pedida"] == b[i]["metas"]["cae_a_meta_pedida"] for i in a),
        })


# --- verdad --------------------------------------------------------------------------------------------------------


def _acciones(r: dict[str, Any]) -> dict[str, float]:
    return {a["variable"]: float(a["despues_numerico"]) for a in r["acciones"] if a.get("despues_numerico") is not None}


def _contra_verdad(resultados, verdad, meta: float, subir: bool) -> dict[str, Any]:
    verdaderas, antes = [], []
    for r in resultados:
        i = int(r["caso"]["indice"])
        verdaderas.append(verdad.p(i, _acciones(r)))
        antes.append(verdad.antes(i))
    v, a = np.array(verdaderas), np.array(antes)
    llega = (v >= meta) if subir else (v <= meta)
    return {"exito_verdadero": float(llega.mean()) if len(v) else None, "p_verdadera_media": float(v.mean()) if len(v) else None,
            "mejora_verdadera_media": float((v - a).mean()) if len(v) else None}


def _resumen_lote(resultados) -> dict[str, Any]:
    exitosos = [r["costo_total"] for r in resultados if r["alcanzado"]]
    metas = [r["metas"] for r in resultados if r.get("metas")]
    return {
        "casos": len(resultados), "exito_modelo": float(np.mean([r["alcanzado"] for r in resultados])),
        "costo_medio_exitosos": float(np.mean(exitosos)) if exitosos else None,
        "costo_medio": float(np.mean([r["costo_total"] for r in resultados])),
        "acciones_por_plan": float(np.mean([len(r["acciones"]) for r in resultados])),
        "pct_cae_a_pedida": 100.0 * float(np.mean([m["cae_a_meta_pedida"] for m in metas])) if metas else None,
    }


class _VerdadPermanencia:
    """La clase ``Verdad`` de permanencia en P(permanecer) (la de ``analisis_verdad_prescripcion``)."""

    def __init__(self) -> None:
        import analisis_verdad_prescripcion as avp

        self._v = avp.Verdad()

    def antes(self, i: int) -> float:
        return self._v.antes(i)

    def p(self, i: int, acciones: dict[str, float]) -> float:
        return self._v.p(i, acciones)


def cmd_verdad(salida: Path, procesos: int) -> None:
    import generar_b

    from pcapp_nucleo.prescripcion import ObjetivoDeseado, actualizar_reglas, calibrar_mu, prescribir_lote, que_no_cumplen

    ejecutor = _grupo(procesos)
    try:
        # 1. Reproducción del margen de permanencia sobre el proyecto de la app (v0.6, μ = 0,001, 0,80 contra 0,90).
        import analisis_verdad_prescripcion as avp

        modelo, datos, config, mu, referencia, filas = avp.cargar_proyecto(PROYECTO_PERMANENCIA)
        verdad_p = _VerdadPermanencia()
        meta = config.objetivo.valor
        subir = config.objetivo.direccion == "subir"
        for deseado in (meta, 0.90):
            c = replace(config, objetivo=replace(config.objetivo, valor=deseado))
            resultados = prescribir_lote(modelo, filas, c, mu, referencia, ejecutor=ejecutor)
            _anexar(salida, {"subcomando": "verdad", "caso": "permanencia_proyecto", "reglas": config.reglas, "mu": mu,
                             "meta": meta, "deseado": deseado, **_resumen_lote(resultados),
                             **_contra_verdad(resultados, verdad_p, meta, subir)})
        # 2. Curva de δ con las reglas v0.7 (μ recalibrado con cada δ) sobre el mismo proyecto.
        for margen in MARGENES:
            c = replace(actualizar_reglas(modelo, config), margen_seguridad=margen, mu="automatico")
            t = time.perf_counter()
            cal = calibrar_mu(modelo, datos.train, c, ejecutor=ejecutor)
            filas_c = que_no_cumplen(modelo, datos.test.drop(columns=[modelo.objetivo], errors="ignore"), c)
            resultados = prescribir_lote(modelo, filas_c, c, cal.mu, referencia, ejecutor=ejecutor)
            _anexar(salida, {"subcomando": "verdad", "caso": "permanencia_proyecto", "reglas": "v0.7", "margen": margen,
                             "mu": cal.mu, "meta": meta, "segundos": time.perf_counter() - t, **_resumen_lote(resultados),
                             **_contra_verdad(resultados, verdad_p, meta, subir)})
        # 3. Banco B (confusor latente motivacion): curva de δ con las reglas v0.7 y la línea v0.6.
        modelo, train, test, info = _cargar("banco_b")
        verdad_b = generar_b.Verdad()
        for reglas, margen in [("v0.6", None), *[("v0.7", m) for m in MARGENES]]:
            c = _configuracion(modelo, info["modificables"], reglas, margen)
            t = time.perf_counter()
            cal = calibrar_mu(modelo, train, c, ejecutor=ejecutor)
            filas_c = que_no_cumplen(modelo, test.drop(columns=[modelo.objetivo], errors="ignore"), c)
            resultados = prescribir_lote(modelo, filas_c, c, cal.mu, None, ejecutor=ejecutor)
            meta_b = c.objetivo.valor
            prob = meta_b if c.objetivo.clase_positiva == 1 else 1 - meta_b  # la verdad es P(aprueba = 1)
            sube = (c.objetivo.direccion == "subir") == (c.objetivo.clase_positiva == 1)
            _anexar(salida, {"subcomando": "verdad", "caso": "banco_b", "reglas": reglas, "margen": margen, "mu": cal.mu,
                             "meta": meta_b, "clase_positiva": c.objetivo.clase_positiva, "direccion": c.objetivo.direccion,
                             "segundos": time.perf_counter() - t, **_resumen_lote(resultados),
                             **_contra_verdad(resultados, verdad_b, prob, sube)})
    finally:
        if ejecutor is not None:
            ejecutor.shutdown()


# --- punta ---------------------------------------------------------------------------------------------------------


def cmd_punta(salida: Path, procesos: int, tope_mb: float, evaluacion: str, caso: str = "dropout",
              objetivo: str | None = None) -> None:
    """``objetivo`` = "bajar:0.19" (meta explícita, con δ); sin él, la meta por defecto."""
    from pcapp_nucleo.entrenamiento import entrenar

    csv, decisiones = _decisiones(caso, hasta=None, procesos=procesos)
    decisiones["opciones"]["evaluacion"] = evaluacion
    if objetivo:
        direccion, valor = objetivo.split(":")
        decisiones.setdefault("prescripcion", {}).setdefault("configuracion", {})["objetivo"] = {
            "direccion": direccion, "valor": float(valor), "clase_positiva": 1}
    cancelar = threading.Event()
    superado = {"mb": None}

    def cortar(mb: float) -> None:
        superado["mb"] = mb
        cancelar.set()

    etapas: list[tuple[str, float]] = []

    def progreso(etapa: str, fraccion: float, mensaje: str) -> None:
        if not etapas or etapas[-1][0] != etapa:
            etapas.append((etapa, time.perf_counter()))
            print(f"[{time.strftime('%H:%M:%S')}] {etapa}: {mensaje}", flush=True)

    destino = TRABAJO / "punta"
    destino.mkdir(parents=True, exist_ok=True)
    t = time.perf_counter()
    error = None
    with Memoria(tope_mb, cortar) as memoria:
        try:
            r = entrenar(csv, decisiones, progreso=progreso, cancelar=cancelar, salida=destino)
        except Exception as e:  # noqa: BLE001 - se registra el corte o el fallo
            r, error = None, f"{type(e).__name__}: {e}"
    registro = {
        "subcomando": "punta", "caso": caso, "procesos": procesos, "evaluacion": evaluacion, "tope_mb": tope_mb,
        "objetivo": objetivo or "por_defecto",
        "segundos": time.perf_counter() - t, "pico_mb": memoria.pico, "corte_por_ram_mb": superado["mb"], "error": error,
    }
    if r is not None:
        calidad = r.metricas.get("calidad") or {}
        registro.update({
            "segundos_por_etapa": r.segundos_por_etapa, "metricas": {k: v for k, v in r.metricas.items() if k != "calidad"},
            "nivel_calidad": calidad.get("nivel"), "motivos_calidad": [(m["codigo"], m["severidad"]) for m in calidad.get("motivos", [])],
            "artefacto": str(r.ruta),
        })
    _anexar(salida, registro)


# --- tabla ---------------------------------------------------------------------------------------------------------


def _f(x, formato="{:.3f}") -> str:
    return "—" if x is None else formato.format(x)


def cmd_tabla(rutas: list[Path]) -> None:
    filas = [json.loads(l) for ruta in rutas for l in ruta.read_text(encoding="utf-8").splitlines() if l.strip()]
    pres = [f for f in filas if f["subcomando"] == "prescripcion"]
    if pres:
        print("| Caso | Reglas | Congeladas | μ (borde) | Éxito modelo | Casos | Sin acción (factible) | Costo | % cae a pedida | Fuera de rejilla | Calib. + eval. |")
        print("|---|---|---:|---|---:|---:|---|---:|---:|---:|---:|")
        for f in pres:
            print(f"| {f['caso']} | {f['reglas']} | {len(f['congeladas'])} | {_f(f['mu'], '{:g}')} ({f['mu_borde'] or '—'}) | "
                  f"{_f(f['exito_modelo'], '{:.1%}')} | {f['casos']} | {f['sin_accion']} ({f['sin_accion_con_accion_factible']}) | "
                  f"{_f(f['costo_medio'])} | {_f(f['pct_cae_a_pedida'], '{:.1f}')} | {f['fuera_de_rejilla']} | "
                  f"{f['segundos_calibracion'] + f['segundos_evaluacion']:.0f} s |")
        print()
        comp = [f for f in pres if "rapida" in f]
        if comp:
            print("| Caso | Éxito completa | Éxito rápida (casos) | Costo completa | Costo rápida | μ submuestra | μ todos los casos |")
            print("|---|---:|---:|---:|---:|---:|---:|")
            for f in comp:
                print(f"| {f['caso']} | {_f(f['exito_modelo'], '{:.1%}')} | {_f(f['rapida']['exito'], '{:.1%}')} ({f['rapida']['casos']}) | "
                      f"{_f(f['costo_medio'])} | {_f(f['rapida']['costo_medio'])} | {f['mu']:g} | {f['calibracion_completa']['mu']:g} |")
            print()
    cambios = [f for f in filas if f["subcomando"] == "cambios"]
    if cambios:
        print("| Caso | Comunes | Sin acción v0.6 → con acción v0.7 | No alcanza v0.6 → alcanza v0.7 | Alcanza v0.6 → no v0.7 |")
        print("|---|---:|---:|---:|---:|")
        for f in cambios:
            print(f"| {f['caso']} | {f['comunes']} | {f['sin_accion_v06_con_accion_v07']} | {f['no_alcanza_v06_alcanza_v07']} | "
                  f"{f['alcanza_v06_no_alcanza_v07']} |")
        print()
    verdad = [f for f in filas if f["subcomando"] == "verdad"]
    if verdad:
        print("| Caso | Reglas | δ / deseado | μ | Éxito modelo | **Éxito verdadero** | Mejora verdadera | Costo (exitosos) | % cae a pedida |")
        print("|---|---|---|---:|---:|---:|---:|---:|---:|")
        for f in verdad:
            eje = f"δ = {f['margen']:g}" if f.get("margen") is not None else f"deseado {f.get('deseado', f['meta']):.2f}"
            print(f"| {f['caso']} | {f['reglas']} | {eje} | {f['mu']:g} | {_f(f['exito_modelo'], '{:.1%}')} | "
                  f"**{_f(f['exito_verdadero'], '{:.1%}')}** | {_f(f['mejora_verdadera_media'], '{:+.3f}')} | "
                  f"{_f(f['costo_medio_exitosos'])} | {_f(f['pct_cae_a_pedida'], '{:.1f}')} |")
        print()
    for f in [f for f in filas if f["subcomando"] == "punta"]:
        print(f"Punta a punta {f['caso']} ({f['procesos']} procesos, evaluación {f['evaluacion']}): {f['segundos']:.0f} s, "
              f"pico {f['pico_mb']:.0f} MB, calidad {f.get('nivel_calidad')}, error {f['error']}")
        for etapa, s in (f.get("segundos_por_etapa") or {}).items():
            print(f"  - {etapa}: {s:.1f} s")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("subcomando", choices=["preparar", "prescripcion", "caida", "verdad", "punta", "tabla"])
    p.add_argument("casos", nargs="*")
    p.add_argument("--salida", type=Path, default=RESULTADOS / "fase4.jsonl")
    p.add_argument("--procesos", type=int, default=4)
    p.add_argument("--tope-mb", type=float, default=2560)
    p.add_argument("--evaluacion", choices=["rapida", "completa"], default="rapida")
    p.add_argument("--objetivo", help="punta: meta explícita, p. ej. bajar:0.19 (sin ella, la meta por defecto)")
    p.add_argument("--sin-comparar", action="store_true", help="prescripcion: sin rápida/completa ni calibración completa")
    a = p.parse_args(argv)
    if a.subcomando == "preparar":
        cmd_preparar(a.casos, a.salida)
    elif a.subcomando == "prescripcion":
        cmd_prescripcion(a.casos, a.salida, a.procesos, not a.sin_comparar)
    elif a.subcomando == "caida":
        cmd_caida(a.casos, a.salida, a.procesos)
    elif a.subcomando == "verdad":
        cmd_verdad(a.salida, a.procesos)
    elif a.subcomando == "punta":
        cmd_punta(a.salida, a.procesos, a.tope_mb, a.evaluacion, *(a.casos[:1] or ["dropout"]), objetivo=a.objetivo)
    else:
        cmd_tabla([Path(c) for c in a.casos] or [a.salida])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
