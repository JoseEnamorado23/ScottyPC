# Diagnóstico v0.7 — Fase 0 (solo lectura)

Estado del código: `main` en `8bad53f` (v0.6.2). Nada de `pcapp_nucleo`, `pcapp_servidor` ni del frontend
se modificó. Las rutas de código son relativas a `pc-app/nucleo/src/pcapp_nucleo/` (núcleo),
`pc-app/sidecar/src/pcapp_servidor/` (servidor) y `pc-app/app/src/` (interfaz), salvo que se indique otra
cosa. Las líneas son las de este commit.

Scripts nuevos (en `pc-app/herramientas/medicion/`):

- `medir_pipeline.py`: pipeline completo CSV → `.scotty` **sin interfaz ni servidor** (llama al núcleo
  directamente), con medición de tiempo y memoria por etapa y límites de seguridad.
- `revisar_columnas.py`: sugerencias del núcleo por columna (revisión + plantilla + preparación).
- `diagnostico_calibracion.py`: sigue un caso por las fases del optimizador con μ = 0 y con μ > 0.

Los resultados crudos (solo cifras agregadas) quedan en `pc-app/herramientas/medicion/resultados/`, que no
se versiona (`.gitignore`): las cifras de este informe son la referencia.

---

## A. Las 10 etapas

| # | Etapa | Núcleo (archivo:función:línea) | Servidor | Produce | Persistencia |
|---|---|---|---|---|---|
| 1 | Carga | `carga.py:cargar_dataset:74` | sube/copia el archivo al proyecto | `DataFrame` | copia del original en la carpeta del proyecto (la exportación lo relee: `artefacto/exportar.py:cargar_proyecto:111`) |
| 2 | Revisión / detectores | `analisis.py:analizar_dataset:22` → `revision.py:revisar_dataset:112` → `detectores*.py` | trabajo de revisión | `InformeRevision` (hallazgos, perfiles) | JSON del informe en el proyecto |
| 3 | Decisiones, receta, separación | `plantilla.py:generar_plantilla:109` / `aplicar_elecciones:116`; `preparacion.py:preparar:994`, `separacion_sugerida:297`, `evaluar_columnas:1210` | `flujo.py:guardar_decisiones:369`, `preparar:440`, `_exigir_columnas_permitidas:414` | `DecisionesUsuario`, `DatosPreparados` (train/test + receta) | `receta.json` (+ decisiones) |
| 4 | Selección de prueba | `seleccion_prueba.py:recomendar_prueba:349` (`estimar_tiempo:297`) | `flujo.py:lanzar_recomendacion:513` (trabajo) | `RecomendacionPrueba` | `recomendacion.json` |
| 5 | PC con bootstrap | `pc_config.py:configuracion_por_defecto:75`; `pc_bootstrap.py:ejecutar_bootstrap:380`, `agregar:669`, `agregar_cuentas:691`; `caracterizacion.py:caracterizar:96`; `exportacion.py:exportar:308` | `flujo.py:plantilla_configuracion_pc:545`, `guardar_configuracion_pc:581`, `_funcion_pc:605`, `lanzar_pc:650` | grafo agregado, caracterización | `pc.json`, `resultado.json` (+ punto de control) |
| 6 | Modelo causal | `causal/aplicabilidad.py:evaluar_aplicabilidad:39`; `causal/modelo.py:construir_modelo:363` | `flujo_causal.py:lanzar_modelo_causal:161`, `_diagnosticos:65` | SCM del subgrafo del objetivo + evaluación | `modelo_causal/modelo_causal.json` |
| 7 | Contrafactuales | `causal/contrafactuales.py:caso_desde_test:150`, `abducir:352`, `contrafactual:386` | ruta a demanda | resultado por caso | no se persiste (cálculo a demanda; no encontré escritura en disco en `flujo_causal.py`) |
| 8 | Prescripción y calibración | `prescripcion/configuracion.py:configuracion_por_defecto:209`, `confirmar_supuestos:230`; `prescripcion/calibracion.py:calibrar_mu:106`; `prescripcion/prescriptor.py:prescribir_caso:321` | `flujo_prescripcion.py:configuracion_prescripcion:139`, `guardar_configuracion_prescripcion:162`, `lanzar_calibracion_mu:252` | configuración, μ calibrado | `prescripcion/prescripcion.json` |
| 9 | Evaluación | `prescripcion/lotes.py:evaluar_prescriptor:237` (y lotes `_en_bloques:54`) | `flujo_prescripcion.py:lanzar_lote:356`, `lanzar_evaluacion:430` | `EvaluacionPrescriptor` | evaluaciones del proyecto |
| 10 | Exportación | `artefacto/exportar.py:exportar_artefacto_completo:542` (`_validar:175`, `controles_a_formato_3:379`) | `flujo_prescripcion.py:_funcion_artefacto:492`, `lanzar_exportacion_artefacto:511` | `.scotty` (zip) | archivo en la carpeta elegida |

### Lógica de decisión fuera del núcleo

**Servidor** (decide cosas que la CLI o el núcleo no deciden igual):

- **Bloqueo por número de columnas.** `flujo.py:_exigir_columnas_permitidas:414` devuelve 409 si
  `evaluar_columnas` da `"bloqueado"`. En la CLI solo se advierte (comentario en
  `cli_preparacion.py`: "La terminal solo advierte; la aplicación no continúa si el estado es 'bloqueado'").
- **Prueba de la plantilla de PC.** `flujo.py:plantilla_configuracion_pc:545-557` usa la recomendación solo si
  está vigente; si no, llama a `recomendar_prueba(datos, estimar=False)`.
- **Monotonía del modelo causal.** `flujo_causal.py:_diagnosticos:65` solo pasa los diagnósticos si la
  recomendación está vigente. Si no, el modelo se construye sin ellos.
- **Modificables por defecto de la prescripción.** `flujo_prescripcion.py:147` los toma de
  `modificables_prescripcion(proyecto)` o de `pc.json`. El núcleo no tiene ese valor por defecto.
- **Procesos.** `procesos.py:GrupoProcesos:37-39` usa `cpu_count − 1`, y la calibración, los lotes y la
  evaluación del servidor usan siempre ese grupo (`self.grupo.uso()`).
- **Validaciones de forma.** `validacion_campos.py` (`validar_decisiones`, `validar_separacion_campos`).
- **μ efectivo.** `flujo_prescripcion.py:_mu_efectivo:130`.

**Interfaz:**

- **Candidatas a ordinal.** `pantallas/Decisiones.tsx:66-77` (`candidatasOrdinal`) aplica una heurística
  propia: numérica, no objetivo, entre 2 y 100 valores únicos, no excluida. No coincide con el detector del
  núcleo (`detectores.py:_orden_sugerido:169`).
- **Umbral de frecuencia.** `estado/ajustes.ts:13,16,42` acota el umbral entre `UMBRAL_MINIMO` 0,2 y el
  máximo, avisa por debajo de `UMBRAL_BAJO` 0,5 y redondea a centésimas.
- **Confirmaciones pendientes.** `estado/useElecciones.ts:26` impide guardar mientras haya acciones con
  `requiere_confirmacion` sin confirmar. El núcleo no lo exige.
- **Prueba de PC.** `pantallas/ConfiguracionPc.tsx:47` mezcla en el borrador la prueba elegida en la
  recomendación.
- **Variables modificables.** `ConfiguracionPc.tsx:210-223`: se marcan a mano; por defecto ninguna
  (`pc_config.py:configuracion_por_defecto:75`).
- **Supuestos de la prescripción.** `estado/prescripcion.ts:14-40`: casillas que rellenan `confirmado_en`.
  Sin ellos, `prescripcion/condiciones.py:62` bloquea con `SUPUESTOS_SIN_CONFIRMAR`.

## B. ¿Corre de punta a punta sin interfaz?

**Hoy, con lo que trae el repo, no.**

