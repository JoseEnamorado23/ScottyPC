"""Pruebas de la configuración de PC, el bootstrap, la agregación, la
caracterización y la exportación."""

import json
import threading
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.caracterizacion import (
    AMBIGUA,
    CAUSA_DIRECTA,
    CAUSA_INDIRECTA,
    CONSECUENCIA,
    SIN_CAMINO,
    caracterizar,
)
from pcapp_nucleo.exportacion import exportar, matriz_frecuencias, matriz_mascara
from pcapp_nucleo.pc_bootstrap import (
    AristaAgregada,
    GrafoAgregado,
    ResultadoBootstrap,
    agregar,
    ejecutar_bootstrap,
    frecuencia_par,
    matriz_spearman,
)
from pcapp_nucleo.pc_config import (
    ErrorConfiguracionPC,
    OrientacionManual,
    configuracion_desde_diccionario,
    configuracion_por_defecto,
    validar_configuracion,
)
from pcapp_nucleo.preparacion import DecisionesUsuario, preparar
from pcapp_nucleo.utilidades import a_diccionario_serializable

N = 2000


def preparados(dataframe, objetivo):
    return preparar(dataframe, objetivo, DecisionesUsuario(normalizar=False))


def cadena():
    rng = np.random.default_rng(1)
    a = rng.normal(size=N)
    b = a + rng.normal(size=N)
    c = b + rng.normal(size=N)
    return pd.DataFrame({"A": a, "B": b, "C": c})


def horquilla():
    rng = np.random.default_rng(2)
    b = rng.normal(size=N)
    return pd.DataFrame({"A": b + rng.normal(size=N), "B": b, "C": b + rng.normal(size=N)})


def colisionador():
    rng = np.random.default_rng(3)
    a, c = rng.normal(size=N), rng.normal(size=N)
    b = a + c + rng.normal(0, 0.7, N)
    return pd.DataFrame({"A": a, "B": b, "C": c, "D": b + rng.normal(size=N)})


def configuracion(datos, **cambios):
    base = configuracion_por_defecto(list(datos.train.columns), datos.objetivo)
    return replace(base, **{"corridas_bootstrap": 8, "procesos": 1, **cambios})


def aristas(grafo):
    return {(a.origen, a.destino, a.tipo) for a in grafo.aristas}


def esqueleto(grafo):
    return {frozenset((a.origen, a.destino)) for a in grafo.aristas}


def correr(datos, **cambios):
    conf = configuracion(datos, **cambios)
    resultado = ejecutar_bootstrap(datos, conf)
    return resultado, agregar(resultado, datos, conf)


# --- Configuración ------------------------------------------------------------------------------


def test_configuracion_por_defecto():
    conf = configuracion_por_defecto(["a", "b", "y"], "y", "chisq", 3)

    assert conf.niveles == [["a", "b"], ["y"]]
    assert (conf.prueba, conf.max_k, conf.alpha, conf.corridas_bootstrap) == ("chisq", 3, 0.05, 100)
    assert conf.procesos >= 1


@pytest.mark.parametrize(
    "cambios, mensaje",
    [
        ({"niveles": [["a", "b"], ["b", "y"]]}, "más de un nivel"),
        ({"niveles": [["a"], ["y"]]}, "faltan: b"),
        ({"niveles": [["a", "b", "x"], ["y"]]}, "no están en los datos"),
        ({"niveles": [["a", "b"]]}, "objetivo 'y' debe estar"),
        ({"modificables": ["y"]}, "distintas del objetivo"),
        ({"orientaciones_manuales": [OrientacionManual("y", "a")]}, "contradice los niveles"),
        ({"prueba": "gsq"}, "Prueba no válida"),
        ({"alpha": 1.5}, "alpha"),
        ({"umbral_frecuencia": 0}, "umbral_frecuencia"),
    ],
)
def test_configuracion_invalida(cambios, mensaje):
    conf = replace(configuracion_por_defecto(["a", "b", "y"], "y"), **cambios)

    with pytest.raises(ErrorConfiguracionPC, match=mensaje):
        validar_configuracion(conf, ["a", "b", "y"], "y")


