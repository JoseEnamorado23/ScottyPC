"""Evaluación del descubrimiento causal contra el banco de validación v0.7 (fase 3).

Corre ``entrenar()`` hasta el modelo causal (``opciones.hasta = "modelo_causal"``) para cada dataset del banco y
cada configuración, y compara el grafo final (ya con la orientación ``por_ajuste``) con el grafo verdadero.

    python evaluar.py --casos todos --configs linea_base --salida resultados/linea_base.jsonl
    python evaluar.py --tabla resultados/linea_base.jsonl              # tabla markdown

Cada corrida va en un **subproceso** (una a la vez): el padre mide el tiempo y el pico de memoria (RSS del
subproceso y sus hijos, muestreado cada 0,2 s). Los resultados se añaden a un ``.jsonl``; si una pareja
(caso, configuración) ya está en el archivo, no se repite (se puede reanudar).

Métricas (sobre las columnas originales: las columnas one-hot se pliegan en su columna de origen; si sus aristas
apuntan en sentidos distintos, la arista plegada queda sin orientar):

- esqueleto: precisión, recall y F1 de las adyacencias;
- orientaciones: precisión, recall y F1 de las flechas (una arista sin orientar no cuenta como flecha);
- SHD: aristas faltantes + sobrantes + mal orientadas (invertida o sin orientar donde la verdad está orientada);
- aristas sin orientar que dejó PC, cuántas orientó ``por_ajuste`` y cuántas quedan sin orientar;
- causas directas del objetivo (encontradas y verdaderas);
- barrido del umbral de frecuencia del bootstrap (0,40 a 0,70) reagregando las mismas cuentas.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

CARPETA = Path(__file__).resolve().parent
PERMANENCIA = CARPETA.parent / "permanencia_ucc" / "salidas"
UMBRALES = (0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70)

# --- El banco ---------------------------------------------------------------------------------------------------

TRATAMIENTO = {"continua": "numerica", "ordinal": "ordinal", "binaria": "binaria", "nominal": "one_hot"}


def _verdad_permanencia() -> dict[str, Any]:
    import csv

    with open(PERMANENCIA / "grafo_verdadero.csv", encoding="utf-8") as archivo:
        aristas = [[f["origen"], f["destino"]] for f in csv.DictReader(archivo)]
    tipos = {
        "estrato": "ordinal", "genero": "binaria", "edad_ingreso": "continua", "primera_generacion": "binaria",
        "vive_con_familia": "binaria", "puntaje_saber11": "continua", "horas_trabajo_semana": "continua",
        "asistencia_pct": "continua", "horas_estudio_semana": "continua", "tutorias_asistidas": "ordinal",
        "creditos_matriculados": "ordinal", "apoyo_bienestar": "binaria", "apoyo_financiero": "binaria",
        "promedio_semestre": "continua", "materias_reprobadas": "ordinal", "permanece": "binaria",
    }
    latentes = {"motivacion": ["asistencia_pct", "horas_estudio_semana", "tutorias_asistidas", "promedio_semestre"]}
    padres = {v: [o for o, d in aristas if d == v] for v in tipos}
    hijos_latentes = set(latentes["motivacion"])
    return {
        "nombre": "permanencia", "objetivo": "permanece", "tipos": tipos, "aristas": aristas, "latentes": latentes,
        "modificables": ["horas_estudio_semana", "tutorias_asistidas", "asistencia_pct", "apoyo_bienestar"],
        "exogenas": [v for v in tipos if not padres[v] and v not in hijos_latentes and v != "permanece"],
    }


def casos() -> dict[str, tuple[Path, dict[str, Any]]]:
    """``{id: (csv, verdad)}``: cada tamaño de cada dataset del banco, más permanencia (3000 filas)."""
    salida: dict[str, tuple[Path, dict[str, Any]]] = {}
    for verdad_json in sorted(CARPETA.glob("*_verdad.json")):
        verdad = json.loads(verdad_json.read_text(encoding="utf-8"))
        for n in verdad["tamanos"]:
            salida[f"{verdad['nombre']}_n{n}"] = (CARPETA / f"{verdad['nombre']}_n{n}.csv", verdad)
    salida["permanencia_n3000"] = (PERMANENCIA / "permanencia_ucc.csv", _verdad_permanencia())
    return salida


# --- Configuraciones --------------------------------------------------------------------------------------------
# Cada una cambia las decisiones de la corrida: ``pc`` y ``opciones`` se mezclan; ``nominales`` elige el tratamiento
# de las nominales; ``inmutables_exogenas`` marca como inmutables las exógenas de la verdad; ``sin_limite_columnas``
# deja pasar más de 50 columnas (solo para comparar con one-hot completo).

CONFIGS: dict[str, dict[str, Any]] = {
    # Línea base (v0.7 fase 2): el comportamiento por defecto (estima el tiempo, que puede sugerir max_k = 3).
    "base_defecto": {"opciones": {"estimar_tiempo": True}},
    "chisq_sin_limite": {"pc": {"prueba": "chisq", "max_k": None}},
    "chisq_k3": {"pc": {"prueba": "chisq", "max_k": 3}},
    "fisherz_sin_limite": {"pc": {"prueba": "fisherz", "max_k": None}},
    "fisherz_k3": {"pc": {"prueba": "fisherz", "max_k": 3}},
    "mv_fisherz_sin_limite": {"pc": {"prueba": "mv_fisherz", "max_k": None}},
    "mv_fisherz_k3": {"pc": {"prueba": "mv_fisherz", "max_k": 3}},
    # max_k intermedios (sección 2).
    "chisq_k2": {"pc": {"prueba": "chisq", "max_k": 2}},
    "fisherz_k2": {"pc": {"prueba": "fisherz", "max_k": 2}},
    "fisherz_k4": {"pc": {"prueba": "fisherz", "max_k": 4}},
    # v0.7 fase 3: las reglas nuevas (prueba, max_k y umbral por defecto), sin estimar el tiempo (no lo usan).
    "nueva": {"agrupar_por_defecto": True},
    "nueva_con_conocimiento": {"agrupar_por_defecto": True, "inmutables_exogenas": True},
    "nueva_one_hot": {"nominales": "one_hot", "sin_limite_columnas": True},
}
GRUPOS = {
    "nueva": ["nueva", "nueva_con_conocimiento"],
    "linea_base": ["base_defecto", "chisq_sin_limite", "chisq_k3", "fisherz_sin_limite", "fisherz_k3",
                   "mv_fisherz_sin_limite", "mv_fisherz_k3"],
}


def _mezclar(base: Any, cambios: Any) -> Any:
    if isinstance(base, dict) and isinstance(cambios, dict):
        return {**base, **{k: _mezclar(base.get(k), v) for k, v in cambios.items()}}
    return cambios


def decisiones_para(verdad: dict[str, Any], config: dict[str, Any], csv: Path) -> dict[str, Any]:
    import pandas as pd

    datos = pd.read_csv(csv)
    objetivo = verdad["objetivo"]
    nominales = config.get("nominales")
    esquema, ordenes = {}, {}
    for columna, tipo in verdad["tipos"].items():
        if columna == objetivo:
            continue
        tratamiento = TRATAMIENTO[tipo]
        if tipo == "nominal" and nominales:
            tratamiento = nominales
        elif tipo == "nominal" and config.get("agrupar_por_defecto") and datos[columna].nunique() > 10:
            tratamiento = "agrupar_raras"  # el tratamiento por defecto de v0.7 (opción sugerida del esquema)
        esquema[columna] = tratamiento
        if tipo == "ordinal":
            ordenes[columna] = sorted(datos[columna].dropna().unique().tolist())
    decisiones = {
        "objetivo": objetivo,
        "esquema": {"politica": "aplicar_confianza_alta", "decisiones": esquema, "ordenes": ordenes},
        "pc": {},
        "politicas": {"modificables": verdad["modificables"], "supuestos": "aceptar_y_registrar",
                      "aristas_sin_orientar": "por_ajuste"},
        "opciones": {"max_procesos": 1, "estimar_tiempo": False, "evaluar": False, "hasta": "modelo_causal"},
    }
    decisiones["pc"] = _mezclar(decisiones["pc"], config.get("pc", {}))
    decisiones["opciones"] = _mezclar(decisiones["opciones"], config.get("opciones", {}))
    if config.get("inmutables_exogenas"):
        decisiones["conocimiento_previo"] = {"inmutables": list(verdad["exogenas"])}
    return decisiones


# --- Métricas ---------------------------------------------------------------------------------------------------


def origen_de_columnas(preparados) -> dict[str, str]:
    """Columna preparada → columna original (one-hot e indicadores a su origen)."""
    return {c.nombre: c.parametros.get("columna_original") or c.nombre for c in preparados.columnas}


def plegar(aristas: list[dict[str, Any]], origen: dict[str, str]) -> dict[frozenset, tuple[str, str] | None]:
    """``{par: (origen, destino) si está orientada, None si no}`` sobre las columnas originales."""
    por_par: dict[frozenset, list[tuple[str, str] | None]] = {}
    for a in aristas:
        o, d = origen.get(a["origen"], a["origen"]), origen.get(a["destino"], a["destino"])
        if o == d:
            continue
        por_par.setdefault(frozenset((o, d)), []).append((o, d) if a["tipo"] != "sin_orientar" else None)
    plegadas = {}
    for par, sentidos in por_par.items():
        distintos = set(sentidos)
        plegadas[par] = sentidos[0] if len(distintos) == 1 and None not in distintos else None
    return plegadas


def _prf(aciertos: int, predichas: int, verdaderas: int) -> dict[str, float]:
    p = aciertos / predichas if predichas else 0.0
    r = aciertos / verdaderas if verdaderas else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}


def comparar(plegadas: dict[frozenset, tuple[str, str] | None], verdad: dict[str, Any]) -> dict[str, Any]:
    verdaderas = {(o, d) for o, d in verdad["aristas"]}
    pares_v = {frozenset(a) for a in verdaderas}
    pares_p = set(plegadas)
    flechas_p = {s for s in plegadas.values() if s is not None}
    mal_orientadas = sum(1 for (o, d) in verdaderas if frozenset((o, d)) in pares_p and plegadas[frozenset((o, d))] != (o, d))
    objetivo = verdad["objetivo"]
    causas = sorted(o for (o, d) in flechas_p if d == objetivo)
    return {
        "esqueleto": _prf(len(pares_p & pares_v), len(pares_p), len(pares_v)),
        "orientacion": _prf(len(flechas_p & verdaderas), len(flechas_p), len(verdaderas)),
        "shd": len(pares_v - pares_p) + len(pares_p - pares_v) + mal_orientadas,
        "aristas": len(pares_p), "verdaderas": len(pares_v),
        "faltantes": sorted("—".join(sorted(p)) for p in pares_v - pares_p),
        "sobrantes": sorted("—".join(sorted(p)) for p in pares_p - pares_v),
        "sin_orientar": sum(1 for s in plegadas.values() if s is None),
        "causas_directas": causas,
        "causas_verdaderas": sorted(o for (o, d) in verdaderas if d == objetivo),
    }


def violaciones(plegadas: dict[frozenset, tuple[str, str] | None], inmutables: list[str], objetivo: str) -> list[str]:
    """Aristas finales que contradicen el conocimiento previo (inmutables que reciben, objetivo que emite)."""
    malas = []
    for par, sentido in plegadas.items():
        if sentido is None:
            if par & set(inmutables) or objetivo in par:
                malas.append("—".join(sorted(par)) + " (sin orientar)")
            continue
        o, d = sentido
        if d in inmutables or o == objetivo:
            malas.append(f"{o}->{d}")
    return malas


def _orientar_y_medir(contenido: dict[str, Any], preparados, verdad: dict[str, Any], umbral: float) -> dict[str, Any]:
    from pcapp_nucleo.causal.subgrafo import subgrafo_objetivo
    from pcapp_nucleo.orientacion_ajuste import orientar_por_ajuste
    from pcapp_nucleo.reagregacion import reagregar

    base = reagregar(contenido, umbral, []).contenido
    sin_orientar_pc = sum(1 for a in base["aristas"] if a["tipo"] == "sin_orientar")
    final, orientadas = base, 0
    if subgrafo_objetivo(base["variables"], base["aristas"], preparados.objetivo).sin_orientar:
        try:
            orientaciones = orientar_por_ajuste(base, preparados.train, preparados.objetivo, verdad["modificables"])
            final = reagregar(base, umbral, [o.a_orientacion_manual() for o in orientaciones]).contenido
            orientadas = len(orientaciones)
        except Exception as error:  # noqa: BLE001 - se informa
            return {"error": f"{type(error).__name__}: {error}"}
    medida = comparar(plegar(final["aristas"], origen_de_columnas(preparados)), verdad)
    return {**medida, "sin_orientar_pc": sin_orientar_pc, "orientadas_por_ajuste": orientadas}


def correr_uno(caso: str, nombre_config: str) -> dict[str, Any]:
    """Una corrida (en el subproceso)."""
    import warnings

    warnings.filterwarnings("ignore")
    from pcapp_nucleo import entrenamiento
    from pcapp_nucleo.entrenamiento import ErrorEntrenamiento, entrenar

    csv, verdad = casos()[caso]
    config = CONFIGS[nombre_config]
    if config.get("sin_limite_columnas"):
        from pcapp_nucleo import etapas

        etapas.exigir_columnas_permitidas = lambda columnas: None  # solo para comparar con one-hot completo
    decisiones = decisiones_para(verdad, config, csv)
    inicio = time.perf_counter()
    salida: dict[str, Any] = {"caso": caso, "config": nombre_config, "decisiones_pc": decisiones["pc"]}
    try:
        resultado = entrenar(str(csv), decisiones)
        contenido, error = resultado.grafo, None
        registro = resultado.registro
        preparados = resultado.preparados
        salida["tiempos"] = resultado.segundos_por_etapa
    except ErrorEntrenamiento as fallo:
        contenido, error, registro, preparados = fallo.grafo, f"{fallo.etapa}: {fallo}", None, None
    salida["segundos"] = round(time.perf_counter() - inicio, 1)
    salida["error"] = error
    if contenido is None:
        return salida
    configuracion = contenido["configuracion"]
    salida.update(prueba=configuracion["prueba"], max_k=configuracion["max_k"],
                  umbral=contenido["agregacion"]["umbral_frecuencia"], variables_pc=len(contenido["variables"]))
    if registro is not None:
        salida["registro_pc"] = [
            {"clave": d.clave, "valor": d.valor, "motivo": d.motivo} for d in registro.decisiones
            if d.etapa in ("pc", "seleccion_prueba") or d.clave.startswith("conocimiento")
        ]
        salida["orientadas_por_ajuste"] = sum(1 for d in registro.decisiones if d.clave.startswith("orientacion:"))
    if preparados is None:
        # Falló el modelo causal (p. ej. por_ajuste no pudo orientar): se mide el grafo de PC tal como quedó, con el
        # origen de cada columna deducido del nombre «columna=categoría» del one-hot.
        origen = {v: v.split("=", 1)[0] if "=" in v and v.split("=", 1)[0] in verdad["tipos"] else v
                  for v in contenido["variables"]}
        plegadas = plegar(contenido["aristas"], origen)
        salida["final"] = comparar(plegadas, verdad)
        salida["violaciones"] = violaciones(plegadas, verdad["exogenas"] if config.get("inmutables_exogenas") else [],
                                            verdad["objetivo"])
        return salida
    origen = origen_de_columnas(preparados)
    plegadas = plegar(contenido["aristas"], origen)
    salida["final"] = comparar(plegadas, verdad)
    salida["final"]["sin_orientar_pc"] = (salida["final"]["sin_orientar"] + salida.get("orientadas_por_ajuste", 0))
    inmutables = verdad["exogenas"] if config.get("inmutables_exogenas") else []
    salida["violaciones"] = violaciones(plegadas, inmutables, verdad["objetivo"])
    salida["barrido_umbral"] = {f"{u:.2f}": _orientar_y_medir(contenido, preparados, verdad, u) for u in UMBRALES}
    # Frecuencia de cada arista (cualquier sentido) en el bootstrap, para la estabilidad.
    salida["frecuencias"] = {f"{a['origen']}->{a['destino']}" if a["tipo"] != "sin_orientar" else
                             f"{a['origen']}--{a['destino']}": a["frecuencia_total"] for a in contenido["aristas"]}
    return salida


# --- El padre: subprocesos y memoria ----------------------------------------------------------------------------


def _medir(comando: list[str], limite_s: float) -> tuple[int, float, float]:
    import psutil

    inicio = time.perf_counter()
    proceso = subprocess.Popen(comando, cwd=CARPETA)
    padre = psutil.Process(proceso.pid)
    pico = 0
    while proceso.poll() is None:
        try:
            rss = padre.memory_info().rss + sum(h.memory_info().rss for h in padre.children(recursive=True))
            pico = max(pico, rss)
        except psutil.Error:
            pass
        if time.perf_counter() - inicio > limite_s:
            for h in padre.children(recursive=True):
                h.kill()
            proceso.kill()
            return -9, time.perf_counter() - inicio, pico / 2**20
        time.sleep(0.2)
    return proceso.returncode, time.perf_counter() - inicio, pico / 2**20


def ya_hechos(ruta: Path) -> set[tuple[str, str]]:
    if not ruta.exists():
        return set()
    return {(r["caso"], r["config"]) for r in map(json.loads, ruta.read_text(encoding="utf-8").splitlines()) if r}


def correr(casos_pedidos: list[str], configs: list[str], ruta: Path, limite_s: float) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    hechos = ya_hechos(ruta)
    for caso in casos_pedidos:
        for config in configs:
            if (caso, config) in hechos:
                continue
            temporal = ruta.with_suffix(f".{caso}.{config}.tmp.json")
            comando = [sys.executable, str(Path(__file__).name), "--uno", caso, config, "--a", str(temporal)]
            codigo, segundos, pico = _medir(comando, limite_s)
            if temporal.exists():
                fila = json.loads(temporal.read_text(encoding="utf-8"))
                temporal.unlink()
            else:
                fila = {"caso": caso, "config": config, "error": "tiempo agotado" if codigo == -9 else f"código {codigo}"}
            fila.update(segundos_total=round(segundos, 1), pico_mb=round(pico))
            with open(ruta, "a", encoding="utf-8") as archivo:
                archivo.write(json.dumps(fila, ensure_ascii=False) + "\n")
            final = fila.get("final") or {}
            print(f"{caso:18} {config:24} {fila.get('prueba', '-'):10} k={fila.get('max_k')} "
                  f"F1={final.get('esqueleto', {}).get('f1', '-')} SHD={final.get('shd', '-')} "
                  f"{segundos:7.1f} s {pico:6.0f} MB {fila.get('error') or ''}", flush=True)


# --- Tabla ------------------------------------------------------------------------------------------------------


def tabla(rutas: list[Path]) -> str:
    filas = [r for ruta in rutas for r in map(json.loads, ruta.read_text(encoding="utf-8").splitlines()) if r]
    lineas = [
        "| Caso | Config | Prueba | max_k | Umbral | Var. PC | F1 esq. | P / R esq. | F1 orient. | SHD | Sin orientar PC "
        "| Por ajuste | Tiempo (s) | Pico (MB) | Error |",
        "|---|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in filas:
        f = r.get("final") or {}
        e, o = f.get("esqueleto", {}), f.get("orientacion", {})
        lineas.append(
            f"| {r['caso']} | {r['config']} | {r.get('prueba', '—')} | {r.get('max_k', '—')} | {r.get('umbral', '—')} "
            f"| {r.get('variables_pc', '—')} | {e.get('f1', '—')} | {e.get('precision', '—')} / {e.get('recall', '—')} "
            f"| {o.get('f1', '—')} | {f.get('shd', '—')} | {f.get('sin_orientar_pc', '—')} "
            f"| {r.get('orientadas_por_ajuste', '—')} | {r.get('segundos_total', '—')} | {r.get('pico_mb', '—')} "
            f"| {(r.get('error') or '')[:80]} |")
    return "\n".join(lineas)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--casos", default="todos")
    parser.add_argument("--configs", default="linea_base")
    parser.add_argument("--salida", type=Path, default=CARPETA / "resultados" / "linea_base.jsonl")
    parser.add_argument("--limite-s", type=float, default=3600.0)
    parser.add_argument("--uno", nargs=2, metavar=("CASO", "CONFIG"))
    parser.add_argument("--a", type=Path)
    parser.add_argument("--tabla", nargs="+", type=Path)
    args = parser.parse_args()
    if args.tabla:
        print(tabla(args.tabla))
        return
    if args.uno:
        try:
            fila = correr_uno(*args.uno)
        except Exception:  # noqa: BLE001 - el error va al resultado
            fila = {"caso": args.uno[0], "config": args.uno[1], "error": traceback.format_exc()[-1500:]}
        args.a.write_text(json.dumps(fila, ensure_ascii=False), encoding="utf-8")
        return
    todos = list(casos())
    pedidos = todos if args.casos == "todos" else args.casos.split(",")
    configs = [c for g in args.configs.split(",") for c in GRUPOS.get(g, [g])]
    correr(pedidos, configs, args.salida, args.limite_s)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
