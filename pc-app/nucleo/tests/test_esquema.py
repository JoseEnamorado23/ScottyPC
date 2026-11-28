"""Sugerencia de esquema (``pcapp_nucleo.esquema``) contra el corpus sintético de ``fixtures/detectores/casos``.

Criterios de aceptación de la fase 2 (v0.7):

- cero errores de confianza alta: si la sugerencia es ``alta``, el tipo es el esperado (o uno aceptable);
- cada columna ambigua llega con confianza media/baja y una pregunta;
- toda columna que no es de confianza alta trae una pregunta con opciones;
- los datos personales e identificadores quedan excluidos por defecto;
- los faltantes disfrazados se detectan;
- determinista, y menos de 2 s para un dataset del tamaño de DropOut.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.esquema import (
    ALTA, BAJA, MEDIA, TIPOS_IDENTIDAD, OpcionesEsquema, sugerir_esquema, sugerir_esquema_archivo,
)

CASOS = Path(__file__).parent / "fixtures" / "detectores" / "casos"
NIVEL = {BAJA: 0, MEDIA: 1, ALTA: 2}
NOMBRES_CASOS = sorted(p.stem for p in CASOS.glob("*.json"))


def _norm(valor) -> str:
    return " ".join(str(valor).split()).lower()


def evaluar_caso(nombre: str):
    """(esquema, errores): los errores son textos legibles; una lista vacía es un caso aprobado."""
    esperado = json.loads((CASOS / f"{nombre}.json").read_text(encoding="utf-8"))
    esquema = sugerir_esquema_archivo(CASOS / f"{nombre}.csv", OpcionesEsquema(objetivo=esperado["objetivo"]))
    errores = []
    formato = esperado.get("formato")
    if formato:
        f = esquema.formato
        if f.separador != formato["separador"]:
            errores.append(f"separador {f.separador!r} != {formato['separador']!r}")
        if f.codificacion not in formato["codificacion"]:
            errores.append(f"codificación {f.codificacion} no está en {formato['codificacion']}")
        if f.separador_decimal != formato["separador_decimal"]:
            errores.append(f"decimal {f.separador_decimal!r} != {formato['separador_decimal']!r}")
        if "con_bom" in formato and f.con_bom != formato["con_bom"]:
            errores.append(f"BOM {f.con_bom} != {formato['con_bom']}")
    nombres = [c.nombre for c in esquema.columnas]
    for columna, e in esperado["columnas"].items():
        if columna not in nombres:
            errores.append(f"{columna}: no aparece (columnas leídas: {nombres})")
            continue
        c = esquema.columna(columna)
        aceptables = {e["tipo"], *e.get("tipos_aceptables", [])}
        etiqueta = f"{columna} ({c.tipo}/{c.confianza})"
        if c.confianza == ALTA and c.tipo not in aceptables:
            errores.append(f"{etiqueta}: ERROR DE CONFIANZA ALTA, se esperaba {sorted(aceptables)}")
        if c.confianza != ALTA and c.tipo not in aceptables and e["tipo"] != c.tipo:
            pass  # tipo distinto con duda: lo resuelve la pregunta
        if NIVEL[c.confianza] < NIVEL[e["confianza_minima"]]:
            errores.append(f"{etiqueta}: confianza menor que la mínima {e['confianza_minima']}")
        if e.get("ambigua") and (c.confianza == ALTA or c.pregunta is None):
            errores.append(f"{etiqueta}: es ambigua y debería preguntar")
        if columna != esperado["objetivo"] and c.confianza != ALTA and c.pregunta is None:
            errores.append(f"{etiqueta}: sin confianza alta y sin pregunta")
        if (e.get("excluida") or e["tipo"] in TIPOS_IDENTIDAD) and not c.excluida_por_defecto:
            errores.append(f"{etiqueta}: debería quedar excluida por defecto (tratamiento {c.tratamiento})")
        if "orden" in e and [_norm(v) for v in (c.orden_sugerido or [])] != [_norm(v) for v in e["orden"]]:
            vistos = []
            for v in c.orden_sugerido or []:
                if _norm(v) not in vistos:
                    vistos.append(_norm(v))
            if vistos != [_norm(v) for v in e["orden"]]:
                errores.append(f"{etiqueta}: orden {c.orden_sugerido} != {e['orden']}")
        detectados = {f.valor for f in c.faltantes_detectados}
        for faltante in e.get("faltantes", []):
            if faltante not in detectados:
                errores.append(f"{etiqueta}: no detectó el faltante {faltante!r} (detectados {sorted(detectados)})")
        codigos = {a.codigo for a in c.advertencias}
        for codigo in e.get("advertencias", []):
            if codigo not in codigos:
                errores.append(f"{etiqueta}: falta la advertencia {codigo} (tiene {sorted(codigos)})")
        if e.get("sin_advertencias") and codigos:
            errores.append(f"{etiqueta}: advertencias inesperadas {sorted(codigos)}")
    return esquema, errores


def test_el_corpus_existe():
    assert len(NOMBRES_CASOS) >= 12


@pytest.mark.parametrize("caso", NOMBRES_CASOS)
def test_caso_del_corpus(caso):
    _, errores = evaluar_caso(caso)
    assert not errores, "\n".join(errores)


def test_cada_pregunta_trae_opciones_y_la_sugerida_esta_entre_ellas():
    for caso in NOMBRES_CASOS:
        esquema, _ = evaluar_caso(caso)
        for c in esquema.columnas:
            if c.pregunta is not None:
                valores = [o.valor for o in c.pregunta.opciones]
                assert len(valores) >= 2 and c.pregunta.sugerida in valores, (caso, c.nombre)
                assert c.pregunta.texto.strip()
            assert c.motivos and all(m.strip() for m in c.motivos), (caso, c.nombre)


def test_es_determinista():
    for caso in NOMBRES_CASOS:
        a, _ = evaluar_caso(caso)
        b, _ = evaluar_caso(caso)
        assert a == b, caso


def test_el_nombre_solo_no_da_confianza_alta():
    """Una columna llamada como identificador o correo, sin valores que lo confirmen, no se marca con
    confianza alta como identidad."""
    rng = np.random.default_rng(0)
    df = pd.DataFrame({
        "id_estudiante": rng.integers(1, 6, 300),
        "correo": rng.choice(["sí", "no"], 300),
        "nombre": rng.choice(["Norte", "Sur", "Centro", "Oriente"], 300),
        "documento": rng.normal(10, 2, 300).round(2),
    })
    esquema = sugerir_esquema(df)
    for c in esquema.columnas:
        assert not (c.confianza == ALTA and c.tipo in TIPOS_IDENTIDAD), c


def test_no_sugiere_logaritmo_ni_cantidad_para_codigos():
    """Los códigos nominales nunca quedan como cantidad (que es lo que llevaba al logaritmo)."""
    esquema, _ = evaluar_caso("codigos_categoria")
    for columna in ("programa", "modo_ingreso", "ocupacion_madre", "nacionalidad", "estado_civil"):
        c = esquema.columna(columna)
        assert not (c.confianza == ALTA and c.tratamiento == "numerica"), c


def test_rendimiento_en_un_dataset_del_tamano_de_dropout():
    """DropOut: 4.424 filas y 37 columnas, casi todas enteras; se imita con datos sintéticos."""
    rng = np.random.default_rng(1)
    n = 4424
    columnas = {}
    for i in range(12):
        columnas[f"codigo_{i}"] = rng.choice(rng.choice(np.arange(1, 200), 20, replace=False), n)
    for i in range(12):
        columnas[f"conteo_{i}"] = rng.poisson(5, n)
    for i in range(8):
        columnas[f"nota_{i}"] = rng.normal(12, 3, n).round(2)
    for i in range(4):
        columnas[f"binaria_{i}"] = rng.integers(0, 2, n)
    columnas["objetivo"] = rng.choice(["Dropout", "Enrolled", "Graduate"], n)
    df = pd.DataFrame(columnas).astype(str)
    inicio = time.perf_counter()
    sugerir_esquema(df, OpcionesEsquema(objetivo="objetivo"))
    assert time.perf_counter() - inicio < 2.0


# --- Datasets reales: anotaciones aprobadas (sin filas de datos en el repositorio) -------------------------------

REALES = Path(__file__).parent / "detectores" / "reales"
ANOTACIONES = sorted(REALES.glob("*.json"))


@pytest.mark.parametrize("anotacion", ANOTACIONES, ids=lambda p: p.stem)
def test_dataset_real_aprobado_sin_errores_de_confianza_alta(anotacion):
    """Solo cuenta cuando la anotación está aprobada y ``SCOTTY_DATOS_REALES`` apunta a la carpeta de los CSV."""
    import os

    datos = json.loads(anotacion.read_text(encoding="utf-8"))
    if datos["estado"] != "aprobada":
        pytest.skip(f"{anotacion.name}: anotación {datos['estado']} (pendiente de revisión humana).")
    carpeta = os.environ.get("SCOTTY_DATOS_REALES")
    if not carpeta or not (Path(carpeta) / datos["dataset"]).exists():
        pytest.skip(f"Sin el CSV real de {datos['dataset']} (defina SCOTTY_DATOS_REALES).")
    esquema = sugerir_esquema_archivo(Path(carpeta) / datos["dataset"], OpcionesEsquema(objetivo=datos["objetivo"]))
    errores = []
    for c in esquema.columnas:
        e = datos["columnas"][c.nombre]
        aceptables = {e["tipo_propuesto"], *e.get("tipos_aceptables", [])}
        if c.confianza == ALTA and c.tipo not in aceptables:
            errores.append(f"{c.nombre}: {c.tipo}/alta, aprobado {sorted(aceptables)}")
        if c.nombre != datos["objetivo"] and c.confianza != ALTA and c.pregunta is None:
            errores.append(f"{c.nombre}: sin confianza alta y sin pregunta")
    assert not errores, "\n".join(errores)


def test_las_anotaciones_reales_no_llevan_filas_de_datos():
    claves_columna = {"sugerido", "tipo_propuesto", "tipos_aceptables", "nota", "discrepancia"}
    for anotacion in ANOTACIONES:
        datos = json.loads(anotacion.read_text(encoding="utf-8"))
        assert set(datos) <= {"dataset", "estado", "objetivo", "nota", "filas", "formato", "tasa_confianza_alta",
                              "columnas"}
        for entrada in datos["columnas"].values():
            assert set(entrada) <= claves_columna


# --- aplicar_esquema ----------------------------------------------------------------------------------------------


def _datos_aplicar():
    rng = np.random.default_rng(5)
    n = 300
    return pd.DataFrame({
        "correo": [f"p{i}@correo.com" for i in range(n)],
        "programa": rng.choice([33, 171, 8014, 9003, 9070, 9119, 9130, 9147, 9238, 9254, 9500, 9556], n,
                               p=rng.dirichlet(np.full(12, 0.6))),
        "nivel": rng.choice(["Bajo", "bajo ", "MEDIO", "medio", "Alto"], n),
        "deporte": rng.choice(["Sí", "si", "No", "no"], n),
        "estrato": rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.15, 0.35, 0.3, 0.12, 0.05, 0.03]),
        "y": rng.integers(0, 2, n),
    })


def test_aplicar_esquema_prellena_variantes_identidad_y_quita_el_logaritmo_de_los_codigos():
    from pcapp_nucleo.esquema import aplicar_esquema
    from pcapp_nucleo.preparacion import DecisionesUsuario

    datos = _datos_aplicar()
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    base = DecisionesUsuario(logaritmos=["programa"])
    resultado = aplicar_esquema(base, esquema, datos, "y", prellenar=True)
    d = resultado.decisiones
    assert "correo" in d.columnas_excluidas
    # 12 códigos sin orden (más de 10): se prellena agrupar las raras (v0.7), que sigue preguntando.
    assert d.codificaciones["programa"].tipo == "agrupar_raras" and d.logaritmos == []
    assert "programa" in {c.nombre for c in resultado.pendientes}
    assert resultado.logaritmos_quitados == ["programa"]
    # Variantes de escritura del mismo nivel: cada una toma la posición de su nivel.
    nivel = d.codificaciones["nivel"]
    assert nivel.tipo == "agrupacion" and nivel.grupos == {"Alto": 2, "Bajo": 0, "MEDIO": 1, "bajo ": 0, "medio": 1}
    deporte = d.codificaciones["deporte"]
    assert deporte.tipo == "agrupacion" and deporte.grupos == {"No": 0, "Sí": 1, "no": 0, "si": 1}
    assert {c.nombre for c in resultado.pendientes} >= {"estrato", "nivel", "deporte"}


def test_aplicar_confianza_alta_y_exigir_todo():
    from pcapp_nucleo.esquema import ErrorEsquema, aplicar_esquema
    from pcapp_nucleo.preparacion import DecisionesUsuario

    datos = _datos_aplicar()
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    with pytest.raises(ErrorEsquema, match="estrato") as error:
        aplicar_esquema(DecisionesUsuario(), esquema, datos, "y", politica="aplicar_confianza_alta")
    assert "correo" not in {c.nombre for c in error.value.pendientes}  # la identidad se excluye sin preguntar
    elecciones = {c.nombre: c.pregunta.sugerida for c in error.value.pendientes}
    resultado = aplicar_esquema(DecisionesUsuario(), esquema, datos, "y", elecciones=elecciones,
                                politica="aplicar_confianza_alta")
    assert not resultado.pendientes
    with pytest.raises(ErrorEsquema) as error:
        sin_programa = {c: t for c, t in elecciones.items() if c != "programa"}
        aplicar_esquema(DecisionesUsuario(), esquema, datos, "y", elecciones=sin_programa, politica="exigir_todo")
    assert {c.nombre for c in error.value.pendientes} == {"programa"}


def test_incluir_una_columna_de_identidad_exige_decision_explicita_y_se_informa():
    from pcapp_nucleo.esquema import aplicar_esquema
    from pcapp_nucleo.preparacion import DecisionesUsuario

    datos = _datos_aplicar().assign(consecutivo=range(300))
    esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo="y"))
    resultado = aplicar_esquema(DecisionesUsuario(), esquema, datos, "y", elecciones={"consecutivo": "numerica"})
    assert "consecutivo" not in resultado.decisiones.columnas_excluidas
    assert "correo" in resultado.decisiones.columnas_excluidas
    assert resultado.identidad_incluida == ["consecutivo"]
