"""Tratamiento ``agrupar_raras`` para nominales de muchas categorías (v0.7, fase 3, formato 4)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.esquema import OpcionesEsquema, sugerir_esquema
from pcapp_nucleo.preparacion import (
    CATEGORIA_OTRAS,
    Codificacion,
    DecisionesUsuario,
    ErrorPreparacion,
    agrupacion_de_raras,
    decisiones_desde_diccionario,
    preparar,
    preparar_nuevos,
)


def _datos(n: int = 600, k: int = 25, semilla: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    pesos = 1 / np.arange(1, k + 1) ** 1.2
    silabas = ["ba", "ce", "di", "fo", "gu", "la", "me", "ni", "po", "ru"]
    nombres = [silabas[i % 10].capitalize() + silabas[(i // 10 + 3 * i) % 10] for i in range(k)]
    ciudad = rng.choice(nombres, n, p=pesos / pesos.sum())
    x = rng.normal(size=n)
    return pd.DataFrame({"ciudad": ciudad, "x": x, "y": (x + rng.normal(size=n) > 0).astype(int)})


def test_conserva_las_frecuentes_y_agrupa_las_raras():
    datos = _datos()
    mapeo = agrupacion_de_raras(datos["ciudad"], Codificacion("agrupar_raras"))
    frecuencias = datos["ciudad"].value_counts(normalize=True)
    assert 1 <= len(mapeo["categorias"]) <= 3  # como mucho maximo_niveles - 1 = 3
    assert all(frecuencias[c] >= 0.05 for c in mapeo["categorias"])
    assert set(mapeo["categorias"]) | set(mapeo["agrupadas"]) == set(frecuencias.index)
    assert mapeo["otras"] == CATEGORIA_OTRAS and mapeo["agrupadas"]
    # Determinista: el mismo resultado con las filas en otro orden.
    otra = agrupacion_de_raras(datos["ciudad"].sample(frac=1, random_state=1), Codificacion("agrupar_raras"))
    assert otra["categorias"] == mapeo["categorias"]


def test_siempre_queda_una_categoria_en_otras():
    serie = pd.Series(["a"] * 50 + ["b"] * 50)
    mapeo = agrupacion_de_raras(serie, Codificacion("agrupar_raras", maximo_niveles=6, frecuencia_minima=0.0))
    assert mapeo["categorias"] == ["a"] and mapeo["agrupadas"] == ["b"]


def test_preparar_y_una_categoria_nueva_va_a_otras():
    datos = _datos()
    p = preparar(datos, "y", DecisionesUsuario(codificaciones={"ciudad": Codificacion("agrupar_raras")}))
    guardada = p.receta.parametros_previos["codificaciones"]["ciudad"]
    columnas = [c for c in p.train.columns if c.startswith("ciudad=")]
    assert columnas == [f"ciudad={c}" for c in guardada["categorias"]]  # «(otras)» es la referencia
    nuevo = datos.drop(columns="y").head(4).copy()
    nuevo.loc[0, "ciudad"] = "Inventada"
    nuevo.loc[1, "ciudad"] = guardada["agrupadas"][-1]
    nuevo.loc[2, "ciudad"] = guardada["categorias"][0]
    r = preparar_nuevos(nuevo, p.receta)
    assert r.problemas == []
    assert r.datos.loc[0, columnas].sum() == 0 and r.datos.loc[1, columnas].sum() == 0
    assert r.datos.loc[2, f"ciudad={guardada['categorias'][0]}"] == 1


def test_parametros_invalidos_y_decisiones_anteriores_sin_cambios():
    with pytest.raises(ErrorPreparacion, match="maximo_niveles"):
        preparar(_datos(), "y", DecisionesUsuario(codificaciones={"ciudad": Codificacion("agrupar_raras", maximo_niveles=1)}))
    # Las decisiones de antes (sin los campos nuevos) se leen igual.
    d = decisiones_desde_diccionario({"codificaciones": {"ciudad": {"tipo": "one_hot"}}})
    assert d.codificaciones["ciudad"].tipo == "one_hot" and d.codificaciones["ciudad"].maximo_niveles is None


def test_el_esquema_lo_sugiere_como_opcion_por_defecto_y_pregunta():
    esquema = sugerir_esquema(_datos(), OpcionesEsquema(objetivo="y"))
    ciudad = next(c for c in esquema.columnas if c.nombre == "ciudad")
    assert ciudad.tratamiento == "agrupar_raras" and ciudad.requiere_decision
    assert ciudad.pregunta.sugerida == "agrupar_raras"
    assert [o.valor for o in ciudad.pregunta.opciones][:3] == ["agrupar_raras", "one_hot", "excluir"]
    assert ciudad.agrupacion_sugerida["categorias"]


def test_sin_categorias_frecuentes_sugiere_excluir():
    rng = np.random.default_rng(0)
    datos = pd.DataFrame({"codigo": [f"K{i}" for i in rng.integers(0, 200, 600)], "y": rng.integers(0, 2, 600)})
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    codigo = next(c for c in esquema.columnas if c.nombre == "codigo")
    if codigo.tipo == "nominal":
        assert codigo.tratamiento == "excluir"



# --- En el artefacto (formato 4) -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def artefacto_agrupado(tmp_path_factory):
    from dataclasses import replace

    from scipy.special import expit

    from pcapp_nucleo.artefacto.cargar import cargar_artefacto
    from pcapp_nucleo.artefacto.exportar import ProyectoParaExportar, exportar_artefacto_completo
    from pcapp_nucleo.causal import construir_modelo, modelo_desde_diccionario
    from pcapp_nucleo.preparacion import receta_a_diccionario
    from pcapp_nucleo.prescripcion import (
        ObjetivoDeseado, ajustar_referencia, configuracion_por_defecto, confirmar_supuestos,
    )
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    rng = np.random.default_rng(4)
    n = 1500
    sede = rng.choice(["Norte", "Sur", "Centro", "Rara"], n, p=[0.5, 0.3, 0.18, 0.02])
    horas = rng.integers(0, 21, n).astype(float)
    nota = (40 + 2.0 * horas + 6 * (sede == "Sur") + rng.normal(0, 5, n)).round(2)
    y = np.where(rng.uniform(size=n) < expit(-8 + 0.12 * nota), "Si", "No")
    df = pd.DataFrame({"Sede": sede, "Horas": horas, "Nota": nota, "Y": y})
    datos = preparar(df, "Y", DecisionesUsuario(codificaciones={"Sede": Codificacion("agrupar_raras")}))
    guardada = datos.receta.parametros_previos["codificaciones"]["Sede"]
    assert "Rara" in guardada["agrupadas"]
    aristas = [("Horas", "Nota"), ("Nota", "Y")] + [(f"Sede={c}", "Nota") for c in guardada["categorias"]]
    resultado_pc = {"variables": list(datos.train.columns), "corridas": {"completo": True},
                    "aristas": [{"origen": o, "destino": d, "tipo": "dirigida"} for o, d in aristas]}
    modelo_json, evaluacion = construir_modelo(resultado_pc, datos)
    modelo = modelo_desde_diccionario(modelo_json, datos.train)
    configuracion = configuracion_por_defecto(modelo, ["Horas"])
    configuracion = replace(configuracion, objetivo=ObjetivoDeseado("subir", 0.8), mu=0.01)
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
    proyecto = ProyectoParaExportar(
        id="d" * 32, nombre="Agrupada", archivo_original="agrupada.csv", receta=receta, modelo_causal=modelo_json,
        evaluacion_modelo=evaluacion, prescripcion=prescripcion, original=df,
    )
    ruta = exportar_artefacto_completo(proyecto, tmp_path_factory.mktemp("agrupada")).ruta
    return cargar_artefacto(ruta), guardada, df


def test_el_artefacto_guarda_el_mapeo_y_una_sede_nueva_va_a_otras(artefacto_agrupado):
    art, guardada, df = artefacto_agrupado
    columna = art.esquema_entrada.columna("Sede")
    assert columna.agrupacion == {"otras": "(otras)", "conservadas": guardada["categorias"],
                                  "agrupadas": guardada["agrupadas"]}
    assert sum("agrupacion" in c for c in art.esquema_entrada.a_diccionario()["columnas"]) == 1
    fila = df.drop(columns="Y").iloc[0].to_dict()
    rara = art.predecir({**fila, "Sede": "Rara"})
    nueva = art.predecir({**fila, "Sede": "Inventada"})
    assert rara["probabilidad"] == pytest.approx(nueva["probabilidad"])  # las dos son «(otras)»
    informe = art.validar_filas(pd.DataFrame([{**fila, "Sede": "Inventada"}]))
    assert informe.filas_preparables == 1 and informe.correcto and informe.categorias_no_vistas == {"Sede": ["Inventada"]}


def test_un_artefacto_anterior_al_formato_4_no_puede_traer_agrupar_raras(artefacto_agrupado):
    from pcapp_nucleo.artefacto import formato as f

    art, _, _ = artefacto_agrupado
    datos = art.esquema_entrada.a_diccionario()
    datos["version_formato"] = 3
    with pytest.raises(f.ErrorFormatoArtefacto, match="formato 4"):
        f.esquema_entrada_desde_diccionario(datos)


# --- Presupuesto de columnas para PC ----------------------------------------------------------------------------


def _muchas_nominales(nominales: int, semilla: int = 11, n: int = 1200) -> pd.DataFrame:
    """``nominales`` columnas de 12 categorías (todas frecuentes: 3 conservadas cada una) más 10 numéricas."""
    rng = np.random.default_rng(semilla)
    silabas = ["ba", "ce", "di", "fo", "gu", "la", "me", "ni", "po", "ru", "sa", "te"]
    datos = {}
    for j in range(nominales):
        nombres = [f"{silabas[i].capitalize()}{silabas[(i + j + 1) % 12]}{silabas[(3 * i + j) % 12]}" for i in range(12)]
        pesos = np.linspace(2.0, 1.0, 12)
        datos[f"nom_{j:02d}"] = rng.choice(nombres, n, p=pesos / pesos.sum())
    for j in range(10):
        datos[f"x{j}"] = rng.normal(size=n)
    datos["y"] = (datos["x0"] + (datos["nom_00"] == datos["nom_00"][0]) + rng.normal(size=n) > 0.5).astype(int)
    return pd.DataFrame(datos)


def test_el_presupuesto_quita_las_categorias_menos_frecuentes_hasta_caber():
    from pcapp_nucleo.esquema import _columnas_pc

    datos = _muchas_nominales(16)  # 16 × 3 + 10 + 1 = 59 columnas sin presupuesto; caben con 1 o 2 por nominal
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    nominales = [c for c in esquema.columnas if c.nombre.startswith("nom_")]

    assert sum(_columnas_pc(c) for c in esquema.columnas) <= 50
    assert all(c.pregunta.sugerida == "agrupar_raras" for c in nominales)  # ninguna excluida: bastó recortar
    assert all(1 <= len(c.agrupacion_sugerida["categorias"]) <= 3 for c in nominales)
    recortadas = [c for c in nominales if len(c.agrupacion_sugerida["categorias"]) < 3]
    assert recortadas and all("Presupuesto de columnas" in c.pregunta.texto for c in recortadas)
    assert all(any("Presupuesto de columnas" in m for m in c.motivos) for c in recortadas)
    # Lo recortado es lo menos frecuente y la preparación lo reproduce con su maximo_niveles.
    c = recortadas[0]
    assert c.agrupacion_sugerida["maximo_niveles"] == len(c.agrupacion_sugerida["categorias"]) + 1

    from pcapp_nucleo.esquema import aplicar_esquema

    aplicadas = aplicar_esquema(DecisionesUsuario(), esquema, datos, "y", prellenar=True).decisiones
    p = preparar(datos, "y", aplicadas)
    assert len(p.train.columns) <= 50


def test_sin_caber_ni_con_una_categoria_sugiere_excluir_la_menos_informativa():
    from pcapp_nucleo.esquema import _columnas_pc

    datos = _muchas_nominales(45)  # 45 + 10 + 1 = 56 columnas aun con una categoría por nominal
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    excluidas = [c for c in esquema.columnas if c.pregunta and c.pregunta.sugerida == "excluir"]

    assert sum(_columnas_pc(c) for c in esquema.columnas) <= 50
    assert excluidas and "nom_00" not in [c.nombre for c in excluidas]  # la que causa y es la más informativa
    assert all("menos informa sobre el objetivo" in c.pregunta.texto for c in excluidas)
    assert all(c.requiere_decision for c in excluidas)  # nunca en silencio: siguen preguntando


def test_entrenar_anota_el_mapeo_y_el_presupuesto_en_el_registro():
    """La etapa de esquema de entrenar() (sin correr PC): mapeo y motivo del presupuesto, aun con decisión explícita."""
    from pcapp_nucleo import entrenamiento as e
    from pcapp_nucleo.revision import revisar_dataset as revisar

    datos = _muchas_nominales(16, n=600)
    registro = e._Registro(e.PoliticasEntrenamiento(modificables=["x1"]))
    elegidas = {c: "agrupar_raras" for c in datos.columns if c.startswith("nom_")}
    e._aplicar_esquema(datos, "y", revisar(datos, "y"), DecisionesUsuario(),
                       {"politica": "aplicar_confianza_alta", "decisiones": elegidas}, {}, registro)
    entradas = {d.clave: d for d in registro.decisiones if d.clave.startswith("agrupacion:")}
    assert len(entradas) == 16
    assert all(set(d.valor) == {"conservadas", "otras", "agrupadas"} for d in entradas.values())
    assert any("Presupuesto de columnas" in d.motivo for d in entradas.values())