- **La CLI se detiene en PC.** `cli.py` ofrece `revisar`, `plantilla`, `preparar`, `sugerir-prueba`,
  `plantilla-pc`, `pc` y `exportar-artefacto`. No hay subcomandos para el modelo causal, la configuración
  de la prescripción, la calibración ni la evaluación.
- **`exportar-artefacto` necesita una carpeta del servidor.** `cli_artefacto.py:ejecutar_exportar_artefacto`
  llama a `exportar_artefacto_completo(carpeta_proyecto, …)`, que necesita una carpeta de proyecto con la
  forma del servidor (`receta.json`, `modelo_causal/…`, `prescripcion/…`).
- **Ninguna prueba recorre la cadena completa.** `tests/test_artefacto.py:construir_proyecto:55` arma el
  proyecto con **aristas escritas a mano**, sin PC. `test_aceptacion_modelo_causal.py` y
  `test_aceptacion_prescripcion.py` (marcadas `lento`) cubren PC → modelo → calibración → evaluación con
  configuraciones guardadas en `datasets_prueba/configuraciones/`, pero no exportan.
- **Script del sintético.** `datasets_sinteticos/permanencia_ucc/experimento_pc_v3_v4.py` solo llega a PC.

**Sí es posible llamando al núcleo.** `medir_pipeline.py` lo hace con
`ProyectoParaExportar` (`artefacto/exportar.py:67`) y `exportar_artefacto_completo`, que acepta el objeto
directamente. Para que corra hubo que sustituir **cuatro decisiones humanas** que hoy no tienen valor por
defecto ni política en el núcleo:

1. **Objetivo multiclase:** agrupar con la propuesta de `plantilla.py:_distribucion:336`. Sin esto,
   `OBJETIVO_MULTICLASE` bloquea en `causal/aplicabilidad.py:71`.
2. **Modificables:** hoy vacíos (`pc_config.py:75`). Sin ellos, `SIN_PRESCRIPTIVAS` bloquea en
   `prescripcion/condiciones.py:44`.
3. **Supuestos:** confirmar todos. Sin ello, `SUPUESTOS_SIN_CONFIRMAR` bloquea en `condiciones.py:62`.
4. **Aristas sin orientar en el subgrafo:** `ARISTA_SIN_ORIENTAR` bloquea en `aplicabilidad.py:97`. El
   script usa una heurística **solo de medición** (hacia el objetivo; si no, la dirección más frecuente en
   el bootstrap). No es una recomendación.

Además, las acciones con `requiere_confirmacion` (por ejemplo `ceros_sospechosos` y `grupo_redundante` en
DropOut) se quedan con la sugerencia, porque el núcleo no exige confirmarlas.

**Qué falta para v0.7:**

- una función del núcleo `ejecutar_pipeline(csv, objetivo, politica)` que haga lo anterior con políticas
  explícitas y registradas;
- un subcomando de CLI que la exponga;
- una prueba de humo de extremo a extremo con un dataset pequeño.

## C. Progreso y cancelación

- **En el núcleo.** Las funciones largas reciben `progreso(hechos, total, …)` y `cancelacion`
  (`threading.Event`):
  - `ejecutar_bootstrap:380` (más `progreso_detallado` y `punto_control`/`reanudar`);
  - `construir_modelo:363`;
  - `calibrar_mu:106`;
  - `evaluar_prescriptor:237`;
  - `exportar_artefacto_completo:542`.

  En paralelo, `_en_paralelo:582` revisa la cancelación cada 0,5 s y termina los procesos. La CLI de PC
  traduce Ctrl+C a ese evento (`cli_pc.py`).
- **En el servidor.** `trabajos.py:GestorTrabajos:60` ejecuta cada trabajo en un hilo con un
  `threading.Event` (`:155`). `cancelar:125` lo activa. El progreso se guarda en memoria y en SQLite como
  mucho una vez por segundo (`_INTERVALO_GUARDADO_S = 1.0`, `:24`, `:177`). Los trabajos cancelados,
  interrumpidos o fallidos se pueden reanudar.
- **En la interfaz.** `api/consultas.ts:useTrabajo:255-266` sondea `GET /trabajos/{id}` cada
  `INTERVALO_SONDEO_MS` hasta un estado final. `api/trabajos.ts:42,48` llama a `/cancelar` y `/reanudar`.
- **Lo que falta.** No hay progreso global del pipeline: cada etapa es un trabajo distinto que la interfaz
  lanza a mano.

## D. Conocimiento previo, orientación manual y aristas sin orientar

- **El conocimiento previo sí llega a causal-learn.** `pc_bootstrap.py:ejecutar_corrida:207-239` crea un
  `BackgroundKnowledge` y añade `add_forbidden_by_node(a, b)` para cada par con `nivel[a] > nivel[b]`
  (`prohibiciones_por_niveles:182`). Llama a `pc(..., stable=True, background_knowledge=conocimiento)`
  (`:238-239`). Solo usa **aristas prohibidas**, nunca requeridas. Con la plantilla por defecto (todas en el
  nivel 1 y el objetivo en el 2) lo único prohibido es objetivo → X.
- **La orientación manual se aplica DESPUÉS, sobre el grafo agregado.** `agregar_cuentas:749-770` la
  aplica solo a aristas ya aceptadas y de tipo `sin_orientar`. En cualquier otro caso solo añade una
  advertencia (no aplicada). No entra en las corridas del bootstrap ni restringe el esqueleto.
- **Las aristas sin orientar no se usan para el modelo causal.** `causal/subgrafo.py:subgrafo_objetivo:45`
  calcula ancestros solo con aristas dirigidas o manuales (`:42`). Las sin orientar que tocan el subgrafo
  van a `sin_orientar` (`:65`). Cada una produce `ARISTA_SIN_ORIENTAR` **bloqueante**
  (`causal/aplicabilidad.py:97`). Un ciclo también bloquea (`:107`): `agregar` lo informa, no lo corrige.
- **En las mediciones,** las aristas sin orientar en el subgrafo bloquearon el modelo en **4 de 6**
  corridas de DropOut (1–5 aristas cada vez). En DropOut completo, PC dejó además un ciclo (fuera del
  subgrafo). Ver "Otros datos por corrida".

## E. Regla de selección de prueba

Regla exacta (`seleccion_prueba.py:recomendar_prueba:349-407`). Se acumulan motivos en este orden y
**decide el primero** (`:407` `prueba, motivo = motivos[0].prueba, motivos[0].texto`):

1. Quedan faltantes → `mv_fisherz`.
2. `if proporcion > configuracion.proporcion_maxima_categoricas` (0,5) → `chisq` (`:388`). Cuentan como
   categóricas las binarias, ordinales, one-hot e indicadores. Una ordinal de más de 10 niveles cuenta como
   continua (`tipos_para_prueba:332`).
3. Hay variables no monótonas respecto al objetivo (`diagnosticar_variable:196`: sextiles,
   chi²/Kruskal con p < 0,01, sube y baja, ρ de Spearman débil) → `chisq`.
4. Si no hay ningún motivo → `fisherz`.

`evaluar_eleccion:502` solo advierte si el usuario elige otra (`:532`).

**Por qué permanencia elige chisq** (medido con `medir_pipeline.py`):

- **Lo decide el motivo 2, y por poco.** Tras la preparación por defecto quedan 15 variables: 7 continuas,
  5 binarias y 3 ordinales (`creditos_matriculados`, con 15 niveles, cuenta como continua). Eso da
  8/15 = **53 % de categóricas**, apenas por encima de 0,5.
- **El motivo 3 también existe, pero no decide.** `creditos_matriculados` es no monótona (la U invertida
  del generador). Como es el segundo motivo, no es el decisivo.
- **Con una sola variable binaria menos, la regla habría seguido eligiendo chisq,** por la no monotonía.

**Por qué fisherz dio mejor resultado (F1 0,85 contra 0,63,
`datasets_sinteticos/permanencia_ucc/salidas/experimento_fisherz_v3_v4/comparacion_v1_v4.md`).**

