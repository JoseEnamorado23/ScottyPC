"""``entrenar``: políticas explícitas, registro de decisiones, progreso y cancelación."""

import importlib.util
import tempfile
import threading
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden
from pcapp_nucleo.entrenamiento import (
    ETAPAS, EntrenamientoCancelado, ErrorEntrenamiento, ErrorPolitica, entrenar,
)

_spec = importlib.util.spec_from_file_location(
    "generar_fixtures", Path(__file__).parent / "fixtures" / "formatos" / "generar_fixtures.py",
)
_generador = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_generador)


def dataset(n=600):
    return _generador.dataset(n)


def decisiones(**cambios):
    base = {
        "objetivo": "Y", "pc": {"corridas_bootstrap": 8},
        "politicas": {"modificables": ["Horas", "Tutoria"], "supuestos": "aceptar_y_registrar"},
        "opciones": {"max_procesos": 1},
    }
    for clave, valor in cambios.items():
        base[clave] = valor
    return base


def _temporales() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("scotty_entrenar_*")}


# --- Errores claros de las políticas (fallan antes de PC: son rápidas) ------------------------------------------


def test_modificables_vacias_es_un_error_claro(tmp_path):
    with pytest.raises(ErrorPolitica, match="modificables está vacía"):
        entrenar(dataset(), decisiones(politicas={"modificables": []}), salida=tmp_path / "x.scotty")


def test_modificables_que_no_existen_listan_las_disponibles(tmp_path):
    with pytest.raises(ErrorPolitica, match="no existen tras la preparación: Fantasma.*Disponibles: .*Horas"):
        entrenar(dataset(), decisiones(politicas={"modificables": ["Fantasma"]}), salida=tmp_path / "x.scotty")


def test_politica_desconocida_es_un_error(tmp_path):
    with pytest.raises(ErrorPolitica, match="aristas_sin_orientar debe ser uno de"):
        entrenar(dataset(), decisiones(politicas={"modificables": ["Horas"], "aristas_sin_orientar": "adivinar"}),
                 salida=tmp_path / "x.scotty")


def _multiclase(n=400):
    df = dataset(n)
    rng = np.random.default_rng(3)
    df["Y"] = np.where(df["Y"] == "Si", "alta", rng.choice(["media", "baja"], n))
    return df


def test_objetivo_multiclase_sin_clases_positivas_lista_las_clases(tmp_path):
    with pytest.raises(ErrorPolitica) as error:
        entrenar(_multiclase(), decisiones(), salida=tmp_path / "x.scotty")
    assert "tiene 3 clases" in str(error.value) and "no se agrupan en silencio" in str(error.value)
    assert sorted(map(str, error.value.detalle["clases"])) == ["alta", "baja", "media"]


def test_objetivo_multiclase_con_clases_que_no_existen(tmp_path):
    politicas = {"modificables": ["Horas"], "clases_positivas": ["altisima"], "supuestos": "aceptar_y_registrar"}
    with pytest.raises(ErrorPolitica, match="no existen: altisima"):
        entrenar(_multiclase(), decisiones(politicas=politicas), salida=tmp_path / "x.scotty")


def test_objetivo_multiclase_no_admite_todas_las_clases_como_positivas(tmp_path):
    politicas = {"modificables": ["Horas"], "clases_positivas": ["alta", "media", "baja"], "supuestos": "aceptar_y_registrar"}
    with pytest.raises(ErrorPolitica, match="subconjunto propio"):
        entrenar(_multiclase(), decisiones(politicas=politicas), salida=tmp_path / "x.scotty")


def test_claves_desconocidas_en_las_decisiones(tmp_path):
    with pytest.raises(ErrorEntrenamiento, match="Claves desconocidas en las decisiones: preparcion"):
        entrenar(dataset(), {**decisiones(), "preparcion": {}}, salida=tmp_path / "x.scotty")


def test_procesos_no_se_fijan_en_pc(tmp_path):
    with pytest.raises(ErrorEntrenamiento, match="use opciones.max_procesos"):
        entrenar(dataset(), decisiones(pc={"procesos": 3}), salida=tmp_path / "x.scotty")


