"""Propone las anotaciones de los datasets reales para ``sugerir_esquema`` (sin filas de datos).

    python tests/detectores/generar_anotaciones.py C:/ruta/a/DatosWeb

Los CSV reales NO están en el repositorio. Por cada dataset se escribe ``reales/<nombre>.json`` con, por
columna: lo que sugiere el sistema (tipo, confianza, tratamiento, motivo) y el tipo que se propone como correcto
(``tipo_propuesto``, a revisar por una persona). El archivo nace con ``"estado": "pendiente_revision"``: solo
cuando se cambie a ``"aprobada"`` cuenta como criterio en ``tests/test_esquema.py`` (que entonces exige cero
errores de confianza alta, si se le indica dónde están los CSV con ``SCOTTY_DATOS_REALES``).

Regenerar conserva ``tipo_propuesto``, ``tipos_aceptables`` y ``nota`` ya escritos a mano.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pcapp_nucleo.esquema import OpcionesEsquema, sugerir_esquema_archivo

CARPETA = Path(__file__).parent / "reales"

# Propuesta inicial (a revisar). Lo que no está aquí se propone igual a la sugerencia.
DATASETS = {
    "DropOut.csv": {
        "objetivo": "Target",
        "propuestas": {
            "Marital status": ("nominal", None, "Códigos 1-6 (soltero, casado, viudo...): sin orden."),
            "Application mode": ("nominal", None, "Códigos de la vía de ingreso."),
            "Application order": ("ordinal", ["discreta"], "Orden de preferencia de la solicitud (0 = primera)."),
            "Course": ("nominal", None, "Códigos de programa."),
            "Previous qualification": ("nominal", None, "Códigos de titulación previa."),
            "Nacionality": ("nominal", None, "Códigos de nacionalidad."),
            "Mother's qualification": ("nominal", None, "Códigos de nivel educativo; el número no sigue el nivel."),
            "Father's qualification": ("nominal", None, "Códigos de nivel educativo; el número no sigue el nivel."),
            "Mother's occupation": ("nominal", None, "Códigos de ocupación."),
            "Father's occupation": ("nominal", None, "Códigos de ocupación."),
            "Curricular units 1st sem (approved)": ("discreta", None, None),
            "Curricular units 2nd sem (approved)": ("discreta", None, None),
            "Inflation rate": ("continua", None, "Una tasa por cohorte: pocos valores, pero es una cantidad."),
            "Target": ("nominal", ["ordinal"], "Objetivo: Dropout / Enrolled / Graduate."),
        },
    },
    "ResearchInformation3_listo.csv": {
        "objetivo": "Clase",
        "propuestas": {
            "Ingreso": ("ordinal", None, "Franjas de ingreso codificadas 0-3 (a confirmar con el diccionario)."),
            "Computadoras": ("ordinal", ["discreta"], "Nivel 1-5 (a confirmar)."),
            "Preparacion": ("ordinal", None, "Niveles 0-2 (a confirmar)."),
            "Videojuegos": ("ordinal", None, "Niveles 0-2 (a confirmar)."),
            "Asistencia": ("ordinal", None, "Niveles 0-3 (a confirmar)."),
            "Ingles": ("ordinal", None, "Nivel 1-5 (a confirmar)."),
            "Semestre": ("discreta", ["ordinal"], None),
        },
    },
    "xAPI-Edu-Data.csv": {
        "objetivo": "Class",
        "propuestas": {
            "StageID": ("ordinal", None, "lowerlevel < MiddleSchool < HighSchool."),
            "GradeID": ("ordinal", None, "G-02 < ... < G-12."),
            "SectionID": ("nominal", None, "Secciones A, B, C."),
            "VisITedResources": ("discreta", None, None),
            "StudentAbsenceDays": ("binaria", ["ordinal"], "Under-7 / Above-7."),
            "Class": ("ordinal", ["nominal"], "Objetivo: L < M < H."),
        },
    },
}


def anotar(carpeta_datos: Path, archivo: str, definicion: dict) -> dict:
    esquema = sugerir_esquema_archivo(carpeta_datos / archivo, OpcionesEsquema(objetivo=definicion["objetivo"]))
    destino = CARPETA / f"{Path(archivo).stem}.json"
    previas = {}
    if destino.exists():
        previas = json.loads(destino.read_text(encoding="utf-8")).get("columnas", {})
    columnas = {}
    for c in esquema.columnas:
        tipo, aceptables, nota = definicion["propuestas"].get(c.nombre, (c.tipo, None, None))
        previa = previas.get(c.nombre, {})
        tipo = previa.get("tipo_propuesto", tipo)
        aceptables = previa.get("tipos_aceptables", aceptables)
        nota = previa.get("nota", nota)
        entrada = {
            "sugerido": {"tipo": c.tipo, "confianza": c.confianza, "tratamiento": c.tratamiento,
                         "pregunta": c.pregunta is not None, "motivo": c.motivos[0]},
            "tipo_propuesto": tipo,
        }
        if aceptables:
            entrada["tipos_aceptables"] = aceptables
        if nota:
            entrada["nota"] = nota
        coincide = c.tipo == tipo or c.tipo in (aceptables or [])
        if not coincide:
            entrada["discrepancia"] = ("ERROR DE CONFIANZA ALTA" if c.confianza == "alta"
                                       else "tipo distinto, pero con pregunta")
        columnas[c.nombre] = entrada
    return {
        "dataset": archivo,
        "estado": "pendiente_revision",
        "objetivo": definicion["objetivo"],
        "nota": "Sin filas de datos: solo nombres de columna, tipos y motivos agregados. 'tipo_propuesto' es una "
                "propuesta a revisar; cambie 'estado' a 'aprobada' cuando esté revisado.",
        "filas": esquema.filas,
        "formato": {"separador": esquema.formato.separador, "codificacion": esquema.formato.codificacion,
                    "separador_decimal": esquema.formato.separador_decimal, "con_bom": esquema.formato.con_bom},
        "tasa_confianza_alta": esquema.tasa_confianza_alta,
        "columnas": columnas,
    }


def main() -> None:
    carpeta = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop" / "DatosWeb"
    CARPETA.mkdir(parents=True, exist_ok=True)
    for archivo, definicion in DATASETS.items():
        if not (carpeta / archivo).exists():
            print(f"No está {carpeta / archivo}; se omite.")
            continue
        anotacion = anotar(carpeta, archivo, definicion)
        destino = CARPETA / f"{Path(archivo).stem}.json"
        destino.write_text(json.dumps(anotacion, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        errores = [c for c, e in anotacion["columnas"].items() if e.get("discrepancia") == "ERROR DE CONFIANZA ALTA"]
        print(f"{archivo}: {len(anotacion['columnas'])} columnas, alta sin preguntar "
              f"{anotacion['tasa_confianza_alta']:.0%}, errores de confianza alta: {errores or 'ninguno'}")


if __name__ == "__main__":
    main()