def test_configuracion_ida_y_vuelta_json():
    conf = replace(
        configuracion_por_defecto(["a", "b", "y"], "y"),
        modificables=["a"], orientaciones_manuales=[OrientacionManual("a", "b", "conocimiento clínico")],
    )

    texto = json.dumps(a_diccionario_serializable(conf))

    assert configuracion_desde_diccionario(json.loads(texto)) == conf
    with pytest.raises(ErrorConfiguracionPC, match="campos desconocidos: umbral"):
        configuracion_desde_diccionario({"umbral": 0.5})


# --- DAG conocidos -------------------------------------------------------------------------------


def test_cadena_recupera_el_esqueleto():
    _, grafo = correr(preparados(cadena(), "C"))

    assert esqueleto(grafo) == {frozenset("AB"), frozenset("BC")}


def test_horquilla_recupera_el_esqueleto():
    _, grafo = correr(preparados(horquilla(), "C"))

    assert esqueleto(grafo) == {frozenset("AB"), frozenset("BC")}


def test_colisionador_se_orienta():
    resultado, grafo = correr(preparados(colisionador(), "D"))

    assert aristas(grafo) == {("A", "B", "dirigida"), ("C", "B", "dirigida"), ("B", "D", "dirigida")}
    assert all(a.frecuencia_total == 1.0 and a.signo == 1 for a in grafo.aristas)
    assert resultado.completo and resultado.corridas_validas == 8


def test_niveles_imponen_la_direccion_permitida():
    datos = preparados(colisionador(), "D")

    _, grafo = correr(datos, niveles=[["B"], ["A", "C"], ["D"]])

    assert ("B", "A", "dirigida") in aristas(grafo)
    assert ("B", "C", "dirigida") in aristas(grafo)
    assert not any(a.destino == "B" for a in grafo.aristas)


# --- Ejecución: paralelo, progreso, cancelación, puntos de control ------------------------------------


def test_paralelo_igual_a_secuencial():
    datos = preparados(colisionador(), "D")

    secuencial = ejecutar_bootstrap(datos, configuracion(datos, corridas_bootstrap=12, procesos=1))
    paralelo = ejecutar_bootstrap(
        datos, configuracion(datos, corridas_bootstrap=12, procesos=3, modo_ejecucion="paralelo")
    )

    assert paralelo.dirigidas == secuencial.dirigidas
    assert paralelo.sin_orientar == secuencial.sin_orientar
    assert paralelo.corridas_fallidas == secuencial.corridas_fallidas


def test_progreso_una_vez_por_corrida():
    datos = preparados(cadena(), "C")
    llamadas = []

    ejecutar_bootstrap(datos, configuracion(datos), progreso=lambda *args: llamadas.append(args))

    assert [c[:2] for c in llamadas] == [(k, 8) for k in range(1, 9)]
    assert all(c[2] >= 0 for c in llamadas)


@pytest.mark.parametrize("procesos", [1, 2])
def test_cancelacion_devuelve_resultado_parcial(procesos):
    datos = preparados(cadena(), "C")
    cancelar = threading.Event()

    def progreso(completadas, total, segundos):
        if completadas >= 4:
            cancelar.set()

    resultado = ejecutar_bootstrap(
        datos,
        configuracion(datos, corridas_bootstrap=60, procesos=procesos, modo_ejecucion="paralelo"),
        progreso,
        cancelar,
    )

    assert resultado.completo is False
    assert 4 <= resultado.corridas_completadas < 60
    assert resultado.corridas_validas == resultado.corridas_completadas
    assert "Resultado parcial" in agregar(resultado, datos, configuracion(datos)).advertencias[0]


