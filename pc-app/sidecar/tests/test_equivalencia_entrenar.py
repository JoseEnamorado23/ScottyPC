"""La app (servidor) y ``entrenar`` (CLI) con las mismas decisiones dan un artefacto equivalente.

Criterio: el del golden. El golden del artefacto de la app se verifica con el artefacto de la CLI (y al
revés): ``predecir`` y ``contrafactual`` exactos (1e-9) y ``prescribir`` idéntico o equivalente dentro de
las tolerancias de ``verificar_golden``. Además, la huella del modelo causal (sus predicciones sobre train),
μ, las variables prescriptivas y los controles deben coincidir.

Datos: el sintético de permanencia (``datasets_sinteticos/permanencia_ucc``), las primeras
``SCOTTY_EQUIVALENCIA_FILAS`` filas (1000 por defecto; 3000 = el dataset completo).
Dos variantes: sin estimar el tiempo del bootstrap y estimándolo (lo que hacen por defecto la app y
``entrenar``); en la segunda, además, ``entrenar`` debe usar el mismo ``max_k`` que la recomendación de la app.
Lenta (ambos caminos calibran μ y evalúan): ``pytest -m lento tests/test_equivalencia_entrenar.py``.
"""

import json
import os
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from conftest import crear_cliente, crear_proyecto, esperar_trabajo, ok

from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden
from pcapp_nucleo.artefacto import golden as modulo_golden
from pcapp_nucleo.cli import main as cli

PERMANENCIA = Path(__file__).resolve().parents[2] / "datasets_sinteticos" / "permanencia_ucc" / "salidas" / "permanencia_ucc.csv"
OBJETIVO = "permanece"
MODIFICABLES = ["horas_estudio_semana", "tutorias_asistidas", "asistencia_pct", "apoyo_bienestar"]
CORRIDAS = 20
ESPERA_S = 3600

pytestmark = pytest.mark.lento


def _golden_cruzado(art, otro):
    """Diferencias al verificar el golden de ``otro`` con ``art`` (sin la comprobación del sha256 del golden)."""
    hibrido = cargar_artefacto(art._datos)
    hibrido.golden = otro.golden
    hibrido.manifest = replace(hibrido.manifest, golden_sha256=modulo_golden.sha256_golden(otro.golden))
    return verificar_golden(hibrido)


