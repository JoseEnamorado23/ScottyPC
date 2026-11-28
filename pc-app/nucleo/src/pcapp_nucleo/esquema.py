"""Sugerencia de esquema: el tipo de cada columna, con su confianza, motivos y, si hay duda, una pregunta.

Es la base del modo automático: el sistema decide el tipo de cada columna y solo pregunta cuando no está
seguro. La regla de diseño es **una sugerencia de confianza alta nunca debe estar equivocada**:

- ``alta`` solo con evidencia en los **valores** (el nombre de la columna es una señal más, nunca la única);
- si la evidencia es parcial, la confianza es ``media`` o ``baja`` y la columna lleva una ``pregunta`` con
  opciones, lista para mostrar;
- los identificadores y los datos personales se excluyen del modelo por defecto.

``sugerir_esquema(df)`` trabaja sobre un DataFrame ya cargado (lo que usan la app y ``entrenar``);
``sugerir_esquema_archivo(ruta)`` lee el archivo como texto (sin que pandas convierta "NA" o "" en
faltantes), detecta separador, codificación y separador decimal, y llama a ``sugerir_esquema``.

Determinista: no hay muestreo aleatorio y todo orden es explícito.
"""

from __future__ import annotations

import io
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from pcapp_nucleo.fechas import interpretar_fechas_texto

# --- Vocabulario ------------------------------------------------------------------------------------------------

CONTINUA, DISCRETA, ORDINAL, NOMINAL, BINARIA = "continua", "discreta", "ordinal", "nominal", "binaria"
FECHA, TEXTO_LIBRE, IDENTIFICADOR, DATO_PERSONAL = "fecha", "texto_libre", "identificador", "dato_personal"
CONSTANTE, CASI_CONSTANTE = "constante", "casi_constante"
TIPOS = (CONTINUA, DISCRETA, ORDINAL, NOMINAL, BINARIA, FECHA, TEXTO_LIBRE, IDENTIFICADOR, DATO_PERSONAL,
         CONSTANTE, CASI_CONSTANTE)
# Nunca son variables del modelo por defecto.
TIPOS_EXCLUIDOS = (TEXTO_LIBRE, IDENTIFICADOR, DATO_PERSONAL, CONSTANTE, CASI_CONSTANTE)
TIPOS_IDENTIDAD = (IDENTIFICADOR, DATO_PERSONAL)

ALTA, MEDIA, BAJA = "alta", "media", "baja"

# Tratamientos (lo que se hace con la columna al preparar); son también los valores de las opciones de las
# preguntas y de ``decisiones["esquema"]`` en ``entrenar``.
T_NUMERICA, T_ORDINAL, T_ONE_HOT, T_BINARIA = "numerica", "ordinal", "one_hot", "binaria"
T_EXCLUIR, T_FECHA = "excluir", "fecha"
T_AGRUPAR = "agrupar_raras"  # v0.7 (formato 4): nominal de muchas categorías, las raras en «otras»
TRATAMIENTOS = (T_NUMERICA, T_ORDINAL, T_ONE_HOT, T_BINARIA, T_EXCLUIR, T_FECHA, T_AGRUPAR)
ETIQUETAS_TRATAMIENTO = {
    T_NUMERICA: "Cantidad: usar el número tal cual",
    T_ORDINAL: "Escala ordenada: codificar por su posición",
    T_ONE_HOT: "Categorías sin orden: una columna 0/1 por categoría",
    T_BINARIA: "Dos valores: codificar como 0/1",
    T_EXCLUIR: "Excluir del modelo",
    T_FECHA: "Fecha: no es variable del modelo (solo para separar por tiempo)",
    T_AGRUPAR: "Muchas categorías sin orden: conservar las frecuentes y agrupar las raras en «otras»",
}

# Textos que suelen marcar un faltante (normalizados: minúsculas y sin espacios en los extremos).
_TOKENS_FALTANTE = ("", "na", "n/a", "n.a.", "nan", "null", "none", "-", "--", "?", "s/d", "sin dato", "sin datos",
                    "#n/a", "nd", "n/d")
# Códigos numéricos de faltante habituales: solo cuentan si están lejos del resto de valores.
_CODIGOS_NUMERICOS_FALTANTE = (-1.0, -9.0, -99.0, -999.0, -9999.0, 99.0, 999.0, 9999.0, 99999.0, 999999.0)

# Escalas ordinales conocidas (normalizadas: minúsculas, sin tildes), de menor a mayor.
_ESCALAS = (
    ("muy bajo", "bajo", "medio", "alto", "muy alto"),
    ("muy baja", "baja", "media", "alta", "muy alta"),
    ("bajo", "moderado", "alto"),
    ("very low", "low", "medium", "high", "very high"),
    ("low", "moderate", "high"),
    ("nunca", "casi nunca", "rara vez", "a veces", "algunas veces", "frecuentemente", "casi siempre", "siempre"),
    ("never", "rarely", "sometimes", "often", "usually", "always"),
    ("totalmente en desacuerdo", "muy en desacuerdo", "en desacuerdo", "ni de acuerdo ni en desacuerdo", "neutral",
     "indiferente", "de acuerdo", "muy de acuerdo", "totalmente de acuerdo"),
    ("strongly disagree", "disagree", "neutral", "neither agree nor disagree", "agree", "strongly agree"),
    ("pesimo", "muy malo", "malo", "regular", "aceptable", "bueno", "muy bueno", "excelente"),
    ("very poor", "poor", "fair", "average", "good", "very good", "excellent"),
    ("bad", "good"),
    ("insuficiente", "suficiente", "notable", "sobresaliente"),
    ("pequeno", "mediano", "grande"),
    ("small", "medium", "large"),
    ("ninguno", "primaria", "secundaria", "bachillerato", "tecnico", "tecnologo", "universitario", "pregrado",
     "especializacion", "maestria", "doctorado"),
    ("none", "primary", "secondary", "high school", "college", "bachelor", "master", "doctorate", "phd"),
)
# Palabras que sugieren un orden aunque los niveles no formen una escala conocida (el orden se pregunta).
_VOCABULARIO_ORDEN = re.compile(
    r"\b(muy|poco|bajo|baja|medio|media|alto|alta|low|lower|mid|middle|high|higher|upper|nivel|level|grado|grade|"
    r"stage|etapa|primero|segundo|tercero|first|second|third|menos|mas|less|more|under|above|over|below|"
    r"basico|intermedio|avanzado|basic|intermediate|advanced|leve|moderado|grave|mild|severe)\b"
)
_ROMANOS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii")

# Señales de nombre (nunca bastan solas para una confianza alta).
_NOMBRE_CORREO = re.compile(r"correo|e-?mail|\bmail\b", re.I)
_NOMBRE_TELEFONO = re.compile(r"tel[eé]fono|\btel\b|celular|m[oó]vil|phone|mobile", re.I)
_NOMBRE_PERSONA = re.compile(r"nombre|apellido|\bname\b|surname|full.?name", re.I)
_NOMBRE_IDENTIFICADOR = re.compile(
    r"(^|[_\s])(id|cod|codigo|código|code|documento|cedula|cédula|dni|matricula|matrícula|uuid)($|[_\s])", re.I)
_NOMBRE_CODIGO = re.compile(r"c[oó]digo|code|mode|modo|tipo|type|status|estado|course|curso|programa|program|"
                            r"nacionalidad|nationality|occupation|ocupaci[oó]n|qualification|carrera|facultad", re.I)
_NOMBRE_MONTO = re.compile(r"ingreso|salario|sueldo|monto|valor|precio|costo|gasto|pago|income|salary|wage|amount|"
                           r"price|cost|payment", re.I)
_NOMBRE_OBJETIVO = re.compile(r"target|objetivo|clase|class|outcome|resultado|label|etiqueta|deserci[oó]n|"
                              r"dropout|abandono|permanec|aprob|estado", re.I)
_NOMBRE_POSTERIOR = re.compile(r"retiro|egreso|graduaci[oó]n|final|motivo|withdraw|graduat|resultado|desert", re.I)

_RE_CORREO = re.compile(r"^[\w.+'-]+@[\w-]+(\.[\w-]+)+$", re.UNICODE)
_RE_UUID = re.compile(r"^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$", re.I)
_RE_HASH = re.compile(r"^([0-9a-f]{32}|[0-9a-f]{40}|[0-9a-f]{64})$", re.I)
_RE_DOCUMENTO = re.compile(r"^((cc|ti|ce|nit|pp|rc|dni)[\s.:#-]*)?\d{1,3}(\.\d{3}){1,3}$|^(cc|ti|ce|nit|pp|rc|dni)[\s.:#-]*\d{5,11}$",
                           re.I)
_RE_NOMBRE = re.compile(
    r"^[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü'-]+(\s+(de|del|la|las|los|y|da|van|von)?\s*[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü'-]+){1,4}$")
_RE_NOMBRE_MAYUSCULAS = re.compile(r"^[A-ZÁÉÍÓÚÑÜ'-]{2,}(\s+[A-ZÁÉÍÓÚÑÜ'-]{2,}){1,4}$")
_RE_NUMERO_PUNTO = re.compile(r"^[+-]?(\d+(\.\d+)?|\.\d+)([eE][+-]?\d+)?$")
_RE_NUMERO_COMA = re.compile(r"^[+-]?(\d+,\d+|\d{1,3}(\.\d{3})+,\d+)$")
_RE_RANGO = re.compile(
    r"^(?P<pre><=?|>=?|menos de|mas de|hasta|desde|under|below|over|above|less than|more than)?\s*\$?\s*"
    r"(?P<a>\d+(?:[.,]\d+)?)\s*(?P<ua>k|mil|m|%)?\s*"
    r"(?:(?P<sep>-|–|a|to|al)\s*\$?\s*(?P<b>\d+(?:[.,]\d+)?)\s*(?P<ub>k|mil|m|%)?)?\s*"
    r"(?P<pos>\+|o mas|or more|y mas|en adelante)?\s*$")
_RE_SUFIJO_NUMERICO = re.compile(r"^(?P<prefijo>\D*?)[\s_-]*(?P<n>\d+)\s*$")


# --- Resultado --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OpcionPregunta:
    valor: str
    etiqueta: str


@dataclass(frozen=True)
class Pregunta:
    """Pregunta lista para mostrar. ``sugerida`` es la opción que se propone (y la que se prellena)."""

    texto: str
    opciones: list[OpcionPregunta]
    sugerida: str


@dataclass(frozen=True)
class FaltanteDetectado:
    valor: str
    conteo: int
    motivo: str


@dataclass(frozen=True)
class Advertencia:
    codigo: str  # fuga_informacion | posterior_al_resultado | alta_cardinalidad | muchos_faltantes | tipos_mezclados | decimal_coma
    mensaje: str


@dataclass(frozen=True)
class ColumnaSugerida:
    nombre: str
    tipo: str
    confianza: str
    motivos: list[str]
    tratamiento: str
    subtipo: str | None = None  # correo | nombre | telefono | documento | secuencial | uuid...
    pregunta: Pregunta | None = None
    orden_sugerido: list[Any] | None = None
    confianza_orden: str | None = None
    faltantes_detectados: list[FaltanteDetectado] = field(default_factory=list)
    advertencias: list[Advertencia] = field(default_factory=list)
    valores_distintos: int = 0
    filas_no_faltantes: int = 0
    # agrupar_raras sugerido (nominal de muchas categorías): el mapeo que resultaría (``preparacion.agrupacion_de_raras``).
    agrupacion_sugerida: dict[str, Any] | None = None

    @property
    def requiere_decision(self) -> bool:
        """Sin una decisión explícita, el modo automático no puede aplicarla."""
        return self.pregunta is not None

    @property
    def excluida_por_defecto(self) -> bool:
        return self.tratamiento in (T_EXCLUIR, T_FECHA)