def test_reanudar_desde_punto_de_control_da_el_mismo_resultado(tmp_path):
    datos = preparados(colisionador(), "D")
    conf = configuracion(datos, corridas_bootstrap=12, punto_control_cada=3)
    punto = tmp_path / "punto_control.json"
    cancelar = threading.Event()

    parcial = ejecutar_bootstrap(
        datos, conf, lambda k, *_: cancelar.set() if k >= 5 else None, cancelar, punto
    )
    guardado = json.loads(punto.read_text(encoding="utf-8"))
    reanudado = ejecutar_bootstrap(datos, conf, punto_control=punto, reanudar=True)
    completo = ejecutar_bootstrap(datos, conf)

    assert parcial.completo is False and guardado["corridas_completadas"] == [0, 1, 2, 3, 4]
    assert reanudado.completo is True
    assert reanudado.dirigidas == completo.dirigidas
    assert reanudado.sin_orientar == completo.sin_orientar
    assert not punto.exists()


def test_punto_de_control_de_otra_configuracion_se_rechaza(tmp_path):
    datos = preparados(cadena(), "C")
    punto = tmp_path / "punto_control.json"
    cancelar = threading.Event()
    ejecutar_bootstrap(datos, configuracion(datos), lambda k, *_: cancelar.set(), cancelar, punto)

    with pytest.raises(ErrorConfiguracionPC, match="no corresponde"):
        ejecutar_bootstrap(datos, configuracion(datos, alpha=0.01), punto_control=punto, reanudar=True)


def test_columna_constante_en_la_submuestra_se_quita_en_esa_corrida():
    """v0.7: una columna constante en la submuestra se deja fuera de esa corrida (antes se descartaba la corrida)."""
    dataframe = cadena()
    dataframe["rara"] = 0.0
    dataframe.loc[[5, 900], "rara"] = 1.0  # en muchas submuestras queda constante
    datos = preparados(dataframe, "C")

    resultado = ejecutar_bootstrap(datos, configuracion(datos, corridas_bootstrap=20))

    assert not resultado.corridas_fallidas
    assert resultado.corridas_validas == 20
    assert resultado.corridas_ajustadas
    assert all(a.columnas == ["rara"] and "constante" in a.motivo for a in resultado.corridas_ajustadas)
    i = resultado.variables.index("rara")
    assert all(resultado.dirigidas[i][j] + resultado.dirigidas[j][i] <= 20 - len(resultado.corridas_ajustadas)
               for j in range(len(resultado.variables)))
    assert any("se dejaron fuera" in a for a in agregar(resultado, datos, configuracion(datos)).advertencias)


def test_columna_colineal_se_quita_y_la_corrida_sigue_valida():
    from pcapp_nucleo.pc_bootstrap import columnas_colineales

    dataframe = cadena()
    dataframe["suma"] = dataframe["A"] + dataframe["B"]  # combinación lineal exacta: matriz singular
    datos = preparados(dataframe, "C")

    resultado = ejecutar_bootstrap(datos, configuracion(datos, corridas_bootstrap=6))

    assert resultado.corridas_validas == 6 and not resultado.corridas_fallidas
    assert resultado.corridas_ajustadas  # solo donde la matriz resultó singular (antes, corridas descartadas)
    assert all("colineal" in a.motivo and len(a.columnas) == 1 for a in resultado.corridas_ajustadas)
    matriz = datos.train[["A", "B", "suma", "C"]].to_numpy(dtype=float)
    assert columnas_colineales(matriz, ["A", "B", "suma", "C"], "C") and "C" not in columnas_colineales(
        matriz, ["A", "B", "suma", "C"], "C")


def test_objetivo_constante_descarta_la_corrida():
    from pcapp_nucleo.pc_bootstrap import ejecutar_corrida

    variables = ["A", "B", "Y"]
    matriz = np.column_stack([np.arange(50.0), np.arange(50.0) % 7, np.zeros(50)])
    datos = preparados(cadena(), "C")
    r = ejecutar_corrida(matriz, variables, [], configuracion(datos), 0, (), "Y")
    assert r.fallo is not None and "objetivo" in r.fallo