- **El criterio decide por la proporción de categóricas, sin mirar la información que se pierde.** No
  compara qué pierde la discretización: chisq pasa las continuas a quintiles
  (`pc_bootstrap.py:matriz_para_pc:158-163`), y con 2 100 filas de train y condicionamientos de varias
  variables las tablas de contingencia quedan casi vacías y la potencia baja. Resultado: recall 0,46
  contra 0,82, con precisión 1,00 contra 0,88.
- **El generador es casi lineal y monótono, el caso que mejor recoge fisherz.** Ver
  `datasets_sinteticos/permanencia_ucc/README.md:188` sobre las no linealidades.
- **El criterio no considera la potencia ni el tamaño de la muestra.** La misma regla elige chisq en
  Factores (77 % categóricas, 343 filas de train).

## F. `cambio_maximo` por defecto

- **Definición** (`prescripcion/configuracion.py:accion_por_defecto:165-171`): `minimo/maximo` = rango
  original de train, `cambio_maximo = round(FRACCION_CAMBIO_MAXIMO · (alto − bajo), 10)`, con
  `FRACCION_CAMBIO_MAXIMO = 0.25` (`:30`). Es igual para continuas, enteras y ordinales.
- **Unidades:** las **originales** (`unidades_limites = "original"`).
  - En una ordinal con etiquetas numéricas, el valor de la etiqueta.
  - En una ordinal con etiquetas no numéricas, la posición.
  - Las configuraciones antiguas en "código" se convierten con `migrar_limites:253`.
- **Paso** (`paso_por_defecto:176-185`): 1 en ordinales; 1 en numéricas que solo toman enteros en train;
  `None` (libre) en el resto.
- **Interacción con la rejilla.** `prescripcion/problema.py:_accion_continua:159-191` convierte
  `x0 ± cambio_maximo` en los límites `lo/hi`; en las ordinales, `niveles_permitidos(centro=x0,
  radio=cambio_maximo)` (`:175`). Después, `prescripcion/rejilla.py:_tramo:54-67` cuenta cuántos pasos
  caben en `[lo, hi]`.
  - **Si `cambio_maximo < paso`, caben 0 pasos y la variable queda congelada sin aviso.** Con el 25 %, esto
    pasa en toda variable entera u ordinal de **rango < 4**: 0–3 da 0,75; 0–2 da 0,5; las binarias
    codificadas 0–1 como numéricas dan 0,25.
  - **Comprobado en Factores** (`diagnostico_calibracion.py`): Asistencia (0–3, cambio 0,75), Preparación
    (0–2, 0,5) y Videojuegos (0–2, 0,5) no pueden moverse. Solo quedan Inglés (1–5, cambio 1,0) y
    Extracurriculares (binaria discreta).
  - **Ordinales discretas:** `_accion_discreta` filtra niveles con `|valor − actual| ≤ cambio_maximo`
    (`problema.py:236-237`) y, si queda un solo estado, **descarta la variable sin aviso**
    (`:270` `if len(estados) < 2: return None`).
- **Redondeo.** `rejilla.py:ajustar_a_rejilla:86` redondea hacia la mejora, hace búsqueda local y recorte
  (`MAXIMO_EVALUACIONES = 400`, `:27`). `comprobar_rejilla:170` lanza `ErrorRejilla` si una solución
  queda fuera.
- **Reparación del formato 3.** `artefacto/exportar.py:controles_a_formato_3:379` y
  `artefacto/cargar.py:389` pasan los límites de las ordinales de los formatos 1 y 2 de códigos a valores
  originales. No cambia el `cambio_maximo` efectivo: solo lo reexpresa.

## G. Calibración de μ

- **Rejilla:** `REJILLA_MU = logspace(-3, -1, 9)`, es decir 0,001 … 0,1
  (`prescripcion/configuracion.py:28`).
- **Criterio** (`prescripcion/calibracion.py:calibrar_mu:106-171`):
  - Por cada caso de train que no cumple, se prueba si es alcanzable con μ = 0 (un arranque, `:85`,
    `:90-95`). Luego se recorre la rejilla en orden ascendente con arranque en caliente (`:98-101`).
  - Se elige el **mayor μ** con éxitos ≥ 95 % de los alcanzables (`:154`, `:163`).
  - Si ningún μ llega o no hay alcanzables, se usa `rejilla[0]` con una advertencia (`:157-168`).
- **Cuándo queda fuera de la meseta de máximo éxito.**
  - **Comprobado en Factores:** 12 casos alcanzables con μ = 0, **0 % de éxito con todos los μ de la
    rejilla**. Se usa μ = 0,001 con advertencia, y la evaluación en test da **2,3 % de éxito** (44 casos).
  - **Causa** (`diagnostico_calibracion.py`): con μ = 0,001 la solución se queda en **cero acciones**. La
    pérdida es `max(0, brecha)² + μ·Σ costo·|d|` (`problema.py:perdida:393-397`). Cerca del umbral, el
    gradiente del término cuadrático (≈ 2·brecha·∂p/∂d, con brecha de 0,018) es menor que el umbral
    proximal μ·costo, y el soft-threshold (`optimizadores.py:140`) deja d = 0.
  - **Por qué no se recupera:** `cerrar` (`optimizadores.py:250-270`) solo escala acciones que ya existen.
    Con soporte vacío no hace nada (`:253`).
  - **A quién afecta:** a los casos **cercanos al umbral**, que son justo los alcanzables cuando las
    acciones son pequeñas.
  - **Arreglo:** la rejilla debe incluir valores menores (o μ = 0), o la pérdida debe usar un término no
    cuadrático cerca del umbral.
- **Permanencia (medido):**
  - 957 alcanzables de 1 019. La tasa **baja de forma monótona** desde el primer punto: 94,6 % con
    0,001; 93,3 % con 0,0018; 87,7 % con 0,0032; … 58,8 % con 0,1.
  - Ningún μ llega al 95 %, así que se usa 0,001 con advertencia. **Toda la rejilla queda a la derecha de
    la meseta.**
  - El éxito en test es 94,4 % (429 casos), con 58 % de casos marcados como "requiere revisión".
- **Patrón en los dos datasets medidos completos:** la calibración termina en `rejilla[0]` con
  advertencia. El extremo inferior de la rejilla (10⁻³) es demasiado alto para la escala de la pérdida.
- **El otro extremo, en DropOut con 500 filas:**
  - 43 de 43 casos tienen éxito con **todos** los μ, así que se elige 0,1, el **borde superior**.
  - La meseta probablemente sigue más allá de 0,1, pero la rejilla no lo puede ver. El μ elegido es un
    artefacto del borde, no del criterio.
- **Conclusión:** una rejilla fija de 9 puntos en 10⁻³–10⁻¹ no se adapta a la escala de la pérdida, que
  depende del rango del objetivo, del número de acciones y de los costos.

## H. Objetivo efectivo y margen de seguridad

- **El objetivo reportado ya incluye un margen.** `objetivo_por_defecto:187-203`: en un objetivo binario,
  la clase 1, BAJAR si es minoritaria y SUBIR si no; `valor = umbral_decision ∓ MARGEN_OBJETIVO` (0,1,
  `:29`), recortado a 0,01–0,99. En uno continuo, `mediana + 0,1·rango`.
- **Ese es el valor que se optimiza.** No encontré otro objetivo "efectivo" distinto del reportado en
  `problema.py` (`self.deseado`, `brecha:382-384`).
- **Pero el éxito se mide sin margen.** `alcanzado:399-400` usa `brecha ≤ 1e-12`. `cerrar` deja la
  solución **justo en la frontera** (lo dice su propio comentario en `recortar:283`). Cualquier error del
  modelo o redondeo posterior la deja del lado malo.