@dataclass(frozen=True)
class FormatoDetectado:
    separador: str | None
    codificacion: str | None
    separador_decimal: str
    con_bom: bool = False


@dataclass(frozen=True)
class CandidataObjetivo:
    columna: str
    motivos: list[str]


@dataclass(frozen=True)
class EsquemaSugerido:
    columnas: list[ColumnaSugerida]
    filas: int
    formato: FormatoDetectado | None = None
    candidatas_objetivo: list[CandidataObjetivo] = field(default_factory=list)
    objetivo: str | None = None

    def columna(self, nombre: str) -> ColumnaSugerida:
        return next(c for c in self.columnas if c.nombre == nombre)

    @property
    def tasa_confianza_alta(self) -> float:
        """Proporción de columnas que se resuelven sin preguntar."""
        return round(sum(not c.requiere_decision for c in self.columnas) / len(self.columnas), 4) if self.columnas else 1.0


@dataclass(frozen=True)
class OpcionesEsquema:
    objetivo: str | None = None
    umbral_casi_constante: float = 0.99
    filas_minimas_casi_constante: int = 100
    maximo_niveles_one_hot: int = 10  # más niveles: se pregunta qué hacer (one-hot añade muchas variables a PC)
    # agrupar_raras: opción sugerida (siempre con pregunta) para una nominal con más de ``minimo_categorias_agrupar``
    # categorías; maximo/frecuencia None: los de la preparación.
    minimo_categorias_agrupar: int = 5
    maximo_niveles_agrupada: int | None = None
    frecuencia_minima_agrupada: float | None = None
    # Presupuesto de columnas para PC (objetivo incluido): si las sugerencias lo superan, se recortan categorías
    # agrupadas y, si no basta, se sugiere excluir la nominal menos informativa (ver ``_aplicar_presupuesto``).
    maximo_columnas_pc: int = 50
    maximo_niveles_categorica: int = 50
    proporcion_muchos_faltantes: float = 0.4
    pureza_fuga: float = 0.98


# --- Utilidades -------------------------------------------------------------------------------------------------


def _normalizar(texto: str) -> str:
    texto = re.sub(r"(?<=[a-záéíóúñ])(?=[A-ZÁÉÍÓÚÑ][a-záéíóúñ])", " ", texto)  # MiddleSchool -> Middle School
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", sin_tildes.strip().lower())


def _fmt(n: float) -> str:
    """Número con separador de miles español (4.424) o con coma decimal."""
    if float(n).is_integer():
        return f"{int(n):,}".replace(",", ".")
    return f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(parte: float, total: float) -> str:
    return f"{100 * parte / total:.0f} %" if total else "0 %"


def _nativo(valor: Any) -> Any:
    if isinstance(valor, (np.integer,)):
        return int(valor)
    if isinstance(valor, (np.floating, float)):
        f = float(valor)
        return int(f) if f.is_integer() else f
    return valor


def _a_numero(texto: str, decimal: str) -> float | None:
    if decimal == "," and _RE_NUMERO_COMA.match(texto):
        return float(texto.replace(".", "").replace(",", "."))
    if _RE_NUMERO_PUNTO.match(texto):
        return float(texto)
    return None


def _mcd(valores: list[int]) -> int:
    paso = 0
    for v in valores:
        paso = math.gcd(paso, int(v))
    return paso


# --- Columna ----------------------------------------------------------------------------------------------------


class _Analisis:
    """Estado del análisis de una columna."""

    def __init__(self, nombre: str, serie: pd.Series, opciones: OpcionesEsquema, decimal_dataset: str) -> None:
        self.nombre = str(nombre)
        self.opciones = opciones
        self.filas = len(serie)
        self.faltantes: list[FaltanteDetectado] = []
        self.advertencias: list[Advertencia] = []
        self.motivos: list[str] = []
        presentes = serie[serie.notna()]
        vacios = self.filas - len(presentes)
        if vacios:
            self.faltantes.append(FaltanteDetectado("(vacío)", int(vacios), "Celdas vacías o leídas como faltantes."))
        self.numerico_original = pd.api.types.is_numeric_dtype(serie.dtype) and not pd.api.types.is_bool_dtype(serie.dtype)
        if pd.api.types.is_bool_dtype(serie.dtype):
            presentes = presentes.astype(str)
        self.decimal = "."
        self.con_decimales = pd.api.types.is_float_dtype(serie.dtype)
        if self.numerico_original:
            self.textos = None
            self.numeros = presentes.astype(float)
        else:
            textos = presentes.astype(str).str.strip()
            normal = textos.str.lower()
            es_token = normal.isin(_TOKENS_FALTANTE)
            for token, conteo in sorted(textos[es_token].value_counts().items(), key=lambda x: (-x[1], str(x[0]))):
                self.faltantes.append(FaltanteDetectado(token if token else "(vacío)", int(conteo),
                                                        "Texto que suele marcar un faltante."))
            self.textos = textos[~es_token]
            self.numeros = self._numeros_desde_texto(decimal_dataset)
        self.no_faltantes = len(self.numeros) if self.numeros is not None else len(self.textos)
        if self.numeros is not None:
            self._codigos_numericos()

    def _numeros_desde_texto(self, decimal_dataset: str) -> pd.Series | None:
        textos = self.textos
        if textos.empty:
            return None
        con_coma = textos.str.match(_RE_NUMERO_COMA).mean()
        con_punto = textos.str.match(_RE_NUMERO_PUNTO).mean()
        decimal = "," if (con_coma > 0 and (decimal_dataset == "," or con_coma > con_punto)) else "."
        # Sobre los valores distintos (pocos en casi todas las columnas), no fila por fila.
        unicos = {t: _a_numero(t, decimal) for t in textos.unique()}
        convertidos = textos.map(unicos)
        validos = convertidos.notna()
        proporcion = validos.mean()
        if proporcion == 1.0:
            self.decimal = decimal
            self.con_decimales = bool(textos.str.contains(r"\d[.,]\d{1,2}$").any()) if decimal == "," else bool(
                textos.str.contains(".", regex=False).any())
            if decimal == "," and textos.str.contains(",").any():
                self.advertencias.append(Advertencia(
                    "decimal_coma", "Usa coma decimal: se lee como número, pero la carga actual del dataset la ve como "
                    "texto."))
            return convertidos.astype(float)
        if proporcion >= 0.9:
            raros = textos[~validos]
            distintos = raros.value_counts()
            if len(distintos) <= 3:
                for token, conteo in sorted(distintos.items(), key=lambda x: (-x[1], str(x[0]))):
                    self.faltantes.append(FaltanteDetectado(
                        token, int(conteo), f"Texto en una columna numérica ({_pct(validos.sum(), len(textos))} son "
                        "números): parece un faltante."))
                self.textos = textos[validos]
                self.decimal = decimal
                return convertidos[validos].astype(float)
        if 0.1 <= proporcion < 0.9:
            self.advertencias.append(Advertencia(
                "tipos_mezclados", f"Mezcla números ({_pct(validos.sum(), len(textos))}) y texto en la misma columna."))
        return None

    def _codigos_numericos(self) -> None:
        """999, -1... muy lejos del resto: probables códigos de faltante (se informan, no se cambian)."""
        valores = self.numeros
        if len(valores) < 20:
            return
        for codigo in _CODIGOS_NUMERICOS_FALTANTE:
            es = valores == codigo
            conteo = int(es.sum())
            if not conteo:
                continue
            resto = valores[~es]
            if len(resto) < 10 or resto.nunique() < 3:
                continue
            if codigo < 0:
                lejos = resto.min() >= 0
                motivo = f"{_fmt(codigo)} es el único valor negativo (el resto va de {_fmt(resto.min())} a {_fmt(resto.max())})."
            else:
                lejos = resto.max() * 3 < codigo and resto.max() > 0
                motivo = f"{_fmt(codigo)} está muy por encima del resto (máximo {_fmt(resto.max())})."
            if lejos:
                self.faltantes.append(FaltanteDetectado(_fmt(codigo), conteo, motivo + " Parece un código de faltante."))
                valores = resto
        self.numeros = valores
        self.no_faltantes = len(valores)


def _sugerir_columna(analisis: _Analisis, objetivo: pd.Series | None, es_objetivo: bool) -> ColumnaSugerida:
    a = analisis
    o = a.opciones
    if a.numeros is not None:
        datos = _tipo_numerico(a)
    elif a.textos is not None and not a.textos.empty:
        datos = _tipo_texto(a)
    else:
        datos = dict(tipo=CONSTANTE, confianza=ALTA, motivos=["No tiene ningún valor."], tratamiento=T_EXCLUIR)

    # Advertencias comunes.
    faltan = a.filas - a.no_faltantes
    if a.filas and faltan / a.filas >= o.proporcion_muchos_faltantes:
        a.advertencias.append(Advertencia(
            "muchos_faltantes", f"Faltan {_fmt(faltan)} de {_fmt(a.filas)} valores ({_pct(faltan, a.filas)})."))
    if datos["tipo"] == NOMINAL and datos.get("distintos", 0) > o.maximo_niveles_one_hot:
        a.advertencias.append(Advertencia(
            "alta_cardinalidad", f"Tiene {datos['distintos']} categorías: en one-hot serían {datos['distintos'] - 1} "
            "variables más para PC."))
    if objetivo is not None and not es_objetivo and datos["tipo"] not in TIPOS_EXCLUIDOS:
        a.advertencias.extend(_fuga(a, datos, objetivo))
    if (not es_objetivo and datos["tipo"] == NOMINAL and datos["tratamiento"] == T_ONE_HOT
            and datos.get("distintos", 0) > o.minimo_categorias_agrupar):
        sugerencia = _sugerencia_agrupada(a, datos)
        datos = {**datos, **sugerencia, "motivos": datos["motivos"] + [sugerencia["detalle_agrupacion"]]}
    if es_objetivo:
        datos = {**datos, "tratamiento": datos["tratamiento"] if datos["tratamiento"] != T_EXCLUIR else T_NUMERICA}
        datos.pop("pregunta", None)

    if datos["tipo"] in TIPOS_IDENTIDAD:
        a.advertencias = [x for x in a.advertencias if x.codigo != "tipos_mezclados"]
    pregunta = datos.get("pregunta")
    if pregunta is None and not es_objetivo:
        pregunta = _pregunta_por_defecto(a, datos)
    return ColumnaSugerida(
        nombre=a.nombre, tipo=datos["tipo"], confianza=datos["confianza"], motivos=a.motivos + datos["motivos"],
        tratamiento=datos["tratamiento"], subtipo=datos.get("subtipo"), pregunta=pregunta,
        orden_sugerido=datos.get("orden"), confianza_orden=datos.get("confianza_orden"),
        faltantes_detectados=a.faltantes, advertencias=a.advertencias,
        valores_distintos=int(datos.get("distintos", 0)), filas_no_faltantes=int(a.no_faltantes),
        agrupacion_sugerida=datos.get("agrupacion_sugerida"),
    )


