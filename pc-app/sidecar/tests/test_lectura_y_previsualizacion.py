"""Endpoints de solo lectura (revisión guardada, datos por hoja, distribución)
y previsualización de decisiones a partir de elecciones."""

import json
from pathlib import Path

import pandas as pd

from conftest import CEROS, crear_proyecto, ok
from fixtures.datos_ceros import CEROS_FALTANTES, CEROS_LEGITIMOS, escribir_dataset_ceros

FIXTURES = Path(__file__).parent / "fixtures"


def test_revision_guardada(cliente, diabetes):
    proyecto = crear_proyecto(cliente, diabetes)
    sin_revision = cliente.get(f"/proyectos/{proyecto}/revision")
    assert sin_revision.status_code == 409

    revisada = ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "Outcome"}))
    guardada = ok(cliente.get(f"/proyectos/{proyecto}/revision"))

    assert guardada == revisada
    acciones = ok(cliente.get(f"/proyectos/{proyecto}/decisiones/plantilla"))["acciones_hallazgos"]
    pendientes = [a for a in acciones.values() if a["requiere_confirmacion"]]
    assert (len(guardada["hallazgos"]), len(pendientes)) == (7, 6)


def test_datos_por_hoja(cliente, tmp_path):
    ruta = tmp_path / "libro.xlsx"
    with pd.ExcelWriter(ruta) as escritor:
        pd.DataFrame({"x": range(150), "y": [0, 1] * 75}).to_excel(escritor, sheet_name="datos", index=False)
        pd.DataFrame({"a": [1, 2]}).to_excel(escritor, sheet_name="notas", index=False)
    proyecto = crear_proyecto(cliente, ruta)

    primera = ok(cliente.get(f"/proyectos/{proyecto}/datos"))
    notas = ok(cliente.get(f"/proyectos/{proyecto}/datos", params={"hoja": "notas"}))
    inexistente = cliente.get(f"/proyectos/{proyecto}/datos", params={"hoja": "otra"})

    assert (primera["hoja"], primera["hojas"], primera["filas"]) == ("datos", ["datos", "notas"], 150)
    assert primera["columnas"] == ["x", "y"] and len(primera["vista_previa"]) == 20
    assert (notas["hoja"], notas["filas"], notas["vista_previa"]) == ("notas", 2, [{"a": 1}, {"a": 2}])
    assert inexistente.status_code == 422
    assert inexistente.json()["error"]["detalles"][0]["campo"] == "hoja"


def test_datos_csv_sin_hojas(cliente, diabetes):
    datos = ok(cliente.get(f"/proyectos/{crear_proyecto(cliente, diabetes)}/datos"))

    assert (datos["hoja"], datos["hojas"], datos["filas"]) == (None, None, 768)


def test_distribucion_categorias_e_histograma(cliente, diabetes):
    proyecto = crear_proyecto(cliente, diabetes)

    objetivo = ok(cliente.get(f"/proyectos/{proyecto}/distribucion", params={"columna": "Outcome"}))
    glucosa = ok(cliente.get(f"/proyectos/{proyecto}/distribucion", params={"columna": "Glucose"}))
    inexistente = cliente.get(f"/proyectos/{proyecto}/distribucion", params={"columna": "Nada"})

    assert objetivo["tipo"] == "categorias" and objetivo["total"] == 768
    assert {c["valor"]: c["conteo"] for c in objetivo["categorias"]} == {0: 500, 1: 268}
    assert round(sum(c["porcentaje"] for c in objetivo["categorias"])) == 100
    assert glucosa["tipo"] == "histograma" and glucosa["categorias"] == []
    assert len(glucosa["histograma"]["limites"]) == len(glucosa["histograma"]["conteos"]) + 1 == 21
    assert sum(glucosa["histograma"]["conteos"]) == 768
    assert inexistente.status_code == 422
    assert inexistente.json()["error"]["detalles"][0]["campo"] == "columna"


def test_distribucion_agrupa_otros(cliente, tmp_path):
    ruta = tmp_path / "muchas.csv"
    pd.DataFrame({"c": [f"v{i % 30}" for i in range(300)], "y": [0, 1] * 150}).to_csv(ruta, index=False)
    proyecto = crear_proyecto(cliente, ruta)

    distribucion = ok(cliente.get(f"/proyectos/{proyecto}/distribucion", params={"columna": "c"}))

    assert len(distribucion["categorias"]) == 21 and distribucion["valores_distintos"] == 30
    assert distribucion["categorias"][-1] == {"valor": "otros", "conteo": 100, "porcentaje": 33.33}