- **Dónde poner un margen de seguridad**, dejando el objetivo reportado intacto y añadiendo
  `margen_seguridad` a la configuración (es un campo nuevo, ver J):
  1. en `ProblemaPrescripcion.__init__` (`problema.py:314-323`), al fijar `self.deseado`;
  2. o en `alcanzado:399`, exigiendo `brecha ≤ −margen`.

  La opción 1 afecta a la vez a la optimización, `cerrar` y `recortar`.
- **Para verificarlo:** el análisis existente `datasets_sinteticos/permanencia_ucc/salidas/analisis_verdad/margen.md`
  compara márgenes contra la verdad del sintético.

## I. Detectores

**Lista** (`modelos.py:TipoHallazgo`; acción por defecto en `plantilla.py:_ESPECIFICADORES:431-451`):

| Detector | Detecta | Sugiere |
|---|---|---|
| filas duplicadas | filas idénticas | eliminar duplicados |
| valores faltantes / alta proporción | NaN o centinelas | imputar mediana / excluir |
| ceros sospechosos | ceros que podrían ser faltantes | conservar (requiere confirmación) |
| constante / casi constante | sin variación | excluir |
| posible identificador | enteros consecutivos sin repetir, nombre id/cod/dni/matrícula (`detectores.py:36-38`), texto único por fila | revisar |
| texto libre | texto largo y variado | excluir |
| posible fecha | fechas | excluir o separar por tiempo |
| variable categórica | texto ≤ 20 valores o enteros con 3–10 valores (`_origen_categorica:696-717`) | enteros: conservar numérica; texto: binaria, ordinal u one-hot |
| posible ordinal | categoría ordenada, escala de texto conocida (`_ESCALAS_ORDINALES:41-50`) o enteros consecutivos (`_orden_sugerido:169-186`) | usar el orden sugerido |
| distribución del objetivo / desbalance | clases | conservar (agrupar si hay más de 2 clases) |
| redundantes, recodificación 1 a 1, derivada, binaria derivada, correlación casi perfecta | columnas con la misma información | excluir una o la derivada (confirmación si toca el objetivo) |
| mezcla de unidades | dos grupos de valores | conservar (confirmación) |
| asimetría fuerte | sesgo | **aplicar logaritmo** (por defecto) |
| faltantes dependientes del objetivo | faltantes informativos | imputar con indicador (confirmación) |
| tamaño efectivo insuficiente | pocas filas por clase | informativo |
| grupo redundante | grupo de variables casi colineales | conservar (confirmación) |

**¿Sugiere tipo, orden ordinal o datos personales?**

- **Tipo:** solo de forma indirecta. El detector de categóricas es la única sugerencia de tipo. Una entera
  con más de 10 valores **siempre** queda como continua, sin hallazgo.
- **Orden ordinal:** sí, pero solo con los tres criterios de `_orden_sugerido` y 8 escalas de texto fijas
  (en español y una en inglés: low/medium/high).
- **Datos personales:** **no hay detector.** `POSIBLE_IDENTIFICADOR` solo mira unicidad y el nombre. No
  hay nada para nombres, correos, teléfonos, direcciones ni documentos con repeticiones (búsqueda de
  `correo|email|telef|pii` en el núcleo: sin resultados).

**Fallos conocidos, confirmados con `revisar_columnas.py`:**

- **DropOut, `Course`** (17 códigos de programa): **continua sin ningún hallazgo**, porque tiene más de 10
  valores. Lo mismo pasa con otros **códigos nominales**:
  - `Application mode` (18);
  - `Previous qualification` (17), a la que además se sugiere **aplicar logaritmo**;
  - `Nacionality` (21), también con **logaritmo**;
  - `Mother's/Father's qualification` y `Mother's/Father's occupation` (29–46).
- **DropOut, `Marital status`** (códigos nominales 1–6): sugerida como **ordinal** por "enteros
  consecutivos".
- **Ordinales con etiquetas de texto (xAPI):** `StageID` (3 niveles escolares) y `GradeID` (10 grados) se
  sugieren como **one-hot**, porque sus etiquetas no están en `_ESCALAS_ORDINALES`. `GradeID` añade 9
  columnas.
- **xAPI, objetivo de 3 clases** (`Class`): la sugerencia es conservar las clases, y eso bloquea el modelo
  causal (`OBJETIVO_MULTICLASE`).
- **xAPI, tamaño:** con las sugerencias quedan **60 variables finales**, por encima de
  `COLUMNAS_PC_MAXIMO = 50` (`preparacion.py:1192`). El servidor bloquea; la CLI solo advierte.

**Sugerencias por columna (resumen):**

- **DropOut** (4 424 × 37, 29 hallazgos, 34 variables finales):
  - Las binarias, bien.
  - Las continuas reales, bien.
  - `GDP` excluida por recodificación 1 a 1 con `Unemployment rate`.
  - `International` excluida por ser binaria derivada de `Nacionality`.
  - 17–18 acciones con "requiere confirmación", según la submuestra (ceros sospechosos en ocupaciones
    y unidades curriculares, grupo redundante).
  - El nombre `Daytime/evening attendance` lleva un tabulador final.
- **Factores** (493 × 14, 14 hallazgos, 13 variables finales): 6 ordinales bien detectadas (Ingreso,
  Computadoras, Preparación, Videojuegos, Asistencia, Inglés), 4 binarias y `Semestre` (11 valores) como
  continua. Se eliminan 2 duplicados.
- **xAPI** (480 × 17, 19 hallazgos): 9 de texto (binaria u one-hot según lo anterior), 4 de conteo
  continuas con ceros sospechosos y el objetivo de 3 clases.

## J. Formato 4 y compatibilidad

**Qué obliga a un formato 4.** Cualquier cambio que un lector v0.6 interprete distinto o rechace:

- **Campos o archivos nuevos.** El lector rechaza **campos desconocidos** (`artefacto/formato.py:_Lector.objeto:147-153`) y
  **archivos desconocidos** en el zip (`artefacto/cargar.py:170-172`, `:320`). Por eso cualquier campo
  nuevo en `manifest.json`, `esquema_entrada.json` o `controles.json` necesita un formato nuevo. Casos
  para v0.7: margen de seguridad, objetivo efectivo, controles discretos de ordinales y el rol `id` o de
  dato personal.
- **Configuración de la prescripción.** Se reconstruye con dataclasses
  (`prescripcion/configuracion.py:configuracion_desde_diccionario:361`), así que un campo nuevo rompe a
  los lectores viejos.
- **Cambios de semántica sin cambio de forma.** Por ejemplo, nuevas unidades de `cambio_maximo`, nuevas
  familias de mecanismo o un nuevo criterio de `alcanzado`, que cambia el golden.

**Cómo garantizar que los formatos 1–3 siguen cargando y verificando igual:**

- **Ya existe:**
  - `VERSIONES_SOPORTADAS` (`formato.py:46`);
  - las ramas por versión en `cargar.py:213` (librerías estrictas), `:354` (huella bit a bit en el
    formato 1) y `:389` (límites de las ordinales);
  - en `golden.py`, la rejilla solo se exige con `version_formato ≥ 3` (`:268`), y un aviso ausente cuenta
    como falso en los formatos < 3 (`:381`).
- **Fixtures reales:**
  - formato 2: `nucleo/tests/datos_formato2/*.scotty`, con `test_artefacto_formato2.py:17,22,31`;
  - formato 3: `docs/artefactos/*_v2_*.scotty`;
  - formato 1: **solo reempaquetando** un artefacto actual (`test_artefacto.py:406-435`). No hay un
    `.scotty` de formato 1 real.
- **Propuesta:** cada cambio de formato añade su versión a `VERSIONES_SOPORTADAS` **sin quitar ramas**,
  congela un fixture real por formato (1, 2 y 3) y añade una prueba paramétrica `cargar_artefacto` +
  `verificar_golden` que exija resultado **idéntico** sobre todos ellos. Fue el hueco que dejó romperse el
  golden del formato 2 en v0.6.0.