def test_faltantes_requieren_mv_fisherz():
    dataframe = cadena()
    dataframe.loc[::7, "A"] = np.nan
    datos = preparados(dataframe, "C")

    with pytest.raises(ErrorConfiguracionPC, match="no admite faltantes"):
        ejecutar_bootstrap(datos, configuracion(datos))
    _, grafo = correr(datos, prueba="mv_fisherz")
    assert esqueleto(grafo) == {frozenset("AB"), frozenset("BC")}


def test_chisq_guarda_limites_de_discretizacion():
    datos = preparados(colisionador(), "D")

    resultado, grafo = correr(datos, prueba="chisq", corridas_bootstrap=3)

    assert set(resultado.limites_discretizacion) == {"A", "B", "C", "D"}
    assert all(len(v) == 4 for v in resultado.limites_discretizacion.values())
    assert frozenset("AB") in esqueleto(grafo)


# --- Modo de ejecución ------------------------------------------------------------------------------


def test_adaptativo_con_corridas_rapidas_queda_en_secuencial():
    datos = preparados(cadena(), "C")

    resultado = ejecutar_bootstrap(datos, configuracion(datos, procesos=4, modo_ejecucion="adaptativo"))

    ejecucion = resultado.ejecucion
    assert (ejecucion.modo_solicitado, ejecucion.modo_usado, ejecucion.procesos) == ("adaptativo", "secuencial", 1)
    assert ejecucion.segundos_primera_corrida is not None
    assert ejecucion.segundos_estimados_restantes < 30
    assert "no compensaba" in ejecucion.motivo


def test_adaptativo_sobre_el_umbral_usa_procesos_con_el_mismo_resultado():
    datos = preparados(colisionador(), "D")
    llamadas = []

    adaptativo = ejecutar_bootstrap(
        datos,
        configuracion(datos, corridas_bootstrap=10, procesos=2, umbral_paralelo_s=0.0),
        progreso=lambda *args: llamadas.append(args),
    )
    secuencial = ejecutar_bootstrap(datos, configuracion(datos, corridas_bootstrap=10))

    assert adaptativo.ejecucion.modo_usado == "paralelo" and adaptativo.ejecucion.procesos == 2
    assert "umbral de 0 s" in adaptativo.ejecucion.motivo
    assert adaptativo.ejecucion.segundos_segunda_corrida is not None
    assert adaptativo.dirigidas == secuencial.dirigidas
    assert adaptativo.sin_orientar == secuencial.sin_orientar
    assert len(llamadas) == 10


@pytest.mark.parametrize(
    "cambios, usado, motivo",
    [
        ({"modo_ejecucion": "secuencial", "procesos": 4}, "secuencial", "secuencial forzado"),
        ({"modo_ejecucion": "paralelo", "procesos": 2}, "paralelo", "paralelo forzado"),
        ({"modo_ejecucion": "paralelo", "procesos": 1}, "secuencial", "un solo proceso"),
    ],
)
def test_modos_forzados(cambios, usado, motivo):
    datos = preparados(cadena(), "C")

    resultado = ejecutar_bootstrap(datos, configuracion(datos, **cambios))

    assert resultado.ejecucion.modo_usado == usado
    assert motivo in resultado.ejecucion.motivo
    assert resultado.ejecucion.segundos_primera_corrida is None


def test_modo_de_ejecucion_invalido():
    conf = replace(configuracion_por_defecto(["a", "y"], "y"), modo_ejecucion="rapido")

    with pytest.raises(ErrorConfiguracionPC, match="Modo de ejecución no válido"):
        validar_configuracion(conf, ["a", "y"], "y")