def test_previsualizar_decisiones(cliente, diabetes):
    proyecto = crear_proyecto(cliente, diabetes)
    ruta = f"/proyectos/{proyecto}/decisiones/previsualizar"
    assert cliente.post(ruta, json={"elecciones": {}}).status_code == 409
    informe = ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "Outcome"}))
    ceros = {h["columnas_involucradas"][0]: h["identificador"]
             for h in informe["hallazgos"] if h["tipo"] == "ceros_sospechosos"}

    plantilla = ok(cliente.get(f"/proyectos/{proyecto}/decisiones/plantilla"))
    sin_elecciones = ok(cliente.post(ruta, json={"elecciones": {}}))
    elegidas = ok(cliente.post(ruta, json={"elecciones": {ceros[c]: "ceros_como_faltantes_imputar_mediana"
                                                          for c in CEROS}}))

    assert sin_elecciones == plantilla
    for columna in CEROS:
        assert elegidas["faltantes"][columna] == {"ceros_como_faltantes": True, "indicador_medido": False,
                                                  "imputacion": "mediana"}
        assert elegidas["acciones_hallazgos"][ceros[columna]]["accion"] == "ceros_como_faltantes_imputar_mediana"
    # Previsualizar no guarda nada.
    assert cliente.get(f"/proyectos/{proyecto}/decisiones").status_code == 409
    # Guardar lo previsualizado se acepta tal cual.
    ok(cliente.put(f"/proyectos/{proyecto}/decisiones", json=elegidas))


def test_previsualizar_eleccion_no_valida(cliente, diabetes):
    proyecto = crear_proyecto(cliente, diabetes)
    informe = ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "Outcome"}))
    identificador = informe["hallazgos"][0]["identificador"]
    ruta = f"/proyectos/{proyecto}/decisiones/previsualizar"

    accion = cliente.post(ruta, json={"elecciones": {identificador: "borrar"}})
    hallazgo = cliente.post(ruta, json={"elecciones": {"no_existe": "conservar"}})
    tipo = cliente.post(ruta, json={"elecciones": {identificador: 3}})

    assert accion.status_code == hallazgo.status_code == tipo.status_code == 422
    assert accion.json()["error"]["codigo"] == "ELECCION_NO_VALIDA"
    assert accion.json()["error"]["detalles"][0]["campo"] == f"elecciones.{identificador}"
    assert hallazgo.json()["error"]["detalles"][0]["campo"] == "elecciones.no_existe"
    assert tipo.json()["error"]["detalles"][0]["campo"] == f"elecciones.{identificador}"


def test_decisiones_de_la_app_coinciden_con_las_de_la_terminal(cliente, tmp_path):
    """Criterio de aceptación: confirmar los ceros como faltantes en la app da las mismas decisiones que
    la plantilla de la terminal editada a mano (``fixtures/decisiones_terminal_ceros.json``, generada con
    la CLI real por ``fixtures/generar_decisiones_terminal.py`` sobre un dataset sintético).
    Solo difiere ``acciones_hallazgos``: en la terminal se editó ``faltantes`` a mano."""
    terminal = json.loads((FIXTURES / "decisiones_terminal_ceros.json").read_text(encoding="utf-8"))
    proyecto = crear_proyecto(cliente, escribir_dataset_ceros(tmp_path))
    informe = ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "Resultado"}))
    elecciones = {
        h["identificador"]: "ceros_como_faltantes" if h["columnas_involucradas"] != [CEROS_LEGITIMOS] else "conservar"
        for h in informe["hallazgos"] if h["tipo"] == "ceros_sospechosos"
    }
    assert len(elecciones) == len(CEROS_FALTANTES) + 1

    previsualizadas = ok(cliente.post(f"/proyectos/{proyecto}/decisiones/previsualizar", json={"elecciones": elecciones}))
    ok(cliente.put(f"/proyectos/{proyecto}/decisiones", json=previsualizadas))
    guardadas = ok(cliente.get(f"/proyectos/{proyecto}/decisiones"))

    assert sorted(terminal["faltantes"]) == sorted(CEROS_FALTANTES)
    assert {k: v for k, v in guardadas.items() if k not in ("acciones_hallazgos", "separacion")} == {
        k: v for k, v in terminal.items() if k != "acciones_hallazgos"
    }


def test_previsualizar_marca_manual_de_ordinal(cliente, diabetes):
    proyecto = crear_proyecto(cliente, diabetes)
    ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "Outcome"}))
    ruta = f"/proyectos/{proyecto}/decisiones/previsualizar"
    base = ok(cliente.post(ruta, json={"elecciones": {}}))
    assert "Pregnancies" not in base["codificaciones"]

    marcada = ok(cliente.post(ruta, json={"elecciones": {"ordinal_manual:Pregnancies": "marcar"}}))
    codificacion = marcada["codificaciones"]["Pregnancies"]
    assert codificacion["tipo"] == "ordinal" and codificacion["orden"] == sorted(codificacion["orden"])
    assert {k: v for k, v in marcada["codificaciones"].items() if k != "Pregnancies"} == base["codificaciones"]
    # Se puede guardar y desmarcar.
    ok(cliente.put(f"/proyectos/{proyecto}/decisiones", json=marcada))
    quitada = ok(cliente.post(ruta, json={"elecciones": {"ordinal_manual:Pregnancies": "quitar"}}))
    assert quitada["codificaciones"] == base["codificaciones"]

    invalida = cliente.post(ruta, json={"elecciones": {"ordinal_manual:no_existe": "marcar"}})
    assert invalida.status_code == 422 and invalida.json()["error"]["codigo"] == "ELECCION_NO_VALIDA"


