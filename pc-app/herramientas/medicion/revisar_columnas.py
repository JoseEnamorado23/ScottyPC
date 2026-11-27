"""Sugerencias del núcleo por columna (revisión + plantilla + preparación) para un CSV.

Solo imprime nombres de columnas, tipos, hallazgos, acciones sugeridas y conteos; nunca filas ni
valores de los datos (salvo, para las ordinales sugeridas, el criterio y el número de niveles).

Uso (desde pc-app/):
    nucleo/.venv/Scripts/python.exe herramientas/medicion/revisar_columnas.py RUTA.csv OBJETIVO [--json SALIDA]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from pcapp_nucleo.analisis import analizar_dataset
from pcapp_nucleo.carga import cargar_dataset
from pcapp_nucleo.plantilla import generar_plantilla
from pcapp_nucleo.preparacion import preparar


def revisar(ruta: Path, objetivo: str) -> dict:
    df = cargar_dataset(ruta)
    resultado = analizar_dataset(df, objetivo)
    if not resultado.valido:
        return {"valido": False, "errores": [p.codigo for p in resultado.validacion.errores]}
    informe = resultado.informe
    decisiones = generar_plantilla(informe)
    por_columna: dict[str, list[str]] = defaultdict(list)
    for h in informe.hallazgos:
        accion = decisiones.acciones_hallazgos[h.identificador]
        texto = f"{h.tipo}→{accion.accion}"
        if accion.requiere_confirmacion:
            texto += " (requiere confirmación)"
        if h.tipo == "posible_variable_ordinal":
            texto += f" [criterio={h.evidencia['criterio']}, niveles={len(h.evidencia['orden_sugerido'])}]"
        if h.tipo == "variable_categorica":
            texto += f" [origen={h.evidencia['origen']}, valores={h.evidencia['valores_distintos']}]"
        for c in h.columnas_involucradas:
            por_columna[c].append(texto)
    datos = preparar(df, objetivo, decisiones)
    finales: dict[str, list[str]] = defaultdict(list)
    for m in datos.columnas:
        base = m.parametros.get("columna_original") or m.nombre.split("=")[0]
        finales[base].append(m.tipo_final)
    columnas = []
    for perfil in informe.perfiles_columnas:
        nombre = perfil.nombre
        columnas.append({
            "columna": nombre,
            "tipo_detectado": perfil.tipo_detectado,
            "valores_unicos": perfil.valores_unicos,
            "hallazgos": por_columna.get(nombre, []),
            "codificacion": (decisiones.codificaciones[nombre].tipo if nombre in decisiones.codificaciones else None),
            "excluida": nombre in decisiones.columnas_excluidas,
            "tipo_final": sorted(set(finales.get(nombre, []))) or None,
            "columnas_finales": len(finales.get(nombre, [])),
        })
    return {
        "valido": True, "filas": int(len(df)), "columnas": int(df.shape[1]), "objetivo": objetivo,
        "hallazgos": len(informe.hallazgos), "variables_finales": int(datos.train.shape[1] - 1),
        "por_columna": columnas,
    }


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("ruta", type=Path)
    p.add_argument("objetivo")
    p.add_argument("--json", type=Path)
    args = p.parse_args(argv)
    r = revisar(args.ruta, args.objetivo)
    if args.json:
        args.json.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    if not r["valido"]:
        print(r)
        return 1
    print(f"{args.ruta.name}: {r['filas']} filas, {r['columnas']} columnas, {r['hallazgos']} hallazgos, "
          f"{r['variables_finales']} variables finales")
    for c in r["por_columna"]:
        print(f"- {c['columna']} | {c['tipo_detectado']} | únicos={c['valores_unicos']} | cod={c['codificacion']} | "
              f"excl={c['excluida']} | final={c['tipo_final']}×{c['columnas_finales']} | {'; '.join(c['hallazgos'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
