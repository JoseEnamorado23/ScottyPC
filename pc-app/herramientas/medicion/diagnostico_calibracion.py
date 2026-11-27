"""Diagnóstico de la calibración de μ: en qué paso del optimizador se pierde el éxito con μ > 0.

Reproduce el pipeline por defecto (como ``medir_pipeline.py``) hasta el modelo causal y, para los
casos de train alcanzables con μ = 0, sigue la solución por las fases de ``optimizar_caso``
(optimizar → pulir → cerrar → recortar → rejilla) con μ = 0 y con el primer μ de la rejilla.
Solo imprime cifras agregadas (conteos y brechas), nunca filas.

Uso (desde pc-app/): nucleo/.venv/Scripts/python.exe herramientas/medicion/diagnostico_calibracion.py factores [--casos 40]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from medir_pipeline import DATASETS, DATOS_WEB, ruta_dataset  # noqa: E402


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("dataset")
    p.add_argument("--casos", type=int, default=40)
    p.add_argument("--filas", type=int)
    args = p.parse_args(argv)

    from pcapp_nucleo.analisis import analizar_dataset
    from pcapp_nucleo.carga import cargar_dataset
    from pcapp_nucleo.causal import caso_desde_test, construir_modelo, evaluar_aplicabilidad, modelo_desde_diccionario
    from pcapp_nucleo.exportacion import exportar
    from pcapp_nucleo.caracterizacion import caracterizar
    from pcapp_nucleo.pc_bootstrap import agregar, ejecutar_bootstrap, matriz_spearman
    from pcapp_nucleo.pc_config import configuracion_por_defecto as pc_por_defecto
    from pcapp_nucleo.plantilla import generar_plantilla
    from pcapp_nucleo.preparacion import preparar
    from pcapp_nucleo.prescripcion import configuracion_por_defecto, confirmar_supuestos
    from pcapp_nucleo.prescripcion.configuracion import REJILLA_MU
    from pcapp_nucleo.prescripcion.optimizadores import GradienteProximal, _a_rejilla, cerrar, pulir, recortar
    from pcapp_nucleo.prescripcion.prescriptor import semilla_de_caso
    from pcapp_nucleo.prescripcion.problema import ProblemaPrescripcion
    from pcapp_nucleo.seleccion_prueba import recomendar_prueba
    from pcapp_nucleo.utilidades import a_diccionario_serializable
    import json, tempfile

    objetivo = DATASETS[args.dataset]["objetivo"]
    df = cargar_dataset(ruta_dataset(args.dataset, DATOS_WEB))
    if args.filas:
        df = df.sample(n=args.filas, random_state=42).sort_index()
    informe = analizar_dataset(df, objetivo).informe
    datos = preparar(df, objetivo, generar_plantilla(informe))
    rec = recomendar_prueba(datos, estimar=False)
    variables = [c for c in datos.train.columns if c != objetivo]
    pc = replace(pc_por_defecto(list(datos.train.columns), objetivo, rec.prueba, rec.max_k_sugerido),
                 modificables=variables, procesos=1, modo_ejecucion="secuencial")
    boot = ejecutar_bootstrap(datos, pc)
    sp = matriz_spearman(datos.train, boot.variables)
    grafo = agregar(boot, datos, pc, sp)
    with tempfile.TemporaryDirectory() as t:
        exportar(t, pc, datos.receta, boot, grafo, caracterizar(grafo, boot, variables), sp)
        contenido = json.loads((Path(t) / "resultado.json").read_text(encoding="utf-8"))
    bloq = [x.codigo for x in evaluar_aplicabilidad(contenido, datos) if x.severidad == "bloqueante"]
    if bloq:
        print("bloqueado:", bloq)
        return 1
    modelo_json, _ = construir_modelo(contenido, datos, a_diccionario_serializable(rec.diagnosticos))
    modelo = modelo_desde_diccionario(modelo_json, datos.train)
    conf = configuracion_por_defecto(modelo, variables)
    conf = confirmar_supuestos(conf, list(conf.acciones))
    print("objetivo:", conf.objetivo, "| prescriptivas:", list(conf.acciones))
    for v, a in conf.acciones.items():
        print(f"  {v}: min={a.minimo} max={a.maximo} cambio_maximo={a.cambio_maximo} paso={a.paso}")
    opt = GradienteProximal.desde(conf, arranques_aleatorios=0)
    mu1 = REJILLA_MU[0]
    fases = Counter()
    brechas_mu = []
    alcanzables = 0
    for indice in datos.train.index:
        if alcanzables >= args.casos:
            break
        caso = caso_desde_test(modelo, datos.train, int(indice))
        prob = ProblemaPrescripcion(modelo, caso, conf, 0.0)
        if prob.alcanzado(float(prob.p([np.zeros(prob.k)], [prob.actual])[0])):
            continue
        semilla = semilla_de_caso(modelo, caso)
        s0 = _a_rejilla(prob, recortar(prob, cerrar(prob, pulir(prob, opt.optimizar(prob, semilla, None)))))
        if not prob.alcanzado(float(prob.p([s0.d], [s0.estado])[0])):
            continue
        alcanzables += 1
        con = prob.con_mu(mu1)
        cruda = opt.optimizar(con, semilla, s0)
        pul = pulir(con, cruda)
        cer = cerrar(con, pul)
        rec_ = recortar(con, cer)
        rej = _a_rejilla(con, rec_)
        estado = []
        for nombre, s in (("optimizar", cruda), ("pulir", pul), ("cerrar", cer), ("recortar", rec_), ("rejilla", rej)):
            pp = float(con.p([s.d], [s.estado])[0])
            estado.append(f"{nombre}:{'ok' if con.alcanzado(pp) else 'no'}(acc={int(np.count_nonzero(s.d)) + sum(e != a.actual for e, a in zip(s.estado, con.discretas))})")
        fases[" → ".join(estado)] += 1
        brechas_mu.append(float(con.brecha(np.array([float(con.p([rej.d], [rej.estado])[0])]))[0]))
    print(f"casos alcanzables con μ=0 analizados: {alcanzables}; μ={mu1}")
    for k, n in fases.most_common(10):
        print(f"  {n:3d} × {k}")
    if brechas_mu:
        b = np.array(brechas_mu)
        print(f"  brecha final con μ={mu1}: mediana {np.median(b):.3g}, máx {b.max():.3g}, >0: {(b > 1e-12).sum()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
