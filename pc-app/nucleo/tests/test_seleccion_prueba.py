"""Pruebas de la selección de la prueba de independencia para PC."""

import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.configuracion import ConfiguracionValidacion
from pcapp_nucleo.preparacion import DecisionesUsuario, TratamientoColumna, preparar
from pcapp_nucleo.seleccion_prueba import (
    CHISQ,
    FISHERZ,
    KCI,
    MV_FISHERZ,
    diagnosticar_variable,
    discretizar,
    recomendar_prueba,
)
from pcapp_nucleo.utilidades import a_diccionario_serializable


def binario(logito, rng):
    return (rng.random(len(logito)) < 1 / (1 + np.exp(-logito))).astype(int)


def dataset_lineal(n=1000, semilla=0):
    rng = np.random.default_rng(semilla)
    x = rng.normal(size=(n, 3))
    y = binario(1.5 * x[:, 0] - x[:, 1] + 0.5 * x[:, 2], rng)
    return pd.DataFrame({"x1": x[:, 0], "x2": x[:, 1], "x3": x[:, 2], "y": y})


def dataset_en_u(n=1000, semilla=1):
    rng = np.random.default_rng(semilla)
    x = rng.normal(size=n)
    otra = rng.normal(size=n)
    y = binario(2.5 * (x**2 - 1) + 0.8 * otra, rng)
    return pd.DataFrame({"x": x, "otra": otra, "ruido": rng.normal(size=n), "y": y})


def recomendar(dataframe, decisiones=None, **opciones):
    datos = preparar(dataframe, "y", decisiones or DecisionesUsuario())
    return recomendar_prueba(datos, estimar=False, **opciones)


def test_dataset_lineal_recomienda_fisherz():
    recomendacion = recomendar(dataset_lineal())

    assert recomendacion.prueba == FISHERZ
    assert recomendacion.variables_no_monotonas == []
    assert {a.prueba for a in recomendacion.alternativas} == {CHISQ, MV_FISHERZ}


def test_relacion_en_u_de_una_continua_se_informa_pero_recomienda_fisherz():
    """v0.7: discretizar una continua para chisq pierde más de lo que gana (banco v0.7: datasets c y permanencia)."""
    recomendacion = recomendar(dataset_en_u())

    assert recomendacion.prueba == FISHERZ
    assert recomendacion.variables_no_monotonas == ["x"]
    assert "x" in recomendacion.motivo and "no monótona" in recomendacion.motivo
    assert recomendacion.discretizacion is None and recomendacion.max_k_sugerido is None
    [diagnostico] = [d for d in recomendacion.diagnosticos if d.nombre == "x"]
    curva = diagnostico.valores_por_intervalo
    assert len(curva) == 6 and curva[0] > curva[2] < curva[5]
    assert diagnostico.p_intervalos < 0.01
    assert sum(diagnostico.filas_por_intervalo) == recomendacion.filas_train


def test_faltantes_recomienda_mv_fisherz():
    dataframe = dataset_lineal()
    dataframe.loc[dataframe.sample(frac=0.15, random_state=3).index, "x2"] = np.nan

    recomendacion = recomendar(dataframe)

    assert recomendacion.prueba == MV_FISHERZ
    assert recomendacion.faltantes_restantes == {"x2": int(recomendacion.faltantes_restantes["x2"])}
    assert "x2" in recomendacion.motivo


def test_faltantes_imputados_recomienda_fisherz():
    dataframe = dataset_lineal()
    dataframe.loc[dataframe.sample(frac=0.15, random_state=3).index, "x2"] = np.nan

    recomendacion = recomendar(dataframe, DecisionesUsuario(
        faltantes={"x2": TratamientoColumna(imputacion="mediana")}
    ))

    assert recomendacion.prueba == FISHERZ