@pytest.fixture(scope="module", params=[False, True], ids=["sin_estimacion", "con_estimacion"])
def artefactos(tmp_path_factory, request):
    estimar = request.param
    if not PERMANENCIA.is_file():
        pytest.skip(f"Falta el dataset sintético {PERMANENCIA}.")
    base = tmp_path_factory.mktemp("equivalencia")
    filas = int(os.environ.get("SCOTTY_EQUIVALENCIA_FILAS", "1000"))
    csv = base / "permanencia.csv"
    pd.read_csv(PERMANENCIA).head(filas).to_csv(csv, index=False)

    with crear_cliente(base / "datos") as cliente:
        # Las decisiones de preparación son las sugeridas por la app, tal como las guarda.
        proyecto = crear_proyecto(cliente, csv)
        ok(cliente.post(f"/proyectos/{proyecto}/revision", json={"objetivo": OBJETIVO}))
        ok(cliente.put(f"/proyectos/{proyecto}/decisiones", json=ok(cliente.get(f"/proyectos/{proyecto}/decisiones/plantilla"))))
        decisiones_app = ok(cliente.get(f"/proyectos/{proyecto}/decisiones"))

        # --- Camino CLI: entrenar con esas mismas decisiones ---------------------------------------------------
        decisiones = {
            "objetivo": OBJETIVO,
            "preparacion": {"decisiones": decisiones_app},
            "pc": {"corridas_bootstrap": CORRIDAS},
            "politicas": {"modificables": MODIFICABLES, "supuestos": "aceptar_y_registrar", "aristas_sin_orientar": "por_ajuste"},
            # La app evalúa con todos los casos (evaluación completa): entrenar, igual, para comparar el mismo proceso.
            "opciones": {"estimar_tiempo": estimar, "evaluacion": "completa"},
        }
        ruta_decisiones = base / "decisiones.json"
        ruta_decisiones.write_text(json.dumps(decisiones, ensure_ascii=False), encoding="utf-8")
        salida_cli = base / "cli.scotty"
        assert cli(["entrenar", "--csv", str(csv), "--decisiones", str(ruta_decisiones), "--salida", str(salida_cli)]) == 0
        art_cli = cargar_artefacto(salida_cli)

        # --- Camino app: las mismas etapas por la API -----------------------------------------------------------
        ok(cliente.post(f"/proyectos/{proyecto}/preparar"))
        trabajo = ok(cliente.post(f"/proyectos/{proyecto}/recomendacion?estimar_tiempo={str(estimar).lower()}"), 202)
        assert esperar_trabajo(cliente, trabajo["id"], ESPERA_S)["estado"] == "completado"
        recomendacion_app = ok(cliente.get(f"/proyectos/{proyecto}/recomendacion"))
        configuracion = ok(cliente.get(f"/proyectos/{proyecto}/configuracion-pc"))["configuracion"]
        configuracion.update({"corridas_bootstrap": CORRIDAS, "modificables": MODIFICABLES})
        ok(cliente.put(f"/proyectos/{proyecto}/configuracion-pc", json=configuracion))
        trabajo = ok(cliente.post(f"/proyectos/{proyecto}/pc"), 202)
        assert esperar_trabajo(cliente, trabajo["id"], ESPERA_S)["estado"] == "completado"
        # Las orientaciones que entrenar decidió por ajuste, puestas a mano como lo haría una persona.
        orientaciones = [
            {"origen": d.valor["origen"], "destino": d.valor["destino"], "justificacion": d.motivo}
            for d in art_cli.registro_decisiones.decisiones if d.clave.startswith("orientacion:")
        ]
        if orientaciones:
            umbral = ok(cliente.get(f"/proyectos/{proyecto}/resultado"))["agregacion"]["umbral_frecuencia"]
            ok(cliente.post(f"/proyectos/{proyecto}/resultado/versiones",
                            json={"umbral_frecuencia": umbral, "orientaciones_manuales": orientaciones}), 201)
        aplicabilidad = ok(cliente.post(f"/proyectos/{proyecto}/modelo-causal/aplicabilidad"))
        assert not aplicabilidad["bloqueado"], aplicabilidad["problemas"]
        trabajo = ok(cliente.post(f"/proyectos/{proyecto}/modelo-causal", json={}), 202)
        assert esperar_trabajo(cliente, trabajo["id"], ESPERA_S)["estado"] == "completado"
        url = f"/proyectos/{proyecto}/prescripcion"
        vista = ok(cliente.get(f"{url}/configuracion"))
        configuracion = vista["configuracion"]
        for variable in vista["prescriptivas"]:
            configuracion["supuestos"][variable] = {
                "modificable_por_decision": True, "medida_antes_del_resultado": True, "no_define_el_objetivo": True,
                "confirmado_en": "2026-11-27T10:00:00",
            }
        ok(cliente.put(f"{url}/configuracion", json=configuracion))
        for ruta in ("/calibrar-mu", "/evaluacion"):
            trabajo = ok(cliente.post(f"{url}{ruta}"), 202)
            assert esperar_trabajo(cliente, trabajo["id"], ESPERA_S)["estado"] == "completado"
        destino = base / "app"
        destino.mkdir()
        trabajo = ok(cliente.post(f"{url}/exportar-artefacto", json={"carpeta_destino": str(destino)}), 202)
        assert esperar_trabajo(cliente, trabajo["id"], ESPERA_S)["estado"] == "completado"
        [salida_app] = destino.glob("*.scotty")
        art_app = cargar_artefacto(salida_app)
    return art_app, art_cli, len(orientaciones), estimar, recomendacion_app


def test_mismo_modelo_y_misma_prescripcion(artefactos):
    app, cli_ = artefactos[:2]
    assert app.manifest.version_formato == cli_.manifest.version_formato == 4
    assert app.manifest.modelo.huella == cli_.manifest.modelo.huella
    assert app.manifest.modelo.train_sha256 == cli_.manifest.modelo.train_sha256
    assert app.manifest.prescripcion.mu == cli_.manifest.prescripcion.mu
    assert app.manifest.variables_prescriptivas == cli_.manifest.variables_prescriptivas
    assert app.controles == cli_.controles
    assert app.manifest.resumen_evaluacion.tasa_exito_prescriptor == cli_.manifest.resumen_evaluacion.tasa_exito_prescriptor


def test_el_golden_de_cada_uno_se_verifica_con_el_otro(artefactos):
    app, cli_ = artefactos[:2]
    for art, otro in ((cli_, app), (app, cli_)):
        informe = _golden_cruzado(art, otro)
        assert informe.correcto, informe.diferencias[:5]
        assert informe.casos_fallidos == 0


def test_la_app_no_registra_decisiones_automaticas_y_entrenar_si(artefactos):
    app, cli_ = artefactos[:2]
    assert app.registro_decisiones.decisiones == []
    assert any(d.clave == "procesos" for d in cli_.registro_decisiones.decisiones)


def test_entrenar_usa_la_misma_estimacion_y_el_mismo_max_k_que_la_app(artefactos):
    _, cli_, _, estimar, recomendacion_app = artefactos
    claves = {d.clave: d for d in cli_.registro_decisiones.decisiones}
    assert claves["max_k"].valor == recomendacion_app["max_k_sugerido"]
    assert claves["prueba"].valor == recomendacion_app["prueba"]
    if estimar:
        assert recomendacion_app["tiempo_estimado_bootstrap_s"] is not None
        assert claves["estimacion_tiempo"].valor["tiempo_estimado_bootstrap_s"] is not None
        assert not claves["estimacion_tiempo"].advertencia
    else:
        assert claves["estimacion_tiempo"].valor is None and claves["estimacion_tiempo"].advertencia