# --- Un entrenamiento completo pequeño ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def entrenado(tmp_path_factory):
    eventos = []
    salida = tmp_path_factory.mktemp("entrenar") / "sintetico.scotty"
    resultado = entrenar(
        dataset(), decisiones(opciones={"max_procesos": 1, "evaluar": False}),
        progreso=lambda etapa, avance, mensaje: eventos.append((etapa, avance, mensaje)), salida=salida,
    )
    return resultado, eventos


def test_el_artefacto_es_de_formato_4_con_su_registro(entrenado):
    resultado, _ = entrenado
    art = cargar_artefacto(resultado.ruta)
    assert art.manifest.version_formato == 4
    assert verificar_golden(art).correcto
    assert art.registro_decisiones == resultado.registro
    assert art.registro_decisiones.politicas["supuestos"] == "aceptar_y_registrar"


def test_el_registro_explica_cada_decision_automatica(entrenado):
    registro = entrenado[0].registro
    claves = {d.clave: d for d in registro.decisiones}
    assert claves["procesos"].valor == 1 and "max_procesos" in claves["procesos"].motivo
    assert claves["prueba"].etapa == "pc" and claves["prueba"].motivo.startswith("Recomendación de prueba")
    assert "separacion" in claves
    for variable in ("Horas", "Tutoria"):
        supuesto = claves[f"supuestos:{variable}"]
        assert supuesto.advertencia and "aceptar_y_registrar" in supuesto.motivo
        assert "Se mide antes del resultado" in supuesto.motivo
    assert claves["mu"].etapa in ("configuracion_prescripcion", "calibracion")
    assert all(d.motivo for d in registro.decisiones)
    # Estima por defecto, como la app: la estimación y el max_k elegido quedan con su motivo.
    estimacion = claves["estimacion_tiempo"]
    assert estimacion.etapa == "seleccion_prueba" and not estimacion.advertencia
    assert estimacion.valor["tiempo_estimado_bootstrap_s"] is not None
    assert claves["max_k"].etapa == "pc" and claves["max_k"].motivo


def test_progreso_en_cada_etapa_y_en_cada_corrida(entrenado):
    _, eventos = entrenado
    for etapa in ETAPAS:
        avances = [a for e, a, _ in eventos if e == etapa]
        assert avances and avances[0] == 0.0 and avances[-1] == 1.0, etapa
        assert all(0.0 <= a <= 1.0 for a in avances)
    assert [m for e, _, m in eventos if e == "pc" and m.startswith("Corrida")] == [f"Corrida {i}/8" for i in range(1, 9)]
    assert any(e == "calibracion" and m.startswith("Caso") for e, _, m in eventos)
    inicios = [e for e, a, _ in eventos if a == 0.0]
    assert list(dict.fromkeys(inicios)) == list(ETAPAS)  # las etapas empiezan en orden


def test_supuestos_exigir_confirmacion_lista_las_variables(tmp_path):
    politicas = {"modificables": ["Horas", "Tutoria"], "supuestos": "exigir_confirmacion"}
    with pytest.raises(ErrorPolitica) as error:
        entrenar(dataset(), decisiones(politicas=politicas, prescripcion={"supuestos_confirmados": ["Horas"]}),
                 salida=tmp_path / "x.scotty")
    assert "Tutoria" in str(error.value) and error.value.detalle["variables"] == ["Tutoria"]
    assert not (tmp_path / "x.scotty").exists()


# --- Cancelación ------------------------------------------------------------------------------------------------


def test_cancelar_durante_el_bootstrap_no_deja_archivos(tmp_path):
    antes = _temporales()
    cancelar = threading.Event()

    def progreso(etapa, avance, mensaje):
        if etapa == "pc" and mensaje.startswith("Corrida 1/"):
            cancelar.set()

    with pytest.raises(EntrenamientoCancelado):
        entrenar(dataset(), decisiones(), progreso=progreso, cancelar=cancelar, salida=tmp_path / "x.scotty")
    assert list(tmp_path.iterdir()) == []
    assert _temporales() == antes


