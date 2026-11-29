"""Resumen de calidad de un artefacto (el semáforo del portal).

``resumen_calidad`` lee lo que ya se calculó al entrenar (registro de decisiones, evaluación del modelo y del
prescriptor, calibración de μ, modelo causal y configuración) y devuelve:

- ``nivel``: ``verde``, ``amarillo`` o ``rojo``;
- ``motivos``: cada señal encontrada, en lenguaje claro, con su severidad (``alta`` → rojo, ``media`` → amarillo,
  ``baja`` → solo informa);
- ``nota``: el aviso fijo sobre los confusores sin medir.

No recalcula nada costoso ni cambia ningún resultado: el portal solo lo muestra. Se guarda en ``calidad.json``
(formato 4). Las señales y sus umbrales están en ``docs/artefacto.md`` («Resumen de calidad»).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pcapp_nucleo.utilidades import a_diccionario_serializable

VERDE, AMARILLO, ROJO = "verde", "amarillo", "rojo"
ALTA, MEDIA, BAJA = "alta", "media", "baja"
VERSION_CALIDAD = 1

NOTA_CONFUSORES = (
    "Las estimaciones suponen que no hay causas comunes sin medir (confusores) entre las acciones y el resultado. "
    "Si las hay, el efecto real de una acción puede ser menor que el estimado; por eso el sistema apunta a una meta "
    "un poco más alta que la pedida (margen de seguridad). Ninguna recomendación reemplaza el criterio de quien "
    "conoce a cada estudiante."
)

# --- Umbrales (justificación en docs/artefacto.md) -----------------------------------------------------------------
# Discriminación del modelo en test. AUC: 0,7 es el mínimo convencional de una discriminación «aceptable» (Hosmer y
# Lemeshow); por debajo de 0,6 el modelo apenas supera al azar. R²: por debajo de 0,3 el modelo explica menos de un
# tercio de la variación; por debajo de 0,1, casi nada.
AUC_MEDIA, AUC_ALTA = 0.70, 0.60
R2_MEDIA, R2_ALTA = 0.30, 0.10
# Pocos datos: casos de la clase menos frecuente (objetivo binario) o filas (continuo) por variable de PC. 10 por
# variable es la regla clásica de eventos por variable (Peduzzi et al., 1996); con menos de 5 las estimaciones son
# inestables.
DATOS_POR_VARIABLE_MEDIA, DATOS_POR_VARIABLE_ALTA = 10, 5
# Metas inalcanzables en la evaluación (fracción de los casos evaluados, que no cumplían la meta pedida).
# - Meta efectiva (con δ) no alcanzada pero la pedida sí: a lo sumo amarillo, desde el 25 %. La prescripción
#   cumple lo que se pidió; solo falta el margen de seguridad.
# - Meta PEDIDA no alcanzada: amarillo desde el 25 % y rojo desde el 50 %. Con más de la mitad de los casos sin
#   una prescripción que alcance la meta, el prescriptor no cumple su función principal en la mayoría de los casos
#   (la mitad es el punto en que «no alcanza» pasa a ser lo habitual); entre el 25 % y el 50 %, uno de cada cuatro
#   casos o más queda sin camino y conviene revisar la meta o los límites de las acciones.
INALCANZABLE_MEDIA, INALCANZABLE_ALTA = 0.25, 0.50
# Corridas del bootstrap descartadas: hasta el 5 % solo informa.
DESCARTADAS_MEDIA = 0.05


@dataclass(frozen=True)
class MotivoCalidad:
    codigo: str
    severidad: str  # alta | media | baja
    texto: str  # en lenguaje claro, para mostrar tal cual
    detalle: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResumenCalidad:
    nivel: str
    motivos: list[MotivoCalidad]
    nota: str = NOTA_CONFUSORES
    version: int = VERSION_CALIDAD

    def a_diccionario(self) -> dict[str, Any]:
        return a_diccionario_serializable(self)


def _nivel(motivos: list[MotivoCalidad]) -> str:
    if any(m.severidad == ALTA for m in motivos):
        return ROJO
    if any(m.severidad == MEDIA for m in motivos):
        return AMARILLO
    return VERDE


def _lista(nombres: list[str]) -> str:
    nombres = [f"«{n}»" for n in nombres]
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _decisiones(registro: Any) -> list[dict[str, Any]]:
    if registro is None:
        return []
    datos = registro if isinstance(registro, dict) else a_diccionario_serializable(registro)
    return list(datos.get("decisiones") or [])


def _usadas_en_prescripciones(evaluacion: dict[str, Any] | None) -> set[str] | None:
    """Variables que alguna prescripción evaluada cambia (``cambio_medio`` de la evaluación); ``None`` sin evaluación."""
    if not evaluacion or not evaluacion.get("casos"):
        return None
    cambio = evaluacion.get("cambio_medio") or {}
    return {v for v, d in cambio.items() if isinstance(d, dict) and (d.get("cambio_absoluto_medio") or 0) > 0}


def _en_camino(modelo: Any, prescriptivas: list[str]):
    """¿La arista origen→destino está en algún camino de una prescriptiva al objetivo? (origen alcanzable desde una
    prescriptiva y destino ancestro del objetivo, o el objetivo)."""
    from pcapp_nucleo.prescripcion.configuracion import columnas_de

    hijos: dict[str, set[str]] = {}
    for hijo, padres in modelo.padres.items():
        for padre in padres:
            hijos.setdefault(padre, set()).add(hijo)
    alcanzables = {c for v in prescriptivas for c in columnas_de(modelo, v)}
    pendientes = list(alcanzables)
    while pendientes:
        for h in hijos.get(pendientes.pop(), ()):
            if h not in alcanzables:
                alcanzables.add(h)
                pendientes.append(h)
    hacia_objetivo = set(modelo.ancestros) | {modelo.objetivo}
    return lambda origen, destino: origen in alcanzables and origen != modelo.objetivo and destino in hacia_objetivo


def resumen_calidad(
    *, modelo: Any, configuracion: Any, train: Any, evaluacion_modelo: dict[str, Any] | None,
    evaluacion_prescriptor: dict[str, Any] | None, calibracion: dict[str, Any] | None, registro: Any = None,
    variables_pc: int | None = None,
) -> ResumenCalidad:
    """Señales de calidad. ``registro``: el registro de decisiones (objeto o diccionario; vacío si se exportó desde la
    app). ``variables_pc``: número de variables del análisis de PC (por defecto, las columnas de train)."""
    from pcapp_nucleo.prescripcion import variables_congeladas, variables_prescriptivas

    motivos: list[MotivoCalidad] = []
    decisiones = _decisiones(registro)
    objetivo = modelo.objetivo

    # 1. Métricas del modelo en test.
    test = ((evaluacion_modelo or {}).get("evaluacion_objetivo") or {}).get("test") or {}
    if modelo.binario and test.get("auc") is not None:
        auc = float(test["auc"])
        if auc < AUC_MEDIA:
            motivos.append(MotivoCalidad(
                "modelo_debil", ALTA if auc < AUC_ALTA else MEDIA,
                f"El modelo distingue poco entre quienes llegan al resultado y quienes no (AUC en datos nuevos = {auc:.2f}; "
                f"se espera al menos {AUC_MEDIA:.2f}). Sus recomendaciones son poco fiables.",
                {"auc_test": auc},
            ))
    elif not modelo.binario and test.get("r2") is not None:
        r2 = float(test["r2"])
        if r2 < R2_MEDIA:
            motivos.append(MotivoCalidad(
                "modelo_debil", ALTA if r2 < R2_ALTA else MEDIA,
                f"El modelo explica poco del resultado (R² en datos nuevos = {r2:.2f}; se espera al menos {R2_MEDIA:.2f}). "
                "Sus recomendaciones son poco fiables.",
                {"r2_test": r2},
            ))

    # 2. Accionables sin camino causal hacia el objetivo.
    variables = variables_prescriptivas(modelo, configuracion.modificables)
    if variables.sin_camino:
        motivos.append(MotivoCalidad(
            "accionables_sin_camino", MEDIA,
            f"{_lista(variables.sin_camino)} se {'marcó' if len(variables.sin_camino) == 1 else 'marcaron'} como "
            "modificable(s), pero según el análisis no influye(n) en el resultado: nunca aparecerá(n) en las "
            "recomendaciones.",
            {"variables": list(variables.sin_camino)},
        ))

    # 3. Accionables congeladas.
    congeladas = variables_congeladas(modelo, configuracion)
    if congeladas:
        todas = len(congeladas) >= len([v for v in variables.prescriptivas if configuracion.acciones[v].permitida])
        motivos.append(MotivoCalidad(
            "accionables_congeladas", ALTA if todas else MEDIA,
            f"{_lista(list(congeladas))} no se puede(n) mover con los límites configurados: "
            + "; ".join(f"{v}: {m}" for v, m in congeladas.items()) + ".",
            {"variables": congeladas},
        ))

    # 4. Aristas orientadas por ajuste (no por PC) en un camino de una accionable al objetivo.
    en_camino = _en_camino(modelo, variables.prescriptivas)
    orientadas = [d for d in decisiones if d.get("etapa") == "modelo_causal" and str(d.get("clave", "")).startswith("orientacion:")
                  and isinstance(d.get("valor"), dict) and en_camino(d["valor"].get("origen"), d["valor"].get("destino"))]
    if orientadas:
        aristas = [d["clave"].split(":", 1)[1] for d in orientadas]
        motivos.append(MotivoCalidad(
            "orientacion_por_ajuste", MEDIA,
            f"La dirección de {len(aristas)} relación(es) entre una variable modificable y el resultado no la decidió el "
            "análisis causal sino el ajuste a los datos (" + ", ".join(aristas) + "). Conviene que alguien que conozca el "
            "tema la confirme.",
            {"aristas": aristas},
        ))

    # 5. Pocos datos para el número de variables.
    n_variables = variables_pc if variables_pc is not None else max(1, len(train.columns) - 1)
    y = train[objetivo]
    if modelo.binario:
        datos = int(min((y == 1).sum(), (y == 0).sum()))
        unidad = "casos de la clase menos frecuente"
    else:
        datos = int(y.notna().sum())
        unidad = "filas"
    por_variable = datos / max(1, n_variables)
    if por_variable < DATOS_POR_VARIABLE_MEDIA:
        motivos.append(MotivoCalidad(
            "pocos_datos", ALTA if por_variable < DATOS_POR_VARIABLE_ALTA else MEDIA,
            f"Hay pocos datos para tantas variables: {datos} {unidad} para {n_variables} variables "
            f"({por_variable:.1f} por variable; se recomiendan al menos {DATOS_POR_VARIABLE_MEDIA}).",
            {"datos": datos, "variables": n_variables, "por_variable": por_variable},
        ))

    # 6. μ en el borde o sin meseta.
    if calibracion:
        if calibracion.get("borde"):
            motivos.append(MotivoCalidad(
                "mu_en_borde", MEDIA,
                "El ajuste automático del costo de las acciones no encontró un punto estable (quedó en el borde de los "
                "valores probados): las recomendaciones pueden ser más grandes o más pequeñas de lo necesario.",
                {"mu": calibracion.get("mu"), "borde": calibracion["borde"]},
            ))
        exito_maximo = calibracion.get("exito_maximo")
        requerido = calibracion.get("exito_requerido")
        if exito_maximo is not None and requerido is not None and exito_maximo < requerido - 1e-12:
            motivos.append(MotivoCalidad(
                "mu_sin_meseta", MEDIA,
                f"Ni siquiera con el ajuste más favorable se alcanza la meta en el {100 * requerido:.0f} % de los casos de "
                f"entrenamiento en que es posible (como máximo, {100 * exito_maximo:.0f} %).",
                {"exito_maximo": exito_maximo, "exito_requerido": requerido},
            ))

    # 7. Metas inalcanzables en muchos casos: la pedida (amarillo o rojo) y, aparte, solo el margen (amarillo).
    if evaluacion_prescriptor and evaluacion_prescriptor.get("casos"):
        efectiva = evaluacion_prescriptor.get("tasa_meta_efectiva")
        pedida = evaluacion_prescriptor.get("tasa_exito")
        sin_pedida = 1.0 - float(pedida) if pedida is not None else 0.0
        if sin_pedida > INALCANZABLE_MEDIA:
            motivos.append(MotivoCalidad(
                "meta_inalcanzable", ALTA if sin_pedida > INALCANZABLE_ALTA else MEDIA,
                f"En el {100 * sin_pedida:.0f} % de los casos evaluados ninguna prescripción alcanza la meta pedida: la "
                "meta puede ser demasiado exigente para lo que permiten las acciones y sus límites.",
                {"sin_meta": sin_pedida},
            ))
        if efectiva is not None and pedida is not None:
            # Alcanzan la pedida pero no la efectiva (solo les falta el margen de seguridad).
            solo_margen = max(0.0, float(pedida) - float(efectiva))
            if solo_margen > INALCANZABLE_MEDIA:
                motivos.append(MotivoCalidad(
                    "meta_efectiva_inalcanzable", MEDIA,
                    f"En el {100 * solo_margen:.0f} % de los casos evaluados la prescripción alcanza la meta pedida pero no "
                    "la meta con el margen de seguridad: el resultado real puede quedar por debajo de lo previsto si hay "
                    "causas sin medir.",
                    {"solo_meta_pedida": solo_margen, "tasa_meta_pedida": pedida, "tasa_meta_efectiva": efectiva,
                     "cae_a_meta_pedida": evaluacion_prescriptor.get("porcentaje_cae_meta_pedida")},
                ))

    # 8. Bootstrap: corridas descartadas o con columnas quitadas.
    corridas = next((d for d in decisiones if d.get("etapa") == "pc" and d.get("clave") == "corridas"), None)
    if corridas and isinstance(corridas.get("valor"), dict):
        valor = corridas["valor"]
        total = int(valor.get("total") or 0)
        descartadas = int(valor.get("descartadas") or 0)
        ajustadas = int(valor.get("con_columnas_quitadas") or 0)
        if descartadas:
            fraccion = descartadas / total if total else 1.0
            motivos.append(MotivoCalidad(
                "bootstrap_descartadas", MEDIA if fraccion > DESCARTADAS_MEDIA else BAJA,
                f"{descartadas} de {total} repeticiones del análisis causal fallaron y no se usaron.",
                {"descartadas": descartadas, "total": total},
            ))
        if ajustadas:
            motivos.append(MotivoCalidad(
                "bootstrap_columnas_quitadas", BAJA,
                f"En {ajustadas} de {total} repeticiones del análisis causal hubo que dejar fuera alguna columna (constante "
                "o redundante en esa muestra).",
                {"corridas": ajustadas, "total": total, "columnas": valor.get("columnas")},
            ))

    # 9. Posible fuga temporal.
    fugas = [str(d["clave"]).split(":", 1)[1] for d in decisiones if d.get("etapa") == "pc" and str(d.get("clave", "")).startswith("posible_fuga:")]
    if fugas:
        padres = set(modelo.padres.get(objetivo, []))
        directas = [c for c in fugas if c in padres or any(modelo.unidades.grupo_de.get(p) == c for p in padres)]
        otras = [c for c in fugas if c not in directas]
        if directas:
            # Rojo solo si la columna es accionable y aparece en las prescripciones evaluadas (se recomendaría actuar
            # sobre algo que quizá se mide después del resultado); si no, amarillo: distorsiona el modelo, pero no
            # las acciones. Sin evaluación del prescriptor no se sabe si aparece: amarillo, y el detalle lo dice.
            usadas = _usadas_en_prescripciones(evaluacion_prescriptor)
            accionables = [c for c in directas if c in variables.prescriptivas]
            en_prescripciones = [c for c in accionables if usadas is not None and c in usadas]
            motivos.append(MotivoCalidad(
                "posible_fuga_causa_directa", ALTA if en_prescripciones else MEDIA,
                f"{_lista(directas)} podría(n) medirse después del resultado y el modelo la(s) usa como causa directa: "
                "el modelo puede estar «viendo el futuro». Revise si se conoce(n) antes del resultado."
                + (f" Además, las prescripciones recomiendan cambiar {_lista(en_prescripciones)}." if en_prescripciones else ""),
                {"columnas": directas, "accionables": accionables, "en_prescripciones": en_prescripciones,
                 "evaluacion_disponible": usadas is not None},
            ))
        if otras:
            motivos.append(MotivoCalidad(
                "posible_fuga", MEDIA,
                f"{_lista(otras)} podría(n) medirse después del resultado (posible fuga de información).",
                {"columnas": otras},
            ))

    # 10. Columnas excluidas por el presupuesto de columnas.
    excluidas = [str(d["clave"]).split(":", 1)[1] for d in decisiones
                 if d.get("etapa") == "preparacion" and str(d.get("clave", "")).startswith("presupuesto:")]
    if excluidas:
        motivos.append(MotivoCalidad(
            "excluidas_por_presupuesto", BAJA,
            f"{_lista(excluidas)} no entró/entraron al análisis para no superar el máximo de columnas.",
            {"columnas": excluidas},
        ))

    return ResumenCalidad(_nivel(motivos), motivos)


def resumen_calidad_artefacto(art: Any) -> ResumenCalidad:
    """El resumen recalculado desde un artefacto cargado (para comprobar ``calidad.json``)."""
    prescriptor = (art.evaluacion.get("prescriptor") or {}).get("evaluacion")
    return resumen_calidad(
        modelo=art.modelo, configuracion=art.configuracion, train=art.train,
        evaluacion_modelo=art.evaluacion.get("modelo_causal"), evaluacion_prescriptor=prescriptor,
        calibracion=art.calibracion, registro=art.registro_decisiones,
    )