def test_modo_no_cambia_la_firma_del_punto_de_control(tmp_path):
    datos = preparados(colisionador(), "D")
    punto = tmp_path / "punto_control.json"
    cancelar = threading.Event()
    conf = configuracion(datos, corridas_bootstrap=6, modo_ejecucion="secuencial")
    ejecutar_bootstrap(datos, conf, lambda k, *_: cancelar.set() if k >= 2 else None, cancelar, punto)

    reanudado = ejecutar_bootstrap(
        datos, replace(conf, modo_ejecucion="adaptativo", procesos=3), punto_control=punto, reanudar=True
    )

    assert reanudado.completo
    assert reanudado.dirigidas == ejecutar_bootstrap(datos, conf).dirigidas


# --- Agregación a partir de cuentas construidas a mano --------------------------------------------


def resultado_a_mano(dirigidas, sin_orientar, validas=10, variables=("X", "Y", "Z", "W"), objetivo="Y"):
    return ResultadoBootstrap(
        variables=list(variables), objetivo=objetivo, corridas_totales=validas,
        corridas_completadas=validas, corridas_validas=validas, corridas_fallidas=[],
        completo=True, dirigidas=dirigidas, sin_orientar=sin_orientar, bidireccionales=0, tiempo_s=1.0,
    )


@pytest.fixture
def datos_xyzw():
    rng = np.random.default_rng(4)
    x = rng.normal(size=300)
    dataframe = pd.DataFrame({"X": x, "Y": x + rng.normal(size=300), "Z": -x + rng.normal(size=300),
                              "W": rng.normal(size=300)})
    return preparados(dataframe, "Y")


def test_agregacion_umbral_orientacion_y_manuales(datos_xyzw):
    #            X  Y  Z  W
    dirigidas = [[0, 7, 0, 0],   # X→Y 7
                 [2, 0, 0, 0],   # Y→X 2
                 [0, 0, 0, 0],
                 [0, 3, 0, 0]]   # W→Y 3 (bajo el umbral)
    sin_orientar = [[0, 1, 7, 0], [1, 0, 0, 0], [7, 0, 0, 0], [0, 0, 0, 0]]
    conf = replace(
        configuracion(datos_xyzw),
        niveles=[["X", "Z", "W"], ["Y"]],
        orientaciones_manuales=[OrientacionManual("Z", "X", "Z precede a X"), OrientacionManual("X", "Y")],
    )

    grafo = agregar(resultado_a_mano(dirigidas, sin_orientar), datos_xyzw, conf)
    por_par = {frozenset((a.origen, a.destino)): a for a in grafo.aristas}

    xy = por_par[frozenset("XY")]
    assert (xy.origen, xy.destino, xy.tipo) == ("X", "Y", "dirigida")
    assert (xy.frecuencia_total, xy.frecuencia_origen_destino, xy.frecuencia_destino_origen,
            xy.frecuencia_sin_orientar) == (1.0, 0.7, 0.2, 0.1)
    assert xy.signo == 1
    xz = por_par[frozenset("XZ")]
    assert (xz.origen, xz.destino, xz.tipo, xz.justificacion) == ("Z", "X", "manual", "Z precede a X")
    assert xz.signo == -1
    assert frozenset("WY") not in por_par
    assert any("PC ya orientó" in a for a in grafo.advertencias)