def _pregunta_por_defecto(a: _Analisis, datos: dict[str, Any]) -> Pregunta | None:
    """Pregunta para las columnas que no se pueden aplicar solas (confianza no alta, o nominal con muchas
    categorías, cuyo tratamiento cambia mucho el modelo)."""
    tipo, confianza, tratamiento = datos["tipo"], datos["confianza"], datos["tratamiento"]
    muchas = tipo == NOMINAL and (datos.get("distintos", 0) > a.opciones.maximo_niveles_one_hot
                                  or "detalle_agrupacion" in datos)
    if confianza == ALTA and not muchas:
        return None
    if tipo in TIPOS_EXCLUIDOS:
        opciones = [T_EXCLUIR, T_ONE_HOT, T_NUMERICA]
        texto = f"¿'{a.nombre}' es {_descripcion_tipo(datos)}? Si lo es, se excluye del modelo."
    elif tipo == FECHA:
        opciones = [T_FECHA, T_EXCLUIR]
        texto = f"¿'{a.nombre}' es una fecha? " + datos.get("detalle_pregunta", "")
    elif muchas and "detalle_agrupacion" in datos:
        opciones = [tratamiento, T_AGRUPAR, T_ONE_HOT, T_EXCLUIR]
        if a.numeros is not None and confianza != ALTA:
            opciones += [T_NUMERICA, T_ORDINAL]
        opciones = list(dict.fromkeys(opciones))
        texto = (f"'{a.nombre}' tiene {datos['distintos']} categorías sin orden (en one-hot serían "
                 f"{datos['distintos'] - 1} variables más para PC). {datos['detalle_agrupacion']} ¿Agrupar las raras, "
                 "usar todas las categorías en one-hot o excluirla?")
    elif muchas and confianza == ALTA:
        opciones = [T_ONE_HOT, T_EXCLUIR]
        texto = (f"'{a.nombre}' tiene {datos['distintos']} categorías sin orden. ¿Usarla en one-hot "
                 f"({datos['distintos'] - 1} variables más para PC) o excluirla?")
    elif tipo == BINARIA:
        opciones = [T_BINARIA, T_ONE_HOT, T_EXCLUIR]
        texto = (f"'{a.nombre}' tiene variantes de escritura ({', '.join(datos.get('variantes', []))}): ¿son dos "
                 "valores escritos de varias formas?")
    elif any(x.codigo == "tipos_mezclados" for x in a.advertencias):
        opciones = [T_EXCLUIR, T_ONE_HOT]
        texto = f"'{a.nombre}' mezcla números y texto. ¿Qué hacer con ella?"
    elif tipo == NOMINAL and tratamiento == T_EXCLUIR:
        opciones = [T_EXCLUIR, T_ONE_HOT]
        texto = (f"'{a.nombre}' tiene {datos.get('distintos', 0)} categorías: ¿excluirla o usarla en one-hot "
                 f"({datos.get('distintos', 1) - 1} variables más para PC)?")
    elif tipo == ORDINAL and datos.get("orden"):
        orden = " < ".join(_unicos_orden([str(v) for v in datos["orden"]], {str(v): _normalizar(str(v)) for v in datos["orden"]}))
        opciones = [T_ORDINAL, T_ONE_HOT, T_EXCLUIR]
        texto = f"¿Los valores de '{a.nombre}' siguen este orden: {orden}?"
    elif a.numeros is not None:
        opciones = [T_NUMERICA, T_ORDINAL, T_ONE_HOT, T_EXCLUIR]
        texto = (f"¿Qué representan los valores de '{a.nombre}'? "
                 + datos.get("detalle_pregunta", "Son números enteros con pocos valores distintos."))
    else:
        opciones = [T_ONE_HOT, T_ORDINAL, T_EXCLUIR]
        texto = f"¿Las categorías de '{a.nombre}' tienen un orden natural?"
    if tratamiento not in opciones:
        opciones = [tratamiento] + opciones
    return Pregunta(texto, [OpcionPregunta(v, ETIQUETAS_TRATAMIENTO[v]) for v in opciones], tratamiento)


def _columnas_pc(c: "ColumnaSugerida") -> int:
    """Columnas de PC que da la opción sugerida de una columna (aproximado: lo exacto lo dice la preparación)."""
    tratamiento = c.pregunta.sugerida if c.pregunta else c.tratamiento
    if tratamiento in (T_EXCLUIR, T_FECHA):
        return 0
    if tratamiento == T_ONE_HOT:
        return max(c.valores_distintos - 1, 1)
    if tratamiento == T_AGRUPAR and c.agrupacion_sugerida:
        return len(c.agrupacion_sugerida["categorias"])
    return 1


def _informacion_mutua(x: pd.Series, y: pd.Series) -> float:
    """Información mutua (bits) entre dos columnas categóricas, sobre las filas sin faltantes."""
    completas = x.notna() & y.notna()
    if not completas.any():
        return 0.0
    tabla = pd.crosstab(x[completas].astype(str), y[completas].astype(str)).to_numpy(dtype=float)
    p = tabla / tabla.sum()
    px, py = p.sum(axis=1, keepdims=True), p.sum(axis=0, keepdims=True)
    con = p > 0
    return float((p[con] * np.log2(p[con] / (px @ py)[con])).sum())


def _aplicar_presupuesto(columnas: list["ColumnaSugerida"], df: pd.DataFrame, o: OpcionesEsquema) -> list["ColumnaSugerida"]:
    """Si las opciones sugeridas dan más de ``maximo_columnas_pc`` columnas para PC (objetivo incluido):

    1. se quitan categorías conservadas de las nominales agrupadas, empezando por las menos frecuentes de todo el
       dataset, sin bajar de 1 categoría por nominal (más «otras»);
    2. si ni así cabe, se sugiere excluir la nominal menos informativa (menor información mutua con el objetivo; sin
       objetivo, menor entropía), una a una. Nunca en silencio: esas columnas ya preguntan y la respuesta sugerida
       cambia; el motivo queda en sus motivos (y en el registro de entrenar).
    """
    from dataclasses import replace

    total = sum(_columnas_pc(c) for c in columnas)
    if total <= o.maximo_columnas_pc:
        return columnas
    por_nombre = {c.nombre: c for c in columnas}
    inicial = total
    agrupadas = {c.nombre: list(c.agrupacion_sugerida["categorias"]) for c in columnas
                 if c.pregunta and c.pregunta.sugerida == T_AGRUPAR and c.agrupacion_sugerida}
    frecuencias = {n: por_nombre[n].agrupacion_sugerida["frecuencias"] for n in agrupadas}
    candidatas = sorted(
        ((frecuencias[n].get(str(cat), 0.0), n, i, cat) for n, cats in agrupadas.items() for i, cat in enumerate(cats)),
        key=lambda t: (t[0], t[1], -t[2]))
    quitadas: dict[str, list[Any]] = {}
    for _, n, _, cat in candidatas:
        if total <= o.maximo_columnas_pc:
            break
        if len(agrupadas[n]) <= 1 or cat not in agrupadas[n]:
            continue
        agrupadas[n].remove(cat)
        quitadas.setdefault(n, []).append(cat)
        total -= 1
    for n, cats in quitadas.items():
        c = por_nombre[n]
        g = dict(c.agrupacion_sugerida)
        g["categorias"] = agrupadas[n]
        g["agrupadas"] = [*cats, *g["agrupadas"]]
        g["maximo_niveles"] = len(agrupadas[n]) + 1
        motivo = (
            f"Presupuesto de columnas: las sugerencias daban {inicial} columnas para PC (máximo {o.maximo_columnas_pc}); "
            f"se conservan solo {len(agrupadas[n])} categorías de '{n}' ({', '.join(map(str, agrupadas[n]))}) y "
            f"{', '.join(map(str, cats))} pasan a «(otras)» (las categorías menos frecuentes del dataset se quitan primero).")
        pregunta = replace(c.pregunta, texto=f"{c.pregunta.texto} {motivo}")
        por_nombre[n] = replace(c, agrupacion_sugerida=g, pregunta=pregunta, motivos=[*c.motivos, motivo])
    objetivo = df[o.objetivo] if o.objetivo is not None and o.objetivo in df.columns else None
    while total > o.maximo_columnas_pc:
        nominales = [c for c in por_nombre.values() if c.nombre != o.objetivo and c.tipo == NOMINAL and c.pregunta
                     and T_EXCLUIR in [x.valor for x in c.pregunta.opciones] and _columnas_pc(c) > 0]
        if not nominales:
            break

        def informacion(c: "ColumnaSugerida") -> float:
            x = df[c.nombre]
            if objetivo is not None:
                return _informacion_mutua(x, objetivo)
            p = x.value_counts(normalize=True).to_numpy()
            return float(-(p * np.log2(p)).sum())

        menos = min(nominales, key=lambda c: (informacion(c), c.nombre))
        ahorro = _columnas_pc(menos)
        motivo = (
            f"Presupuesto de columnas: aun con una sola categoría por nominal agrupada quedaban {total} columnas para PC "
            f"(máximo {o.maximo_columnas_pc}); se sugiere excluir '{menos.nombre}', la nominal que menos informa sobre "
            f"el objetivo ({informacion(menos):.3f} bits de información mutua).")
        pregunta = replace(menos.pregunta, sugerida=T_EXCLUIR, texto=f"{menos.pregunta.texto} {motivo}")
        por_nombre[menos.nombre] = replace(menos, pregunta=pregunta, motivos=[*menos.motivos, motivo])
        total -= ahorro
    return [por_nombre[c.nombre] for c in columnas]


def _sugerencia_agrupada(a: _Analisis, datos: dict[str, Any]) -> dict[str, Any]:
    """Nominal de muchas categorías: sugiere agrupar las raras en «otras» (``agrupar_raras``) o, si incluso agrupada
    le quedarían menos de dos categorías frecuentes, excluirla. Nunca se aplica sola: la columna pregunta."""
    from pcapp_nucleo.preparacion import Codificacion, agrupacion_de_raras

    o = a.opciones
    valores = a.textos if a.textos is not None else a.numeros
    agrupada = agrupacion_de_raras(valores, Codificacion(
        T_AGRUPAR, maximo_niveles=o.maximo_niveles_agrupada, frecuencia_minima=o.frecuencia_minima_agrupada))
    k = datos.get("distintos", 0)
    conservadas = agrupada["categorias"]
    minima = f"{100 * agrupada['frecuencia_minima']:g} %"
    if len(conservadas) < 2:
        return {"tratamiento": T_EXCLUIR, "agrupacion_sugerida": agrupada, "detalle_agrupacion": (
            f"Tiene {k} categorías y solo {len(conservadas)} llega al {minima} de las filas: incluso agrupando las "
            "raras aportaría poca información, así que se sugiere excluirla.")}
    lista = ", ".join(str(c) for c in conservadas)
    return {"tratamiento": T_AGRUPAR, "agrupacion_sugerida": agrupada, "detalle_agrupacion": (
        f"Se sugiere conservar las {len(conservadas)} categorías con al menos el {minima} de las filas ({lista}) y "
        f"agrupar las otras {k - len(conservadas)} en «(otras)»: {len(conservadas)} variables para PC en vez de {k - 1}.")}


def _descripcion_tipo(datos: dict[str, Any]) -> str:
    subtipo = datos.get("subtipo")
    return {
        "correo": "un correo electrónico", "nombre": "un nombre de persona", "telefono": "un teléfono",
        "documento": "un documento de identidad",
    }.get(subtipo, {IDENTIFICADOR: "un identificador", DATO_PERSONAL: "un dato personal",
                    TEXTO_LIBRE: "texto libre", CONSTANTE: "constante", CASI_CONSTANTE: "casi constante"}[datos["tipo"]])