- **Riesgo:** los fixtures `.scotty` traen `train.parquet` con datos reales (DropOut y Factores) en un
  repositorio público. Ver los riesgos.

## K. Recorte de DropOut a 100 filas

**No está en el código.** Ningún recorte a 100 filas aparece en el núcleo, el servidor, la interfaz, las
configuraciones ni los scripts.

**Origen.** La única mención está fuera del repositorio:
`DatosWeb/Claude outputs/contexto_sesion_scotty_portal*.md`, que dice "antes se recortó a 100 filas por
RAM". En el proyecto `DatosWeb/2_proyectos_corridos/DropOut (descercion)`:

- el `.scotty` exportado tiene train completo (3 096 filas) y test (1 328);
- la calibración usó 1 845 casos;
- `prescripciones.csv` tiene 50 filas;
- **no hay evaluación** (`SIN_EVALUACION_PRESCRIPTOR`).

Es decir, lo que se recortó fue el **lote o la evaluación** en la interfaz, a mano, porque agotaban la RAM.

**Causa.** `prescripcion/lotes.py:_en_bloques:54-70` envía **todos los bloques a la vez** al ejecutor
(`:70`) y serializa el modelo, los datos, la configuración, la referencia y los vecinos en cada bloque.
`docs/artefacto.md:207` lo documenta.

**La medición muestra que no es la única causa: la RAM la consume ya el grupo de procesos.** Con 15
procesos (`cpu_count − 1` en este equipo, el valor de `procesos.py:39` y de
`pc_config.py:ConfiguracionPC.procesos`), **PC solo, con DropOut de 1000 filas, pasa de 2,5 GB a los
26 s**. Cada proceso `spawn` cuesta unos 170 MB.

**Para usar el dataset completo** no hay que quitar nada del código. Hay que hacer dos cosas:

1. limitar los procesos por memoria disponible, no por CPU;
2. acotar los bloques en vuelo (ventana de cupos) en `_en_bloques`.

Ver la medición.

## L. Pruebas

| Suite | Cómo se corre | Total | Estado (2026-11-27) | Tiempo |
|---|---|---:|---|---:|
| Núcleo | `cd pc-app/nucleo && .venv/Scripts/python.exe -m pytest -q` (excluye `lento` por defecto) | 702 (689 + 13 `lento`) | **689 pasan**, 13 excluidas | 385 s |
| Núcleo, lentas | `… -m pytest -m lento -s` | 13 | no ejecutadas (aceptación con PC de 100 corridas) | — |
| Servidor | `cd pc-app/sidecar && .venv/Scripts/python.exe -m pytest -q` | 124 | **124 pasan** | 189 s |
| Interfaz | `cd pc-app/app && npx vitest run` | 65 (8 archivos) | **65 pasan** | 32 s |

---

## Medición

### Cómo se midió

- **Script:** `pc-app/herramientas/medicion/medir_pipeline.py`. Llama **al núcleo directamente**, sin
  servidor ni interfaz, y recorre el CSV hasta el `.scotty`.
  - Cada corrida se ejecuta en un subproceso.
  - El orquestador muestrea cada 100 ms la RSS de **todo el árbol de procesos** (incluidos los de PC y los
    de la prescripción) y la memoria libre del sistema.
  - Aborta si el árbol pasa de 2,5 GB, si quedan menos de 800 MB libres o si una etapa supera el tope de
    tiempo de la serie.
- **Archivos temporales:** el resultado de PC y el `.scotty` se escriben en `%TEMP%`, fuera del repo, y se
  borran al terminar cada corrida.
- **Resultados:** solo cifras agregadas, en `pc-app/herramientas/medicion/resultados/medicion_*.json|md`.
- **Configuración:** la de la aplicación por defecto. Las cuatro sustituciones de decisiones humanas
  están en la sección B.
  - 100 corridas de bootstrap y estimación de tiempo activada.
  - Prueba y `max_k` recomendados.
  - Evaluación del prescriptor completa (comparador, sensibilidades y los dos optimizadores).
- **Modos de ejecución:**
  - **1 proceso:** PC secuencial; calibración y evaluación sin ejecutor.
  - **N procesos:** PC en modo adaptativo con N procesos; calibración y evaluación reparten bloques entre
    N procesos, como el servidor.
- **Equipo:** 16 CPU y 15,4 GB de RAM. Docker estaba apagado.
- **Lectura de las cifras:**
  - "Pico árbol" es la RSS máxima del árbol durante la etapa. El `python.exe` del venv es un lanzador de
    unos 4 MB que arranca el intérprete real, así que la RSS del intérprete es prácticamente la del árbol
    en modo 1 proceso.
  - Las etapas de menos de 100 ms pueden no tener muestra de memoria.
  - Las corridas del mismo dataset no son comparables etapa por etapa en calibración y evaluación: PC da
    grafos distintos con cada submuestra, así que cambian los ancestros y las prescriptivas.

### Tabla dataset × tamaño × etapa (tiempo / pico RSS del árbol)

| Dataset | Filas | Proc. | Train | Var. | Prueba | carga | revisión | prep. | sel. prueba | PC | modelo | contraf. | calibración | evaluación | export. | Total | Pico árbol |
|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Factores | 493 (completo) | 1 | 343 | 13 | chisq | 0,03 s | 0,36 s / 164 MB | 0,10 s / 164 MB | 11 s / 357 MB | 32 s / 227 MB | 0,63 s / 220 MB | 0,03 s | 1 s / 221 MB | 27 s / 223 MB | 8 s / 229 MB | 88 s | 357 MB |
| permanencia | 3 000 (completo) | 1 | 2 100 | 15 | chisq | 0,02 s | 0,46 s / 166 MB | 0,07 s | 11 s / 359 MB | 43 s / 231 MB | 3 s / 227 MB | 0,03 s | **838 s** / 218 MB | **965 s** / 221 MB | 14 s / 236 MB | 1 880 s | 359 MB |
| DropOut | 500 | 1 | 350 | 34 | chisq | 0,03 s | 0,54 s / 167 MB | 0,06 s | 7 s / 362 MB | **103 s** / 261 MB | 0,30 s | 0,01 s | 0,63 s | 4 s | 6 s | 125 s | 362 MB |
| DropOut | 1 000 | 1 | 700 | 34 | chisq | 0,03 s | 0,52 s | 0,05 s | 8 s / 363 MB | 195 s / 264 MB | 1 s | 0,05 s | 252 s / 244 MB | 257 s / 247 MB | 20 s / 261 MB | 736 s | 363 MB |
| DropOut | 2 000 | 1 | 1 400 | 34 | chisq | 0,03 s | 0,54 s | 0,05 s | 16 s / 369 MB | **618 s** / 266 MB | 0,33 s | 0,01 s | 2 s | 14 s | 8 s | 661 s | 369 MB |
| DropOut | 4 424 (completo) | 1 | 3 096 | 34 | chisq (max_k 3) | 0,02 s | 0,74 s | 0,06 s | 75 s / 389 MB | **corte por tiempo** a 1 200 s (68/100 corridas) / 239 MB | — | — | — | — | — | 1 278 s | 389 MB |
| DropOut | 1 000 | **15** | 700 | 34 | chisq | 0,03 s | 0,54 s | 0,05 s | 8 s / 363 MB | **corte por RAM** a 26 s (30/100 corridas) / **2 572 MB** | — | — | — | — | — | 37 s | 2 572 MB |
| DropOut | 4 424 (completo) | **6** | 3 096 | 34 | chisq (max_k 3) | 0,02 s | 0,69 s | 0,05 s | 70 s / 390 MB | 448 s / **1 496 MB** | 5 s / 262 MB | 0,06 s | **corte por tiempo** a 1 800 s (2 575/3 096 casos) / 1 240 MB | — | — | 2 327 s | 1 496 MB |