def test_empate_queda_sin_orientar(datos_xyzw):
    dirigidas = [[0, 4, 0, 0], [4, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    sin_orientar = [[0] * 4 for _ in range(4)]

    grafo = agregar(resultado_a_mano(dirigidas, sin_orientar), datos_xyzw, configuracion(datos_xyzw))

    assert [(a.tipo, a.frecuencia_total) for a in grafo.aristas] == [("sin_orientar", 0.8)]


def test_ciclos_se_reportan(datos_xyzw):
    dirigidas = [[0, 9, 0, 0], [0, 0, 9, 0], [9, 0, 0, 0], [0, 0, 0, 0]]  # X→Y→Z→X
    sin_orientar = [[0] * 4 for _ in range(4)]

    grafo = agregar(resultado_a_mano(dirigidas, sin_orientar), datos_xyzw, configuracion(datos_xyzw))

    assert len(grafo.ciclos) == 1 and set(grafo.ciclos[0]) == {"X", "Y", "Z"}
    assert any("ciclo" in a for a in grafo.advertencias)


def test_frecuencia_par():
    resultado = resultado_a_mano([[0, 3, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]],
                                 [[0, 1, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]])

    assert frecuencia_par(resultado, "X", "Y") == 0.5
    assert frecuencia_par(resultado, "Z", "W") == 0.0


# --- Caracterización sobre un grafo construido a mano ------------------------------------------------


def arista(origen, destino, tipo="dirigida"):
    return AristaAgregada(origen, destino, tipo, 0.9, 0.9, 0.0, 0.0, 0.5, 1)


VARIABLES = ["Y", "D", "M", "I", "C", "A", "B", "S", "F"]


def grafo_a_mano():
    return GrafoAgregado(
        variables=VARIABLES, objetivo="Y", umbral_frecuencia=0.6, corridas_validas=10,
        aristas=[
            arista("D", "Y"),                     # causa directa
            arista("M", "Y"), arista("I", "M"),   # I causa indirecta a través de M
            arista("Y", "C"),                     # consecuencia
            arista("A", "Y", "sin_orientar"),     # ambigua
            arista("B", "A", "sin_orientar"),     # ambigua a través de A
            arista("F", "C"),                     # F → C ← Y: sin camino
        ],
        ciclos=[],
    )


def resultado_para_caracterizar():
    n = len(VARIABLES)
    dirigidas = [[0] * n for _ in range(n)]
    dirigidas[VARIABLES.index("S")][0] = 4  # S–Y en el 40 %, bajo el umbral
    dirigidas[VARIABLES.index("D")][0] = 9
    return resultado_a_mano(dirigidas, [[0] * n for _ in range(n)], variables=tuple(VARIABLES))


def test_caracterizacion_de_cada_categoria():
    caracterizacion = caracterizar(grafo_a_mano(), resultado_para_caracterizar(), ["D", "I", "C"], [["M", "I"]])
    por_variable = {v.variable: v for v in caracterizacion.variables}

    assert {v: c.categoria for v, c in por_variable.items()} == {
        "D": CAUSA_DIRECTA, "M": CAUSA_DIRECTA, "I": CAUSA_INDIRECTA, "C": CONSECUENCIA,
        "A": AMBIGUA, "B": AMBIGUA, "S": SIN_CAMINO, "F": SIN_CAMINO,
    }
    assert por_variable["I"].a_traves_de == ["M"]
    assert por_variable["S"].frecuencia_con_objetivo == 0.4
    assert por_variable["D"].frecuencia_con_objetivo == 0.9
    assert por_variable["I"].grupo_redundante == ["M", "I"]
    assert caracterizacion.candidatas_prescriptivas == ["D", "I"]
    assert caracterizacion.mensaje == "Candidatas prescriptivas: D, I."


def test_caracterizacion_sin_modificables_o_sin_candidatas():
    resultado = resultado_para_caracterizar()

    sin_marcar = caracterizar(grafo_a_mano(), resultado, [])
    sin_candidatas = caracterizar(grafo_a_mano(), resultado, ["C", "S"])

    assert "márquelas" in sin_marcar.mensaje
    assert sin_candidatas.candidatas_prescriptivas == []
    assert "con estos datos no hay variables prescriptivas" in sin_candidatas.mensaje.lower()


def test_camino_indirecto_largo_indica_las_intermedias():
    grafo = GrafoAgregado(
        variables=["Y", "P", "Q", "R"], objetivo="Y", umbral_frecuencia=0.6, corridas_validas=10,
        aristas=[arista("P", "Q"), arista("Q", "R"), arista("R", "Y")], ciclos=[],
    )
    resultado = resultado_a_mano([[0] * 4 for _ in range(4)], [[0] * 4 for _ in range(4)],
                                 variables=("Y", "P", "Q", "R"))

    [p] = [v for v in caracterizar(grafo, resultado, []).variables if v.variable == "P"]

    assert (p.categoria, p.a_traves_de) == (CAUSA_INDIRECTA, ["Q", "R"])


# --- Exportación -------------------------------------------------------------------------------------


def test_exportacion(tmp_path):
    datos = preparados(colisionador(), "D")
    conf = replace(configuracion(datos), modificables=["A"])
    resultado = ejecutar_bootstrap(datos, conf)
    spearman = matriz_spearman(datos.train, resultado.variables)
    grafo = agregar(resultado, datos, conf, spearman)
    caracterizacion = caracterizar(grafo, resultado, conf.modificables)

    rutas = exportar(tmp_path, conf, datos.receta, resultado, grafo, caracterizacion, spearman)

    mascara = pd.read_csv(rutas["mascara.csv"], index_col=0)
    assert list(mascara.index) == list(mascara.columns) == ["A", "B", "C", "D"]
    assert mascara.loc["A", "B"] == 1 and mascara.loc["B", "A"] == 0
    assert mascara.to_numpy().sum() == 3
    frecuencias = pd.read_csv(rutas["matriz_frecuencias.csv"], index_col=0)
    assert frecuencias.loc["A", "B"] == 1.0 and frecuencias.loc["B", "A"] == 0.0
    tabla = pd.read_csv(rutas["aristas.csv"])
    assert list(tabla.columns[:4]) == ["origen", "destino", "tipo", "frecuencia_total"]
    contenido = json.loads(rutas["resultado.json"].read_text(encoding="utf-8"))
    assert contenido["corridas"]["validas"] == 8
    assert contenido["ejecucion"]["modo_usado"] == "secuencial"
    assert contenido["caracterizacion"]["candidatas_prescriptivas"] == ["A"]
    assert contenido["receta"]["sha256"] == datos.receta.origen.sha256
    assert contenido["cuentas"]["dirigidas"] == resultado.dirigidas
    assert contenido["agregacion"] == {"umbral_frecuencia": conf.umbral_frecuencia, "orientaciones_manuales": []}
    assert len(contenido["spearman"]) == 4 and contenido["spearman"][0][0] is None
    assert rutas["grafo.png"].stat().st_size > 10_000


def test_mascara_sin_orientar_marca_ambas_direcciones():
    grafo = GrafoAgregado(["a", "b", "c"], "c", 0.6, 10,
                          [arista("a", "b", "sin_orientar"), arista("b", "c")], [])

    mascara = matriz_mascara(grafo)

    assert mascara.loc["a", "b"] == mascara.loc["b", "a"] == 1
    assert mascara.loc["b", "c"] == 1 and mascara.loc["c", "b"] == 0


def test_matriz_frecuencias_suma_dirigida_y_sin_orientar():
    resultado = resultado_a_mano([[0, 6, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]],
                                 [[0, 2, 0, 0], [2, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]])

    matriz = matriz_frecuencias(resultado)

    assert matriz.loc["X", "Y"] == 0.8 and matriz.loc["Y", "X"] == 0.3


def test_grafo_con_muchas_variables_y_un_solo_nivel(tmp_path):
    from pcapp_nucleo.exportacion import dibujar_grafo

    variables = [f"variable_con_nombre_largo_{i}" for i in range(25)] + ["y"]
    aristas_grafo = [arista(variables[i], variables[i + 1]) for i in range(24)] + [arista(variables[3], "y")]
    grafo = GrafoAgregado(variables, "y", 0.6, 10, aristas_grafo, [])
    resultado = resultado_a_mano([[0] * 26 for _ in range(26)], [[0] * 26 for _ in range(26)],
                                 variables=tuple(variables), objetivo="y")
    caracterizacion = caracterizar(grafo, resultado, [])

    figura = dibujar_grafo(grafo, caracterizacion, [variables])
    figura.savefig(tmp_path / "g.png")

    assert (tmp_path / "g.png").stat().st_size > 10_000


def test_etiquetas_se_parten_en_limites_naturales():
    from pcapp_nucleo.exportacion import partir_etiqueta

    assert partir_etiqueta("DiabetesPedigreeFunction") == "DiabetesPedigree\nFunction"
    assert partir_etiqueta("total sulfur dioxide") == "total sulfur\ndioxide"
    assert all(len(l) <= 18 for l in partir_etiqueta("abnormal_short_term_variability_x").split("\n"))
    assert partir_etiqueta("Age") == "Age"


def test_adaptativo_descuenta_el_calentamiento_de_la_primera_corrida():
    import time

    from pcapp_nucleo.pc_bootstrap import _decidir_y_ejecutar

    ejecutadas, en_paralelo = [], []

    def secuencial(corridas):
        for corrida in corridas:
            time.sleep(0.2 if corrida == 0 else 0.01)  # la primera paga el arranque
            ejecutadas.append(corrida)

    conf = replace(configuracion_por_defecto(["a", "y"], "y"), procesos=4, umbral_paralelo_s=1.0)

    ejecucion = _decidir_y_ejecutar(conf, list(range(10)), secuencial, en_paralelo.extend, lambda: False)

    assert ejecucion.modo_usado == "secuencial"
    assert ejecucion.segundos_primera_corrida >= 0.2
    assert ejecucion.segundos_segunda_corrida < 0.1
    assert ejecutadas == list(range(10)) and en_paralelo == []


# --- Progreso detallado y grupo de procesos externo -------------------------------------------------


def test_progreso_detallado_incluye_fallidas_y_el_progreso_simple_no_cambia():
    from unittest import mock

    from pcapp_nucleo import pc_bootstrap

    datos = preparados(cadena(), "C")
    original = pc_bootstrap.ejecutar_corrida

    def falla_las_pares(*args, **kwargs):
        r = original(*args, **kwargs)
        return replace(r, dirigidas=None, sin_orientar=None, bidireccionales=0, fallo="falla simulada") if r.corrida % 2 == 0 else r
    simples, detallados = [], []

    with mock.patch.object(pc_bootstrap, "ejecutar_corrida", falla_las_pares):
        resultado = ejecutar_bootstrap(
            datos, configuracion(datos, corridas_bootstrap=12, modo_ejecucion="secuencial"),
            progreso=lambda *args: simples.append(args), progreso_detallado=detallados.append,
        )

    assert [s[:2] for s in simples] == [(k, 12) for k in range(1, 13)]
    assert [d.completadas for d in detallados] == list(range(1, 13))
    assert detallados[-1].fallidas == len(resultado.corridas_fallidas) > 0
    assert all(d.completadas_al_inicio == 0 for d in detallados)


def test_grupo_externo_reutilizable_con_el_mismo_resultado():
    from pcapp_nucleo.pc_bootstrap import crear_grupo_procesos

    datos = preparados(colisionador(), "D")
    conf = configuracion(datos, corridas_bootstrap=10, procesos=2, modo_ejecucion="paralelo")
    secuencial = ejecutar_bootstrap(datos, configuracion(datos, corridas_bootstrap=10))
    grupo = crear_grupo_procesos(2)
    try:
        primero = ejecutar_bootstrap(datos, conf, ejecutor=grupo)
        segundo = ejecutar_bootstrap(datos, conf, ejecutor=grupo)
        cancelar = threading.Event()
        parcial = ejecutar_bootstrap(
            datos, replace(conf, corridas_bootstrap=40), cancelacion=cancelar, ejecutor=grupo,
            progreso=lambda k, *_: cancelar.set() if k >= 3 else None,
        )
        despues = ejecutar_bootstrap(datos, conf, ejecutor=grupo)  # el grupo sigue sirviendo
    finally:
        grupo.shutdown(wait=True, cancel_futures=True)

    for resultado in (primero, segundo, despues):
        assert resultado.dirigidas == secuencial.dirigidas
        assert resultado.sin_orientar == secuencial.sin_orientar
        assert resultado.ejecucion.modo_usado == "paralelo"
    assert parcial.completo is False and parcial.corridas_completadas < 40