def test_cancelar_antes_de_empezar(tmp_path):
    cancelar = threading.Event()
    cancelar.set()
    with pytest.raises(EntrenamientoCancelado):
        entrenar(dataset(), decisiones(), cancelar=cancelar, salida=tmp_path / "x.scotty")
    assert list(tmp_path.iterdir()) == []


def test_cancelar_durante_la_calibracion_no_deja_archivos(tmp_path):
    antes = _temporales()
    cancelar = threading.Event()

    def progreso(etapa, avance, mensaje):
        if etapa == "calibracion" and mensaje.startswith("Caso"):
            cancelar.set()

    with pytest.raises(EntrenamientoCancelado):
        entrenar(dataset(), decisiones(), progreso=progreso, cancelar=cancelar, salida=tmp_path / "x.scotty")
    assert list(tmp_path.iterdir()) == []
    assert _temporales() == antes


def test_el_resumen_de_la_cli_no_falla_en_una_consola_cp1252():
    """El resumen de ``entrenar`` lleva «μ»: en la consola de Windows (cp1252) se escribe escapado en vez de
    lanzar UnicodeEncodeError cuando el artefacto ya está escrito."""
    import io

    from pcapp_nucleo.cli_entrenar import imprimir

    crudo = io.BytesIO()
    consola = io.TextIOWrapper(crudo, encoding="cp1252", errors="strict")
    imprimir("μ: 0.01 · Éxito", consola)
    consola.flush()
    assert crudo.getvalue().decode("cp1252").rstrip("\r\n") == r"\u03bc: 0.01 · Éxito"


# --- Estimación de tiempo y max_k en el registro -------------------------------------------------------------


def _registro_seleccion(recomendacion, estimar):
    from pcapp_nucleo.entrenamiento import _anotar_estimacion, _anotar_max_k, _Registro

    registro = _Registro({})
    _anotar_estimacion(registro, recomendacion, estimar)
    _anotar_max_k(registro, recomendacion, recomendacion.get("max_k_sugerido"), estimar)
    return {d.clave: d for d in registro.final().decisiones}


def test_max_k_sugerido_por_un_bootstrap_lento_queda_con_su_motivo_y_la_estimacion():
    nota = "Se sugiere limitar el condicionamiento a max_k = 3: ... Con max_k = 3, 100 corridas tardarían unos 7 min."
    claves = _registro_seleccion({
        "prueba": "chisq", "max_k_sugerido": 3, "tiempo_por_ejecucion_s": 9.5, "tiempo_estimado_bootstrap_s": 950.0,
        "estimacion_completa": True, "tiempo_estimado_bootstrap_max_k_s": 420.0, "nota_tiempo": nota,
    }, estimar=True)
    assert claves["estimacion_tiempo"].valor == {
        "tiempo_por_ejecucion_s": 9.5, "tiempo_estimado_bootstrap_s": 950.0, "estimacion_completa": True,
        "tiempo_estimado_bootstrap_max_k_s": 420.0,
    }
    assert claves["estimacion_tiempo"].motivo == nota
    assert claves["max_k"].valor == 3 and claves["max_k"].motivo == nota and claves["max_k"].advertencia


def test_sin_estimacion_se_registra_como_advertencia_y_sin_max_k():
    claves = _registro_seleccion({"prueba": "chisq", "max_k_sugerido": None}, estimar=False)
    assert claves["estimacion_tiempo"].advertencia and claves["estimacion_tiempo"].valor is None
    assert "estimar_tiempo = false" in claves["estimacion_tiempo"].motivo
    assert claves["max_k"].valor is None and "no se estimó" in claves["max_k"].motivo