Topes de tiempo por etapa: 3 600 s en la primera serie (Factores, permanencia, DropOut 500) y 1 200 s
en DropOut 1000, 2000 y completo con 1 proceso y con 15 procesos. En DropOut completo con 6 procesos,
1 800 s.

### Otros datos por corrida

| Corrida | Aristas (dirigidas / sin orientar) | Sin orientar en el subgrafo | Ancestros del objetivo | AUC test | Prescriptivas | μ elegido (advertencia) | Éxito en test (casos) | "Requiere revisión" |
|---|---|---:|---:|---:|---:|---|---|---:|
| Factores | 12 / 0 | 0 | 5 | 0,90 | 5 (3 congeladas) | 0,001 (sí; 0 % con toda la rejilla) | 2,3 % (44) | 18 % |
| permanencia | 11 / 2 | 0 | 6 | 0,84 | 6 | 0,001 (sí; 94,6 %) | 94,4 % (429) | 58 % |
| DropOut 500 | 8 / 14 | 1 | 2 | 0,66 | 2 | 0,1 (borde superior) | 100 % (21) | 52 % |
| DropOut 1000 | 23 / 11 | 3 | 5 | 0,87 | 5 | 0,1 (95,0 %) | 97,2 % (107) | 61 % |
| DropOut 2000 | 41 / 7 | 1 | 1 | 0,64 | 1 | 0,1 (borde superior) | 100 % (73) | 70 % |
| DropOut completo (6 proc.) | 75 / 7 (+1 ciclo) | 5 | 13 | 0,90 | — | — | — | — |

### Etapa dominante

- **DropOut: PC (chisq).** Crece mucho más que linealmente con las filas: 103 s → 195 s → 618 s →
  unos 1 750 s, proyectado desde 68 corridas en 1 193 s. La estimación de la app para el completo fue de
  2 474 s.
  - Es **chisq** por la regla de no monotonía, que en DropOut señala precisamente los **códigos nominales
    tratados como continuos** (`Course`, `Application mode`, `Mother's qualification`…).
  - Con 6 procesos y `max_k = 3`, PC baja a 448 s.
- **Con PC resuelto, mandan la calibración y la evaluación.**
  - Escalan con *casos × variantes × tamaño del subgrafo*.
  - En permanencia son el **95 %** del tiempo: 838 s + 965 s de 1 880 s.
  - En DropOut completo, la calibración con 6 procesos no terminó en 30 min (83 % hecho).
- **Memoria en modo 1 proceso:** estable en unos 220–390 MB en todos los tamaños. El pico es la
  estimación de tiempo de la selección de prueba, que lanza un subproceso. **El problema de RAM es solo
  del paralelismo:** cada proceso `spawn` cuesta unos 170 MB.

### Dónde se corta DropOut completo

| Modo | Dónde se corta | Por qué |
|---|---|---|
| 1 proceso | **PC** | tiempo: unos 29 min solo en PC, más calibración y evaluación |
| 15 procesos (el valor por defecto del servidor en este equipo) | **PC**, ya con 1 000 filas | **RAM**: 2,57 GB a los 26 s |
| 6 procesos | **Calibración de μ** | tiempo: proyección de unos 36 min; la evaluación del prescriptor, que en el servidor es la que agotaba la RAM, ni siquiera se alcanzó |

**Conclusión:**

- **Sí cabe:** PC y el modelo causal con DropOut completo, con 6 procesos y menos de 1,5 GB.
- **Lo que no cabe en un tiempo razonable** es la calibración y la evaluación tal como están: todos los
  casos de train, 9 μ, y en la evaluación cada caso de test se resuelve con comparador, sensibilidades
  (3 fracciones de `cambio_maximo` × 3 factores de μ) y los dos optimizadores, incluido el genético
  (`prescripcion/lotes.py:41-42,173,274`).
- **No medí** la evaluación de DropOut completo. Para medirla: `medir_pipeline.py --procesos 6
  --limite-etapa-s 7200 --corrida dropout:completo`, con unas 1,5–2 h.

---

## Riesgos

1. **Datos reales en el repositorio público.**
   - En la raíz están `DropOut.csv`, `ResearchInformation3_listo.csv`, `diabetic_data_*.csv` y
     `Supplementary data - PRV-FCM.xlsx`.
   - Los `.scotty` de `docs/artefactos/` y `pc-app/nucleo/tests/datos_formato2/` llevan `train.parquet`
     con filas reales.
   - Comprobado con `git ls-files`.
2. **Versión del núcleo engañosa.** `__version__ = "0.1.0"` (`__init__.py:16`, `pyproject.toml:7`),
   mientras las etiquetas van por v0.6.2. `version_nucleo` del manifest no sirve para saber con qué
   versión se exportó.
3. **El modo automático produciría prescripciones malas sin avisar con claridad:**
   - variables congeladas por `cambio_maximo < paso` (F);
   - ordinales descartadas sin aviso (`problema.py:270`);
   - μ en el borde de la rejilla (G);
   - éxito medido sin margen (H);
   - códigos nominales como continuas, con logaritmo (I).
4. **El paralelismo por defecto (`cpu_count − 1`) no escala con la RAM.** En un equipo de 16 hilos agota
   2,5 GB solo con PC.
5. **El servidor y la interfaz deciden cosas que el núcleo no decide** (lista en A). Un pipeline sin
   interfaz puede dar resultados distintos que la aplicación con los mismos datos.
6. **El lector de artefactos rechaza campos desconocidos.** Cualquier cambio de v0.7 en
   `controles.json`, el manifest o la configuración obliga a un formato 4, y hoy no hay fixture real del
   formato 1.

## Cambios propuestos para v0.7 (en orden)

| # | Cambio | Tamaño | Detalle |
|---|---|---|---|
| 1 | Pipeline sin interfaz en el núcleo | grande | `ejecutar_pipeline(csv, objetivo, politica)` con políticas explícitas para las 4 decisiones de B; registro de cada decisión automática en el artefacto; subcomando de CLI; prueba de humo de extremo a extremo. Que el servidor lo use, para no duplicar la lógica de A. |
| 2 | Paralelismo acotado por memoria | mediano | `procesos = min(cpu − 1, RAM libre / ~250 MB)`; ventana de bloques en vuelo en `lotes._en_bloques`. Permite DropOut completo. |
| 3 | `cambio_maximo` | chico | mínimo de un `paso` (o un nivel) cuando hay rejilla; avisar en lugar de congelar o descartar (`problema.py:270`). |
| 4 | μ | mediano | rejilla adaptativa (extender hacia abajo hasta μ = 0 o 10⁻⁵ y hacia arriba mientras haya meseta) o escalar μ por la pérdida típica; tratar el caso "soporte vacío con μ > 0" (G). |
| 5 | Margen de seguridad | chico (núcleo) + formato 4 | `margen_seguridad` en la configuración, aplicado a `deseado` (H). Exige formato 4. |
| 6 | Evaluación más barata | mediano | modo rápido por defecto (sin genético ni sensibilidades, o sobre una muestra) y modo completo opcional. Es la etapa dominante con PC resuelto. |
| 7 | Selección de prueba | chico | no decidir solo por "> 50 % categóricas"; considerar fisherz cuando las continuas son monótonas o comparar ambas en una submuestra (E). |
| 8 | Conocimiento previo | mediano | permitir aristas requeridas y orientaciones manuales **antes** del bootstrap (en `BackgroundKnowledge`), y una política automática para las aristas sin orientar que tocan el objetivo (D). |
| 9 | Detectores | mediano | códigos nominales (enteros de más de 10 valores con nombre o patrón de código, sin orden), no aplicar logaritmo a códigos, ordinales de texto con patrón numérico (`G-02…G-12`, niveles escolares), detector de datos personales (correo, teléfono, documento, nombre). |
| 10 | Quitar el recorte de DropOut | chico | no está en el código: basta con 2 y 6, y documentar que la evaluación de DropOut completo ya cabe. |
| 11 | Compatibilidad de formatos | chico | fixture real de los formatos 1, 2 y 3 y prueba paramétrica de carga y golden idénticos (J); `__version__` real del núcleo. |

