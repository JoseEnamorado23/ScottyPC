"""Conocimiento previo para PC: aristas prohibidas, aristas obligatorias e inmutables (v0.7, formato 4).

Lo declara una persona en las decisiones de preparación (``DecisionesUsuario.conocimiento_previo``, sobre las
columnas **originales**) y se aplica **dentro de cada corrida del bootstrap** (``BackgroundKnowledge`` de
causal-learn) y otra vez al agregar, así que actúa antes de cualquier orientación automática (``por_ajuste``).

Reglas automáticas (siempre, también sin conocimiento declarado):

- **objetivo**: la variable objetivo no causa ninguna otra (se prohíbe objetivo → X para toda X);
- **categorias**: las columnas one-hot de una misma columna original no tienen aristas entre sí (en ningún sentido):
  las categorías de una misma variable son excluyentes; su dependencia no es causal. Una regla por columna;
- **inmutable**: una variable que nunca cambia (sexo, edad de ingreso, lugar de nacimiento...) no recibe aristas de
  variables no inmutables: se prohíbe X → inmutable para toda X no inmutable. Entre dos inmutables sí puede haber
  arista (p. ej. la educación de la madre y la del padre); se orienta como cualquier otra (conocimiento previo, PC y
  ``por_ajuste``, que no advierte por ella: no está en un camino de una variable accionable al objetivo).

Las columnas se traducen a las de PC: una columna con one-hot (o con indicador de faltante) aporta todas sus
columnas preparadas. Una arista obligatoria debe unir dos columnas que en PC sean una sola variable cada una.

Lo que hace causal-learn 0.1.4.8 con cada cosa (verificado en su código):

- prohibidas: si una arista está prohibida en **los dos** sentidos, el esqueleto la elimina; si lo está en uno, se
  orienta en el otro (``orient_by_background_knowledge``) y los colisionadores y las reglas de Meek la respetan;
- obligatorias: se orientan si PC deja la adyacencia, pero el esqueleto **no** las protege (una prueba puede
  eliminarlas). Por eso, además, la agregación garantiza cada obligatoria (``pc_bootstrap.agregar_cuentas``);
- niveles temporales: ``add_node_to_tier`` los soporta y equivalen a prohibir «de un nivel posterior a uno
  anterior», que es lo que ya hacen los ``niveles`` de la configuración de PC (no se duplican aquí).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

OBJETIVO, INMUTABLE, PROHIBIDA, OBLIGATORIA, NIVELES = "objetivo", "inmutable", "prohibida", "obligatoria", "niveles"
CATEGORIAS = "categorias"  # regla automática: sin aristas entre las columnas one-hot de una misma columna


class ErrorConocimiento(ValueError):
    """El conocimiento previo no es válido o es contradictorio; el mensaje dice qué regla choca con cuál."""


@dataclass(frozen=True)
class AristaConocida:
    origen: str
    destino: str
    justificacion: str = ""


@dataclass(frozen=True)
class ConocimientoPrevio:
    """Lo que una persona sabe del dominio, sobre las columnas originales."""

    inmutables: list[str] = field(default_factory=list)
    prohibidas: list[AristaConocida] = field(default_factory=list)
    obligatorias: list[AristaConocida] = field(default_factory=list)

    @property
    def vacio(self) -> bool:
        return not (self.inmutables or self.prohibidas or self.obligatorias)


def _arista(valor: Any, contexto: str) -> AristaConocida:
    if isinstance(valor, (list, tuple)) and len(valor) == 2:
        return AristaConocida(str(valor[0]), str(valor[1]))
    if isinstance(valor, dict):
        desconocidos = sorted(set(valor) - {"origen", "destino", "justificacion"})
        if desconocidos or "origen" not in valor or "destino" not in valor:
            raise ErrorConocimiento(f"{contexto}: use {{\"origen\", \"destino\", \"justificacion\"}} o [origen, destino].")
        return AristaConocida(str(valor["origen"]), str(valor["destino"]), str(valor.get("justificacion") or ""))
    raise ErrorConocimiento(f"{contexto}: use {{\"origen\", \"destino\"}} o [origen, destino].")


def conocimiento_desde_diccionario(datos: Any) -> ConocimientoPrevio | None:
    if datos is None:
        return None
    if isinstance(datos, ConocimientoPrevio):
        return datos
    if not isinstance(datos, dict):
        raise ErrorConocimiento("El conocimiento previo debe ser un objeto con 'inmutables', 'prohibidas' u 'obligatorias'.")
    desconocidas = sorted(set(datos) - {"inmutables", "prohibidas", "obligatorias"})
    if desconocidas:
        extra = (" Los niveles temporales van en la configuración de PC ('pc.niveles')." if "niveles" in desconocidas
                 else "")
        raise ErrorConocimiento(f"Claves desconocidas en el conocimiento previo: {', '.join(desconocidas)}.{extra}")
    inmutables = datos.get("inmutables") or []
    if not isinstance(inmutables, list) or not all(isinstance(v, str) for v in inmutables):
        raise ErrorConocimiento("'inmutables' debe ser una lista de nombres de columna.")
    return ConocimientoPrevio(
        inmutables=list(dict.fromkeys(inmutables)),
        prohibidas=[_arista(v, f"La arista prohibida {i + 1}") for i, v in enumerate(datos.get("prohibidas") or [])],
        obligatorias=[_arista(v, f"La arista obligatoria {i + 1}") for i, v in enumerate(datos.get("obligatorias") or [])],
    )


@dataclass(frozen=True)
class ReglaAplicada:
    """Una regla con las aristas que prohíbe u obliga en PC (columnas preparadas) y su motivo en lenguaje claro."""

    regla: str  # objetivo | inmutable | prohibida | obligatoria
    sujeto: str  # la columna (objetivo, inmutable) o la arista "A -> B"
    aristas: list[list[str]]
    motivo: str


@dataclass(frozen=True)
class ConocimientoEfectivo:
    """El conocimiento traducido a las variables de PC. ``prohibidas`` no incluye las de los niveles (salen de la
    configuración de PC); ``ignoradas`` son columnas del conocimiento que no llegan a PC (excluidas)."""

    prohibidas: list[list[str]]
    obligatorias: list[list[str]]
    reglas: list[ReglaAplicada]
    ignoradas: list[str] = field(default_factory=list)

    def a_diccionario(self) -> dict[str, Any]:
        from pcapp_nucleo.utilidades import a_diccionario_serializable

        return a_diccionario_serializable(self)


def efectivo_desde_diccionario(datos: Any) -> ConocimientoEfectivo | None:
    if not datos:
        return None
    return ConocimientoEfectivo(
        prohibidas=[list(p) for p in datos.get("prohibidas", [])],
        obligatorias=[list(p) for p in datos.get("obligatorias", [])],
        reglas=[ReglaAplicada(**r) for r in datos.get("reglas", [])],
        ignoradas=list(datos.get("ignoradas", [])),
    )


def columnas_por_origen(variables: list[str], origenes: dict[str, str]) -> dict[str, list[str]]:
    """Columna original → sus variables de PC (en el orden de ``variables``)."""
    grupos: dict[str, list[str]] = {}
    for v in variables:
        grupos.setdefault(origenes.get(v, v), []).append(v)
    return grupos


def origenes_de_metadatos(columnas: list[Any]) -> dict[str, str]:
    """Variable preparada → columna original (``MetadatosColumna`` o sus diccionarios)."""
    salida = {}
    for c in columnas:
        nombre = c["nombre"] if isinstance(c, dict) else c.nombre
        parametros = c["parametros"] if isinstance(c, dict) else c.parametros
        salida[nombre] = (parametros or {}).get("columna_original") or nombre
    return salida


def derivar(
    conocimiento: ConocimientoPrevio | None,
    variables: list[str],
    origenes: dict[str, str],
    objetivo: str,
    prohibidas_por_niveles: list[tuple[str, str]] | None = None,
    columnas_originales: list[str] | None = None,
    categorias: dict[str, list[str]] | None = None,
) -> ConocimientoEfectivo:
    """Traduce el conocimiento a las variables de PC y añade las reglas automáticas (objetivo e inmutables).

    ``variables``: las de PC (columnas de train, con el objetivo); ``origenes``: variable → columna original;
    ``columnas_originales``: las del dataset (para distinguir una columna excluida de una que no existe);
    ``categorias``: columna original → sus columnas one-hot (regla ``categorias``).

    Raises:
        ErrorConocimiento: columnas desconocidas, una obligatoria sobre una columna con varias variables en PC o
            que contradice otra regla (el mensaje dice cuál).
    """
    conocimiento = conocimiento or ConocimientoPrevio()
    grupos = columnas_por_origen(variables, origenes)
    conocidas = set(columnas_originales or []) | set(grupos)
    mencionadas = [*conocimiento.inmutables, *(c for a in conocimiento.prohibidas for c in (a.origen, a.destino)),
                   *(c for a in conocimiento.obligatorias for c in (a.origen, a.destino))]
    desconocidas = sorted({c for c in mencionadas if c not in conocidas})
    if desconocidas:
        raise ErrorConocimiento(f"El conocimiento previo menciona columnas que no existen: {', '.join(desconocidas)}. "
                                f"Disponibles: {', '.join(sorted(grupos))}.")
    ignoradas = sorted({c for c in mencionadas if c not in grupos})
    if objetivo in conocimiento.inmutables:
        raise ErrorConocimiento(f"El objetivo '{objetivo}' no puede ser inmutable: es lo que el modelo explica.")

    reglas: list[ReglaAplicada] = []
    motivo_de: dict[tuple[str, str], str] = {}

    def prohibir(regla: str, sujeto: str, pares: list[tuple[str, str]], motivo: str) -> None:
        pares = [p for p in pares if p[0] != p[1]]
        reglas.append(ReglaAplicada(regla, sujeto, [list(p) for p in pares], motivo))
        for p in pares:
            motivo_de.setdefault(p, motivo)

    otras = [v for v in variables if v != objetivo]
    prohibir(OBJETIVO, objetivo, [(objetivo, v) for v in otras],
             f"'{objetivo}' es el objetivo: el modelo explica sus causas, así que no puede causar otras variables.")
    for columna, indicadoras in sorted((categorias or {}).items()):
        indicadoras = [v for v in indicadoras if v in variables and v != objetivo]
        if len(indicadoras) >= 2:
            prohibir(CATEGORIAS, columna, [(a, b) for a in indicadoras for b in indicadoras],
                     f"Las categorías de una misma variable ('{columna}') son excluyentes; su dependencia no es causal: "
                     "no hay aristas entre sus columnas one-hot.")
    de_inmutables = {p for i in conocimiento.inmutables if i in grupos for p in grupos[i]}
    for inmutable in conocimiento.inmutables:
        if inmutable not in grupos:
            continue
        propias = grupos[inmutable]
        prohibir(INMUTABLE, inmutable, [(v, p) for p in propias for v in variables if v not in de_inmutables],
                 f"'{inmutable}' está marcada como inmutable (nunca cambia): ninguna variable que no sea inmutable "
                 "puede causarla.")
    for a in conocimiento.prohibidas:
        if a.origen not in grupos or a.destino not in grupos:
            continue
        pares = [(o, d) for o in grupos[a.origen] for d in grupos[a.destino]]
        prohibir(PROHIBIDA, f"{a.origen} -> {a.destino}", pares,
                 f"Prohibida por conocimiento previo: {a.origen} no causa {a.destino}"
                 + (f" ({a.justificacion})." if a.justificacion else "."))

    por_niveles = set(map(tuple, prohibidas_por_niveles or []))
    obligatorias: list[list[str]] = []
    for a in conocimiento.obligatorias:
        if a.origen == a.destino:
            raise ErrorConocimiento(f"La arista obligatoria {a.origen} → {a.destino} une una columna consigo misma.")
        for columna in (a.origen, a.destino):
            if columna not in grupos:
                raise ErrorConocimiento(
                    f"La arista obligatoria {a.origen} → {a.destino} no se puede aplicar: '{columna}' no llega a PC "
                    "(está excluida).")
            if len(grupos[columna]) != 1:
                raise ErrorConocimiento(
                    f"La arista obligatoria {a.origen} → {a.destino} no se puede aplicar: '{columna}' son "
                    f"{len(grupos[columna])} variables en PC ({', '.join(grupos[columna])}). Use una codificación de una "
                    "sola variable o declare la arista sobre una de ellas.")
        par = (grupos[a.origen][0], grupos[a.destino][0])
        if list(par[::-1]) in obligatorias:
            raise ErrorConocimiento(f"Las aristas obligatorias {a.origen} → {a.destino} y {a.destino} → {a.origen} se "
                                    "contradicen: una arista tiene un solo sentido.")
        if par in motivo_de or par in por_niveles:
            choque = motivo_de.get(par) or (f"los niveles de la configuración de PC ponen a '{a.origen}' después de "
                                            f"'{a.destino}'.")
            raise ErrorConocimiento(f"La arista obligatoria {a.origen} → {a.destino} contradice otra regla: {choque}")
        obligatorias.append(list(par))
        reglas.append(ReglaAplicada(OBLIGATORIA, f"{a.origen} -> {a.destino}", [list(par)],
                                    f"Obligatoria por conocimiento previo: {a.origen} causa {a.destino}"
                                    + (f" ({a.justificacion})." if a.justificacion else ".")))
    prohibidas = sorted(motivo_de)
    return ConocimientoEfectivo([list(p) for p in prohibidas], obligatorias, reglas, ignoradas)