def test_la_cli_desactiva_la_estimacion(tmp_path, monkeypatch):
    import json

    from pcapp_nucleo import cli_entrenar, entrenamiento

    vistas = []
    monkeypatch.setattr(entrenamiento, "entrenar", lambda *a, opciones=None, **k: vistas.append(opciones) or (_ for _ in ()).throw(
        ErrorEntrenamiento("detenido en la prueba")))
    ruta = tmp_path / "decisiones.json"
    ruta.write_text(json.dumps(decisiones()), encoding="utf-8")
    cli_entrenar.ejecutar_entrenar(tmp_path / "x.csv", ruta, tmp_path / "x.scotty", sin_estimacion=True)
    cli_entrenar.ejecutar_entrenar(tmp_path / "x.csv", ruta, tmp_path / "x.scotty")
    assert [o.estimar_tiempo for o in vistas] == [False, True]


# --- Esquema sugerido (v0.7, fase 2) ----------------------------------------------------------------------------


def test_aplicar_confianza_alta_falla_listando_las_columnas_que_preguntan(tmp_path):
    with pytest.raises(ErrorPolitica, match="necesitan una decisión explícita") as error:
        entrenar(dataset(), decisiones(esquema={"politica": "aplicar_confianza_alta"}), salida=tmp_path / "x.scotty")
    pendientes = {p["columna"]: p for p in error.value.detalle["pendientes"]}
    assert set(pendientes) == {"Horas", "Creditos", "Sede"}
    assert all(p["pregunta"] and len(p["opciones"]) >= 2 for p in pendientes.values())
    assert "Sede" in str(error.value) and "Opciones:" in str(error.value)


def test_exigir_todo_pide_cada_columna_menos_el_objetivo(tmp_path):
    with pytest.raises(ErrorPolitica) as error:
        entrenar(dataset(), decisiones(esquema={"politica": "exigir_todo",
                                                "decisiones": {"Horas": "numerica"}}), salida=tmp_path / "x.scotty")
    assert {p["columna"] for p in error.value.detalle["pendientes"]} == {
        "Tutoria", "Nivel", "Creditos", "Sede", "Edad", "Nota"}


def test_esquema_con_claves_o_tratamientos_desconocidos(tmp_path):
    with pytest.raises(ErrorEntrenamiento, match="Claves desconocidas en 'esquema'"):
        entrenar(dataset(), decisiones(esquema={"adivinar": True}), salida=tmp_path / "x.scotty")
    with pytest.raises(ErrorEntrenamiento, match="Tratamiento no válido"):
        entrenar(dataset(), decisiones(esquema={"decisiones": {"Sede": "magia"}}), salida=tmp_path / "x.scotty")


def test_esquema_aplicado_queda_en_el_registro_y_la_identidad_se_excluye(tmp_path):
    datos = dataset()
    datos.insert(0, "correo", [f"persona{i}@correo.com" for i in range(len(datos))])
    datos.insert(0, "consecutivo", range(1, len(datos) + 1))
    esquema = {"politica": "aplicar_confianza_alta",
               "decisiones": {"Horas": "numerica", "Creditos": "ordinal", "Sede": "one_hot",
                              "consecutivo": "numerica"}}
    politicas = {**decisiones()["politicas"], "aristas_sin_orientar": "por_ajuste"}
    resultado = entrenar(datos, decisiones(esquema=esquema, politicas=politicas,
                                           opciones={"max_procesos": 1, "evaluar": False}),
                         salida=tmp_path / "x.scotty")
    claves = {d.clave: d for d in resultado.registro.decisiones}
    nivel = claves["esquema:Nivel"]
    assert nivel.valor == {"tipo": "ordinal", "confianza": "alta", "tratamiento": "ordinal"}
    assert "escala conocida" in nivel.motivo and not nivel.advertencia
    correo = claves["esquema:correo"]
    assert correo.valor["tratamiento"] == "excluir" and "se excluye siempre" in correo.motivo
    consecutivo = claves["esquema:consecutivo"]
    assert consecutivo.advertencia and consecutivo.valor["tratamiento"] == "numerica"
    assert "esquema:Horas" not in claves  # decisión explícita: no es automática
    # Cada columna dice de dónde salió su tratamiento (lo decidió una persona o el sistema, con su confianza).
    origenes = {c[len("origen:"):]: d.valor for c, d in claves.items() if c.startswith("origen:")}
    assert set(origenes) == set(datos.columns) - {"Y"}
    assert origenes["Horas"] == {"origen": "preparacion_explicita", "tratamiento": "numerica", "confianza": None}
    assert origenes["Sede"]["origen"] == "preparacion_explicita" and origenes["Sede"]["tratamiento"] == "one_hot"
    assert origenes["consecutivo"]["origen"] == "preparacion_explicita"
    assert origenes["Nivel"] == {"origen": "esquema_automatico", "tratamiento": "ordinal", "confianza": "alta"}
    assert origenes["correo"] == {"origen": "esquema_automatico", "tratamiento": "excluir", "confianza": "alta"}
    decisiones_receta = cargar_artefacto(resultado.ruta).receta.decisiones
    assert "correo" in decisiones_receta.columnas_excluidas
    assert "consecutivo" not in decisiones_receta.columnas_excluidas
    assert decisiones_receta.codificaciones["Sede"].tipo == "one_hot"
    assert decisiones_receta.codificaciones["Creditos"].tipo == "ordinal"