---

## Decisiones tras el diagnóstico (2026-11-27)

- **Evaluación de DropOut completo:** no se mide ahora. Se medirá después de limitar el paralelismo
  (cambio 2) y de tener la evaluación rápida (cambio 6).
- **Datos en el repositorio público:** el historial no se reescribe por ahora. En la próxima fase los
  datasets salen del árbol, se añaden a `.gitignore` y un README indicará de dónde descargarlos.
  Licencias abajo.
- **Modo automático:**
  - Las variables modificables se preguntan **siempre** al usuario; no hay política por defecto.
  - Las aristas sin orientar tendrán una política explícita, que se definirá en el siguiente paso.
- **Margen de seguridad:** la persona ve su meta (p. ej. 0,80) y una línea que explica que el sistema
  apunta un poco más alto por la incertidumbre. En el modo avanzado el margen es editable.

## Fase 4: prescripción confiable en modo automático (2026-11-28)

Herramienta: `pc-app/herramientas/medicion/validar_fase4.py` (subcomandos `preparar`, `prescripcion`, `caida`,
`verdad`, `punta` y `tabla`); resultados en `herramientas/medicion/resultados/fase4_*.jsonl` (no versionados). Los
datos reales (Factores, xAPI, DropOut) se leen de `DatosWeb` y los artefactos quedan en `%TEMP%/scotty_fase4`.
4 procesos y tope de 2,5 GB.

### Antes y después

«v0.6» son las reglas de prescripción de v0.6.2 (las que siguen usando los formatos 1 a 3), sobre el mismo modelo
causal. «v0.7» es `entrenar` de punta a punta con los valores por defecto nuevos y la evaluación rápida (hasta 200
casos de test). El éxito «según el modelo» es la fracción de casos de test, de los que no cumplen la meta, cuya
prescripción la alcanza según el modelo; el «verdadero» se mide con la verdad del generador (solo banco B, con el
mismo modelo).

| Caso | Meta | Reglas | Congeladas | μ | Éxito (modelo) | Éxito verdadero | Costo medio | Sin acción | % cae a pedida | Tiempo | Semáforo |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| banco_a | por defecto | v0.6 | 0 | 0,001778 | 47,3 % | — | 1,000 | 18,6 % | — | 0,1 min¹ | — |
| banco_a | por defecto (0,630) | v0.7 (δ 0) | 0 | 0,021544 | 49,5 % | — | 1,000 | 18,0 % | 0,0 % | 0,3 min | rojo: meta_inalcanzable (alta) |
| banco_b | por defecto | v0.6 | 0 | 0,001 | 55,8 % | 6,0 % | 0,335 | 0,0 % | — | 2,5 min¹ | — |
| banco_b | por defecto (0,582) | v0.7 (δ 0) | 0 | 0,01 | 56,0 % | 6,2 % | 0,405 | 0,0 % | 0,0 % | 1,2 min | amarillo: orientacion_por_ajuste (media), meta_inalcanzable (media) |
| banco_c | por defecto | v0.6 | 0 | 0,031623 | 77,5 % | — | 0,119 | 0,0 % | — | 0,3 min¹ | — |
| banco_c | por defecto (0,393) | v0.7 (δ 0) | 0 | 1 | 77,5 % | — | 0,118 | 0,0 % | 0,0 % | 0,5 min | verde |
| banco_d | por defecto | v0.6 | 0 | 0,005623 | 42,5 % | — | 0,456 | 0,0 % | — | 0,7 min¹ | — |
| banco_d | por defecto (0,660) | v0.7 (δ 0) | 0 | 0,464159 | 41,5 % | — | 0,460 | 0,0 % | 0,0 % | 0,8 min | rojo: meta_inalcanzable (alta) |
| banco_e | por defecto | v0.6 | 1 | 0,001 | 0,0 % | — | — | 100,0 % | — | 0,0 min¹ | — |
| banco_e | por defecto (0,315) | v0.7 (δ 0) | 0 | 0,001 | 53,5 % | — | 1,000 | 0,0 % | 0,0 % | 0,2 min | amarillo: modelo_debil (media), accionables_sin_camino (media), meta_inalcanzable (media) |
| factores | por defecto | v0.6 | 3 | 0,001 | 2,3 % | — | 1,000 | 2,3 % | — | 0,0 min¹ | — |
| factores | por defecto (0,493) | v0.7 (δ 0) | 0 | 0,01 | 100,0 % | — | 1,455 | 0,0 % | 0,0 % | 0,2 min | amarillo: accionables_sin_camino (media), pocos_datos (media) |
| xapi | por defecto | v0.6 | 0 | 0,005623 | 100,0 % | — | 0,847 | 0,0 % | — | 0,1 min¹ | — |
| xapi | por defecto (0,234) | v0.7 (δ 0) | 0 | 0,046416 | 100,0 % | — | 0,847 | 0,0 % | 0,0 % | 0,5 min | rojo: accionables_sin_camino (media), orientacion_por_ajuste (media), pocos_datos (alta), bootstrap_columnas_quitadas (baja) |
| permanencia | por defecto | v0.6 | 0 | 0,001 | 62,5 % | — | 0,243 | 0,0 % | — | 1,4 min¹ | — |
| permanencia | por defecto (0,865) | v0.7 (δ 0) | 0 | 0,002154 | 61,5 % | — | 0,215 | 0,0 % | 0,0 % | 0,9 min | amarillo: accionables_sin_camino (media), meta_inalcanzable (media) |
| dropout | por defecto (0,239) | v0.7 (δ 0) | 0 | 0,021544 | 53,5 % | — | 0,471 | 0,5 % | 0,0 % | 28,7 min | amarillo: meta_inalcanzable (media), posible_fuga_causa_directa (media) |
| dropout | explícita (0,189) | v0.7 (δ 0,1) | 0 | 0,004642 | 59,5 % | — | 0,709 | 0,0 % | 20,0 % | 33,5 min | amarillo: meta_inalcanzable (media), posible_fuga_causa_directa (media) |

¹ v0.6: calibración y evaluación completa sobre el mismo modelo, no de punta a punta (no es comparable con la columna de v0.7, que es `entrenar` completo con evaluación rápida).

- **Congeladas:** 0 en todos los casos (antes, 3 en Factores y 1 en `banco_e`). **Fuera de la rejilla:** 0 en todos.
- **Sin acción cuando había una acción factible:** 0 en todos. El 18 % sin acción de `banco_a` son casos sin ninguna
  acción factible (con μ ≈ 0 tampoco alcanzan la meta).
- **Casos que cambian de v0.6 a v0.7** (mismos casos de test, evaluación completa): `banco_e` 459 pasan de sin
  acción a con acción y 248 pasan a alcanzar la meta; Factores, 1 y 43; permanencia, 0 y 4; `banco_d`, 2 dejan de
  alcanzarla; el resto, sin cambios.
- **DropOut v0.6.2** no terminaba de punta a punta: con 6 procesos la calibración se cortó a los 30 min (sección
  «Medición»). Ahora: **28,7 min con la meta por defecto y 33,5 min con una meta explícita** (con δ), pico de
  1,14 GB. Por etapa (por defecto / explícita): PC 6,1 / 11,7 min (la segunda medición de PC salió más lenta con la
  misma configuración; no se investigó), calibración 10,9 / 10,2, evaluación 9,4 / 9,3, exportación 2,1 / 1,7.
  Antes de los cambios A y B la exportación tardaba 22,6 min (golden, verificación y comparación en serie) y la
  evaluación, hasta 19,4 min con meta explícita.