def test_mayoria_categorica_ya_no_decide_la_prueba():
    rng = np.random.default_rng(4)
    n = 600
    dataframe = pd.DataFrame({f"b{i}": rng.integers(0, 2, n) for i in range(3)})
    dataframe["x"] = rng.normal(size=n)
    dataframe["y"] = binario(dataframe["b0"] * 2 - 1 + dataframe["x"], rng)

    recomendacion = recomendar(dataframe)

    # Hasta v0.7 fase 2: chisq. Banco v0.7, dataset a (todo discreto y monótono): F1 0,75 con chisq y 0,93 con fisherz.
    assert recomendacion.prueba == FISHERZ
    assert recomendacion.proporcion_categoricas == 0.75 and not recomendacion.todas_discretas


def test_kci_como_alternativa_con_pocas_filas():
    recomendacion = recomendar(dataset_en_u(n=450))

    assert recomendacion.prueba == FISHERZ
    assert KCI in {a.prueba for a in recomendacion.alternativas}
    assert "KCI" in recomendacion.motivo


def test_kci_no_se_menciona_con_muchas_filas():
    assert KCI not in {a.prueba for a in recomendar(dataset_en_u()).alternativas}


def test_ondulacion_pequena_no_cuenta_como_no_linealidad():
    rng = np.random.default_rng(5)
    n = 20000
    x = rng.normal(size=n)
    y = binario(1.2 * x + 0.15 * np.sin(4 * x), rng)
    dataframe = pd.DataFrame({"x": x, "z": rng.normal(size=n), "y": y})

    assert recomendar(dataframe).prueba == FISHERZ


def test_objetivo_continuo_usa_kruskal_y_media():
    rng = np.random.default_rng(6)
    x = rng.normal(size=800)
    y = pd.Series(x**2 + rng.normal(0, 0.3, 800))

    diagnostico = diagnosticar_variable("x", pd.Series(x), y, "continuo", ConfiguracionValidacion())

    assert diagnostico.monotona is False
    assert diagnostico.medida == "media del objetivo"


def test_empates_en_limites_no_dejan_intervalos_vacios():
    rng = np.random.default_rng(7)
    x = np.where(rng.random(1000) < 0.4, 0.0, rng.exponential(size=1000))
    y = pd.Series(binario(x - 1, rng))

    diagnostico = diagnosticar_variable("x", pd.Series(x), y, "binario", ConfiguracionValidacion())

    assert all(n > 0 for n in diagnostico.filas_por_intervalo)
    assert not any(np.isnan(diagnostico.valores_por_intervalo))


def test_discretizar_usa_limites_de_entrenamiento():
    train = pd.DataFrame({"a": np.arange(100.0), "b": [0, 1] * 50})

    discretizado, limites = discretizar(train, ["a"], 5)

    assert sorted(discretizado["a"].unique()) == [0, 1, 2, 3, 4]
    assert len(limites["a"]) == 4
    assert discretizado["b"].equals(train["b"])


def test_recomendacion_serializable_a_json():
    texto = json.dumps(a_diccionario_serializable(recomendar(dataset_discreto_en_u(), decisiones_discretas())),
                       ensure_ascii=False)

    datos = json.loads(texto)
    assert datos["prueba"] == CHISQ and datos["pares_no_monotonos"][0]["variable_a"] == "carga"


def test_estimacion_de_tiempo_con_pc_real():
    datos = preparar(dataset_lineal(n=300), "y", DecisionesUsuario())

    recomendacion = recomendar_prueba(datos)

    assert recomendacion.estimacion_completa is True
    assert recomendacion.tiempo_por_ejecucion_s >= 0
    assert recomendacion.tiempo_estimado_bootstrap_s == pytest.approx(
        recomendacion.tiempo_por_ejecucion_s * 100, abs=1.0
    )
    assert recomendacion.max_k_sugerido is None


# --- Regla v0.7: chisq solo con todo discreto y relaciones no monótonas; max_k por filas por celda ---------