# --- Numéricas --------------------------------------------------------------------------------------------------


def _tipo_numerico(a: _Analisis) -> dict[str, Any]:
    o = a.opciones
    v = a.numeros
    n = len(v)
    conteos = v.value_counts()
    k = len(conteos)
    if k == 0:
        return dict(tipo=CONSTANTE, confianza=ALTA, motivos=["No tiene valores."], tratamiento=T_EXCLUIR)
    if k == 1:
        return dict(tipo=CONSTANTE, confianza=ALTA, distintos=1, tratamiento=T_EXCLUIR,
                    motivos=[f"Todos sus {_fmt(n)} valores son {_fmt(conteos.index[0])}."])
    principal = conteos.iloc[0] / n
    if principal >= o.umbral_casi_constante and n >= o.filas_minimas_casi_constante:
        return dict(tipo=CASI_CONSTANTE, confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"El {_pct(conteos.iloc[0], n)} de los valores es {_fmt(conteos.index[0])}."])
    if k == 2:
        valores = sorted(_nativo(x) for x in conteos.index)
        return dict(tipo=BINARIA, confianza=ALTA, distintos=2, tratamiento=T_NUMERICA if valores == [0, 1] else T_BINARIA,
                    motivos=[f"Solo tiene dos valores: {valores[0]} y {valores[1]}."], valor_positivo=valores[1])
    enteros = bool(np.all(np.mod(v.to_numpy(), 1) == 0))
    if enteros:
        return _tipo_entero(a, v, conteos)
    if k >= 10:
        return dict(tipo=CONTINUA, confianza=ALTA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"Tiene {_fmt(k)} valores decimales distintos en {_fmt(n)} filas."])
    return dict(tipo=CONTINUA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA,
                motivos=[f"Tiene decimales pero solo {k} valores distintos: puede ser una cantidad o una escala."],
                detalle_pregunta=f"Tiene solo {k} valores distintos con decimales.")


def _digitos(x: float) -> int:
    return len(str(abs(int(x))))


def _tipo_entero(a: _Analisis, v: pd.Series, conteos: pd.Series) -> dict[str, Any]:
    n = len(v)
    k = len(conteos)
    minimo, maximo = int(v.min()), int(v.max())
    nombre = a.nombre
    # Identidad: teléfonos, documentos, identificadores.
    telefonos = _proporcion_telefonos(v.map(lambda x: str(int(x))))
    if telefonos >= 0.9 and k / n >= 0.8:
        return dict(tipo=DATO_PERSONAL, subtipo="telefono", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"El {_pct(telefonos * n, n)} de los valores tiene forma de celular o fijo colombiano "
                             "(10 dígitos que empiezan por 3 o 60)."])
    if k == n and n >= 20 and maximo - minimo + 1 == n:
        return dict(tipo=IDENTIFICADOR, subtipo="secuencial", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"Los {_fmt(n)} valores son enteros consecutivos sin repetir ({_fmt(minimo)} a "
                             f"{_fmt(maximo)}): numeran las filas."])
    monto = bool(_NOMBRE_MONTO.search(nombre)) and not _NOMBRE_IDENTIFICADOR.search(nombre)
    if k / n >= 0.95 and n >= 20 and minimo >= 100_000 and not a.con_decimales and not monto:
        # Enteros grandes casi sin repetir: un documento o código... o un monto (ingresos en pesos). Los valores
        # solos no lo distinguen: solo con el nombre como segunda señal la confianza es alta.
        motivos = [f"Casi todos los valores son distintos ({_pct(k, n)}) y tienen {_digitos(minimo)} a "
                   f"{_digitos(maximo)} dígitos: pueden ser documentos o códigos que identifican a cada fila."]
        if _NOMBRE_IDENTIFICADOR.search(nombre):
            motivos.append("El nombre también indica un identificador o documento.")
            return dict(tipo=IDENTIFICADOR, subtipo="documento", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                        motivos=motivos)
        motivos.append("También pueden ser una cantidad grande (por ejemplo, un monto en pesos).")
        return dict(tipo=IDENTIFICADOR, subtipo="documento", confianza=MEDIA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=motivos, detalle_pregunta="")

    if k >= 50 and k / n >= 0.5:
        motivos = [f"Tiene {_fmt(k)} valores enteros distintos en {_fmt(n)} filas ({_fmt(minimo)} a {_fmt(maximo)}): "
                   "casi no se repiten, así que no son categorías; es una cantidad."]
        if a.con_decimales:
            motivos.append("Los valores se escriben con decimales, así que no son códigos.")
        elif monto:
            motivos.append("El nombre indica un monto.")
        else:
            motivos[0] = motivos[0].replace("es una cantidad.", "puede ser una cantidad o un código que identifica "
                                            "a cada fila.")
            return dict(tipo=DISCRETA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA, motivos=motivos,
                        detalle_pregunta="Casi no se repiten: ¿es una cantidad o un código?")
        return dict(tipo=DISCRETA, confianza=ALTA, distintos=k, tratamiento=T_NUMERICA, motivos=motivos)
    valores = sorted(int(x) for x in conteos.index)
    amplitud = maximo - minimo + 1
    paso = _mcd([x - minimo for x in valores]) or 1
    casillas = (maximo - minimo) // paso + 1
    cobertura_paso = k / casillas
    nombre_codigo = bool(_NOMBRE_CODIGO.search(nombre))
    resumen = f"Tiene {k} valores enteros distintos ({_fmt(minimo)} a {_fmt(maximo)}) en {_fmt(n)} filas"
    motivos_redondeo: list[str] = []
    rejilla = conteos
    # Valores redondeados (presión 70, 72, 74...; puntajes de 5 en 5): se miden sobre la rejilla del redondeo.
    for m in (10, 5, 2):
        if paso >= m or k < 8:
            continue
        # Sin la moda: un valor dominante (93 % de "1") no hace "redondeada" a una columna de códigos.
        sin_moda = conteos.iloc[1:]
        restos = pd.Series(sin_moda.to_numpy(), index=[int(x) % m for x in sin_moda.index]).groupby(level=0).sum()
        resto = int(restos.idxmax())
        if restos.max() / sin_moda.sum() < 0.85 or int(conteos.index[0]) % m != resto:
            continue
        sobre = conteos[[int(x) % m == resto for x in conteos.index]]
        bajo, alto = int(min(sobre.index)), int(max(sobre.index))
        casillas_m = (alto - bajo) // m + 1
        if len(sobre) >= 5 and len(sobre) / casillas_m >= 0.6:
            rejilla, paso, casillas, cobertura_paso = sobre, m, casillas_m, len(sobre) / casillas_m
            minimo_rejilla = bajo
            motivos_redondeo.append(f"El {_pct(restos.max() + conteos.iloc[0], n)} de las filas está en múltiplos de {m}: son valores "
                                    "redondeados.")
            break
    minimo_rejilla = int(min(rejilla.index))
    casillas = (int(max(rejilla.index)) - minimo_rejilla) // paso + 1
    picos = _picos_significativos(rejilla, minimo_rejilla, paso, casillas)
    cobertura = cobertura_paso if motivos_redondeo else k / amplitud
    repeticiones = n / k  # los códigos se repiten mucho; una cantidad medida con pocas filas, no
    dispersos = k >= 3 and cobertura < 0.5 and cobertura_paso < 0.6 and repeticiones >= 10
    irregulares = picos >= 3
    if cobertura_paso < 0.5 and repeticiones < 10 and k >= 10:
        return dict(tipo=DISCRETA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"{resumen}; ocupan el {_pct(k, amplitud)} del rango y cada valor aparece pocas veces "
                             f"({repeticiones:.1f} filas por valor en promedio): parece una cantidad medida, pero "
                             "también pueden ser códigos."],
                    detalle_pregunta=f"Son {k} enteros de {_fmt(minimo)} a {_fmt(maximo)}: ¿cantidad o códigos?")

    # Códigos: valores dispersos por el rango y frecuencias que suben y bajan sin patrón.
    if dispersos and irregulares:
        motivos = [f"{resumen}; ocupan solo el {_pct(k, amplitud)} del rango y su frecuencia sube y baja sin patrón "
                   f"({picos} picos): son códigos de categoría, no cantidades."]
        if nombre_codigo:
            motivos.append("El nombre también sugiere un código o una categoría.")
        if k > 50:
            return dict(tipo=NOMINAL, confianza=MEDIA, distintos=k, tratamiento=T_EXCLUIR, motivos=motivos,
                        detalle_pregunta="Son muchos códigos distintos.")
        return dict(tipo=NOMINAL, confianza=ALTA, distintos=k, tratamiento=T_ONE_HOT, motivos=motivos)
    if dispersos:
        return dict(tipo=NOMINAL, confianza=MEDIA, distintos=k, tratamiento=T_ONE_HOT,
                    motivos=[f"{resumen}; ocupan solo el {_pct(k, amplitud)} del rango: pueden ser códigos de "
                             "categoría."],
                    detalle_pregunta="Pueden ser códigos de categoría (sin orden) o una cantidad.")
    concentracion = float(conteos.iloc[:3].sum() / n)
    if irregulares and k >= 30 and cobertura_paso >= 0.6 and concentracion < 0.35:
        return dict(tipo=DISCRETA, confianza=ALTA if k >= 50 and cobertura_paso >= 0.75 else MEDIA, distintos=k,
                    tratamiento=T_NUMERICA, detalle_pregunta=f"Son {k} enteros de {_fmt(minimo)} a {_fmt(maximo)}: "
                                                            "¿cantidad o códigos?",
                    motivos=[f"{resumen}; cubren el {_pct(cobertura_paso, 1)} del rango y ningún valor domina (los 3 más "
                             f"frecuentes suman el {_pct(concentracion, 1)}): es una cantidad. Los {picos} picos están "
                             "en valores redondos, como pasa con cantidades anotadas a mano."])
    if irregulares:
        motivos = [f"{resumen}; la frecuencia sube y baja sin seguir el orden de los valores ({picos} picos "
                   "claros): pueden ser códigos de categoría o una cantidad redondeada."]
        if nombre_codigo:
            motivos.append("El nombre sugiere un código o una categoría.")
        return dict(tipo=NOMINAL, confianza=MEDIA if nombre_codigo else BAJA, distintos=k, tratamiento=T_ONE_HOT,
                    motivos=motivos,
                    detalle_pregunta=f"Son {k} enteros de {_fmt(minimo)} a {_fmt(maximo)} con una frecuencia "
                                     "irregular: ¿códigos de categoría, escala ordenada o cantidad?")
    # Cantidades: muchos valores que cubren el rango con una distribución suave.
    if k >= 10 and cobertura_paso >= 0.6 and _unimodal(rejilla, minimo_rejilla, paso, casillas):
        return dict(tipo=DISCRETA, confianza=ALTA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"{resumen}; cubren el {_pct(cobertura_paso, 1)} del rango y la frecuencia baja de forma "
                             "regular al alejarse del valor más común: es una cantidad."] + motivos_redondeo)
    if k >= 10 and cobertura_paso >= 0.6:
        return dict(tipo=DISCRETA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"{resumen}; cubren el {_pct(cobertura_paso, 1)} del rango, pero la frecuencia no baja de "
                             "forma regular al alejarse del valor más común: puede ser una cantidad o códigos."] + motivos_redondeo,
                    detalle_pregunta=f"Son {k} enteros de {_fmt(minimo)} a {_fmt(maximo)}: ¿cantidad o códigos?")
    # Pocos enteros: escala, conteo o códigos; no se puede saber solo con los valores.
    if k >= 10:
        return dict(tipo=DISCRETA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"{resumen}; la distribución es suave pero hay huecos en el rango."],
                    detalle_pregunta=f"Son {k} enteros de {_fmt(minimo)} a {_fmt(maximo)}: ¿cantidad o códigos?")
    frecuencias = [int(rejilla.get(x, 0)) for x in range(minimo_rejilla, int(max(rejilla.index)) + 1, paso)]
    decreciente = all(b <= a + 3 * math.sqrt(a) + 1 for a, b in zip(frecuencias, frecuencias[1:]))
    if cobertura_paso >= 0.6 and minimo in (0, 1) and decreciente and frecuencias[0] == max(frecuencias):
        return dict(tipo=DISCRETA, confianza=MEDIA, distintos=k, tratamiento=T_NUMERICA,
                    motivos=[f"{resumen}; empiezan en {minimo} y son menos frecuentes cuanto más altos: parece un conteo "
                             "(si fuera una escala ordenada se trataría casi igual)."],
                    detalle_pregunta=f"Son {k} enteros de {minimo} a {maximo}: ¿cantidad, escala ordenada o códigos?")
    if picos >= 2 or (minimo in (0, 1) and frecuencias[0] == max(frecuencias) and not decreciente):
        return dict(tipo=NOMINAL, confianza=BAJA, distintos=k, tratamiento=T_ONE_HOT,
                    motivos=[f"{resumen}; la frecuencia sube y baja sin seguir el orden de los valores: pueden ser "
                             "códigos de categoría."],
                    detalle_pregunta=f"Son {k} enteros de {minimo} a {maximo} con una frecuencia irregular: "
                                     "¿códigos de categoría, escala ordenada o cantidad?")
    return dict(tipo=ORDINAL, confianza=BAJA, distintos=k, tratamiento=T_ORDINAL, orden=valores, confianza_orden=MEDIA,
                motivos=[f"{resumen}: pueden ser una escala ordenada, un conteo o códigos."],
                detalle_pregunta=f"Son {k} enteros de {minimo} a {maximo}: ¿escala ordenada, cantidad o códigos?")


