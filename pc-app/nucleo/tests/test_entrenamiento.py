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