def _registro_esquema(esquema_json, preparacion=None):
    from pcapp_nucleo import entrenamiento as e
    from pcapp_nucleo.analisis import analizar_dataset
    from pcapp_nucleo.plantilla import aplicar_elecciones

    datos = dataset()
    informe = analizar_dataset(datos, "Y").informe
    registro = e._Registro(e.PoliticasEntrenamiento(modificables=["Horas"]))
    preparacion = preparacion if preparacion is not None else {}
    e._aplicar_esquema(datos, "Y", informe, aplicar_elecciones(informe, {}), esquema_json, preparacion, registro)
    return {d.clave: d for d in registro.decisiones}


def test_sin_politica_de_esquema_queda_una_advertencia_y_se_mantiene_el_comportamiento():
    claves = _registro_esquema(None)
    aviso = claves["esquema:politica"]
    assert aviso.advertencia and aviso.valor is None and "aplicar_confianza_alta" in aviso.motivo
    assert "esquema:politica" not in _registro_esquema({"politica": "aplicar_confianza_alta",
                                                        "decisiones": {"Horas": "numerica", "Creditos": "ordinal",
                                                                       "Sede": "one_hot"}})


def test_el_origen_de_cada_columna_sin_politica_y_con_decisiones_completas():
    from pcapp_nucleo.analisis import analizar_dataset
    from pcapp_nucleo.plantilla import aplicar_elecciones
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    sin_politica = _registro_esquema(None)
    origenes = {c: d.valor["origen"] for c, d in sin_politica.items() if c.startswith("origen:")}
    assert origenes and set(origenes.values()) == {"revision_automatica"}
    # Con las decisiones completas (las de la app) todo lo decidió una persona.
    datos = dataset()
    completas = a_diccionario_serializable(aplicar_elecciones(analizar_dataset(datos, "Y").informe, {}))
    explicitas = _registro_esquema(None, {"decisiones": completas})
    origenes = {c: d.valor["origen"] for c, d in explicitas.items() if c.startswith("origen:")}
    assert set(origenes) == {f"origen:{c}" for c in datos.columns if c != "Y"}
    assert set(origenes.values()) == {"preparacion_explicita"}


def test_las_decisiones_sugeridas_escriben_la_politica_en_las_notas():
    from pcapp_nucleo.analisis import analizar_dataset
    from pcapp_nucleo.esquema import decisiones_sugeridas

    datos = dataset()
    informe = analizar_dataset(datos, "Y").informe
    nota = decisiones_sugeridas(informe, datos).decisiones.notas[-1]
    assert nota.startswith("Tipos de columna: política aplicar_confianza_alta") and "por confirmar" in nota
    nota = decisiones_sugeridas(informe, datos, {"esquema:Horas": "numerica", "esquema:Creditos": "ordinal",
                                                 "esquema:Sede": "one_hot"}).decisiones.notas[-1]
    assert "3 con tratamiento elegido a mano." in nota and "por confirmar" not in nota