def _unimodal(conteos: pd.Series, minimo: int, paso: int, casillas: int) -> bool:
    """La frecuencia (suavizada con una ventana de 3) baja al alejarse de la moda, a cada lado con ≥ 4 valores:
    correlación de Spearman entre distancia y frecuencia ≤ -0,6. Así son las cantidades (edad, conteos); en los
    códigos con un valor dominante, la cola sube y baja al azar."""
    if casillas > 200_000:
        return False
    rejilla = np.zeros(casillas)
    for valor, conteo in conteos.items():
        rejilla[(int(valor) - minimo) // paso] = conteo
    suave = np.convolve(np.pad(rejilla, 1, mode="edge"), np.ones(3) / 3, mode="valid")
    moda = int(np.argmax(rejilla))
    for lado in (suave[:moda + 1][::-1], suave[moda:]):
        if len(lado) >= 5:
            rho = pd.Series(np.arange(len(lado))).corr(pd.Series(lado), method="spearman")
            if not rho <= -0.6:
                return False
    return True


def _picos_significativos(conteos: pd.Series, minimo: int, paso: int, casillas: int) -> int:
    """Máximos locales claros de la frecuencia sobre la rejilla completa del rango (los valores ausentes cuentan
    como 0): un valor es un pico si duplica al mayor de sus vecinos (o a la media de su ventana de ±3 valores)
    y además lo supera por más del ruido de muestreo (3·√vecino + 1). Una cantidad tiene una distribución suave (0-2 picos así); los códigos, muchos."""
    if casillas > 200_000:
        return len(conteos)
    rejilla = np.zeros(casillas)
    for valor, conteo in conteos.items():
        rejilla[(int(valor) - minimo) // paso] = conteo
    vecino = np.maximum(np.concatenate(([0.0], rejilla[:-1])), np.concatenate((rejilla[1:], [0.0])))
    # Media de la ventana de ±3 casillas sin la propia: con pocas filas por valor, un hueco al lado no
    # convierte en pico a un valor corriente.
    ventana = (np.convolve(np.pad(rejilla, 3), np.ones(7), mode="valid") - rejilla) / 6
    vecino = np.maximum(vecino, ventana)
    return int(np.sum((rejilla > 2 * vecino) & (rejilla > vecino + 3 * np.sqrt(vecino) + 1)))


# --- Texto ------------------------------------------------------------------------------------------------------


def _proporcion_telefonos(textos: pd.Series) -> float:
    digitos = textos.str.replace(r"[\s().-]", "", regex=True)
    patron = digitos.str.fullmatch(r"(\+?57)?(3\d{9}|60\d{8})")
    con_formato = textos.str.fullmatch(r"(\+?57[\s-]?)?(\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{4}|\d{3}[\s-]?\d{7})")
    return float((patron & (con_formato | digitos.str.fullmatch(r"\d+"))).mean()) if len(textos) else 0.0


def _tipo_texto(a: _Analisis) -> dict[str, Any]:
    o = a.opciones
    t = a.textos
    n = len(t)
    conteos = t.value_counts()
    k = len(conteos)
    unicidad = k / n
    nombre = a.nombre

    # Correos (válidos y malformados).
    validos = float(t.str.match(_RE_CORREO).mean())
    con_arroba = float(t.str.contains("@", regex=False).mean())
    if con_arroba >= 0.8:
        motivos = [f"El {_pct(con_arroba * n, n)} de los valores contiene «@»; el {_pct(validos * n, n)} son correos "
                   "válidos" + (f" y el {_pct((con_arroba - validos) * n, n)} están malformados." if con_arroba > validos
                                else ".")]
        if _NOMBRE_CORREO.search(nombre):
            motivos.append("El nombre también indica un correo.")
        return dict(tipo=DATO_PERSONAL, subtipo="correo", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=motivos)
    # UUID y hashes.
    for patron, subtipo, texto in ((_RE_UUID, "uuid", "UUID"), (_RE_HASH, "hash", "códigos hexadecimales (hash)")):
        proporcion = float(t.str.match(patron).mean())
        if proporcion >= 0.95:
            return dict(tipo=IDENTIFICADOR, subtipo=subtipo, confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                        motivos=[f"El {_pct(proporcion * n, n)} de los valores son {texto}."])
    # Teléfonos y documentos.
    telefonos = _proporcion_telefonos(t)
    if telefonos >= 0.9 and unicidad >= 0.8:
        return dict(tipo=DATO_PERSONAL, subtipo="telefono", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"El {_pct(telefonos * n, n)} de los valores tiene forma de teléfono colombiano."])
    documentos = float(t.str.match(_RE_DOCUMENTO).mean())
    if documentos >= 0.9 and unicidad >= 0.8:
        return dict(tipo=DATO_PERSONAL, subtipo="documento", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"El {_pct(documentos * n, n)} de los valores tiene forma de documento de identidad "
                             "(con puntos de miles o un prefijo como CC o TI)."])
    # Nombres de persona.
    nombres = float((t.str.match(_RE_NOMBRE) | t.str.match(_RE_NOMBRE_MAYUSCULAS)).mean())
    if nombres >= 0.9 and unicidad >= 0.8 and k >= 20:
        primeros = t.str.split().str[0].str.lower()
        repetidos = primeros.nunique() / n
        senal_nombre = bool(_NOMBRE_PERSONA.search(nombre))
        motivos = [f"El {_pct(nombres * n, n)} de los valores son 2 a 5 palabras con mayúscula inicial y el "
                   f"{_pct(k, n)} son distintos"]
        if repetidos <= 0.7:
            motivos[0] += f"; la primera palabra se repite mucho (como un nombre de pila: {_pct(primeros.nunique(), n)} distintas)."
            if senal_nombre:
                motivos.append("El nombre de la columna también indica un nombre.")
            return dict(tipo=DATO_PERSONAL, subtipo="nombre", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                        motivos=motivos)
        motivos[0] += "."
        return dict(tipo=DATO_PERSONAL, subtipo="nombre", confianza=MEDIA if senal_nombre else BAJA, distintos=k,
                    tratamiento=T_EXCLUIR, motivos=motivos)
    # Fechas.
    fechas = interpretar_fechas_texto(t, 90.0)
    if fechas is not None:
        motivos = [f"El {fechas.porcentaje_convertible:.0f} % de los valores se lee como fecha con el formato "
                   f"{_formato_legible(fechas.formato)}."]
        if fechas.formatos_alternativos:
            alternativas = ", ".join(_formato_legible(f) for f in fechas.formatos_alternativos)
            motivos.append(f"También encajan {alternativas}: día y mes son intercambiables (todos los días son ≤ 12).")
            return dict(tipo=FECHA, confianza=MEDIA, distintos=k, tratamiento=T_FECHA, motivos=motivos,
                        detalle_pregunta=f"¿Es {_formato_legible(fechas.formato)} o {alternativas}?")
        return dict(tipo=FECHA, confianza=ALTA, distintos=k, tratamiento=T_FECHA, motivos=motivos)
    # Identificadores alfanuméricos.
    con_digito = float(t.str.contains(r"\d").mean())
    if unicidad == 1.0 and n >= 20 and con_digito >= 0.9 and t.str.len().std() <= 2 and t.str.split().str.len().max() <= 2:
        return dict(tipo=IDENTIFICADOR, subtipo="codigo", confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"Los {_fmt(n)} valores son códigos alfanuméricos distintos y de longitud parecida."])
    # Texto libre.
    longitud = float(t.str.len().mean())
    palabras = float(t.str.split().str.len().mean())
    if unicidad >= 0.5 and longitud >= 30 and palabras >= 5:
        return dict(tipo=TEXTO_LIBRE, confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"Textos largos ({longitud:.0f} caracteres y {palabras:.0f} palabras en promedio) y "
                             f"variados ({_pct(k, n)} distintos)."])
    if unicidad >= 0.9 and n >= 20:
        return dict(tipo=IDENTIFICADOR if con_digito >= 0.5 else TEXTO_LIBRE, confianza=MEDIA, distintos=k,
                    tratamiento=T_EXCLUIR,
                    motivos=[f"Casi todos los valores son distintos ({_pct(k, n)}): no sirve como categoría."])
    # Constantes.
    if k == 1:
        return dict(tipo=CONSTANTE, confianza=ALTA, distintos=1, tratamiento=T_EXCLUIR,
                    motivos=[f"Todos sus valores son «{conteos.index[0]}»."])
    if conteos.iloc[0] / n >= o.umbral_casi_constante and n >= o.filas_minimas_casi_constante:
        return dict(tipo=CASI_CONSTANTE, confianza=ALTA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"El {_pct(conteos.iloc[0], n)} de los valores es «{conteos.index[0]}»."])
    return _categorica_texto(a, conteos)


def _formato_legible(formato: str) -> str:
    return formato.replace("%Y", "aaaa").replace("%y", "aa").replace("%m", "mm").replace("%d", "dd")


