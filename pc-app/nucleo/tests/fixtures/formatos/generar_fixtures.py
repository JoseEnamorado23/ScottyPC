"""Genera los fixtures de compatibilidad de los formatos 1, 2 y 3 del artefacto ``.scotty``.

Cada formato se exporta con el núcleo del tag que lo producía, en un worktree temporal:

| Formato | Tag      | Archivo           |
|---------|----------|-------------------|
| 1       | v0.5.0   | ``formato1.scotty`` |
| 2       | v0.5.2   | ``formato2.scotty`` |
| 3       | v0.6.2   | ``formato3.scotty`` |

Los datos son **sintéticos** (``dataset()``, semilla fija): no hay datos reales. El proyecto se arma en
memoria (``ProyectoParaExportar``) con un grafo fijo, como en ``tests/test_artefacto.py``: el formato no
depende de PC. Tiene las variables que distinguen los formatos: una entera (``Horas``, paso 1 desde el
formato 3), una binaria, una ordinal con etiquetas de texto (``Nivel``) y una ordinal con etiquetas
numéricas que no empiezan en 0 (``Creditos``: en los formatos 1 y 2 sus límites van en códigos), una
categórica one-hot, una continua con faltantes imputados y una intermedia.

Después, con el núcleo de **v0.6.2**, se carga cada fixture y se guardan en ``esperado.json`` los
resultados de ``predecir``, ``prescribir`` y ``contrafactual`` para los casos del golden y para filas
nuevas. ``tests/test_compatibilidad_formatos.py`` exige que el núcleo actual dé exactamente lo mismo.

Uso (desde ``pc-app/nucleo``; necesita git y el entorno ``.venv`` del núcleo, cuyas librerías estrictas
—pygam, scikit-learn, numpy, scipy— quedan registradas en cada manifest):

    .venv/Scripts/python.exe tests/fixtures/formatos/generar_fixtures.py

Modos internos (los usa el propio script en subprocesos con ``PYTHONPATH`` apuntando al worktree):
``--exportar DESTINO`` y ``--esperado CARPETA``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ_REPO = AQUI.parents[4]  # pc-app/nucleo/tests/fixtures/formatos → raíz del repositorio
FORMATOS = {1: "v0.5.0", 2: "v0.5.2", 3: "v0.6.2"}
TAG_ESPERADO = "v0.6.2"
FILAS_NUEVAS = 12


def dataset(n: int = 1200, semilla: int = 7):
    import numpy as np
    import pandas as pd
    from scipy.special import expit

    rng = np.random.default_rng(semilla)
    horas = rng.integers(0, 21, n).astype(float)
    tutoria = rng.integers(0, 2, n)
    nivel = rng.choice(["bajo", "medio", "alto"], n, p=[0.4, 0.4, 0.2])
    creditos = rng.integers(12, 19, n)
    sede = rng.choice(["A", "B", "C"], n)
    edad = rng.normal(22, 3, n).round(1)
    codigo_nivel = pd.Series(nivel).map({"bajo": 0, "medio": 1, "alto": 2}).to_numpy()
    nota = (35 + 1.6 * horas + 7 * tutoria + 4 * codigo_nivel + rng.normal(0, 5, n)).round(2)
    p = expit(-9 + 0.12 * nota + 0.25 * (creditos - 15) + 0.5 * (sede == "B") - 0.04 * (edad - 22))
    y = np.where(rng.uniform(size=n) < p, "Si", "No")
    edad[rng.choice(n, max(1, n // 24), replace=False)] = np.nan  # 50 faltantes con n = 1200
    return pd.DataFrame({
        "Horas": horas, "Tutoria": tutoria, "Nivel": nivel, "Creditos": creditos, "Sede": sede, "Edad": edad,
        "Nota": nota, "Y": y,
    })


def construir_proyecto():
    """Proyecto en memoria, con la API común a v0.5.0, v0.5.2 y v0.6.2."""
    from dataclasses import replace

    from pcapp_nucleo.artefacto.exportar import ProyectoParaExportar
    from pcapp_nucleo.causal import construir_modelo, modelo_desde_diccionario
    from pcapp_nucleo.preparacion import Codificacion, DecisionesUsuario, TratamientoColumna, preparar, receta_a_diccionario
    from pcapp_nucleo.prescripcion import ObjetivoDeseado, ajustar_referencia, configuracion_por_defecto, confirmar_supuestos
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    df = dataset()
    datos = preparar(df, "Y", DecisionesUsuario(
        codificaciones={
            "Sede": Codificacion("one_hot"),
            "Nivel": Codificacion("ordinal", orden=["bajo", "medio", "alto"]),
            "Creditos": Codificacion("ordinal", orden=list(range(12, 19))),
        },
        faltantes={"Edad": TratamientoColumna(imputacion="mediana")},
    ))
    variables = list(datos.train.columns)
    aristas = [
        ("Horas", "Nota"), ("Tutoria", "Nota"), ("Nivel", "Nota"), ("Nota", "Y"), ("Creditos", "Y"),
        ("Sede=B", "Y"), ("Sede=C", "Y"), ("Edad", "Y"),
    ]
    resultado_pc = {
        "variables": variables, "aristas": [{"origen": o, "destino": d, "tipo": "dirigida"} for o, d in aristas],
        "corridas": {"completo": True},
    }
    modelo_json, evaluacion = construir_modelo(resultado_pc, datos)
    modelo = modelo_desde_diccionario(modelo_json, datos.train)
    configuracion = configuracion_por_defecto(modelo, ["Horas", "Tutoria", "Nivel", "Creditos"])
    configuracion = replace(configuracion, objetivo=ObjetivoDeseado("subir", 0.75), mu=0.01)
    configuracion = confirmar_supuestos(configuracion, list(configuracion.acciones))
    prescripcion = {
        "configuracion": a_diccionario_serializable(configuracion),
        "modelo_causal": {"huella": modelo_json["huella"], "version_resultado": 1},
        "referencia": a_diccionario_serializable(ajustar_referencia(datos.train, "Y", True)),
        "calibracion": None, "semilla": modelo.semilla,
    }
    modelo_json["resultado_pc"] = {"version": 1, "sha256": "b" * 64}
    receta = receta_a_diccionario(datos.receta)
    receta["origen"]["sha256"] = "c" * 64
    return ProyectoParaExportar(
        id="f" * 32, nombre="Fixture sintetico", archivo_original="sintetico.csv", receta=receta,
        modelo_causal=modelo_json, evaluacion_modelo=evaluacion, prescripcion=prescripcion, original=df,
    )


def exportar(destino: Path) -> None:
    from pcapp_nucleo.artefacto.exportar import exportar_artefacto_completo

    resultado = exportar_artefacto_completo(construir_proyecto(), destino)
    print(f"exportado: {resultado.ruta}")


def _sin_segundos(valor):
    if isinstance(valor, dict):
        return {k: _sin_segundos(v) for k, v in valor.items() if k != "segundos"}
    if isinstance(valor, list):
        return [_sin_segundos(v) for v in valor]
    return valor


def filas_de_prueba(art) -> list[tuple[str, dict]]:
    """(origen, fila original): los casos del golden y filas nuevas (otra semilla) en unidades originales."""
    import math

    filas = [(f"golden[{i}]", c["fila_original"]) for i, c in enumerate(art.golden["casos"])]
    nuevas = dataset(FILAS_NUEVAS, semilla=99).drop(columns=["Y"])
    for i, fila in enumerate(nuevas.to_dict(orient="records")):
        filas.append((f"nueva[{i}]", {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in fila.items()}))
    return filas


def calcular_esperado(art) -> list[dict]:
    """Resultados de la API de carga para cada fila de prueba (sin ``segundos``, el único campo no determinista)."""
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    intervencion = [{"variable": art.manifest.variables_prescriptivas[0], "tipo": "desplazar", "valor": 1}]
    salida = []
    for origen, fila in filas_de_prueba(art):
        salida.append(_sin_segundos(a_diccionario_serializable({
            "origen": origen,
            "fila": fila,
            "predecir": art.predecir(fila),
            "prescribir": art.prescribir(fila),
            "contrafactual": art.contrafactual(fila, intervencion),
        })))
    return salida


def esperado(carpeta: Path) -> None:
    from pcapp_nucleo import __version__
    from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden

    resultado = {"generado_con": f"pcapp_nucleo {__version__} ({TAG_ESPERADO})", "formatos": {}}
    for formato in FORMATOS:
        art = cargar_artefacto(carpeta / f"formato{formato}.scotty")
        informe = verificar_golden(art)
        resultado["formatos"][str(formato)] = {
            "golden": {
                "correcto": informe.correcto, "casos": informe.casos, "casos_identicos": informe.casos_identicos,
                "casos_equivalentes": informe.casos_equivalentes, "casos_fallidos": informe.casos_fallidos,
            },
            "informe_carga": art.informe_carga.tipo,
            "controles": art.controles.a_diccionario(),
            "resultados": calcular_esperado(art),
        }
    texto = json.dumps(resultado, ensure_ascii=False, indent=1, allow_nan=False, sort_keys=True)
    (carpeta / "esperado.json").write_text(texto + "\n", encoding="utf-8")
    print(f"esperado: {carpeta / 'esperado.json'}")


def _ejecutar(src: Path, *argumentos: str) -> None:
    entorno = {**os.environ, "PYTHONPATH": str(src), "PYTHONIOENCODING": "utf-8"}
    subprocess.run([sys.executable, str(Path(__file__).resolve()), *argumentos], check=True, env=entorno)


def generar() -> None:
    base = Path(tempfile.mkdtemp(prefix="scotty_fixtures_"))
    arboles: dict[str, Path] = {}
    try:
        for tag in sorted(set(FORMATOS.values()) | {TAG_ESPERADO}):
            arbol = base / tag
            subprocess.run(["git", "-C", str(RAIZ_REPO), "worktree", "add", "--detach", str(arbol), tag], check=True)
            arboles[tag] = arbol
        for formato, tag in FORMATOS.items():
            destino = AQUI / f"formato{formato}.scotty"
            destino.unlink(missing_ok=True)
            _ejecutar(arboles[tag] / "pc-app" / "nucleo" / "src", "--exportar", str(destino))
        _ejecutar(arboles[TAG_ESPERADO] / "pc-app" / "nucleo" / "src", "--esperado", str(AQUI))
    finally:
        for arbol in arboles.values():
            subprocess.run(["git", "-C", str(RAIZ_REPO), "worktree", "remove", "--force", str(arbol)], check=False)
        shutil.rmtree(base, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--exportar", type=Path)
    p.add_argument("--esperado", type=Path)
    args = p.parse_args(argv)
    if args.exportar:
        exportar(args.exportar)
    elif args.esperado:
        esperado(args.esperado)
    else:
        generar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
