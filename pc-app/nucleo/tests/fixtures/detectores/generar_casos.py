"""Genera el corpus sintético de ``sugerir_esquema``: un CSV y un JSON de expectativas por caso.

    python tests/fixtures/detectores/generar_casos.py

Todo es inventado (semilla fija): nombres, correos, teléfonos y documentos se construyen con listas y
números aleatorios; no hay datos de personas reales. Los CSV se escriben byte a byte (separador,
codificación y BOM controlados); ``.gitattributes`` marca la carpeta ``casos`` como binaria para que git no
cambie los fines de línea ni la codificación.

Formato del JSON de cada caso::

    {"descripcion": ..., "objetivo": "col" | null,
     "formato": {"separador": ";", "codificacion": ["cp1252"], "separador_decimal": ","},   # opcional
     "columnas": {"col": {
         "tipo": "nominal",                 # tipo correcto
         "tipos_aceptables": [...],         # opcional: otros tipos defendibles (ambigüedad real)
         "confianza_minima": "alta|media|baja",
         "ambigua": true,                   # opcional: debe llegar con confianza media/baja y una pregunta
         "excluida": true,                  # opcional: debe quedar excluida por defecto
         "orden": [...],                    # opcional: orden sugerido esperado
         "faltantes": [...],                # opcional: faltantes disfrazados que deben detectarse
         "advertencias": [...]}}}           # opcional: códigos de advertencia esperados
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from pathlib import Path

import numpy as np

CARPETA = Path(__file__).parent / "casos"

NOMBRES = ["Juan", "María", "Carlos", "Ana", "Luis", "Laura", "Andrés", "Camila", "Jorge", "Valentina", "Diego",
           "Daniela", "Felipe", "Sofía", "Santiago", "Paula", "Miguel", "Natalia", "Julián", "Carolina", "Sebastián",
           "Juliana", "David", "Mariana", "Alejandro"]
SEGUNDOS = ["Andrés", "José", "Fernanda", "Alejandra", "Eduardo", "Isabel", "Antonio", "Lucía"]
APELLIDOS = ["Pérez", "Gómez", "Rodríguez", "Martínez", "García", "López", "Hernández", "Díaz", "Moreno",
             "Álvarez", "Romero", "Torres", "Ramírez", "Vargas", "Castro", "Rojas", "Ortiz", "Suárez", "Jiménez",
             "Muñoz", "Restrepo", "Ospina", "Cárdenas", "Quintero", "Salazar", "Mejía", "Arango", "Zapata"]
DOMINIOS = ["correo.com", "ejemplo.org", "mail.co", "universidad.edu.co", "dominio.net"]


def _rng(semilla: int) -> np.random.Generator:
    return np.random.default_rng(semilla)


def _codigos(rng, valores, n, alfa=0.6):
    """Códigos con frecuencias muy desiguales y sin relación con su valor."""
    pesos = rng.dirichlet(np.full(len(valores), alfa))
    return [str(v) for v in rng.choice(valores, n, p=pesos)]


def _escribir(nombre: str, columnas: dict[str, list[str]], esperado: dict, separador: str = ",",
              codificacion: str = "utf-8", bom: bool = False) -> None:
    salida = io.StringIO()
    escritor = csv.writer(salida, delimiter=separador, lineterminator="\n")
    nombres = list(columnas)
    escritor.writerow(nombres)
    for fila in zip(*(columnas[c] for c in nombres)):
        escritor.writerow(fila)
    datos = salida.getvalue().encode(codificacion)
    if bom:
        datos = b"\xef\xbb\xbf" + datos
    (CARPETA / f"{nombre}.csv").write_bytes(datos)
    (CARPETA / f"{nombre}.json").write_text(json.dumps(esperado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def caso_codigos_categoria() -> None:
    rng, n = _rng(1), 600
    estado_civil = rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.885, 0.086, 0.002, 0.02, 0.006, 0.001])
    nacionalidad = np.where(rng.random(n) < 0.93, 1, rng.integers(2, 22, n))
    columnas = {
        "programa": _codigos(rng, [33, 171, 8014, 9003, 9070, 9085, 9119, 9130, 9147, 9238, 9254, 9500, 9556,
                                   9670, 9773, 9853, 9991], n),
        "estado_civil": [str(v) for v in estado_civil],
        "nacionalidad": [str(v) for v in nacionalidad],
        "modo_ingreso": _codigos(rng, [1, 2, 5, 7, 10, 15, 16, 17, 18, 26, 27, 39, 42, 43, 44, 51, 53, 57], n),
        "ocupacion_madre": _codigos(rng, sorted(rng.choice(np.arange(0, 196), 30, replace=False)), n, 0.4),
        "resultado": list(rng.choice(["Graduado", "Desertor"], n, p=[0.6, 0.4])),
    }
    _escribir("codigos_categoria", columnas, {
        "descripcion": "Códigos numéricos que son categorías: programa, estado civil 1-6, nacionalidad 1-21 con un "
                       "valor dominante, modo de ingreso y ocupación.",
        "objetivo": "resultado",
        "columnas": {
            "programa": {"tipo": "nominal", "confianza_minima": "media"},
            "estado_civil": {"tipo": "nominal", "confianza_minima": "baja", "ambigua": True},
            "nacionalidad": {"tipo": "nominal", "confianza_minima": "baja", "ambigua": True},
            "modo_ingreso": {"tipo": "nominal", "confianza_minima": "media"},
            "ocupacion_madre": {"tipo": "nominal", "confianza_minima": "media"},
            "resultado": {"tipo": "binaria", "confianza_minima": "alta"},
        },
    })


def caso_enteros_cantidades() -> None:
    rng, n = _rng(2), 500
    edad = np.clip(17 + rng.gamma(2.0, 2.5, n), 17, 60).round().astype(int)
    horas = np.clip(rng.normal(15, 6, n), 0, 40).round().astype(int)
    creditos = np.clip(rng.normal(18, 3, n), 6, 30).round().astype(int)
    columnas = {
        "edad": [str(v) for v in edad],
        "materias_reprobadas": [str(v) for v in np.clip(rng.poisson(0.8, n), 0, 8)],
        "hijos": [str(v) for v in np.clip(rng.poisson(0.5, n), 0, 5)],
        "horas_estudio": [str(v) for v in horas],
        "estrato": [str(v) for v in rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.15, 0.35, 0.3, 0.12, 0.05, 0.03])],
        "creditos_inscritos": [str(v) for v in creditos],
    }
    _escribir("enteros_cantidades", columnas, {
        "descripcion": "Enteros que son cantidades reales; los conteos pequeños y el estrato son ambiguos entre "
                       "cantidad discreta y escala ordinal.",
        "objetivo": None,
        "columnas": {
            "edad": {"tipo": "discreta", "confianza_minima": "alta"},
            "materias_reprobadas": {"tipo": "discreta", "tipos_aceptables": ["ordinal"], "confianza_minima": "baja",
                                    "ambigua": True},
            "hijos": {"tipo": "discreta", "tipos_aceptables": ["ordinal"], "confianza_minima": "baja", "ambigua": True},
            "horas_estudio": {"tipo": "discreta", "confianza_minima": "alta"},
            "estrato": {"tipo": "ordinal", "tipos_aceptables": ["discreta"], "confianza_minima": "baja",
                        "ambigua": True},
            "creditos_inscritos": {"tipo": "discreta", "confianza_minima": "alta"},
        },
    })


def caso_ordinales_texto() -> None:
    rng, n = _rng(3), 400
    sucio = ["Bajo", "bajo ", " MEDIO", "medio", "Alto", "alto"]
    columnas = {
        "satisfaccion": list(rng.choice(["Muy bajo", "Bajo", "Medio", "Alto", "Muy alto"], n)),
        "frecuencia": list(rng.choice(["Nunca", "A veces", "Siempre"], n)),
        "acuerdo": list(rng.choice(["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"], n)),
        "calidad": list(rng.choice(["malo", "regular", "bueno", "excelente"], n)),
        "nivel_sucio": list(rng.choice(sucio, n)),
        "categoria_premio": list(rng.choice(["Bronce", "Plata", "Oro", "Platino"], n)),
        "ingreso_rango": list(rng.choice(["<20k", "20k-40k", "40k-60k", "60k+"], n)),
        "rango_edad": list(rng.choice(["0-5", "6-10", "11-15", "16-20"], n)),
        "puntaje_texto": [f" {v} " for v in rng.integers(20, 100, n)],
        "nivel_curso": list(rng.choice(["Nivel 1", "Nivel 2", "Nivel 3", "Nivel 4", "Nivel 5"], n)),
    }
    _escribir("ordinales_texto", columnas, {
        "descripcion": "Escalas en texto: conocidas (ES/EN), con niveles faltantes, con espacios y mayúsculas "
                       "inconsistentes, desconocidas, rangos y números guardados como texto.",
        "objetivo": None,
        "columnas": {
            "satisfaccion": {"tipo": "ordinal", "confianza_minima": "alta",
                             "orden": ["Muy bajo", "Bajo", "Medio", "Alto", "Muy alto"]},
            "frecuencia": {"tipo": "ordinal", "confianza_minima": "alta", "orden": ["Nunca", "A veces", "Siempre"]},
            "acuerdo": {"tipo": "ordinal", "confianza_minima": "alta",
                        "orden": ["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"]},
            "calidad": {"tipo": "ordinal", "confianza_minima": "alta",
                        "orden": ["malo", "regular", "bueno", "excelente"]},
            "nivel_sucio": {"tipo": "ordinal", "confianza_minima": "media", "orden": ["bajo", "medio", "alto"]},
            "categoria_premio": {"tipo": "ordinal", "tipos_aceptables": ["nominal"], "confianza_minima": "baja",
                                 "ambigua": True},
            "ingreso_rango": {"tipo": "ordinal", "confianza_minima": "alta",
                              "orden": ["<20k", "20k-40k", "40k-60k", "60k+"]},
            "rango_edad": {"tipo": "ordinal", "confianza_minima": "alta", "orden": ["0-5", "6-10", "11-15", "16-20"]},
            "puntaje_texto": {"tipo": "discreta", "confianza_minima": "media"},
            "nivel_curso": {"tipo": "ordinal", "confianza_minima": "media",
                            "orden": ["Nivel 1", "Nivel 2", "Nivel 3", "Nivel 4", "Nivel 5"]},
        },
    })


def caso_binarias() -> None:
    rng, n = _rng(4), 300
    columnas = {
        "beca": list(rng.choice(["sí", "no"], n)),
        "trabaja": [str(v) for v in rng.integers(0, 2, n)],
        "repitente": list(rng.choice(["True", "False"], n)),
        "transporte": list(rng.choice(["S", "N"], n)),
        "resultado": list(rng.choice(["Graduate", "Dropout"], n)),
        "deporte": list(rng.choice(["Sí", "si", "No", "no "], n)),
        "sexo": list(rng.choice(["F", "M"], n)),
    }
    _escribir("binarias", columnas, {
        "descripcion": "Binarias en todas sus formas; 'deporte' mezcla mayúsculas, tildes y espacios.",
        "objetivo": None,
        "columnas": {
            "beca": {"tipo": "binaria", "confianza_minima": "alta"},
            "trabaja": {"tipo": "binaria", "confianza_minima": "alta"},
            "repitente": {"tipo": "binaria", "confianza_minima": "alta"},
            "transporte": {"tipo": "binaria", "confianza_minima": "alta"},
            "resultado": {"tipo": "binaria", "confianza_minima": "alta"},
            "deporte": {"tipo": "binaria", "confianza_minima": "media"},
            "sexo": {"tipo": "binaria", "confianza_minima": "alta"},
        },
    })


def caso_fechas() -> None:
    rng, n = _rng(5), 200
    base = np.datetime64("2020-01-01")
    dias = base + rng.integers(0, 1400, n).astype("timedelta64[D]")
    fechas = [str(d) for d in dias]  # aaaa-mm-dd

    def formato(f, patron):
        a, m, d = f.split("-")
        return patron.format(a=a, m=m, d=d)

    ambiguas = [f"{rng.integers(1, 13):02d}/{rng.integers(1, 13):02d}/{rng.integers(2019, 2024)}" for _ in range(n)]
    columnas = {
        "fecha_iso": fechas,
        "fecha_dmy": [formato(f, "{d}/{m}/{a}") for f in fechas],
        "fecha_mdy": [formato(f, "{m}/{d}/{a}") for f in fechas],
        "fecha_ambigua": ambiguas,
        "fecha_hora": [f"{f} {rng.integers(0, 24):02d}:{rng.integers(0, 60):02d}" for f in fechas],
    }
    _escribir("fechas", columnas, {
        "descripcion": "Fechas en varios formatos; 'fecha_ambigua' tiene todos los días <= 12 (dd/mm o mm/dd).",
        "objetivo": None,
        "columnas": {
            "fecha_iso": {"tipo": "fecha", "confianza_minima": "alta", "excluida": True},
            "fecha_dmy": {"tipo": "fecha", "confianza_minima": "alta", "excluida": True},
            "fecha_mdy": {"tipo": "fecha", "confianza_minima": "alta", "excluida": True},
            "fecha_ambigua": {"tipo": "fecha", "confianza_minima": "media", "ambigua": True},
            "fecha_hora": {"tipo": "fecha", "confianza_minima": "alta", "excluida": True},
        },
    })


def caso_decimal_coma_latin1() -> None:
    rng, n = _rng(6), 250
    ciudades = ["Bogotá", "Medellín", "Cúcuta", "Ibagué", "Montería", "Popayán", "Neiva", "Sincelejo", "Riohacha",
                "Pasto"]
    columnas = {
        "estatura": [f"{v:.2f}".replace(".", ",") for v in rng.normal(1.68, 0.09, n)],
        "promedio": [f"{v:.1f}".replace(".", ",") for v in np.clip(rng.normal(3.6, 0.5, n), 0, 5)],
        "ciudad": list(rng.choice(ciudades, n)),
        "ingreso": [f"{int(v):,}".replace(",", ".") + ",00" for v in rng.lognormal(14, 0.5, n)],
    }
    _escribir("decimal_coma_latin1", columnas, {
        "descripcion": "Separador ';', coma decimal (también con puntos de miles) y codificación latin-1.",
        "objetivo": None,
        "formato": {"separador": ";", "codificacion": ["cp1252", "latin-1"], "separador_decimal": ","},
        "columnas": {
            "estatura": {"tipo": "continua", "confianza_minima": "alta"},
            "promedio": {"tipo": "continua", "confianza_minima": "alta"},
            "ciudad": {"tipo": "nominal", "confianza_minima": "alta"},
            "ingreso": {"tipo": "continua", "tipos_aceptables": ["discreta"], "confianza_minima": "alta"},
        },
    }, separador=";", codificacion="latin-1")


def caso_utf8_bom() -> None:
    rng, n = _rng(7), 150
    columnas = {
        "jornada": list(rng.choice(["Mañana", "Tarde", "Noche"], n)),
        "puntaje": [f"{v:.1f}" for v in rng.normal(65, 12, n)],
        "año_ingreso": [str(v) for v in rng.integers(2015, 2024, n)],
    }
    _escribir("utf8_bom", columnas, {
        "descripcion": "UTF-8 con BOM, separador ',' y punto decimal; la primera columna no debe llevar el BOM.",
        "objetivo": None,
        "formato": {"separador": ",", "codificacion": ["utf-8"], "separador_decimal": ".", "con_bom": True},
        "columnas": {
            "jornada": {"tipo": "nominal", "tipos_aceptables": ["ordinal"], "confianza_minima": "baja",
                        "ambigua": True},
            "puntaje": {"tipo": "continua", "confianza_minima": "alta"},
            "año_ingreso": {"tipo": "discreta", "tipos_aceptables": ["ordinal", "nominal"],
                            "confianza_minima": "baja", "ambigua": True},
        },
    }, bom=True)


def caso_faltantes_disfrazados() -> None:
    rng, n = _rng(8), 400

    def con(valores, indices, token):
        for i in indices:
            valores[i] = token
        return valores

    def elegir(k):
        return rng.choice(n, k, replace=False)

    edad = [str(v) for v in np.clip(17 + rng.gamma(2.0, 2.5, n), 17, 60).round().astype(int)]
    ingreso = [str(int(v)) for v in rng.lognormal(14, 0.5, n)]
    nota = [f"{v:.1f}" for v in np.clip(rng.normal(3.5, 0.6, n), 0, 5)]
    estrato = [str(v) for v in rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.15, 0.35, 0.3, 0.12, 0.05, 0.03])]
    ciudad = list(rng.choice(["Bogotá", "Cali", "Medellín", "Barranquilla", "Bucaramanga", "Cartagena", "Pereira",
                              "Manizales", "Armenia"], n))
    sexo = list(rng.choice(["F", "M"], n))
    columnas = {
        "edad": con(edad, elegir(12), "999"),
        "ingreso": con(ingreso, elegir(10), "-1"),
        "nota": con(con(nota, elegir(8), "NA"), elegir(6), "N/A"),
        "estrato": con(estrato, elegir(9), "-"),
        "ciudad": con(con(ciudad, elegir(7), "?"), elegir(5), ""),
        "sexo": con(sexo, elegir(4), ""),
    }
    _escribir("faltantes_disfrazados", columnas, {
        "descripcion": "Faltantes disfrazados: 999 y -1 lejos del resto, NA, N/A, -, ? y vacío.",
        "objetivo": None,
        "columnas": {
            "edad": {"tipo": "discreta", "confianza_minima": "alta", "faltantes": ["999"]},
            "ingreso": {"tipo": "discreta", "tipos_aceptables": ["continua"], "confianza_minima": "alta",
                        "faltantes": ["-1"]},
            "nota": {"tipo": "continua", "confianza_minima": "alta", "faltantes": ["NA", "N/A"]},
            "estrato": {"tipo": "ordinal", "tipos_aceptables": ["discreta"], "confianza_minima": "baja",
                        "ambigua": True, "faltantes": ["-"]},
            "ciudad": {"tipo": "nominal", "confianza_minima": "alta", "faltantes": ["?", "(vacío)"]},
            "sexo": {"tipo": "binaria", "confianza_minima": "alta", "faltantes": ["(vacío)"]},
        },
    })


def caso_identificadores() -> None:
    rng, n = _rng(9), 300
    letras = np.array(list("ABCDEFGHJKLMNPQRSTUVWXYZ"))
    alfanumericos = sorted({"".join(rng.choice(letras, 3)) + "-" + f"{rng.integers(0, 100000):05d}" for _ in range(n * 2)})
    cedulas = rng.choice(np.arange(10_000_000, 1_200_000_000), n, replace=False)
    uuids = [str(uuid.UUID(int=int(rng.integers(0, 2**62)) << 64 | int(rng.integers(0, 2**62)), version=4))
             for _ in range(n)]
    columnas = {
        "consecutivo": [str(i) for i in range(1001, 1001 + n)],
        "codigo_estudiante": list(rng.permutation(alfanumericos)[:n]),
        "uuid": uuids,
        "documento": [str(v) for v in cedulas],
        "cedula_texto": [f"CC {v:,}".replace(",", ".") for v in rng.permutation(cedulas)],
        "codigo_grupo": [str(v) for v in rng.integers(1, 6, n)],
        "id_sede": list(rng.choice(["Norte", "Sur", "Centro"], n)),
    }
    _escribir("identificadores", columnas, {
        "descripcion": "Identificadores secuenciales, alfanuméricos, UUID y documentos; 'codigo_grupo' e 'id_sede' "
                       "tienen nombre de identificador pero no lo son.",
        "objetivo": None,
        "columnas": {
            "consecutivo": {"tipo": "identificador", "confianza_minima": "alta", "excluida": True},
            "codigo_estudiante": {"tipo": "identificador", "confianza_minima": "alta", "excluida": True},
            "uuid": {"tipo": "identificador", "confianza_minima": "alta", "excluida": True},
            "documento": {"tipo": "identificador", "tipos_aceptables": ["dato_personal"], "confianza_minima": "alta",
                          "excluida": True},
            "cedula_texto": {"tipo": "dato_personal", "tipos_aceptables": ["identificador"],
                             "confianza_minima": "alta", "excluida": True},
            "codigo_grupo": {"tipo": "nominal", "tipos_aceptables": ["ordinal", "discreta"],
                             "confianza_minima": "baja", "ambigua": True},
            "id_sede": {"tipo": "nominal", "confianza_minima": "baja"},
        },
    })


def caso_datos_personales() -> None:
    rng, n = _rng(10), 300
    nombres, correos, malformados, telefonos = [], [], [], []
    for i in range(n):
        nombre = str(rng.choice(NOMBRES))
        segundo = str(rng.choice(SEGUNDOS)) if rng.random() < 0.4 else None
        a1, a2 = (str(x) for x in rng.choice(APELLIDOS, 2, replace=False))
        completo = " ".join(x for x in (nombre, segundo, a1, a2) if x)
        nombres.append(completo)
        usuario = f"{nombre.lower()}.{a1.lower()}{i}".translate(str.maketrans("áéíóúñ", "aeioun"))
        correos.append(f"{usuario}@{rng.choice(DOMINIOS)}")
        if rng.random() < 0.15:
            malformados.append(rng.choice([f"{usuario}@", f"{usuario}@correo", f"{usuario}@@correo.com"]))
        else:
            malformados.append(f"{usuario}@{rng.choice(DOMINIOS)}")
        forma = rng.integers(0, 3)
        celular = f"3{rng.integers(0, 3)}{rng.integers(0, 10)}{rng.integers(1000000, 9999999)}"
        telefonos.append([celular, f"+57 {celular[:3]} {celular[3:6]} {celular[6:]}",
                          f"601 {rng.integers(200, 799)} {rng.integers(1000, 9999)}"][forma])
    columnas = {
        "nombre_completo": nombres,
        "correo": correos,
        "correo_contacto": malformados,
        "telefono": telefonos,
        "celular_numerico": [str(3_000_000_000 + int(v)) for v in rng.choice(250_000_000, n, replace=False)],
        "programa": list(rng.choice(["Ingeniería", "Derecho", "Medicina", "Economía", "Psicología", "Arquitectura",
                                     "Biología", "Física", "Química", "Música"], n)),
    }
    _escribir("datos_personales", columnas, {
        "descripcion": "Correos válidos y malformados, nombres completos y teléfonos colombianos (todo inventado).",
        "objetivo": None,
        "columnas": {
            "nombre_completo": {"tipo": "dato_personal", "confianza_minima": "alta", "excluida": True},
            "correo": {"tipo": "dato_personal", "confianza_minima": "alta", "excluida": True},
            "correo_contacto": {"tipo": "dato_personal", "confianza_minima": "alta", "excluida": True},
            "telefono": {"tipo": "dato_personal", "confianza_minima": "alta", "excluida": True},
            "celular_numerico": {"tipo": "dato_personal", "tipos_aceptables": ["identificador"],
                                 "confianza_minima": "alta", "excluida": True},
            "programa": {"tipo": "nominal", "confianza_minima": "alta"},
        },
    })


def caso_constantes_y_texto() -> None:
    rng, n = _rng(11), 300
    sujetos = ["El estudiante", "La docente", "El grupo", "La familia", "El tutor"]
    verbos = ["manifestó que", "indicó que", "comentó que", "reportó que"]
    hechos = ["no pudo asistir por problemas de transporte", "tuvo dificultades con la plataforma virtual",
              "necesita apoyo adicional en matemáticas", "trabaja en las tardes y llega cansado",
              "mejoró mucho en el segundo corte", "pidió cambio de horario por motivos de salud"]
    cierres = ["durante el semestre.", "en la última reunión.", "según el acta de seguimiento.", "la semana pasada."]
    estado = ["activo"] * n
    for i in rng.choice(n, 3, replace=False):
        estado[i] = "inactivo"
    mixta = [str(v) if rng.random() < 0.5 else str(rng.choice(["alto", "ninguno", "pendiente", "sin revisar"]))
             for v in rng.integers(1, 60, n)]
    columnas = {
        "pais": ["Colombia"] * n,
        "estado": estado,
        "observacion": [f"{rng.choice(sujetos)} {rng.choice(verbos)} {rng.choice(hechos)} {rng.choice(cierres)} "
                        f"Caso {i}." for i in range(n)],
        "mixta": mixta,
        "puntaje": [f"{v:.2f}" for v in rng.normal(50, 10, n)],
    }
    _escribir("constantes_y_texto", columnas, {
        "descripcion": "Constante, casi constante (99 %), texto libre largo y una columna con tipos mezclados.",
        "objetivo": None,
        "columnas": {
            "pais": {"tipo": "constante", "confianza_minima": "alta", "excluida": True},
            "estado": {"tipo": "casi_constante", "confianza_minima": "alta", "excluida": True},
            "observacion": {"tipo": "texto_libre", "confianza_minima": "alta", "excluida": True},
            "mixta": {"tipo": "nominal", "tipos_aceptables": ["texto_libre", "identificador", "discreta"],
                      "confianza_minima": "baja", "ambigua": True, "advertencias": ["tipos_mezclados"]},
            "puntaje": {"tipo": "continua", "confianza_minima": "alta"},
        },
    })


def caso_fuga() -> None:
    rng, n = _rng(12), 500
    aprobado = rng.random(n) < 0.6
    casi = aprobado.copy()
    casi[rng.choice(n, 6, replace=False)] ^= True
    nota_final = np.where(aprobado, rng.uniform(3.0, 5.0, n), rng.uniform(0.0, 2.9, n))
    motivo = [("" if a else str(rng.choice(["económico", "académico", "traslado", "salud"]))) for a in aprobado]
    columnas = {
        "horas_estudio": [str(v) for v in np.clip(rng.normal(12, 4, n), 0, 30).round().astype(int)],
        "aprobado_copia": ["1" if a else "0" for a in aprobado],
        "aprobado_casi": ["Sí" if a else "No" for a in casi],
        "nota_final": [f"{v:.2f}" for v in nota_final],
        "motivo_retiro": motivo,
        "aprobado": ["Sí" if a else "No" for a in aprobado],
    }
    _escribir("fuga", columnas, {
        "descripcion": "Fuga de información: copia y casi copia del objetivo, una nota que lo separa por completo y "
                       "un motivo de retiro que solo existe para una clase (posterior al resultado).",
        "objetivo": "aprobado",
        "columnas": {
            "horas_estudio": {"tipo": "discreta", "confianza_minima": "alta", "sin_advertencias": True},
            "aprobado_copia": {"tipo": "binaria", "confianza_minima": "alta", "advertencias": ["fuga_informacion"]},
            "aprobado_casi": {"tipo": "binaria", "confianza_minima": "alta", "advertencias": ["fuga_informacion"]},
            "nota_final": {"tipo": "continua", "confianza_minima": "alta", "advertencias": ["fuga_informacion"]},
            "motivo_retiro": {"tipo": "nominal", "confianza_minima": "baja",
                              "advertencias": ["posterior_al_resultado"]},
            "aprobado": {"tipo": "binaria", "confianza_minima": "alta"},
        },
    })


def caso_cantidades_redondeadas() -> None:
    rng, n = _rng(13), 500
    presion = (np.clip(rng.normal(72, 12, n), 30, 120) / 2).round().astype(int) * 2
    presion[rng.choice(n, 4, replace=False)] += 1  # alguna medida impar
    puntaje = (np.clip(rng.normal(60, 15, n), 0, 100) / 5).round().astype(int) * 5
    insulina = np.where(rng.random(n) < 0.45, 0, rng.lognormal(4.8, 0.6, n)).round().astype(int)
    columnas = {
        "presion": [str(v) for v in presion],
        "puntaje_5": [str(v) for v in puntaje],
        "insulina": [str(v) for v in insulina],
    }
    _escribir("cantidades_redondeadas", columnas, {
        "descripcion": "Cantidades anotadas con redondeo (pares, múltiplos de 5) y una medida con muchos valores "
                       "poco repetidos: no son códigos aunque dejen huecos en el rango.",
        "objetivo": None,
        "columnas": {
            "presion": {"tipo": "discreta", "confianza_minima": "alta"},
            "puntaje_5": {"tipo": "discreta", "tipos_aceptables": ["ordinal"], "confianza_minima": "media"},
            "insulina": {"tipo": "discreta", "tipos_aceptables": ["continua"], "confianza_minima": "media"},
        },
    })


CASOS = (caso_codigos_categoria, caso_enteros_cantidades, caso_ordinales_texto, caso_binarias, caso_fechas,
         caso_decimal_coma_latin1, caso_utf8_bom, caso_faltantes_disfrazados, caso_identificadores,
         caso_datos_personales, caso_constantes_y_texto, caso_fuga, caso_cantidades_redondeadas)


def main() -> None:
    CARPETA.mkdir(exist_ok=True)
    for caso in CASOS:
        caso()
    print(f"{len(CASOS)} casos en {CARPETA}")


if __name__ == "__main__":
    main()