def _categorica_texto(a: _Analisis, conteos: pd.Series) -> dict[str, Any]:
    o = a.opciones
    n = int(conteos.sum())
    k = len(conteos)
    niveles = sorted(str(x) for x in conteos.index)
    normalizados = {nivel: _normalizar(nivel) for nivel in niveles}
    inconsistentes = len(set(normalizados.values())) < k
    lista = ", ".join(niveles[:8]) + ("…" if k > 8 else "")
    if k == 2 or len(set(normalizados.values())) == 2:
        if inconsistentes:
            dos = sorted(set(normalizados.values()))
            motivos = [f"Tiene dos valores ({dos[0]} y {dos[1]}) escritos de {k} formas ({lista}): cambian mayúsculas, "
                       "tildes o espacios."]
        else:
            motivos = [f"Solo tiene dos valores: {niveles[0]} y {niveles[-1]}."]
        return dict(tipo=BINARIA, confianza=ALTA if not inconsistentes else MEDIA, distintos=2, tratamiento=T_BINARIA,
                    motivos=motivos, variantes=niveles)
    # Escala conocida.
    distintos_norm = sorted(set(normalizados.values()))
    for escala in _ESCALAS:
        if set(distintos_norm) <= set(escala) and len(distintos_norm) >= 3:
            orden = sorted(niveles, key=lambda nivel: (escala.index(normalizados[nivel]), nivel))
            motivos = [f"Sus {len(distintos_norm)} niveles forman una escala conocida: {' < '.join(_unicos_orden(orden, normalizados))}."]
            if len(distintos_norm) < len(escala):
                motivos.append("No aparecen todos los niveles de la escala, pero el orden es el mismo.")
            if inconsistentes:
                motivos.append("Hay variantes de mayúsculas o espacios del mismo nivel; se tratan como iguales.")
                return dict(tipo=ORDINAL, confianza=MEDIA, confianza_orden=ALTA, distintos=k, tratamiento=T_ORDINAL,
                            orden=orden, motivos=motivos)
            return dict(tipo=ORDINAL, confianza=ALTA, confianza_orden=ALTA, distintos=k, tratamiento=T_ORDINAL,
                        orden=orden, motivos=motivos)
    # Rangos numéricos ("0-5", "<20k", "20k-40k", "40k+").
    rangos = _orden_rangos(niveles)
    if rangos is not None:
        return dict(tipo=ORDINAL, confianza=ALTA, confianza_orden=ALTA, distintos=k, tratamiento=T_ORDINAL, orden=rangos,
                    motivos=[f"Sus {k} niveles son rangos numéricos que no se solapan: {' < '.join(rangos)}."])
    # Niveles con un número (G-02 … G-12, Nivel 1 … Nivel 5) o números romanos.
    sufijos = _orden_sufijos(niveles)
    if sufijos is not None:
        return dict(tipo=ORDINAL, confianza=MEDIA, confianza_orden=MEDIA, distintos=k, tratamiento=T_ORDINAL,
                    orden=sufijos,
                    motivos=[f"Sus {k} niveles comparten un prefijo y se distinguen por un número: "
                             f"{' < '.join(sufijos)}. No es una escala conocida: hay que confirmar el orden."])
    # Palabras de orden sin escala conocida.
    con_vocabulario = [nivel for nivel in niveles if _VOCABULARIO_ORDEN.search(normalizados[nivel])]
    if len(con_vocabulario) >= max(2, k // 2):
        orden = _orden_por_vocabulario(niveles, normalizados)
        return dict(tipo=ORDINAL, confianza=BAJA, confianza_orden=BAJA, distintos=k, tratamiento=T_ORDINAL, orden=orden,
                    motivos=[f"Varios niveles ({', '.join(con_vocabulario[:4])}) usan palabras de orden, pero no forman "
                             "una escala conocida: el orden es una suposición."])
    if k > o.maximo_niveles_categorica:
        return dict(tipo=NOMINAL, confianza=MEDIA, distintos=k, tratamiento=T_EXCLUIR,
                    motivos=[f"Tiene {k} categorías de texto en {_fmt(n)} filas: demasiadas para usarla como categoría."])
    letras = all(len(normalizados[nivel]) <= 2 for nivel in niveles)
    if letras or inconsistentes:
        motivo = ("Sus niveles son letras o abreviaturas (" + lista + "): pueden ser categorías o una escala "
                  "(p. ej. notas A, B, C).") if letras else (
            f"Tiene {k} valores de texto ({lista}) con variantes de mayúsculas o espacios.")
        return dict(tipo=NOMINAL, confianza=MEDIA, distintos=k, tratamiento=T_ONE_HOT, motivos=[motivo])
    if k < 8:
        # Pocos niveles sin escala conocida: pueden tener un orden que solo conoce quien hizo los datos
        # (bronce < plata < oro). Se pregunta.
        return dict(tipo=NOMINAL, confianza=MEDIA, distintos=k, tratamiento=T_ONE_HOT,
                    motivos=[f"Tiene {k} categorías de texto ({lista}) que no forman una escala conocida; si tienen "
                             "un orden, solo usted lo sabe."])
    return dict(tipo=NOMINAL, confianza=ALTA, distintos=k, tratamiento=T_ONE_HOT,
                motivos=[f"Tiene {k} categorías de texto ({lista}) sin números ni palabras que indiquen un orden."])


def _unicos_orden(orden: list[str], normalizados: dict[str, str]) -> list[str]:
    vistos, salida = set(), []
    for nivel in orden:
        if normalizados[nivel] not in vistos:
            vistos.add(normalizados[nivel])
            salida.append(nivel)
    return salida


def _numero_rango(texto: str, unidad: str | None) -> float:
    valor = float(texto.replace(",", "."))
    return valor * {"k": 1e3, "mil": 1e3, "m": 1e6}.get(unidad or "", 1.0)


def _orden_rangos(niveles: list[str]) -> list[str] | None:
    """Orden de niveles que son rangos numéricos sin solaparse, o ``None``."""
    if len(niveles) < 3:
        return None
    intervalos = []
    for nivel in niveles:
        m = _RE_RANGO.match(_normalizar(nivel))
        if m is None:
            return None
        pre, pos = m.group("pre"), m.group("pos")
        a = _numero_rango(m.group("a"), m.group("ua") or m.group("ub"))
        b = _numero_rango(m.group("b"), m.group("ub") or m.group("ua")) if m.group("b") else None
        if pre in ("<", "<=", "menos de", "hasta", "under", "below", "less than"):
            bajo, alto = -math.inf, a
        elif pre in (">", ">=", "mas de", "desde", "over", "above", "more than") or pos:
            bajo, alto = a, math.inf
        elif b is not None:
            bajo, alto = a, b
        else:
            return None  # un número suelto no es un rango
        if bajo > alto:
            return None
        intervalos.append((bajo, alto, nivel))
    intervalos.sort()
    for (_, alto, _), (bajo, _, _) in zip(intervalos, intervalos[1:]):
        if bajo < alto:
            return None
    return [nivel for _, _, nivel in intervalos]


def _orden_sufijos(niveles: list[str]) -> list[str] | None:
    if len(niveles) < 3:
        return None
    partes = [_RE_SUFIJO_NUMERICO.match(nivel.strip()) for nivel in niveles]
    if all(partes) and len({_normalizar(p.group("prefijo")) for p in partes}) == 1 and partes[0].group("prefijo").strip():
        return sorted(niveles, key=lambda nivel: int(_RE_SUFIJO_NUMERICO.match(nivel.strip()).group("n")))
    normal = [_normalizar(nivel) for nivel in niveles]
    if all(x in _ROMANOS for x in normal):
        return sorted(niveles, key=lambda nivel: _ROMANOS.index(_normalizar(nivel)))
    return None


def _orden_por_vocabulario(niveles: list[str], normalizados: dict[str, str]) -> list[str]:
    rango = {"lower": 0, "low": 0, "bajo": 0, "baja": 0, "basico": 0, "basic": 0, "primero": 0, "first": 0,
             "under": 0, "below": 0, "menos": 0, "less": 0, "leve": 0, "mild": 0,
             "mid": 1, "middle": 1, "medio": 1, "media": 1, "intermedio": 1, "intermediate": 1, "segundo": 1,
             "second": 1, "moderado": 1,
             "high": 2, "higher": 2, "upper": 2, "alto": 2, "alta": 2, "avanzado": 2, "advanced": 2, "tercero": 2,
             "third": 2, "above": 2, "over": 2, "mas": 2, "more": 2, "grave": 2, "severe": 2}

    def clave(nivel: str) -> tuple[float, str]:
        palabras = re.findall(r"[a-z]+", normalizados[nivel])
        rangos = [rango[p] for p in palabras if p in rango]
        return (min(rangos) if rangos else 1.5, nivel)

    return sorted(niveles, key=clave)


# --- Fuga de información ----------------------------------------------------------------------------------------


def _fuga(a: _Analisis, datos: dict[str, Any], objetivo: pd.Series) -> list[Advertencia]:
    """Columnas que casi determinan el objetivo o cuyos faltantes dependen de él (posteriores al resultado)."""
    advertencias = []
    serie = a._serie_original
    y = objetivo
    presentes = y.notna()
    if presentes.sum() < 20 or y[presentes].nunique() < 2:
        return advertencias
    clase_mayoritaria = y[presentes].value_counts(normalize=True).iloc[0]
    # Faltantes que dependen del objetivo: la columna solo existe para una clase.
    falta = serie.isna() | serie.astype(str).str.strip().str.lower().isin(_TOKENS_FALTANTE)
    if 0.05 <= falta[presentes].mean() <= 0.95:
        tabla = pd.crosstab(falta[presentes], y[presentes])
        pureza = float(tabla.max(axis=1).sum() / tabla.values.sum())
        if pureza >= a.opciones.pureza_fuga and pureza > clase_mayoritaria + 0.02:
            texto = (f"Sus faltantes coinciden casi siempre con una clase del objetivo ({_pct(pureza, 1)} de acierto "
                     "sabiendo solo si falta): puede registrarse después del resultado.")
            if _NOMBRE_POSTERIOR.search(a.nombre):
                texto += " El nombre también sugiere algo posterior al resultado."
            advertencias.append(Advertencia("posterior_al_resultado", texto))
    # Casi determina el objetivo.
    validos = presentes & ~falta
    if validos.sum() < 20:
        return advertencias
    x = serie[validos]
    yy = y[validos]
    pureza = None
    if datos["tipo"] in (CONTINUA, DISCRETA) and yy.nunique() == 2 and pd.api.types.is_numeric_dtype(a.numeros):
        numeros = pd.to_numeric(x.astype(str).str.replace(",", ".", regex=False), errors="coerce")
        clases = sorted(yy.unique(), key=str)
        positivos = (yy == clases[1]).to_numpy()
        rangos = numeros.rank().to_numpy()
        n1, n0 = positivos.sum(), (~positivos).sum()
        if n1 and n0 and not np.isnan(rangos).any():
            auc = (rangos[positivos].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)
            if max(auc, 1 - auc) >= a.opciones.pureza_fuga:
                advertencias.append(Advertencia(
                    "fuga_informacion", f"Separa casi perfectamente las clases del objetivo (AUC {max(auc, 1 - auc):.3f}): "
                    "puede ser una copia del objetivo o un dato posterior al resultado."))
                return advertencias
    if x.nunique() <= max(2, len(x) // 10):
        tabla = pd.crosstab(x.astype(str), yy)
        pureza = float(tabla.max(axis=1).sum() / tabla.values.sum())
        if pureza >= a.opciones.pureza_fuga and pureza > clase_mayoritaria + 0.02:
            advertencias.append(Advertencia(
                "fuga_informacion", f"Casi determina el objetivo: conociendo su valor se acierta el objetivo en el "
                f"{_pct(pureza, 1)} de las filas. Puede ser una copia del objetivo o un dato posterior al resultado."))
    return advertencias


# --- Dataset ----------------------------------------------------------------------------------------------------


def _decimal_dataset(df: pd.DataFrame) -> str:
    textos = [s.dropna().astype(str).str.strip() for _, s in df.items()
              if not pd.api.types.is_numeric_dtype(s.dtype) and not pd.api.types.is_bool_dtype(s.dtype)]
    coma = sum(int(t.str.match(_RE_NUMERO_COMA).sum()) for t in textos)
    punto = sum(int(t.str.match(r"^[+-]?\d+\.\d+$").sum()) for t in textos)
    return "," if coma > punto else "."


def _candidatas_objetivo(df: pd.DataFrame, columnas: list[ColumnaSugerida]) -> list[CandidataObjetivo]:
    candidatas = []
    ultima = str(df.columns[-1]) if len(df.columns) else None
    for c in columnas:
        if c.tipo in TIPOS_EXCLUIDOS or c.tipo == FECHA or c.valores_distintos < 2 or c.valores_distintos > 10:
            continue
        if c.tipo not in (BINARIA, NOMINAL, ORDINAL):
            continue
        motivos, puntos = [], 0
        if c.tipo == BINARIA:
            motivos.append("Es binaria.")
            puntos += 2
        else:
            motivos.append(f"Tiene {c.valores_distintos} clases.")
            puntos += 1
        if _NOMBRE_OBJETIVO.search(c.nombre):
            motivos.append("El nombre sugiere un resultado.")
            puntos += 2
        if c.nombre == ultima:
            motivos.append("Es la última columna.")
            puntos += 1
        if puntos >= 3:
            candidatas.append((-puntos, c.nombre, CandidataObjetivo(c.nombre, motivos)))
    return [c for _, _, c in sorted(candidatas, key=lambda x: (x[0], x[1]))][:5]


def sugerir_esquema(
    df: pd.DataFrame, opciones: OpcionesEsquema | None = None, formato: FormatoDetectado | None = None
) -> EsquemaSugerido:
    """Tipo sugerido de cada columna de ``df`` con su confianza, motivos y, si hay duda, una pregunta."""
    opciones = opciones or OpcionesEsquema()
    decimal = formato.separador_decimal if formato is not None else _decimal_dataset(df)
    objetivo = None
    nombres = [str(c) for c in df.columns]
    if opciones.objetivo is not None and opciones.objetivo in nombres:
        objetivo = df.iloc[:, nombres.index(opciones.objetivo)]
        objetivo = objetivo.where(~objetivo.astype(str).str.strip().str.lower().isin(_TOKENS_FALTANTE))
    columnas = []
    for i, nombre in enumerate(nombres):
        serie = df.iloc[:, i]
        analisis = _Analisis(nombre, serie, opciones, decimal)
        analisis._serie_original = serie
        columnas.append(_sugerir_columna(analisis, objetivo, nombre == opciones.objetivo))
    columnas = _aplicar_presupuesto(columnas, df, opciones)
    return EsquemaSugerido(columnas=columnas, filas=len(df), formato=formato,
                           candidatas_objetivo=_candidatas_objetivo(df, columnas), objetivo=opciones.objetivo)


def detectar_formato(contenido: bytes) -> tuple[FormatoDetectado, str]:
    """Codificación, separador y separador decimal de un CSV; devuelve también el texto decodificado."""
    from pcapp_nucleo.carga import detectar_codificacion, detectar_separador
    from pcapp_nucleo.configuracion import ConfiguracionValidacion

    configuracion = ConfiguracionValidacion()
    codificacion = detectar_codificacion(contenido, configuracion.codificaciones_csv)
    texto = contenido.decode(codificacion)
    con_bom = contenido.startswith(b"\xef\xbb\xbf")
    separador = detectar_separador(texto, configuracion.separadores_csv, configuracion.filas_muestra_separador)
    crudo = pd.read_csv(io.StringIO(texto), sep=separador, dtype=str, keep_default_na=False)
    decimal = _decimal_dataset(crudo)
    nombre_codificacion = "utf-8" if codificacion in ("utf-8-sig", "utf-8") else codificacion
    return FormatoDetectado(separador, nombre_codificacion, decimal, con_bom), texto


def sugerir_esquema_archivo(ruta: str | Path, opciones: OpcionesEsquema | None = None,
                            hoja: str | None = None) -> EsquemaSugerido:
    """Como ``sugerir_esquema``, leyendo el archivo como texto: ve "NA", "-" o celdas vacías tal como están."""
    ruta = Path(ruta)
    if ruta.suffix.lower() == ".csv":
        formato, texto = detectar_formato(ruta.read_bytes())
        df = pd.read_csv(io.StringIO(texto), sep=formato.separador, dtype=str, keep_default_na=False)
        return sugerir_esquema(df, opciones, formato)
    from pcapp_nucleo.carga import cargar_excel

    return sugerir_esquema(cargar_excel(ruta, hoja), opciones, None)


# --- Aplicación a las decisiones de preparación -----------------------------------------------------------------

POLITICAS_ESQUEMA = ("aplicar_confianza_alta", "exigir_todo")
POLITICA_SUGERIDA = "aplicar_confianza_alta"  # la que usan la app y `pcapp plantilla`


class ErrorEsquema(Exception):
    """Faltan decisiones de esquema o una decisión no es aplicable. ``pendientes`` son las columnas que preguntan."""

    def __init__(self, mensaje: str, pendientes: list[ColumnaSugerida] | None = None) -> None:
        super().__init__(mensaje)
        self.pendientes = pendientes or []


@dataclass(frozen=True)
class ColumnaAplicada:
    columna: str
    tratamiento: str
    origen: str  # explicita | sugerencia | identidad
    sugerida: ColumnaSugerida
    nota: str | None = None  # p. ej. por qué no se pudo aplicar


@dataclass(frozen=True)
class ResultadoEsquema:
    decisiones: Any  # DecisionesUsuario
    aplicadas: list[ColumnaAplicada]
    pendientes: list[ColumnaSugerida]
    identidad_incluida: list[str]
    logaritmos_quitados: list[str]


def describir_pendientes(pendientes: list[ColumnaSugerida]) -> str:
    lineas = []
    for c in pendientes:
        opciones = ", ".join(o.valor for o in c.pregunta.opciones) if c.pregunta else ", ".join(TRATAMIENTOS)
        texto = c.pregunta.texto if c.pregunta else f"¿Qué hacer con '{c.nombre}'?"
        lineas.append(f"- {c.nombre} ({c.tipo}, confianza {c.confianza}): {texto} Opciones: {opciones}.")
    return "\n".join(lineas)


def _clave(valor: Any) -> str:
    return _normalizar(str(_nativo(valor)))


def _orden_ascendente(valores: list[Any]) -> list[Any]:
    numeros = [v for v in valores if isinstance(v, (int, float))]
    textos = sorted((v for v in valores if not isinstance(v, (int, float))), key=str)
    return sorted(numeros) + textos


def _valores_reales(serie: pd.Series) -> list[Any]:
    """Valores distintos sin los textos centinela que la preparación convierte en faltantes ("NA", "?", "-")."""
    from pcapp_nucleo.configuracion import ConfiguracionValidacion

    centinelas = set(ConfiguracionValidacion().valores_centinela_faltantes)
    return sorted({_nativo(v) for v in serie.dropna().unique() if str(v).strip() not in centinelas}, key=str)


def _codificacion_ordinal(columna: str, serie: pd.Series, orden: list[Any]):
    from pcapp_nucleo.preparacion import Codificacion

    rango: dict[str, int] = {}
    for posicion, valor in enumerate(orden):
        rango.setdefault(_clave(valor), posicion)
    crudos = _valores_reales(serie)
    sin_lugar = [v for v in crudos if _clave(v) not in rango]
    if sin_lugar:
        raise ErrorEsquema(f"El orden de '{columna}' no incluye los valores: {', '.join(map(str, sin_lugar[:10]))}.")
    if len({_clave(v) for v in crudos}) == len(crudos):
        return Codificacion("ordinal", orden=sorted(crudos, key=lambda v: rango[_clave(v)]))
    # Variantes de escritura del mismo nivel ("Bajo", "bajo "): cada una toma la posición de su nivel.
    niveles = sorted({rango[_clave(v)] for v in crudos})
    return Codificacion("agrupacion", grupos={v: niveles.index(rango[_clave(v)]) for v in crudos})


def _codificacion_binaria(columna: str, serie: pd.Series):
    from pcapp_nucleo.preparacion import Codificacion

    crudos = _valores_reales(serie)
    if len(crudos) == 2:
        return Codificacion("binaria")
    claves = sorted({_clave(v) for v in crudos})
    if len(claves) != 2:
        raise ErrorEsquema(f"'{columna}' tiene {len(claves)} valores distintos: no puede codificarse como binaria.")
    return Codificacion("agrupacion", grupos={v: claves.index(_clave(v)) for v in crudos})


def aplicar_esquema(
    decisiones: Any,
    esquema: EsquemaSugerido,
    datos: pd.DataFrame,
    objetivo: str,
    elecciones: dict[str, str] | None = None,
    ordenes: dict[str, list[Any]] | None = None,
    politica: str | None = None,
    prellenar: bool = False,
    logaritmos_explicitos: set[str] | frozenset[str] = frozenset(),
    columnas_decididas: set[str] | frozenset[str] = frozenset(),
) -> ResultadoEsquema:
    """Superpone el esquema a unas ``DecisionesUsuario`` (las que salen de los hallazgos de la revisión).

    - ``elecciones`` ({columna: tratamiento}) son decisiones explícitas y siempre se aplican.
    - Sin decisión explícita, los identificadores y datos personales se excluyen siempre.
    - ``politica``:
        - ``None``: solo lo anterior; el resto de columnas queda como lo dejaron los hallazgos;
        - ``aplicar_confianza_alta``: aplica las sugerencias que no preguntan; si alguna columna pregunta y no tiene
          elección, ``ErrorEsquema`` con la lista de columnas y sus preguntas;
        - ``exigir_todo``: toda columna (menos el objetivo y las de identidad) necesita una elección.
    - ``prellenar`` (la app): aplica todas las sugerencias, también la opción sugerida de las columnas que
      preguntan; esas quedan en ``pendientes`` hasta que se elijan explícitamente (no falla).
    - Un logaritmo que no se eligió explícitamente se quita si la columna no es una cantidad con confianza alta.
    - ``columnas_decididas``: columnas cuyo tipo ya se eligió explícitamente en un hallazgo de la revisión
      (codificación, excluir...): se respetan y no preguntan (salvo identidad, que se excluye igual).
    """
    from dataclasses import replace

    from pcapp_nucleo.preparacion import Codificacion

    elecciones = dict(elecciones or {})
    ordenes = dict(ordenes or {})
    if politica is not None and politica not in POLITICAS_ESQUEMA:
        raise ErrorEsquema(f"Política de esquema desconocida: {politica!r}. Opciones: {', '.join(POLITICAS_ESQUEMA)}.")
    nombres = [str(c) for c in datos.columns]
    desconocidas = sorted((set(elecciones) | set(ordenes)) - set(nombres))
    if desconocidas:
        raise ErrorEsquema(f"Columnas desconocidas en el esquema: {', '.join(desconocidas)}.")
    if objetivo in elecciones:
        raise ErrorEsquema(f"El objetivo '{objetivo}' no lleva decisión de esquema.")
    for columna, tratamiento in elecciones.items():
        if tratamiento not in TRATAMIENTOS:
            raise ErrorEsquema(f"Tratamiento no válido para '{columna}': {tratamiento!r}. Opciones: "
                               f"{', '.join(TRATAMIENTOS)}.")

    excluidas = list(decisiones.columnas_excluidas)
    codificaciones = dict(decisiones.codificaciones)
    logaritmos = list(decisiones.logaritmos)
    fechas = list(decisiones.columnas_fecha_disponibles)
    aplicadas: list[ColumnaAplicada] = []
    pendientes: list[ColumnaSugerida] = []
    identidad: list[str] = []
    quitados: list[str] = []
    automatico = politica == "aplicar_confianza_alta" or prellenar

    for sugerida in esquema.columnas:
        columna = sugerida.nombre
        if columna == objetivo or columna not in nombres:
            continue
        if columna in elecciones:
            tratamiento, origen = elecciones[columna], "explicita"
        elif sugerida.tipo in TIPOS_IDENTIDAD and columna not in columnas_decididas:
            tratamiento, origen = T_EXCLUIR, "identidad"
        elif columna in columnas_decididas:
            tratamiento, origen = None, None
        elif politica == "exigir_todo":
            pendientes.append(sugerida)
            tratamiento, origen = (sugerida.pregunta.sugerida if sugerida.pregunta else sugerida.tratamiento,
                                   "sugerencia") if prellenar else (None, None)
        elif sugerida.requiere_decision and automatico:
            pendientes.append(sugerida)
            tratamiento, origen = (sugerida.pregunta.sugerida, "sugerencia") if prellenar else (None, None)
        elif automatico:
            tratamiento, origen = sugerida.tratamiento, "sugerencia"
        else:
            tratamiento, origen = None, None

        cantidad_segura = sugerida.tipo in (CONTINUA, DISCRETA) and sugerida.confianza == ALTA
        if columna in logaritmos and columna not in logaritmos_explicitos and (
                not cantidad_segura or tratamiento not in (None, T_NUMERICA)):
            logaritmos.remove(columna)
            quitados.append(columna)
        if tratamiento is None:
            continue
        if origen == "explicita" and sugerida.tipo in TIPOS_IDENTIDAD and tratamiento not in (T_EXCLUIR, T_FECHA):
            identidad.append(columna)

        serie = datos.iloc[:, nombres.index(columna)]
        nota = None
        if tratamiento == T_FECHA:
            # Como hasta ahora: nunca es variable de PC; queda disponible para una separación temporal.
            if columna not in fechas:
                fechas.append(columna)
            codificaciones.pop(columna, None)
            aplicadas.append(ColumnaAplicada(columna, tratamiento, origen, sugerida))
            continue
        if tratamiento == T_EXCLUIR:
            if columna not in excluidas:
                excluidas.append(columna)
            codificaciones.pop(columna, None)
            aplicadas.append(ColumnaAplicada(columna, tratamiento, origen, sugerida))
            continue
        if tratamiento == T_NUMERICA:
            if not pd.api.types.is_numeric_dtype(serie.dtype) or pd.api.types.is_bool_dtype(serie.dtype):
                nota = ("Los valores no se cargan como números (p. ej. por la coma decimal): se mantiene la decisión "
                        "anterior para esta columna.")
                aplicadas.append(ColumnaAplicada(columna, tratamiento, origen, sugerida, nota))
                continue
            codificaciones.pop(columna, None)
        elif tratamiento == T_ONE_HOT:
            codificaciones[columna] = Codificacion("one_hot")
        elif tratamiento == T_AGRUPAR:
            # Con el número de categorías de la sugerencia (puede haberlo recortado el presupuesto de columnas).
            maximo = (sugerida.agrupacion_sugerida or {}).get("maximo_niveles")
            codificaciones[columna] = Codificacion(T_AGRUPAR, maximo_niveles=maximo)
        elif tratamiento == T_BINARIA:
            codificaciones[columna] = _codificacion_binaria(columna, serie)
        elif tratamiento == T_ORDINAL:
            orden = ordenes.get(columna) or sugerida.orden_sugerido
            if not orden:
                orden = _orden_ascendente(sorted({_nativo(v) for v in serie.dropna().unique()}, key=str))
                nota = "Sin orden sugerido: se usa el orden ascendente de los valores."
            codificaciones[columna] = _codificacion_ordinal(columna, serie, list(orden))
        if columna in excluidas:
            excluidas.remove(columna)
        if columna in fechas:
            fechas.remove(columna)
        if tratamiento != T_NUMERICA and columna in logaritmos:
            logaritmos.remove(columna)
            if columna not in quitados:
                quitados.append(columna)
        aplicadas.append(ColumnaAplicada(columna, tratamiento, origen, sugerida, nota))

    if pendientes and not prellenar:
        raise ErrorEsquema(
            f"{len(pendientes)} columnas necesitan una decisión explícita en 'esquema.decisiones' "
            f"(política {politica}):\n" + describir_pendientes(pendientes), pendientes)
    nuevas = replace(decisiones, columnas_excluidas=excluidas, codificaciones=codificaciones, logaritmos=logaritmos,
                     columnas_fecha_disponibles=fechas)
    return ResultadoEsquema(nuevas, aplicadas, pendientes, identidad, quitados)


def esquema_a_diccionario(esquema: EsquemaSugerido) -> dict[str, Any]:
    from pcapp_nucleo.utilidades import a_diccionario_serializable

    # Solo los campos de las dataclasses (la API los refleja tal cual): "requiere decisión" es tener pregunta.
    return a_diccionario_serializable(esquema)


def esquema_desde_diccionario(datos: dict[str, Any]) -> EsquemaSugerido:
    def columna(c: dict[str, Any]) -> ColumnaSugerida:
        pregunta = c.get("pregunta")
        return ColumnaSugerida(
            nombre=c["nombre"], tipo=c["tipo"], confianza=c["confianza"], motivos=list(c["motivos"]),
            tratamiento=c["tratamiento"], subtipo=c.get("subtipo"),
            pregunta=Pregunta(pregunta["texto"], [OpcionPregunta(**o) for o in pregunta["opciones"]],
                              pregunta["sugerida"]) if pregunta else None,
            orden_sugerido=c.get("orden_sugerido"), confianza_orden=c.get("confianza_orden"),
            faltantes_detectados=[FaltanteDetectado(**f) for f in c.get("faltantes_detectados", [])],
            advertencias=[Advertencia(**a) for a in c.get("advertencias", [])],
            valores_distintos=c.get("valores_distintos", 0), filas_no_faltantes=c.get("filas_no_faltantes", 0),
            agrupacion_sugerida=c.get("agrupacion_sugerida"),
        )

    formato = datos.get("formato")
    return EsquemaSugerido(
        columnas=[columna(c) for c in datos["columnas"]], filas=datos["filas"],
        formato=FormatoDetectado(**formato) if formato else None,
        candidatas_objetivo=[CandidataObjetivo(**c) for c in datos.get("candidatas_objetivo", [])],
        objetivo=datos.get("objetivo"),
    )


# --- Decisiones sugeridas completas (app y terminal) ------------------------------------------------------------

# Elecciones de esquema junto a las de hallazgos: ``{"esquema:<columna>": tratamiento}``.
PREFIJO_ELECCION = "esquema:"


def separar_elecciones_esquema(elecciones: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Divide en (acciones de hallazgos, ``{columna: tratamiento}`` del esquema)."""
    hallazgos: dict[str, str] = {}
    tipos: dict[str, str] = {}
    for identificador, accion in elecciones.items():
        if identificador.startswith(PREFIJO_ELECCION):
            tipos[identificador[len(PREFIJO_ELECCION):]] = accion
        else:
            hallazgos[identificador] = accion
    return hallazgos, tipos


# Hallazgos cuya acción decide qué es la columna (su tipo o si se usa).
_HALLAZGOS_DE_TIPO = ("variable_categorica", "posible_variable_ordinal", "constante", "posible_identificador",
                      "texto_libre", "posible_fecha")


def columnas_decididas_en_hallazgos(informe: Any, elecciones_hallazgos: dict[str, str]) -> set[str]:
    """Columnas con una elección explícita en un hallazgo que decide su tipo: el esquema no las cambia."""
    return {
        h.columnas_involucradas[0] for h in informe.hallazgos
        if str(getattr(h.tipo, "value", h.tipo)) in _HALLAZGOS_DE_TIPO and h.identificador in elecciones_hallazgos
    }


def logaritmos_elegidos(informe: Any, elecciones_hallazgos: dict[str, str]) -> set[str]:
    return {
        h.columnas_involucradas[0] for h in informe.hallazgos
        if str(getattr(h.tipo, "value", h.tipo)) == "asimetria_fuerte"
        and elecciones_hallazgos.get(h.identificador) == "aplicar_logaritmo"
    }


def decisiones_sugeridas(informe: Any, datos: pd.DataFrame, elecciones: dict[str, str] | None = None,
                         esquema: EsquemaSugerido | None = None) -> ResultadoEsquema:
    """Las decisiones que proponen la app (pantalla de decisiones) y ``pcapp plantilla``: las acciones de los
    hallazgos (``aplicar_elecciones``) con el esquema sugerido encima, prellenado. Las columnas que preguntan y no
    tienen elección quedan en ``pendientes``.

    Raises:
        ErrorEleccion: una acción de hallazgo no es válida.
        ErrorEsquema: una elección de esquema no es válida.
    """
    from pcapp_nucleo.plantilla import aplicar_elecciones

    hallazgos, tipos = separar_elecciones_esquema(dict(elecciones or {}))
    decisiones = aplicar_elecciones(informe, hallazgos)
    if esquema is None:
        esquema = sugerir_esquema(datos, OpcionesEsquema(objetivo=informe.objetivo))
    resultado = aplicar_esquema(decisiones, esquema, datos, informe.objetivo, elecciones=tipos, prellenar=True,
                                logaritmos_explicitos=logaritmos_elegidos(informe, hallazgos),
                                columnas_decididas=columnas_decididas_en_hallazgos(informe, hallazgos))
    # La política queda escrita en las decisiones (sin cambiar su formato): app y plantilla usan siempre la misma.
    nota = (f"Tipos de columna: política {POLITICA_SUGERIDA} (se aplican las sugerencias de confianza alta); "
            f"{len(tipos)} con tratamiento elegido a mano")
    if resultado.pendientes:
        nota += (f"; {len(resultado.pendientes)} por confirmar, con la opción sugerida: "
                 + ", ".join(c.nombre for c in resultado.pendientes))
    resultado.decisiones.notas.append(nota + ".")
    posteriores = [c.nombre for c in esquema.columnas if c.nombre != informe.objetivo
                   and c.nombre not in resultado.decisiones.columnas_excluidas
                   and any(a.codigo == "posterior_al_resultado" for a in c.advertencias)]
    if posteriores:
        # Nunca en silencio: se propone; quien entrena decide si las declara en pc.posible_fuga.
        resultado.decisiones.notas.append(
            "Posible fuga temporal (se propone declararlas en pc.posible_fuga del decisiones.json de entrenar): "
            + ", ".join(posteriores) + ". La revisión las marca como posteriores al resultado.")
    return resultado
