"""Conocimiento previo (v0.7, fase 3): reglas automáticas, aplicación en cada corrida y en la agregación."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from pcapp_nucleo.conocimiento import (
    AristaConocida, ConocimientoPrevio, ErrorConocimiento, conocimiento_desde_diccionario, derivar,
)
from pcapp_nucleo.pc_bootstrap import agregar, ejecutar_bootstrap
from pcapp_nucleo.pc_config import ErrorConfiguracionPC, configuracion_por_defecto
from pcapp_nucleo.preparacion import Codificacion, DecisionesUsuario, decisiones_desde_diccionario, preparar
from pcapp_nucleo.reagregacion import reagregar
from pcapp_nucleo.utilidades import a_diccionario_serializable

N = 1500


def _datos():
    """sexo y edad son exógenas; trabajo ← edad; estudio ← sexo, trabajo; Y ← estudio. ``ruido`` es independiente."""
    rng = np.random.default_rng(11)
    sexo = rng.integers(0, 2, N).astype(float)
    edad = rng.normal(20, 2, N)
    trabajo = 0.8 * (edad - 20) / 2 + rng.normal(size=N)
    estudio = 0.7 * sexo - 0.7 * trabajo + rng.normal(size=N)
    ruido = rng.normal(size=N)
    y = (estudio + rng.normal(size=N) > 0).astype(int)
    return pd.DataFrame({"sexo": sexo, "edad": edad, "trabajo": trabajo, "estudio": estudio, "ruido": ruido, "Y": y})


def _preparados(conocimiento=None, datos=None):
    return preparar(datos if datos is not None else _datos(), "Y",
                    DecisionesUsuario(normalizar=False, conocimiento_previo=conocimiento))


def _correr(preparados, **cambios):
    conf = replace(configuracion_por_defecto(list(preparados.train.columns), "Y"),
                   **{"corridas_bootstrap": 10, "procesos": 1, **cambios})
    resultado = ejecutar_bootstrap(preparados, conf)
    return resultado, agregar(resultado, preparados, conf), conf


# --- Derivación ---------------------------------------------------------------------------------------------


def test_reglas_automaticas_objetivo_e_inmutables():
    variables = ["sexo", "edad", "trabajo", "Y"]
    efectivo = derivar(ConocimientoPrevio(inmutables=["sexo", "edad"]), variables, {}, "Y")
    prohibidas = {tuple(p) for p in efectivo.prohibidas}
    assert {("Y", v) for v in ("sexo", "edad", "trabajo")} <= prohibidas
    # Ninguna variable no inmutable causa a un inmutable; entre dos inmutables la arista se permite (en los dos
    # sentidos: la orientan PC y por_ajuste como cualquier otra).
    assert {(v, "sexo") for v in ("trabajo", "Y")} <= prohibidas
    assert {(v, "edad") for v in ("trabajo", "Y")} <= prohibidas
    assert ("sexo", "edad") not in prohibidas and ("edad", "sexo") not in prohibidas
    assert ("sexo", "trabajo") not in prohibidas
    reglas = {(r.regla, r.sujeto) for r in efectivo.reglas}
    assert reglas == {("objetivo", "Y"), ("inmutable", "sexo"), ("inmutable", "edad")}
    assert all("Y" in r.motivo or "inmutable" in r.motivo for r in efectivo.reglas)


def test_one_hot_se_traduce_a_todas_sus_columnas():
    variables = ["sede=B", "sede=C", "nota", "Y"]
    origenes = {"sede=B": "sede", "sede=C": "sede"}
    efectivo = derivar(ConocimientoPrevio(inmutables=["sede"], prohibidas=[AristaConocida("nota", "Y")]),
                       variables, origenes, "Y")
    prohibidas = {tuple(p) for p in efectivo.prohibidas}
    assert {("nota", "sede=B"), ("nota", "sede=C"), ("nota", "Y")} <= prohibidas
    assert ("sede=B", "sede=C") not in prohibidas  # las dos columnas del inmutable son inmutables


@pytest.mark.parametrize("conocimiento, mensaje", [
    (ConocimientoPrevio(inmutables=["sexo"], obligatorias=[AristaConocida("edad", "sexo")]), "inmutable"),
    (ConocimientoPrevio(obligatorias=[AristaConocida("Y", "edad")]), "objetivo"),
    (ConocimientoPrevio(prohibidas=[AristaConocida("edad", "trabajo")], obligatorias=[AristaConocida("edad", "trabajo")]),
     "Prohibida por conocimiento previo"),
    (ConocimientoPrevio(obligatorias=[AristaConocida("edad", "trabajo"), AristaConocida("trabajo", "edad")]),
     "se contradicen"),
    (ConocimientoPrevio(inmutables=["no_existe"]), "no existen"),
    (ConocimientoPrevio(inmutables=["Y"]), "no puede ser inmutable"),
])
def test_contradicciones_dan_un_error_claro(conocimiento, mensaje):
    with pytest.raises(ErrorConocimiento, match=mensaje):
        derivar(conocimiento, ["sexo", "edad", "trabajo", "Y"], {}, "Y")


def test_obligatoria_contra_los_niveles_y_sobre_one_hot():
    with pytest.raises(ErrorConocimiento, match="niveles"):
        derivar(ConocimientoPrevio(obligatorias=[AristaConocida("trabajo", "edad")]), ["edad", "trabajo", "Y"], {}, "Y",
                prohibidas_por_niveles=[("trabajo", "edad")])
    with pytest.raises(ErrorConocimiento, match="2 variables en PC"):
        derivar(ConocimientoPrevio(obligatorias=[AristaConocida("sede", "Y")]), ["sede=B", "sede=C", "Y"],
                {"sede=B": "sede", "sede=C": "sede"}, "Y")


def test_desde_diccionario_y_en_las_decisiones():
    datos = {"inmutables": ["sexo"], "prohibidas": [["ruido", "Y"]],
             "obligatorias": [{"origen": "edad", "destino": "trabajo", "justificacion": "la edad no cambia"}]}
    conocimiento = conocimiento_desde_diccionario(datos)
    assert conocimiento.obligatorias[0].justificacion == "la edad no cambia"
    with pytest.raises(ErrorConocimiento, match="pc.niveles"):
        conocimiento_desde_diccionario({"niveles": [["a"], ["b"]]})
    # Ida y vuelta en las decisiones; unas decisiones guardadas antes (sin la clave) cargan igual.
    decisiones = DecisionesUsuario(conocimiento_previo=conocimiento)
    assert decisiones_desde_diccionario(a_diccionario_serializable(decisiones)) == decisiones
    viejas = a_diccionario_serializable(DecisionesUsuario())
    assert "conocimiento_previo" not in viejas  # sin conocimiento, el JSON es el de antes
    assert decisiones_desde_diccionario(viejas).conocimiento_previo is None


# --- En cada corrida y al agregar -------------------------------------------------------------------------------


def test_ninguna_arista_final_viola_el_conocimiento():
    preparados = _preparados(ConocimientoPrevio(inmutables=["sexo", "edad"], prohibidas=[AristaConocida("trabajo", "Y")]))
    resultado, grafo, _ = _correr(preparados)
    assert resultado.conocimiento is not None
    for a in grafo.aristas:
        assert a.destino not in ("sexo", "edad"), a
        assert a.origen != "Y", a
        assert (a.origen, a.destino) != ("trabajo", "Y"), a
        assert a.tipo != "sin_orientar" or not ({a.origen, a.destino} & {"sexo", "edad", "Y"}), a
    pares = {frozenset((a.origen, a.destino)) for a in grafo.aristas}
    assert frozenset(("sexo", "edad")) not in pares  # dos inmutables: sin arista
    assert frozenset(("edad", "trabajo")) in pares and frozenset(("estudio", "Y")) in pares


def test_el_conocimiento_por_conjuntos_da_lo_mismo_que_el_de_causal_learn():
    """``_con_conocimiento`` (búsqueda en conjuntos) da el mismo grafo que el ``BackgroundKnowledge`` original."""
    from causallearn.graph.GraphNode import GraphNode
    from causallearn.search.ConstraintBased.PC import pc
    from causallearn.utils.PCUtils.BackgroundKnowledge import BackgroundKnowledge

    from pcapp_nucleo.pc_bootstrap import _con_conocimiento, matriz_para_pc

    preparados = _preparados()
    conf = replace(configuracion_por_defecto(list(preparados.train.columns), "Y"), procesos=1)
    matriz, variables, _ = matriz_para_pc(preparados, conf)
    prohibidos = [("Y", v) for v in variables if v != "Y"] + [(v, "sexo") for v in variables if v != "sexo"]
    obligatorias = [("trabajo", "estudio")]
    original = BackgroundKnowledge()
    for a, b in prohibidos:
        original.add_forbidden_by_node(GraphNode(a), GraphNode(b))
    for a, b in obligatorias:
        original.add_required_by_node(GraphNode(a), GraphNode(b))
    grafos = [
        np.asarray(pc(matriz, 0.05, "fisherz", stable=True, background_knowledge=c, show_progress=False,
                      node_names=variables).G.graph)
        for c in (original, _con_conocimiento(prohibidos, obligatorias))
    ]
    assert (grafos[0] == grafos[1]).all()


def test_sin_conocimiento_declarado_solo_queda_la_regla_del_objetivo():
    resultado, _, _ = _correr(_preparados())
    assert [r["regla"] for r in resultado.conocimiento["reglas"]] == ["objetivo"]


def test_obligatoria_queda_aunque_pc_no_la_encuentre():
    preparados = _preparados(ConocimientoPrevio(obligatorias=[AristaConocida("ruido", "estudio", "lo dice el experto")]))
    resultado, grafo, conf = _correr(preparados)
    arista = next(a for a in grafo.aristas if {a.origen, a.destino} == {"ruido", "estudio"})
    assert (arista.origen, arista.destino, arista.tipo) == ("ruido", "estudio", "manual")
    assert "obligatoria" in arista.justificacion and "menos que el umbral" in arista.justificacion
    # La reagregación (otro umbral) la mantiene.
    from pcapp_nucleo.exportacion import resultado_a_diccionario
    from pcapp_nucleo.caracterizacion import caracterizar
    from pcapp_nucleo.pc_bootstrap import matriz_spearman

    spearman = matriz_spearman(preparados.train, resultado.variables)
    contenido = resultado_a_diccionario(conf, preparados.receta, resultado, grafo,
                                        caracterizar(grafo, resultado, []), spearman)
    contenido["spearman"] = spearman
    otra = reagregar(contenido, 0.9, [])
    assert any({a.origen, a.destino} == {"ruido", "estudio"} and a.tipo == "manual" for a in otra.grafo.aristas)


def test_conocimiento_contradictorio_falla_antes_del_bootstrap():
    preparados = _preparados(ConocimientoPrevio(inmutables=["edad"], obligatorias=[AristaConocida("trabajo", "edad")]))
    with pytest.raises(ErrorConfiguracionPC, match="contradice"):
        _correr(preparados)


def test_inmutable_con_one_hot():
    datos = _datos()
    datos["sede"] = np.where(datos["sexo"] > 0, "Norte", np.where(datos["ruido"] > 0, "Sur", "Este"))
    preparados = preparar(datos, "Y", DecisionesUsuario(
        normalizar=False, codificaciones={"sede": Codificacion("one_hot")},
        conocimiento_previo=ConocimientoPrevio(inmutables=["sede"])))
    _, grafo, _ = _correr(preparados)
    assert not [a for a in grafo.aristas if a.destino.startswith("sede=") and not a.origen.startswith("sede=")]


# --- Ciclos de la orientación por mayoría (v0.7) -----------------------------------------------------------------


def test_un_ciclo_de_la_mayoria_deja_sin_orientar_su_flecha_mas_debil():
    from pcapp_nucleo.pc_bootstrap import AristaAgregada, _romper_ciclos

    def arista(o, d, a_favor, en_contra, tipo="dirigida"):
        return AristaAgregada(o, d, tipo, 1.0, a_favor, en_contra, 1 - a_favor - en_contra, 0.3, 1)

    aristas = {frozenset(p[:2]): arista(*p) for p in [
        ("a", "b", 0.9, 0.0), ("b", "c", 0.55, 0.30), ("c", "a", 0.7, 0.1), ("c", "d", 0.8, 0.0),
    ]}
    aristas[frozenset(("d", "e"))] = arista("d", "e", 0.6, 0.0, tipo="manual")
    avisos: list[str] = []

    _romper_ciclos(aristas, ["a", "b", "c", "d", "e"], avisos)

    rota = aristas[frozenset(("b", "c"))]
    assert rota.tipo == "sin_orientar" and "ciclo" in rota.justificacion and "55 %" in rota.justificacion
    assert [a.tipo for k, a in aristas.items() if k != frozenset(("b", "c"))] == ["dirigida"] * 3 + ["manual"]
    assert len(avisos) == 1
    # Sin ciclos no cambia nada.
    antes = dict(aristas)
    _romper_ciclos(aristas, ["a", "b", "c", "d", "e"], avisos)
    assert aristas == antes and len(avisos) == 1


def test_entre_inmutables_hay_aristas_y_por_ajuste_no_advierte():
    """Regla v0.7: dos inmutables correlacionados (educación de la madre y del padre) conservan su arista; nada que no
    sea inmutable puede causarlos, y orientar la arista entre ellos por ajuste no es advertencia."""
    from pcapp_nucleo.orientacion_ajuste import orientar_por_ajuste
    from pcapp_nucleo.pc_config import configuracion_por_defecto
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    rng = np.random.default_rng(3)
    n = 3000
    madre = rng.normal(size=n)
    padre = 0.8 * madre + rng.normal(size=n)
    trabajo = rng.normal(size=n)
    y = 0.6 * padre + 0.6 * trabajo + rng.normal(size=n)
    datos = pd.DataFrame({"madre": madre, "padre": padre, "trabajo": trabajo, "Y": y})
    variables = list(datos.columns)

    efectivo = derivar(ConocimientoPrevio(inmutables=["madre", "padre"]), variables, {}, "Y")
    prohibidas = {tuple(p) for p in efectivo.prohibidas}
    assert ("madre", "padre") not in prohibidas and ("padre", "madre") not in prohibidas
    assert {("trabajo", "madre"), ("trabajo", "padre"), ("Y", "madre"), ("Y", "padre")} <= prohibidas

    # madre — padre sin orientar en el subgrafo del objetivo: empate de BIC (Markov-equivalentes), que fuera de dos
    # inmutables sería advertencia; aquí no lo es.
    contenido = {
        "variables": variables, "configuracion": a_diccionario_serializable(configuracion_por_defecto(variables, "Y")),
        "conocimiento": efectivo.a_diccionario(),
        "aristas": [
            {"origen": "madre", "destino": "padre", "tipo": "sin_orientar", "frecuencia_origen_destino": 0.4,
             "frecuencia_destino_origen": 0.4},
            {"origen": "padre", "destino": "Y", "tipo": "dirigida", "frecuencia_origen_destino": 1.0,
             "frecuencia_destino_origen": 0.0},
            {"origen": "trabajo", "destino": "Y", "tipo": "dirigida", "frecuencia_origen_destino": 1.0,
             "frecuencia_destino_origen": 0.0},
        ],
    }
    (o,) = orientar_por_ajuste(contenido, datos, "Y", modificables=["trabajo"])
    assert o.entre_inmutables and o.empate and not o.advertencia


# --- Categorías de una misma columna (regla automática, v0.7) ------------------------------------------------------


def test_las_indicadoras_de_una_misma_nominal_no_tienen_aristas_entre_si():
    variables = ["sede=B", "sede=C", "sede=D", "jornada=N", "nota", "Y"]
    categorias = {"sede": ["sede=B", "sede=C", "sede=D"], "jornada": ["jornada=N"]}
    efectivo = derivar(None, variables, {v: v.split("=")[0] for v in variables}, "Y", categorias=categorias)
    prohibidas = {tuple(p) for p in efectivo.prohibidas}
    assert {(a, b) for a in categorias["sede"] for b in categorias["sede"] if a != b} <= prohibidas
    assert ("sede=B", "nota") not in prohibidas and ("nota", "sede=B") not in prohibidas
    # Una sola regla por nominal (no una por par); jornada tiene una sola indicadora: sin regla.
    reglas = [r for r in efectivo.reglas if r.regla == "categorias"]
    assert [r.sujeto for r in reglas] == ["sede"] and len(reglas[0].aristas) == 6
    assert "son excluyentes; su dependencia no es causal" in reglas[0].motivo


def test_las_indicadoras_quedan_sin_aristas_en_el_bootstrap_aun_sin_conocimiento():
    datos = _datos()
    datos["sede"] = np.where(datos["sexo"] > 0, "Norte", np.where(datos["ruido"] > 0, "Sur", "Este"))
    preparados = preparar(datos, "Y", DecisionesUsuario(normalizar=False, codificaciones={"sede": Codificacion("one_hot")}))
    _, grafo, _ = _correr(preparados)
    assert not [a for a in grafo.aristas if a.origen.startswith("sede=") and a.destino.startswith("sede=")]