def dataset_discreto_en_u(n=1500, semilla=8):
    """Todo discreto: carga (4 niveles) → rendimiento en U invertida → y, más una binaria monótona."""
    rng = np.random.default_rng(semilla)
    carga = rng.integers(0, 4, n)
    rendimiento = np.clip(np.where(np.isin(carga, [1, 2]), 2, 0) + rng.integers(0, 2, n), 0, 3)
    beca = rng.integers(0, 2, n)
    y = binario(1.2 * (rendimiento - 1.5) + 0.8 * beca, rng)
    return pd.DataFrame({"carga": carga, "rendimiento": rendimiento, "beca": beca, "y": y})


def decisiones_discretas():
    from pcapp_nucleo.preparacion import Codificacion

    orden = [0, 1, 2, 3]
    return DecisionesUsuario(codificaciones={
        "carga": Codificacion("ordinal", orden=orden), "rendimiento": Codificacion("ordinal", orden=orden),
    })


def test_todo_discreto_con_relacion_en_u_recomienda_chisq_y_max_k_por_filas_por_celda():
    rec = recomendar(dataset_discreto_en_u(), decisiones_discretas())

    assert rec.prueba == CHISQ and rec.todas_discretas and rec.discretizacion is None
    assert ("carga", "rendimiento") in [(p.variable_a, p.variable_b) for p in rec.pares_no_monotonos]
    # n / L^(k+2) >= 5 con L = media geométrica de los niveles: el mayor k, como mucho 3.
    esperado = {k: rec.filas_train / rec.niveles_medios ** (k + 2) for k in (1, 2, 3)}
    assert rec.max_k_sugerido == max(k for k in (1, 2, 3) if esperado[k] >= 5)
    assert f"max_k = {rec.max_k_sugerido}" in rec.motivo_max_k and "filas esperadas por celda" in rec.motivo_max_k


def test_todo_discreto_con_pocas_filas_por_celda_recomienda_fisherz():
    configuracion = replace(ConfiguracionValidacion(), esperado_minimo_por_celda=10_000.0)
    datos = preparar(dataset_discreto_en_u(), "y", decisiones_discretas())

    rec = recomendar_prueba(datos, configuracion, estimar=False)

    assert rec.prueba == FISHERZ and rec.pares_no_monotonos and "demasiado pocas" in rec.motivo


def test_todo_discreto_y_monotono_recomienda_fisherz():
    from pcapp_nucleo.preparacion import Codificacion

    rng = np.random.default_rng(9)
    n = 1500
    a = rng.integers(0, 4, n)
    b = np.clip(a + rng.integers(-1, 2, n), 0, 3)
    dataframe = pd.DataFrame({"a": a, "b": b, "y": binario(b - 1.5, rng)})
    orden = [0, 1, 2, 3]

    rec = recomendar(dataframe, DecisionesUsuario(codificaciones={
        "a": Codificacion("ordinal", orden=orden), "b": Codificacion("ordinal", orden=orden)}))

    assert rec.prueba == FISHERZ and rec.todas_discretas and rec.pares_no_monotonos == []
    assert "monótonas" in rec.motivo


@pytest.mark.parametrize("segundos", [0.001, 5.0, 900.0, None])
def test_max_k_no_depende_del_tiempo_estimado(monkeypatch, segundos):
    """Misma prueba y mismo max_k con cualquier tiempo estimado (máquina rápida, lenta o límite superado)."""
    import pcapp_nucleo.seleccion_prueba as sp

    datos = preparar(dataset_discreto_en_u(), "y", decisiones_discretas())
    sin_estimar = recomendar_prueba(datos, estimar=False)
    monkeypatch.setattr(sp, "estimar_tiempo", lambda *a, **k: (segundos, segundos is not None))

    rec = recomendar_prueba(datos, replace(ConfiguracionValidacion(), segundos_maximos_chisq=0.0))

    assert (rec.prueba, rec.max_k_sugerido, rec.motivo_max_k) == (
        sin_estimar.prueba, sin_estimar.max_k_sugerido, sin_estimar.motivo_max_k)
    assert rec.max_k_sugerido is not None
    assert "Solo informa" in rec.nota_tiempo


# --- Ordinales con muchos niveles y motivos múltiples ---------------------------------------------