- **Semáforo:** verde solo en `banco_c`. Rojo en `banco_a` y `banco_d` (la meta pedida no se alcanza en más de la
  mitad de los casos) y en xAPI (pocos datos: menos de 5 casos de la clase menos frecuente por variable). En DropOut,
  amarillo: el 46,5 % de los casos no alcanza la meta pedida y Debtor y Tuition fees up to date (posible fuga) son
  causas directas y accionables, pero ninguna prescripción las cambia.

### Margen de seguridad δ contra la verdad

Con un confusor latente, la meta efectiva más exigente mejora el éxito **verdadero**. El de permanencia es el
proyecto de la app (meta 0,80; `validar_fase4.py verdad`); el de banco B, la meta por defecto (0,58).

| Caso | v0.6 | δ = 0 | δ = 0,05 | δ = 0,10 | δ = 0,15 |
|---|---:|---:|---:|---:|---:|
| Permanencia, éxito verdadero (costo de los exitosos) | 37,5 % (0,79) | 37,8 % (0,72) | 42,4 % (1,14) | **48,3 % (1,80)** | 47,7 % (2,19) |
| Permanencia, % que cae a la pedida | — | 0 | 5,3 | 14,9 | 47,7 |
| Banco B, éxito verdadero (costo) | 6,0 % (0,34) | 6,2 % (0,34) | 21,8 % (0,50) | **30,5 % (0,57)** | 23,0 % (0,53) |
| Banco B, % que cae a la pedida | — | 0 | 11,6 | 20,1 | 32,8 |

δ = 0,10 es el mejor en los dos; con 0,15 sube el costo, no mejora el éxito y muchos más casos caen a la pedida. Se
mantiene **δ = 0,10, provisional**. **Reproducción** del margen en permanencia (v0.6, metas 0,80 y 0,90): el éxito
verdadero sube de 37,5 % a 51,1 % (costo 0,79 → 1,92); la cifra anterior (≈76 %, costo ≈2,31) **no se
reproduce** con este proyecto y estos 323 casos (no se identificó la causa: otro proyecto, otra muestra u otra
definición de éxito).

Desde esta fase, **con la meta por defecto no se aplica δ** (ya deja un margen respecto del umbral). En banco B la
meta por defecto da 6,2 % de éxito verdadero sin δ y 30,5 % con δ: ahí ese margen no basta frente al confusor.

### Caída a la meta pedida en caliente (B)

Misma meta explícita (la de por defecto + 0,05) y mismo μ; «desde cero» es la versión anterior (5 arranques):

| Caso | Casos | Caen a la pedida | Éxito en caliente / desde cero | Mismo resultado caso a caso | Costo medio en caliente / desde cero | Tiempo |
|---|---:|---:|---:|---:|---:|---:|
| Permanencia | 570 | 305 | 53,5 % / 53,5 % | 570 / 570 | 0,2747 / 0,2780 (−1,2 %) | −34 % |
| Banco B | 535 | 102 | 49,7 % / 49,7 % | 535 / 535 | 0,4990 / 0,5033 (−0,9 %) | −34 % |
| Factores | 44 | 0 | 100 % / 100 % | 44 / 44 | 1,5455 / 1,5455 | igual |

### Evaluación rápida frente a completa y calibración por submuestra

| Caso | Éxito completa | Éxito rápida (casos) | Costo completa / rápida | μ con submuestra / con todos los casos |
|---|---:|---:|---:|---:|
| banco_a | 47,3 % | 49,5 % (200) | 1,000 / 1,000 | 0,1 / 0,1 |
| banco_b | 55,8 % | 56,0 % (200) | 0,570 / 0,635 | 0,0022 / 0,0046 |
| banco_c | 77,5 % | 77,5 % (187) | 0,186 / 0,186 | 1 / 1 |
| banco_d | 42,0 % | 41,5 % (200) | 0,789 / 0,857 | 0,464 / 0,464 |
| banco_e | 54,0 % | 53,5 % (200) | 1,000 / 1,000 | 0,1 / 0,1 |
| Factores | 100 % | 100 % (44) | 1,545 / 1,545 | 0,0215 / 0,0215 |
| xAPI | 100 % | 100 % (40) | 0,946 / 0,946 | 0,0215 / 0,0215 |
| Permanencia | 63,4 % | 63,5 % (200) | 0,255 / 0,256 | 0,001 / 0,001 |

(Medido con δ también sobre la meta por defecto, antes de ese cambio.) El éxito de la rápida queda a menos de
2,2 puntos del de la completa; el costo, hasta un 12 % arriba en B y D. La submuestra de 300 casos da el mismo μ que
todos los casos salvo en B (un punto de la rejilla más abajo).

### Preguntas abiertas, para revisar con el asesor

Se dejan como están (decisión del 2026-11-29); no se investigaron más.

1. **La reproducción del margen no coincide.** En permanencia, pasar de meta 0,80 a 0,90 (v0.6) sube el éxito
   verdadero de 37,5 % a 51,1 % (costo 0,79 → 1,92), no al ≈76 % (costo ≈2,31) de la medición anterior. No se
   identificó la causa: proyecto, muestra o definición de éxito distintos.
2. **En banco B la meta por defecto no basta como margen.** Sin δ (la regla con la meta por defecto) el éxito
   verdadero es 6,2 %; con δ = 0,10, 30,5 %. La meta por defecto ya deja 0,1 respecto del umbral, pero frente al
   confusor latente de B no alcanza.
3. **μ de DropOut: train frente a test.** La calibración llega a 100 % de éxito en toda la meseta en train y se
   elige el mayor μ (0,0215), pero en test el éxito es 53,5 %. Una corrida anterior, con μ = 0,01 y δ también sobre
   la meta por defecto, dio 60,5 % (no es directamente comparable). La diferencia entre train y test no se
   investigó.

### Bootstrap

xAPI: **100/100 corridas válidas** (en una se dejó fuera `NationalITy=KW`, constante en esa submuestra); con el
núcleo anterior eran 99/100 (una descartada). Las aristas estables son **las mismas 22**.

## Licencias de los datasets reales del repositorio

| Archivo(s) | Dataset de origen | Licencia | Cita / DOI | Cómo se verificó |
|---|---|---|---|---|
| `DropOut.csv` | Predict Students' Dropout and Academic Success (UCI, id 697) | **CC BY 4.0** | Realinho, Vieira Martins, Machado y Baptista (2021), doi:10.24432/C5MC89 | página de UCI; coincide en filas (4 424), columnas y clases. La identificación es por estructura: el archivo no trae la cita. |
| `ResearchInformation3_listo.csv` | Student Performance Metrics Dataset (Mendeley Data, v1, 2024-10-07) | **CC BY 4.0** | Hasan, Hasan y Manzoor (2024), doi:10.17632/5b82ytz489.1 | el `ResearchInformation3.csv` original del escritorio tiene **el mismo sha256** que el archivo de Mendeley (`a3c6ce12…76b3`). `_listo` es una versión derivada (columnas renombradas y objetivo `Clase` binario). |
| `diabetic_data_final_v2.csv`, `diabetic_data_reducido.csv` | Diabetes 130-US Hospitals for Years 1999-2008 (UCI, id 296) | **CC BY 4.0** | Clore, Cios, DeShazo y Strack (2014), doi:10.24432/C5230J | página de UCI. Son versiones derivadas (columnas recodificadas en español), identificadas por el nombre y las columnas. |

- **Qué exige la licencia:** CC BY 4.0 permite redistribuir y adaptar con **atribución**: cita, enlace a
  la licencia e indicar los cambios. Hoy el repo publica los tres sin atribución ni aviso de cambios. Eso
  incumple la licencia aunque no la publicación en sí.
- **Pendiente de revisar:**
  - **Mientras sigan en el repo**, los `.scotty` (`docs/artefactos/` y `nucleo/tests/datos_formato2/`)
    también necesitan atribución, porque contienen filas derivadas de DropOut y Factores.
  - **Fuera de este análisis:** `Supplementary data - PRV-FCM.xlsx` y los datasets de
    `pc-app/datasets_prueba/` no se revisaron.
