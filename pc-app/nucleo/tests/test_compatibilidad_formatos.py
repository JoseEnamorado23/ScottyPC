"""Compatibilidad de los formatos 1, 2 y 3 del artefacto durante toda la v0.7 (y del 4, congelado al cerrarla).

Los fixtures (``tests/fixtures/formatos``) se exportaron con los tags que producían cada formato (v0.5.0,
v0.5.2 y v0.6.2) sobre datos sintéticos, y ``esperado.json`` guarda lo que respondía el núcleo de v0.6.2
(``generar_fixtures.py``). El núcleo actual debe cargarlos, verificar su golden y dar **exactamente** los
mismos resultados en ``predecir``, ``prescribir`` y ``contrafactual``.

La suite normal compara una muestra de filas; ``pytest -m lento`` las compara todas (unos 13 minutos).
"""

import importlib.util
import json
from pathlib import Path

import pytest

from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden

CARPETA = Path(__file__).parent / "fixtures" / "formatos"
FORMATOS = (1, 2, 3)
MUESTRA = ("golden[0]", "golden[7]", "golden[13]", "nueva[0]", "nueva[5]")


def _generador():
    spec = importlib.util.spec_from_file_location("generar_fixtures", CARPETA / "generar_fixtures.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def esperado():
    return json.loads((CARPETA / "esperado.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def artefactos():
    return {formato: cargar_artefacto(CARPETA / f"formato{formato}.scotty") for formato in FORMATOS}


def _normalizado(valor):
    """Como quedó en esperado.json (ida y vuelta por JSON, sin perder dígitos)."""
    return json.loads(json.dumps(valor, ensure_ascii=False, allow_nan=False, sort_keys=True))


@pytest.mark.parametrize("formato", FORMATOS)
def test_carga_y_golden_identicos(formato, artefactos, esperado):
    art = artefactos[formato]
    datos = esperado["formatos"][str(formato)]
    assert art.manifest.version_formato == formato
    assert art.informe_carga.tipo == datos["informe_carga"] == "exacta"
    assert art.registro_decisiones is None  # el registro existe desde el formato 4
    informe = verificar_golden(art)
    assert informe.correcto, informe.diferencias[:3]
    assert {
        "correcto": informe.correcto, "casos": informe.casos, "casos_identicos": informe.casos_identicos,
        "casos_equivalentes": informe.casos_equivalentes, "casos_fallidos": informe.casos_fallidos,
    } == datos["golden"]
    assert _normalizado(art.controles.a_diccionario()) == datos["controles"]


@pytest.mark.parametrize("formato", FORMATOS)
def test_avisa_que_se_exporto_con_otra_version_del_nucleo(formato, artefactos):
    assert any("pcapp_nucleo 0.1.0" in a for a in artefactos[formato].avisos_carga)


def _comparar(art, esperados, origenes):
    generador = _generador()
    filas = dict(generador.filas_de_prueba(art))
    por_origen = {r["origen"]: r for r in esperados}
    intervencion = [{"variable": art.manifest.variables_prescriptivas[0], "tipo": "desplazar", "valor": 1}]
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    for origen in origenes:
        fila = filas[origen]
        obtenido = _normalizado(generador._sin_segundos(a_diccionario_serializable({
            "origen": origen, "fila": fila, "predecir": art.predecir(fila), "prescribir": art.prescribir(fila),
            "contrafactual": art.contrafactual(fila, intervencion),
        })))
        for clave in ("fila", "predecir", "prescribir", "contrafactual"):
            assert obtenido[clave] == por_origen[origen][clave], f"{origen}: '{clave}' cambió respecto de v0.6.2"


@pytest.mark.parametrize("formato", FORMATOS)
def test_predecir_prescribir_y_contrafactual_identicos_en_una_muestra(formato, artefactos, esperado):
    _comparar(artefactos[formato], esperado["formatos"][str(formato)]["resultados"], MUESTRA)


@pytest.mark.lento
@pytest.mark.parametrize("formato", FORMATOS)
def test_predecir_prescribir_y_contrafactual_identicos_en_todas_las_filas(formato, artefactos, esperado):
    resultados = esperado["formatos"][str(formato)]["resultados"]
    _comparar(artefactos[formato], resultados, [r["origen"] for r in resultados])


def test_el_golden_de_formato_2_trae_valores_fuera_de_la_rejilla_del_paso_informativo(artefactos):
    """En los formatos 1 y 2 el ``paso`` de controles.json es solo informativo: el golden exportado con v0.5
    trae valores intermedios aunque ``paso`` valga 1. Por eso ``verificar_golden`` comprueba la rejilla y los
    ``valores_permitidos`` solo desde el formato 3 (antes lo cubría ``test_artefacto_formato2.py`` con
    artefactos de datos reales, que ya no están en el repositorio)."""
    art = artefactos[2]
    assert art.controles.control("Horas").paso == 1
    valores = [a["despues"] for c in art.golden["casos"] for a in c["prescribir"]["acciones"] if a["variable"] == "Horas"]
    assert any(abs(v - round(v)) > 1e-3 for v in valores)


# --- Formato 4 (congelado al cerrar la v0.7) ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def formato4():
    esperado4 = json.loads((CARPETA / "esperado_formato4.json").read_text(encoding="utf-8"))
    return cargar_artefacto(CARPETA / "formato4.scotty"), esperado4


def test_formato4_carga_golden_y_campos_opcionales(formato4):
    art, esperado4 = formato4
    assert art.manifest.version_formato == 4
    assert art.informe_carga.tipo == esperado4["informe_carga"]
    assert art.registro_decisiones is not None and art.registro_decisiones.decisiones
    assert art.configuracion.reglas == "v0.7" and art.configuracion.margen_seguridad > 0
    assert art.receta.decisiones.conocimiento_previo is not None
    assert art.calibracion["reglas"] == "v0.7" and all("costo_medio" in p for p in art.calibracion["rejilla"])
    assert _normalizado(art.calidad) == esperado4["calidad"]
    informe = verificar_golden(art)
    assert {
        "correcto": informe.correcto, "casos": informe.casos, "casos_identicos": informe.casos_identicos,
        "casos_equivalentes": informe.casos_equivalentes, "casos_fallidos": informe.casos_fallidos,
    } == esperado4["golden"]
    assert _normalizado(art.controles.a_diccionario()) == esperado4["controles"]


def test_formato4_resultados_identicos_en_una_muestra(formato4):
    art, esperado4 = formato4
    _comparar(art, esperado4["resultados"], MUESTRA)
    assert "metas" in next(r for r in esperado4["resultados"] if r["origen"] == "golden[0]")["prescribir"]


@pytest.mark.lento
def test_formato4_resultados_identicos_en_todas_las_filas(formato4):
    art, esperado4 = formato4
    _comparar(art, esperado4["resultados"], [r["origen"] for r in esperado4["resultados"]])