# --- Conocimiento previo y parada temprana (v0.7, fase 3) -------------------------------------------------------


def test_conocimiento_previo_queda_en_el_registro_y_se_respeta(tmp_path):
    esquema = {"politica": "aplicar_confianza_alta",
               "decisiones": {"Horas": "numerica", "Creditos": "ordinal", "Sede": "one_hot"}}
    resultado = entrenar(dataset(), decisiones(
        esquema=esquema, conocimiento_previo={"inmutables": ["Edad", "Sede"]},
        opciones={"max_procesos": 1, "hasta": "pc"}))
    assert resultado.ruta is None and resultado.grafo is not None
    claves = {d.clave: d for d in resultado.registro.decisiones}
    edad = claves["conocimiento:inmutable:Edad"]
    assert edad.valor["derivada"] and ["Y", "Edad"] in edad.valor["aristas_prohibidas"]
    assert "inmutable" in edad.motivo and "cada corrida del bootstrap" in edad.motivo
    sede = claves["conocimiento:inmutable:Sede"]
    assert any(par[1].startswith("Sede=") for par in sede.valor["aristas_prohibidas"])
    assert claves["conocimiento:objetivo"].valor["regla"] == "objetivo"
    for a in resultado.grafo["aristas"]:
        inmutable = lambda v: v == "Edad" or v.startswith("Sede=")  # noqa: E731
        # Un inmutable solo puede recibir aristas de otro inmutable (regla v0.7).
        assert not inmutable(a["destino"]) or inmutable(a["origen"])
        assert a["origen"] != "Y"


def test_conocimiento_previo_contradictorio_o_duplicado(tmp_path):
    with pytest.raises(ErrorEntrenamiento, match="contradice") as error:
        entrenar(dataset(), decisiones(conocimiento_previo={"inmutables": ["Edad"], "obligatorias": [["Nota", "Edad"]]},
                                       opciones={"max_procesos": 1, "hasta": "pc"}))
    assert error.value.etapa == "pc"
    with pytest.raises(ErrorEntrenamiento, match="no existen"):
        entrenar(dataset(), decisiones(conocimiento_previo={"inmutables": ["Fantasma"]},
                                       opciones={"max_procesos": 1, "hasta": "pc"}))
    with pytest.raises(ErrorEntrenamiento, match="hasta"):
        entrenar(dataset(), decisiones(opciones={"hasta": "calibracion"}), salida=tmp_path / "x.scotty")


def test_posible_fuga_queda_en_el_registro_como_advertencia():
    from pcapp_nucleo import entrenamiento as e

    registro = e._Registro(e.PoliticasEntrenamiento(modificables=["x"]))
    e._anotar_posible_fuga(registro, ["Deuda", "Deuda"], ["Deuda", "Horas", "Y"], "Y")
    (entrada,) = registro.decisiones
    assert entrada.clave == "posible_fuga:Deuda" and entrada.advertencia and "fuga temporal" in entrada.motivo
    for valor, mensaje in [("Deuda", "lista"), (["Fantasma"], "no existen"), (["Y"], "objetivo")]:
        with pytest.raises(ErrorEntrenamiento, match=mensaje):
            e._anotar_posible_fuga(registro, valor, ["Deuda", "Horas", "Y"], "Y")


def test_la_plantilla_propone_posible_fuga_para_las_columnas_posteriores_al_resultado():
    from pcapp_nucleo.esquema import decisiones_sugeridas
    from pcapp_nucleo.revision import revisar_dataset

    rng = np.random.default_rng(5)
    n = 400
    y = rng.integers(0, 2, n)
    datos = pd.DataFrame({"horas": rng.normal(size=n), "motivo_retiro_dias": np.where(y == 1, rng.integers(1, 90, n), np.nan),
                          "Y": y})
    notas = decisiones_sugeridas(revisar_dataset(datos, "Y"), datos).decisiones.notas
    (nota,) = [x for x in notas if "pc.posible_fuga" in x]
    assert "motivo_retiro_dias" in nota and "horas" not in nota