def dataset_con_ordinales(n=1500, semilla=7):
    rng = np.random.default_rng(semilla)
    amplia = rng.integers(0, 15, n)  # 15 niveles
    corta = rng.integers(0, 5, n)  # 5 niveles
    datos = pd.DataFrame({f"b{i}": rng.integers(0, 2, n) for i in range(3)})
    datos["amplia"], datos["corta"], datos["x"] = amplia, corta, rng.normal(size=n)
    datos["y"] = binario(0.35 * (amplia - 7) ** 2 - 4 + 0.3 * datos["x"], rng)
    return datos


def decisiones_ordinales(datos):
    from pcapp_nucleo.preparacion import Codificacion

    return DecisionesUsuario(codificaciones={
        "amplia": Codificacion("ordinal", orden=list(range(15))),
        "corta": Codificacion("ordinal", orden=list(range(5))),
    })


def test_ordinal_con_muchos_niveles_se_trata_como_numerica_para_la_prueba():
    from pcapp_nucleo.preparacion import CONTINUA, ORDINAL
    from pcapp_nucleo.seleccion_prueba import tipos_para_prueba

    datos = dataset_con_ordinales()
    preparados = preparar(datos, "y", decisiones_ordinales(datos))
    tipos_receta = {m.nombre: m.tipo_final for m in preparados.columnas}
    assert tipos_receta["amplia"] == tipos_receta["corta"] == ORDINAL  # en la receta siguen siendo ordinales

    tipos = tipos_para_prueba(preparados)
    assert tipos["amplia"] == CONTINUA and tipos["corta"] == ORDINAL

    rec = recomendar_prueba(preparados, estimar=False)
    assert rec.proporcion_categoricas == round(4 / 6, 4)  # 3 binarias + corta; amplia no cuenta
    assert "amplia" in rec.variables_no_monotonas  # y por eso se diagnostica como numérica
    assert rec.prueba == FISHERZ and not rec.todas_discretas  # con una «continua», chisq ya no se sugiere


def test_pc_discretiza_la_ordinal_amplia_pero_no_la_corta():
    from pcapp_nucleo.pc_bootstrap import matriz_para_pc
    from pcapp_nucleo.pc_config import ConfiguracionPC

    datos = dataset_con_ordinales()
    preparados = preparar(datos, "y", decisiones_ordinales(datos))
    matriz, variables, limites = matriz_para_pc(preparados, ConfiguracionPC(prueba="chisq"))
    columna = lambda c: matriz[:, variables.index(c)]
    assert len(np.unique(columna("amplia"))) <= 5
    assert len(np.unique(columna("corta"))) == 5  # intacta (los códigos 0..4 normalizados)
    assert "amplia" in limites and "corta" not in limites


def test_la_recomendacion_informa_todos_los_motivos():
    datos = dataset_con_ordinales()
    rec = recomendar_prueba(preparar(datos, "y", decisiones_ordinales(datos)), estimar=False)

    assert rec.prueba == FISHERZ
    assert [m.decisivo for m in rec.motivos] == [True]
    assert "no monótona" in rec.motivos[0].texto and "amplia" in rec.motivos[0].texto
    assert rec.motivos[0].texto == rec.motivo
    # Con faltantes decide mv_fisherz y la relación en U sigue informada en su motivo.
    datos.loc[datos.sample(frac=0.1, random_state=1).index, "x"] = np.nan
    con_faltantes = recomendar_prueba(preparar(datos, "y", decisiones_ordinales(datos)), estimar=False)
    assert con_faltantes.prueba == MV_FISHERZ and "amplia" in con_faltantes.motivo
    assert a_diccionario_serializable(rec)["motivos"][0]["decisivo"] is True


def test_un_solo_motivo_cuando_solo_aplica_uno():
    rec = recomendar(dataset_lineal())
    assert [(m.prueba, m.decisivo) for m in rec.motivos] == [(FISHERZ, True)]
    assert rec.motivos[0].texto == rec.motivo
