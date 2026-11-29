"""Reglas de prescripción v0.7: cambio máximo de al menos un paso (sin congeladas), meta efectiva con margen de
seguridad y caída a la pedida, éxito con tolerancia (sin casos «sin acción» cerca de la meta), calibración de μ por
meseta con rejilla ampliable, evaluación rápida, resumen de calidad y niveles por columna original."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit

from pcapp_nucleo.causal import caso_desde_test, construir_modelo, modelo_desde_diccionario
from pcapp_nucleo.preparacion import DecisionesUsuario, preparar
from pcapp_nucleo.prescripcion import (
    MARGEN_SEGURIDAD,
    ObjetivoDeseado,
    actualizar_reglas,
    calibrar_mu,
    configuracion_desde_diccionario,
    configuracion_por_defecto,
    confirmar_supuestos,
    evaluar_prescriptor,
    prescribir_caso,
    problemas_configuracion,
    usa_reglas_anteriores,
    variables_congeladas,
)
from pcapp_nucleo.prescripcion.calibracion import submuestra_estratificada
from pcapp_nucleo.prescripcion.problema import ProblemaPrescripcion, meta_efectiva
from pcapp_nucleo.utilidades import a_diccionario_serializable

N = 3000


def _construir(df, objetivo, aristas):
    datos = preparar(df, objetivo, DecisionesUsuario())
    variables = list(datos.train.columns)
    resultado = {
        "variables": variables, "aristas": [{"origen": o, "destino": d, "tipo": "dirigida"} for o, d in aristas],
        "corridas": {"completo": True},
    }
    modelo_json, _ = construir_modelo(resultado, datos)
    return datos, modelo_desde_diccionario(modelo_json)


def _configuracion(modelo, modificables, reglas="v0.7", direccion="bajar", valor=0.3, **acciones):
    c = configuracion_por_defecto(modelo, modificables, reglas)
    c = replace(c, objetivo=ObjetivoDeseado(direccion, valor))
    if acciones:
        c = replace(c, acciones={**c.acciones, **{v: replace(c.acciones[v], **a) for v, a in acciones.items()}})
    return confirmar_supuestos(c, list(c.acciones))


@pytest.fixture(scope="module")
def logistico():
    """Y ~ Bernoulli(σ(−4 + 0,4·X1 + 0,2·X2)), X1 y X2 uniformes en [0, 10]: p mínima σ(−4) ≈ 0,018."""
    rng = np.random.default_rng(7)
    x1, x2 = rng.uniform(0, 10, (2, N))
    y = (rng.uniform(size=N) < expit(-4 + 0.4 * x1 + 0.2 * x2)).astype(int)
    return _construir(pd.DataFrame({"X1": x1, "X2": x2, "Y": y}), "Y", [("X1", "Y"), ("X2", "Y")])


@pytest.fixture(scope="module")
def discreto():
    """Asistencia entera 0–3 (4 niveles): el 25 % del rango (0,75) no llega a un paso."""
    rng = np.random.default_rng(3)
    asistencia = rng.integers(0, 4, N).astype(float)
    x = rng.uniform(0, 10, N)
    y = (rng.uniform(size=N) < expit(1.5 - 1.2 * asistencia + 0.1 * x)).astype(int)
    return _construir(pd.DataFrame({"Asistencia": asistencia, "X": x, "Y": y}), "Y", [("Asistencia", "Y"), ("X", "Y")])


def _p(modelo, caso):
    return float(modelo.media("Y", {v: np.array([caso.valores[v]]) for v in modelo.padres["Y"]})[0])


def _caso(datos, modelo, desde, hasta):
    for indice in datos.test.index:
        caso = caso_desde_test(modelo, datos.test, int(indice))
        if desde < _p(modelo, caso) < hasta:
            return caso
    raise AssertionError(f"No hay casos con p en ({desde}, {hasta})")


# --- Configuración por defecto, compatibilidad y actualización -----------------------------------------------------


def test_por_defecto_v07_y_sin_campo_es_v06(logistico):
    _, modelo = logistico
    c = configuracion_por_defecto(modelo, ["X1", "X2"])
    assert c.reglas == "v0.7" and c.margen_seguridad == MARGEN_SEGURIDAD and c.v07
    viejo = a_diccionario_serializable(c)
    viejo.pop("reglas")
    viejo.pop("margen_seguridad")
    leida = configuracion_desde_diccionario(viejo)
    assert leida.reglas == "v0.6" and leida.margen_seguridad == 0.0 and usa_reglas_anteriores(leida)


def test_margen_solo_con_reglas_v07(logistico):
    _, modelo = logistico
    c = replace(_configuracion(modelo, ["X1"], reglas="v0.6"), margen_seguridad=0.1)
    assert any(p.campo == "margen_seguridad" for p in problemas_configuracion(modelo, c))
    otra = configuracion_desde_diccionario({**a_diccionario_serializable(c), "reglas": "v9", "margen_seguridad": 0.0})
    assert any(p.campo == "reglas" for p in problemas_configuracion(modelo, otra))


def test_actualizar_reglas_cambia_solo_los_valores_por_defecto(discreto):
    _, modelo = discreto
    vieja = _configuracion(modelo, ["Asistencia", "X"], reglas="v0.6")
    vieja = replace(vieja, acciones={**vieja.acciones, "X": replace(vieja.acciones["X"], cambio_maximo=4.0)})
    nueva = actualizar_reglas(modelo, vieja)
    assert nueva.reglas == "v0.7" and nueva.margen_seguridad == MARGEN_SEGURIDAD
    assert nueva.acciones["Asistencia"].cambio_maximo == pytest.approx(1.0)  # 0,75 → un paso
    assert nueva.acciones["X"].cambio_maximo == 4.0  # puesto a mano: no se toca
    assert nueva.objetivo == vieja.objetivo


# --- 1. Cambio máximo de al menos un paso -------------------------------------------------------------------------


def test_ninguna_accionable_congelada_por_defecto(discreto):
    _, modelo = discreto
    v06 = _configuracion(modelo, ["Asistencia", "X"], reglas="v0.6")
    v07 = _configuracion(modelo, ["Asistencia", "X"])
    assert "Asistencia" in variables_congeladas(modelo, v06)
    assert variables_congeladas(modelo, v07) == {}
    assert v07.acciones["Asistencia"].cambio_maximo == pytest.approx(1.0)


def test_la_discreta_se_prescribe_dentro_de_la_rejilla(discreto):
    datos, modelo = discreto
    c = _configuracion(modelo, ["Asistencia"], valor=0.5)
    caso = _caso(datos, modelo, 0.55, 0.9)
    r = prescribir_caso(modelo, caso, c, 0.01)
    usadas = {a.variable: a for a in r.acciones}
    assert "Asistencia" in usadas
    nuevo = usadas["Asistencia"].despues_numerico
    assert float(nuevo) == pytest.approx(round(float(nuevo)))  # en la rejilla de niveles
    assert abs(usadas["Asistencia"].cambio) <= 1 + 1e-9


# --- 3 y 4. Meta efectiva, caída a la pedida y éxito con tolerancia ------------------------------------------------


def test_meta_efectiva_binaria(logistico):
    _, modelo = logistico
    assert meta_efectiva(modelo, 0.3, "bajar", 0.1) == pytest.approx(0.2)
    assert meta_efectiva(modelo, 0.95, "subir", 0.1) == pytest.approx(0.99)  # techo
    assert meta_efectiva(modelo, 0.05, "bajar", 0.1) == pytest.approx(0.01)  # piso
    assert meta_efectiva(modelo, 0.995, "subir", 0.1) == pytest.approx(0.995)  # ya pasada del techo: la pedida
    assert meta_efectiva(modelo, 0.3, "bajar", 0.0) == pytest.approx(0.3)


def test_prescripcion_reporta_meta_pedida_y_efectiva(logistico):
    datos, modelo = logistico
    c = _configuracion(modelo, ["X1", "X2"], valor=0.3, X1={"cambio_maximo": None}, X2={"cambio_maximo": None})
    r = prescribir_caso(modelo, _caso(datos, modelo, 0.5, 0.9), c, 0.01)
    m = r.metas
    assert m["meta_pedida"] == pytest.approx(0.3) and m["meta_efectiva"] == pytest.approx(0.2)
    assert m["margen_seguridad"] == pytest.approx(0.1)
    assert m["alcanza_meta_efectiva"] and m["alcanza_meta_pedida"] and not m["cae_a_meta_pedida"]
    assert r.alcanzado and r.despues <= 0.2 + 1e-6
    assert m["prediccion"] == pytest.approx(r.despues) and m["prediccion_antes"] == pytest.approx(r.antes)


def test_cae_a_la_meta_pedida_si_la_efectiva_no_se_alcanza(logistico):
    datos, modelo = logistico
    # Meta 0,03: la efectiva (0,01, el piso) queda por debajo del mínimo posible σ(−4) ≈ 0,018; la pedida, no.
    c = _configuracion(modelo, ["X1", "X2"], valor=0.03, X1={"cambio_maximo": None}, X2={"cambio_maximo": None})
    r = prescribir_caso(modelo, _caso(datos, modelo, 0.5, 0.9), c, 0.001)
    assert r.metas["cae_a_meta_pedida"] and not r.metas["alcanza_meta_efectiva"]
    assert r.alcanzado and r.despues <= 0.03 + 1e-6


def test_la_caida_en_caliente_alcanza_lo_mismo_que_desde_cero(logistico, monkeypatch):
    """La caída a la pedida parte de la solución de la efectiva (pulir o arranque en caliente): mismo éxito y costo no
    mayor (más un 2 %) que optimizando la pedida desde cero."""
    from pcapp_nucleo.prescripcion import prescriptor

    datos, modelo = logistico
    c = _configuracion(modelo, ["X1", "X2"], valor=0.03, X1={"cambio_maximo": None}, X2={"cambio_maximo": None})
    resultados = {}
    for caliente in (True, False):
        monkeypatch.setattr(prescriptor, "CAIDA_EN_CALIENTE", caliente)
        resultados[caliente] = [prescribir_caso(modelo, _caso(datos, modelo, x1, x2), c, 0.001)
                                for x1, x2 in ((0.5, 0.9), (0.3, 0.5), (0.15, 0.3))]
    for caliente, frio in zip(resultados[True], resultados[False]):
        assert caliente.metas["cae_a_meta_pedida"] == frio.metas["cae_a_meta_pedida"]
        assert caliente.alcanzado == frio.alcanzado
    costo = {k: np.mean([r.costo_total for r in v if r.alcanzado]) for k, v in resultados.items()}
    assert costo[True] <= costo[False] * 1.02, costo  # costo medio de los exitosos: como mucho un 2 % más


def test_sin_margen_con_la_meta_por_defecto(logistico):
    """La meta por defecto (umbral ± 0,1) ya incluye un margen: no se le suma δ. Una meta explícita, sí."""
    from pcapp_nucleo.prescripcion import es_meta_por_defecto, margen_aplicado, objetivo_por_defecto

    datos, modelo = logistico
    defecto = configuracion_por_defecto(modelo, ["X1", "X2"])
    assert es_meta_por_defecto(modelo, defecto.objetivo) and margen_aplicado(modelo, defecto) == 0.0
    problema = ProblemaPrescripcion(modelo, _caso(datos, modelo, 0.5, 0.9), defecto, 0.01)
    assert problema.deseado == problema.deseado_pedido and not problema.con_margen
    r = prescribir_caso(modelo, _caso(datos, modelo, 0.5, 0.9), defecto, 0.01)
    assert r.metas["meta_por_defecto"] and r.metas["margen_seguridad"] == 0.0
    assert r.metas["meta_efectiva"] == pytest.approx(r.metas["meta_pedida"])
    # Explícita: 0,05 más exigente que la de por defecto.
    d = objetivo_por_defecto(modelo)
    valor = d.valor - 0.05 if d.direccion == "bajar" else d.valor + 0.05
    explicita = replace(defecto, objetivo=ObjetivoDeseado(d.direccion, valor))
    assert not es_meta_por_defecto(modelo, explicita.objetivo) and margen_aplicado(modelo, explicita) == MARGEN_SEGURIDAD
    r = prescribir_caso(modelo, _caso(datos, modelo, 0.5, 0.9), explicita, 0.01)
    assert not r.metas["meta_por_defecto"] and r.metas["margen_seguridad"] == MARGEN_SEGURIDAD
    assert r.metas["meta_efectiva"] != pytest.approx(r.metas["meta_pedida"])
    # Con las reglas v0.6 no hay margen en ningún caso.
    assert margen_aplicado(modelo, replace(explicita, reglas="v0.6", margen_seguridad=0.0)) == 0.0


def test_las_reglas_v06_no_reportan_metas(logistico):
    datos, modelo = logistico
    r = prescribir_caso(modelo, _caso(datos, modelo, 0.5, 0.9), _configuracion(modelo, ["X1"], reglas="v0.6"), 0.01)
    assert r.metas is None


def test_cerca_de_la_meta_hay_accion(logistico):
    """Un caso apenas por encima de la meta: con v0.6 el término cuadrático no compensa el costo y queda sin acción;
    con v0.7 (bisagra lineal, μ = precio por punto de probabilidad) se recomienda una acción que la alcanza."""
    datos, modelo = logistico
    caso = _caso(datos, modelo, 0.301, 0.32)
    v07 = replace(_configuracion(modelo, ["X1", "X2"], valor=0.3), margen_seguridad=0.0)
    r = prescribir_caso(modelo, caso, v07, 0.05)
    assert r.acciones and r.alcanzado
    problema = ProblemaPrescripcion(modelo, caso, v07, 0.05)
    assert problema.tolerancia_exito == pytest.approx(1e-4)


# --- 2. Calibración de μ -----------------------------------------------------------------------------------------


def test_submuestra_estratificada_determinista_y_proporcional():
    brechas = [(i, float(i)) for i in range(1000)]
    a = submuestra_estratificada(brechas, 100, 42)
    assert a == submuestra_estratificada(brechas, 100, 42) and len(a) == 100
    assert all(15 <= sum(1 for i in a if q * 200 <= i < (q + 1) * 200) <= 25 for q in range(5))
    assert submuestra_estratificada(brechas[:50], 100, 42) == list(range(50))


def test_calibracion_v07_meseta_y_curva(logistico):
    datos, modelo = logistico
    c = replace(_configuracion(modelo, ["X1", "X2"], valor=0.3), mu="automatico")
    cal = calibrar_mu(modelo, datos.train, c)
    assert cal.reglas == "v0.7" and cal.motivo
    tasas = {p.mu: p.tasa_exito for p in cal.rejilla}
    assert cal.mu == cal.meseta[1]
    assert tasas[cal.mu] >= cal.exito_maximo - cal.tolerancia_meseta - 1e-12
    assert all(t < cal.exito_maximo - cal.tolerancia_meseta for mu, t in tasas.items() if mu > cal.mu)
    assert any(p.costo_medio is not None for p in cal.rejilla)
    assert cal.casos <= 300 or cal.casos_no_cumplen_train >= cal.casos


# --- 6. Evaluación rápida ------------------------------------------------------------------------------------------


def test_evaluacion_rapida(logistico):
    datos, modelo = logistico
    c = _configuracion(modelo, ["X1", "X2"], valor=0.3)
    e = evaluar_prescriptor(modelo, datos.test, c, 0.01, None, modo="rapida", casos_rapida=40)
    assert e.modo == "rapida" and e.casos == 40 and e.casos_no_cumplen >= 40
    assert e.comparador == [] and e.sensibilidad_mu == [] and e.comparacion_optimizadores == []
    assert 0 <= e.tasa_exito <= 1 and e.tasa_meta_efectiva <= e.tasa_exito + 1e-12
    assert e.porcentaje_cae_meta_pedida is not None and e.costo_medio is not None
    with pytest.raises(ValueError):
        evaluar_prescriptor(modelo, datos.test, c, 0.01, None, modo="otra")


# --- 7. Resumen de calidad -----------------------------------------------------------------------------------------


def test_resumen_de_calidad(logistico, discreto):
    from pcapp_nucleo.calidad import AMARILLO, ROJO, VERDE, resumen_calidad

    datos, modelo = logistico
    c = _configuracion(modelo, ["X1", "X2"])
    bueno = resumen_calidad(
        modelo=modelo, configuracion=c, train=datos.train, evaluacion_modelo={"evaluacion_objetivo": {"test": {"auc": 0.85}}},
        evaluacion_prescriptor={"casos": 100, "tasa_exito": 0.95, "tasa_meta_efectiva": 0.9}, calibracion={"borde": None},
    )
    assert bueno.nivel == VERDE and not bueno.motivos and "confusores" in bueno.nota
    debil = resumen_calidad(
        modelo=modelo, configuracion=c, train=datos.train, evaluacion_modelo={"evaluacion_objetivo": {"test": {"auc": 0.55}}},
        evaluacion_prescriptor={"casos": 100, "tasa_exito": 0.9, "tasa_meta_efectiva": 0.6}, calibracion={"borde": "superior"},
        registro={"decisiones": [
            {"etapa": "pc", "clave": "posible_fuga:X1", "valor": True},
            {"etapa": "modelo_causal", "clave": "orientacion:X1->Y", "valor": {"origen": "X1", "destino": "Y"}},
            {"etapa": "modelo_causal", "clave": "orientacion:Y->X2", "valor": {"origen": "Y", "destino": "X2"}},
        ]},
    )
    codigos = {m.codigo: m.severidad for m in debil.motivos}
    assert debil.nivel == ROJO
    assert codigos["modelo_debil"] == "alta" and codigos["mu_en_borde"] == "media"
    # Alcanzan la pedida (90 %) pero solo el 60 % la efectiva: amarillo. La fuga X1 es accionable pero no hay
    # cambios por variable en la evaluación (no se sabe si aparece en las prescripciones): amarillo.
    assert codigos["meta_efectiva_inalcanzable"] == "media" and codigos["posible_fuga_causa_directa"] == "media"
    assert "meta_inalcanzable" not in codigos
    orientacion = next(m for m in debil.motivos if m.codigo == "orientacion_por_ajuste")
    assert orientacion.detalle["aristas"] == ["X1->Y"]  # Y->X2 no está en un camino accionable → objetivo

    def severidades(evaluacion):
        r = resumen_calidad(
            modelo=modelo, configuracion=c, train=datos.train, evaluacion_modelo={"evaluacion_objetivo": {"test": {"auc": 0.85}}},
            evaluacion_prescriptor=evaluacion, calibracion={"borde": None},
            registro={"decisiones": [{"etapa": "pc", "clave": "posible_fuga:X1", "valor": True}]},
        )
        return r.nivel, {m.codigo: m.severidad for m in r.motivos}

    # La fuga aparece en las prescripciones: rojo. Si solo cambian otras variables: amarillo.
    usada = {"X1": {"cambio_absoluto_medio": 0.4}, "X2": {"cambio_absoluto_medio": 0.1}}
    nivel, cod = severidades({"casos": 100, "tasa_exito": 0.95, "tasa_meta_efectiva": 0.9, "cambio_medio": usada})
    assert nivel == ROJO and cod["posible_fuga_causa_directa"] == "alta"
    nivel, cod = severidades({"casos": 100, "tasa_exito": 0.95, "tasa_meta_efectiva": 0.9,
                              "cambio_medio": {"X2": {"cambio_absoluto_medio": 0.1}}})
    assert nivel == AMARILLO and cod["posible_fuga_causa_directa"] == "media"
    # Meta pedida inalcanzable: amarillo desde el 25 %, rojo desde el 50 % (sin contar el margen aparte).
    sin_uso = {"X2": {"cambio_absoluto_medio": 0.1}}
    assert severidades({"casos": 100, "tasa_exito": 0.7, "tasa_meta_efectiva": 0.7, "cambio_medio": sin_uso})[1]["meta_inalcanzable"] == "media"
    nivel, cod = severidades({"casos": 100, "tasa_exito": 0.4, "tasa_meta_efectiva": 0.3, "cambio_medio": sin_uso})
    assert nivel == ROJO and cod["meta_inalcanzable"] == "alta" and "meta_efectiva_inalcanzable" not in cod
    datos_d, modelo_d = discreto
    congelada = resumen_calidad(
        modelo=modelo_d, configuracion=_configuracion(modelo_d, ["Asistencia", "X"], reglas="v0.6"), train=datos_d.train,
        evaluacion_modelo=None, evaluacion_prescriptor=None, calibracion=None,
    )
    assert congelada.nivel == AMARILLO and congelada.motivos[0].codigo == "accionables_congeladas"


# --- 5b. Niveles por columna original ------------------------------------------------------------------------------


def test_niveles_por_columna_original():
    from pcapp_nucleo.pc_config import ErrorConfiguracionPC, expandir_niveles

    variables = ["Edad", "Color_rojo", "Color_azul", "Nota", "Nota_faltante", "Y"]
    origenes = {"Color_rojo": "Color", "Color_azul": "Color", "Nota_faltante": "Nota"}
    e = expandir_niveles([["Edad", "Color"], ["Nota"]], variables, origenes, "Y", ["Edad", "Color", "Nota", "Otra", "Y"])
    assert e.niveles == [["Edad", "Color_rojo", "Color_azul"], ["Nota", "Nota_faltante"], ["Y"]]
    assert e.expansiones == {"Color": ["Color_rojo", "Color_azul"], "Nota": ["Nota", "Nota_faltante"]} and e.objetivo_agregado
    # Los niveles escritos con variables preparadas valen igual que antes.
    igual = expandir_niveles([["Edad", "Color_rojo", "Color_azul", "Nota"], ["Nota_faltante", "Y"]], variables, origenes, "Y")
    assert igual.niveles == [["Edad", "Color_rojo", "Color_azul", "Nota"], ["Nota_faltante", "Y"]] and not igual.expansiones
    assert expandir_niveles([["Otra", "Edad", "Color", "Nota"]], variables, origenes, "Y", ["Otra"]).excluidas == ["Otra"]
    with pytest.raises(ErrorConfiguracionPC, match="Nota"):
        expandir_niveles([["Edad", "Color"]], variables, origenes, "Y")
    with pytest.raises(ErrorConfiguracionPC, match="Inventada"):
        expandir_niveles([["Inventada"]], variables, origenes, "Y")
