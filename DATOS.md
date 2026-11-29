# Datos

Este repositorio **no contiene datos reales**: los datasets reales con los que se probó Scotty PC se
descargan de su fuente y se dejan en local. El `.gitignore` excluye `*.csv`, `*.parquet`, `*.scotty`,
`*.xlsx` y `*.xls` (salvo datos sintéticos y fixtures de pruebas) y el hook `.githooks/pre-commit`
rechaza esos archivos fuera de las carpetas permitidas aunque se añadan con `git add -f` (ver el
[README](pc-app/README.md#protección-contra-datos-reales)).

Los datos de estudiantes de la UCC **nunca** deben llegar a un repositorio.

## Datasets públicos usados en las pruebas y mediciones

Los tres tienen licencia [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/):
se pueden usar y modificar citando a sus autores e indicando los cambios.

### Predict Students' Dropout and Academic Success — `DropOut.csv`

- **Autores:** Valentim Realinho, Mónica Vieira Martins, Jorge Machado y Luís Baptista.
- **Año:** 2021.
- **DOI:** [10.24432/C5MC89](https://doi.org/10.24432/C5MC89).
- **Página:** <https://archive.ics.uci.edu/dataset/697/predict+students+dropout+and+academic+success> (UCI Machine Learning Repository, id 697).
- **Licencia:** CC BY 4.0.
- **Dónde ponerlo:** descargue el zip, extraiga `data.csv`, renómbrelo `DropOut.csv` y déjelo en la raíz del
  repositorio (o en la carpeta que use `pc-app/herramientas/medicion/medir_pipeline.py`, `DATOS_WEB`).
- **Cambios:** ninguno conocido. El archivo local usa `;` como separador y trae BOM, como el de UCI, y
  coincide en filas (4 424), columnas y clases de `Target`. La identificación con el dataset de UCI se hizo
  **por estructura**: el archivo no traía la cita, y no se comparó su sha256 con el de UCI.

### Student Performance Metrics Dataset — `ResearchInformation3_listo.csv`

- **Autores:** Hasan, Hasan y Manzoor (los que figuran en Mendeley Data).
- **Año:** 2024 (versión 1, publicada el 2024-10-07).
- **DOI:** [10.17632/5b82ytz489.1](https://doi.org/10.17632/5b82ytz489.1).
- **Página:** <https://data.mendeley.com/datasets/5b82ytz489/1>.
- **Licencia:** CC BY 4.0.
- **Dónde ponerlo:** el archivo publicado es `ResearchInformation3.csv`; su sha256 (`a3c6ce12…76b3`) coincide
  con la copia original que se usó. `ResearchInformation3_listo.csv` va en la raíz del repositorio.
- **Cambios:** `_listo` es una versión derivada: columnas renombradas al español (`Genero`, `Nota_HSC`,
  `Nota_SSC`, `Ingreso`, `Origen`, `Computadoras`, `Preparacion`, `Videojuegos`, `Asistencia`, `Trabaja`,
  `Ingles`, `Extracurriculares`, `Semestre`) y un objetivo binario `Clase` (493 filas × 14 columnas).
  **No se puede reconstruir desde el repositorio:** no hay un script que la genere ni consta qué columnas
  del original se descartaron ni con qué umbral se binarizó el objetivo.

### Diabetes 130-US Hospitals for Years 1999-2008 — `diabetic_data_final_v2.csv` y `diabetic_data_reducido.csv`

- **Autores:** John Clore, Krzysztof Cios, Jon DeShazo y Beata Strack.
- **Año:** 2014.
- **DOI:** [10.24432/C5230J](https://doi.org/10.24432/C5230J).
- **Página:** <https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008> (UCI, id 296).
- **Licencia:** CC BY 4.0.
- **Dónde ponerlo:** el archivo publicado es `diabetic_data.csv`; las dos versiones derivadas van en la raíz.
- **Cambios:** son versiones derivadas del original, identificadas por el nombre y las columnas:
  `diabetic_data_final_v2.csv` conserva columnas del original y añade recodificaciones (p. ej. `insulin_usa`);
  `diabetic_data_reducido.csv` agrupa los diagnósticos en indicadores (`diag_tiene_diabetes`,
  `diag_tiene_circulatorio`, `diag_tiene_respiratorio`) y el tipo de admisión (`admision_urgencias`,
  `admision_por_traslado`). **No se pueden reconstruir desde el repositorio:** no hay scripts que las generen.

## Datos de prueba versionados (`pc-app/datasets_prueba/`)

Las pruebas del núcleo revisan todos los CSV y XLSX de esa carpeta (ver su [README](pc-app/datasets_prueba/README.md)).
Solo se pueden versionar los archivos de la lista `.githooks/datos_permitidos.txt`, y **cada uno debe tener su
entrada en esta tabla** (con la ruta completa): el hook de pre-commit lo exige. Como el `.gitignore` excluye `*.csv`
y `*.xlsx`, un archivo nuevo de la lista se añade con `git add -f`. Los datos sintéticos nuevos van en
`pc-app/datasets_sinteticos/`, que no necesita lista.

| Archivo | Origen | Licencia |
|---|---|---|
| `pc-app/datasets_prueba/dataset_prueba.csv` | Sintético: `construir_dataset_prueba()` de `pc-app/nucleo/tests/datos_sinteticos.py` (semilla fija). | — (generado en el repositorio) |
| `pc-app/datasets_prueba/diabetes.csv` | Pima Indians Diabetes, copia del repositorio `plotly/datasets`. | No documentada en el repositorio |
| `pc-app/datasets_prueba/NSW_AFDC_CS.csv` | Programa de empleo National Supported Work (NSW), estudiado por LaLonde (1986); por sus columnas, la muestra de beneficiarias de AFDC. | No documentada en el repositorio |
| `pc-app/datasets_prueba/winequality-red.csv` | Wine Quality (vino tinto). | No documentada en el repositorio |
| `pc-app/datasets_prueba/winequality-white.csv` | Wine Quality (vino blanco). | No documentada en el repositorio |
| `pc-app/datasets_prueba/fetal_health.csv` | Fetal Health Classification (cardiotocografías). | No documentada en el repositorio |
| `pc-app/datasets_prueba/auto-mpg.csv` | Auto MPG. | No documentada en el repositorio |
| `pc-app/datasets_prueba/xAPI-Edu-Data.csv` | xAPI-Edu-Data (rendimiento académico de estudiantes, datos públicos). | No documentada en el repositorio |
| `pc-app/datasets_prueba/Dengue Dataset 2023-2025.xlsx` | **Origen pendiente de confirmar** (posiblemente de los artículos de William Hoyos; se le está preguntando cómo citarlo). Sin metadatos de autor. | Pendiente |
| `pc-app/datasets_prueba/MASTER_CHART_F1000Research.xlsx` | **Origen pendiente de confirmar**: dengue pediátrico; los metadatos nombran a William Segundo Hoyos Morales como último editor y el nombre apunta a F1000Research. Se le está preguntando cómo citarlo. | Pendiente |

## Otros archivos

| Archivo | Origen | Estado |
|---|---|---|
| `Supplementary data - PRV-FCM.xlsx` | **Origen pendiente de confirmar**: datos suplementarios de un artículo sobre PRV-FCM (mapas cognitivos difusos); hojas `Synthetic dataset` (c1–c11) y `Case study 1`–`4`. Creado en 2023-03, sin autor en los metadatos. Posiblemente de los artículos de William Hoyos; se le está preguntando cómo citarlo. | Sigue versionado, sin cambios. No está en la lista de permitidos: el hook rechaza cualquier commit que lo modifique. |
| `pc-app/datasets_prueba/dataset_2022_estudiantes.csv` | Datos de estudiantes (una fila por estudiante, identificadores en hash), limpiados con `pc-app/datasets_prueba/limpiar_dataset_2022.py`. **Origen pendiente de confirmar.** | Fuera del árbol desde la v0.7 (no del historial) e ignorado, mientras se confirma su origen. Sigue en local; las pruebas lo revisan si existe. |

## Datos sintéticos (sí versionados)

- `pc-app/datasets_sinteticos/permanencia_ucc/`: dataset sintético de permanencia con su grafo y sus
  efectos verdaderos (`generador.py`). No contiene datos de estudiantes reales.
- `pc-app/nucleo/tests/fixtures/`: fixtures de pruebas generados con datos sintéticos (p. ej. los
  artefactos de compatibilidad de los formatos 1 a 4, `fixtures/formatos/generar_fixtures.py`; el del formato 4 con
  `--formato4`).

## Archivos que salieron del repositorio en la v0.7

Se quitaron del árbol (no del historial) y quedan ignorados: `DropOut.csv`, `ResearchInformation3_listo.csv`,
`diabetic_data_final_v2.csv`, `diabetic_data_reducido.csv`, los `.scotty` de `docs/artefactos/` y los de
`pc-app/nucleo/tests/datos_formato2/` (estos `.scotty` llevaban el train preparado con filas reales) y
`pc-app/datasets_prueba/dataset_2022_estudiantes.csv` (origen pendiente de confirmar). Los
informes JSON de `docs/artefactos/` siguen: solo traen cifras agregadas.