# --- Esquema sugerido (v0.7, fase 2) ----------------------------------------------------------------------------


def _proyecto_con_esquema(cliente, tmp_path):
    import numpy as np

    rng = np.random.default_rng(3)
    n = 300
    dataframe = pd.DataFrame({
        "correo": [f"persona{i}@correo.com" for i in range(n)],
        "programa": rng.choice([33, 171, 8014, 9003, 9070, 9119, 9130, 9147, 9238, 9254, 9500, 9556], n,
                               p=rng.dirichlet(np.full(12, 0.6))),
        "satisfaccion": rng.choice(["bajo", "medio", "alto"], n),
        "estrato": rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.15, 0.35, 0.3, 0.12, 0.05, 0.03]),
        "nota": rng.normal(3.5, 0.5, n).round(2),
        "y": rng.integers(0, 2, n),
    })
    ruta = tmp_path / "esquema.csv"
    dataframe.to_csv(ruta, index=False)
    proyecto = crear_proyecto(cliente, ruta)
    ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": "y"}))
    return proyecto


def test_el_esquema_se_calcula_al_revisar_con_confianza_motivos_y_preguntas(cliente, tmp_path):
    proyecto = _proyecto_con_esquema(cliente, tmp_path)
    esquema = ok(cliente.get(f"/proyectos/{proyecto}/esquema"))
    columnas = {c["nombre"]: c for c in esquema["columnas"]}
    assert columnas["correo"]["tipo"] == "dato_personal" and columnas["correo"]["tratamiento"] == "excluir"
    assert columnas["programa"]["tipo"] == "nominal"
    assert columnas["satisfaccion"]["confianza"] == "alta" and columnas["satisfaccion"]["orden_sugerido"] == [
        "bajo", "medio", "alto"]
    assert columnas["estrato"]["pregunta"]["opciones"] and columnas["estrato"]["confianza"] != "alta"
    assert all(c["motivos"] for c in esquema["columnas"])


def test_las_decisiones_prellenan_el_esquema_y_una_eleccion_lo_cambia(cliente, tmp_path):
    proyecto = _proyecto_con_esquema(cliente, tmp_path)
    url = f"/proyectos/{proyecto}/decisiones/previsualizar"
    sugeridas = ok(cliente.post(url, json={"elecciones": {}}))
    assert "correo" in sugeridas["columnas_excluidas"]
    # 12 códigos sin orden (más de 10): se prellena agrupar las raras en «otras» (v0.7, fase 3).
    assert sugeridas["codificaciones"]["programa"]["tipo"] == "agrupar_raras"
    assert sugeridas["codificaciones"]["satisfaccion"] == {
        "tipo": "ordinal", "orden": ["bajo", "medio", "alto"], "valor_positivo": None, "grupos": None}
    elegidas = ok(cliente.post(url, json={"elecciones": {"esquema:estrato": "numerica", "esquema:programa": "excluir"}}))
    assert "estrato" not in elegidas["codificaciones"]
    assert "programa" in elegidas["columnas_excluidas"] and "programa" not in elegidas["codificaciones"]
    error = cliente.post(url, json={"elecciones": {"esquema:nota": "magia"}})
    assert error.status_code == 422
    assert error.json()["error"]["detalles"][0]["campo"] == "elecciones.esquema:nota"


def test_las_decisiones_guardan_el_conocimiento_previo_y_validan_sus_columnas(cliente, tmp_path):
    proyecto = _proyecto_con_esquema(cliente, tmp_path)
    sugeridas = ok(cliente.post(f"/proyectos/{proyecto}/decisiones/previsualizar", json={"elecciones": {}}))
    assert "conocimiento_previo" not in sugeridas  # sin conocimiento, las decisiones son las de antes
    con_inmutables = {**sugeridas, "conocimiento_previo": {"inmutables": ["estrato"]}}
    ok(cliente.put(f"/proyectos/{proyecto}/decisiones", json=con_inmutables))
    guardadas = ok(cliente.get(f"/proyectos/{proyecto}/decisiones"))
    assert guardadas["conocimiento_previo"] == {"inmutables": ["estrato"], "prohibidas": [], "obligatorias": []}

    malas = {**sugeridas, "conocimiento_previo": {"inmutables": ["y", "fantasma"]}}
    error = cliente.put(f"/proyectos/{proyecto}/decisiones", json=malas)
    assert error.status_code == 422
    campos = {d["campo"]: d["mensaje"] for d in error.json()["error"]["detalles"]}
    assert "objetivo no puede ser inmutable" in campos["conocimiento_previo.inmutables.0"]
    assert "no existe" in campos["conocimiento_previo.inmutables.1"]
