# Artefacto `.scotty`

Un artefacto es un único archivo con todo lo necesario para **predecir, prescribir y calcular
contrafactuales de estudiantes nuevos sin entrenar nada**: el modelo causal, la configuración de la
prescripción, el modelo de referencia, los datos de train (para la evidencia de vecinos) y los
esquemas de entrada. No usa `pickle`: solo JSON y Parquet.

Lo escribe Scotty PC (`pcapp_nucleo.artefacto.exportar`) y lo lee cualquier aplicación que instale el
núcleo (`pcapp_nucleo.artefacto.cargar`), sin la carpeta del proyecto, sin SQLite y sin el dataset
original.

## Exportar

| Desde | Cómo |
|---|---|
| La app | Pestaña **Lote** de Prescripción → **Exportar para producción (.scotty)** (elige la carpeta; es un trabajo con progreso). |
| El sidecar | `POST /proyectos/{id}/prescripcion/exportar-artefacto` con `{"carpeta_destino": "..."}` → trabajo (`tipo: exportacion_artefacto`); el mensaje del trabajo completado trae la ruta. |
| La terminal | `python -m pcapp_nucleo exportar-artefacto <carpeta_proyecto> <destino>` |
| Python | `exportar_artefacto(carpeta_o_objetos, destino) -> Path` (o `exportar_artefacto_completo`, que además devuelve advertencias y la comparación con Scotty PC). |

El archivo se llama `<proyecto>_v<version_resultado>_<AAAAMMDD-HHMMSS>.scotty`. **Nunca se
sobrescribe** un archivo existente (se añade `_2`, `_3`…).

### Condiciones que bloquean la exportación (`ErrorExportacion`)

- La prescripción no está vigente (su huella no es la del modelo causal) o no hay prescripción guardada.
- μ efectivo es `None` (automático sin calibrar).
- Los supuestos de las variables prescriptivas no están confirmados.
- `evaluar_prescribibilidad` devuelve algún bloqueante (por ejemplo, no hay variables prescriptivas).
- Las librerías instaladas no son las del modelo (no se podría reproducir), o el train reconstruido
  con receta y dataset no es el del modelo.
- El artefacto recién escrito no supera su propia verificación (`verificar_golden`).

### Advertencias que no bloquean (van en `manifest.advertencias`)

`SIN_EVALUACION_PRESCRIPTOR` (o `EVALUACION_PRESCRIPTOR_OBSOLETA`, si la evaluación no corresponde al
modelo y a μ actuales), `INTERMEDIAS_BINARIAS` (el modelo usa Monte Carlo), `COSTO_PARSIMONIA` y las demás
advertencias no bloqueantes de aplicabilidad (por ejemplo `MODIFICABLES_SIN_CAMINO`).

## Contenido

Un zip con fechas fijas (1980-01-01), de modo que el mismo contenido da el mismo archivo.

| Archivo | Contenido |
|---|---|
| `manifest.json` | Identidad y resumen (abajo). |
| `receta.json` | La receta de preparación (se reutiliza `preparar_nuevos`). |
| `modelo_causal.json` | El modelo estructural (mecanismos por parámetros, huella, `train_sha256`). |
| `prescripcion.json` | Configuración, modelo de referencia y calibración de μ. |
| `train.parquet` | El train preparado, con índice y tipos (zstd). |
| `predicciones_train.parquet` | (formato 2) `eta` de cada mecanismo sobre train, sin pérdida: el mismo vector que resume la huella. Sirve de referencia para cargar en otra plataforma (ver «Carga exacta y equivalente»). |
| `esquema_entrada.json` | Columnas **originales** (nombres exactos, también con tabuladores). |
| `controles.json` | Qué se puede modificar y dentro de qué límites. |
| `evaluacion.json` | Evaluación del modelo y, si es vigente, del prescriptor. |
| `golden.json` | Casos de verificación con sus resultados. |
| `registro_decisiones.json` | (formato 4) Las políticas con las que se entrenó y cada valor elegido sin un humano (ver «Formato 4»). |
| `calidad.json` | (formato 4) El resumen de calidad: semáforo `verde`/`amarillo`/`rojo`, sus motivos y la nota sobre confusores (ver «Resumen de calidad»). |

### `manifest.json`

`formato = "scotty-artefacto"`, `version_formato = 4` (**estable** desde la v0.7.0; el 1, el 2 y el 3 se siguen leyendo; ver «Comportamiento por formato»), `creado_en`, `version_nucleo` (la de `pcapp_nucleo`, de una sola fuente: `pcapp_nucleo/_version.py`; `0.7.0` desde la v0.7 (`0.7.0.dev0` durante su desarrollo); los artefactos exportados hasta v0.6.2 dicen `0.1.0` y cargan igual, con un aviso que pide verificar el golden),
`versiones_librerias` (pygam, scikit-learn, numpy, scipy, y desde el formato 2 también python, pandas, pyarrow y networkx), `proyecto` (id, nombre, archivo, sha256 del dataset), `objetivo` (columna, tipo,
`clase_positiva`, `clase_objetivo`, medida, dirección, deseado, `umbral_decision`), `prescripcion` (`mu`,
`mu_origen` = `manual` | `automatico`, optimizador), `modelo` (`huella`, `train_sha256`,
`version_resultado_pc`), `variables_prescriptivas`, `supuestos_confirmados`, `resumen_evaluacion`,
`aviso` (el aviso permanente), `advertencias`, `archivos` (sha256 de cada archivo) y `golden_sha256`.

### `esquema_entrada.json`

Por columna: `nombre` (exacto), `nombre_visible` (sin caracteres de control ni espacios extra),
`tipo` (`continua` | `binaria` | `ordinal` | `categorica`), `categorias`, `minimo`/`maximo` observados en
train **en unidades originales**, `rol` (`ancestro_objetivo` | `prescriptiva` | `fuera_del_subgrafo` | `id`),
`admite_faltantes`, `imputacion` y `detalle_imputacion`. El rol `id` está reservado: hoy las columnas
identificadoras se descartan en la receta y no llegan al esquema.

### `controles.json`

Por variable prescriptiva: `variable`, `nombre_visible`, `tipo`, `direccion`, `minimo`, `maximo`,
`cambio_maximo`, `costo`, `estados_permitidos`, `permitida`, `paso` y `valores_permitidos`. Solo hay controles de
las variables con supuestos confirmados. Todo está en **unidades originales** (ver «Formato 3»).

| Campo | Continuas | Ordinales | Binarias y categóricas |
|---|---|---|---|
| `minimo`, `maximo` | Límites absolutos | Límites absolutos, **en valores originales** | `null` |
| `cambio_maximo` | Máximo cambio respecto al valor actual | Ídem, en valores originales (créditos, no niveles) | `null` |
| `paso` | Resolución con la que prescribe el núcleo (1 para enteras, 0,5 para horas a media hora, `null` = libre) | `null` (se usa `valores_permitidos`) | `null` |
| `valores_permitidos` | `null` | Niveles a los que se puede pasar | `null` |
| `estados_permitidos` | `null` | Etiquetas de esos niveles | Valores a los que se puede pasar |

`valores_permitidos` es una lista, por orden de nivel, de `{"valor": número, "etiqueta": texto | null}`: `valor` es
el valor original del nivel (la etiqueta si todas son números —créditos 14, 15, …— y entonces `etiqueta` es `null`;
si no, su posición 0, 1, … y `etiqueta` es el texto, p. ej. `{"valor": 2, "etiqueta": "alto"}`). Solo incluye los niveles que están entre
`minimo` y `maximo` y en `estados_permitidos`.

### Formato 3: qué cambia para quien consume el artefacto (el portal)

Solo cambia `controles.json` (y el número `version_formato` de todos los archivos); `prescripcion.json`, el modelo y
el train son los mismos. Un lector del formato 2 que encuentre un `3` lo rechaza por `version_formato`; el núcleo
nuevo lee los formatos 1, 2 y 3.

1. **`paso` es el paso real, no «1 si hay enteros».** Antes era informativo (1 o `null`, solo continuas) y la
   prescripción podía proponer 2,4 tutorías. Ahora el núcleo solo propone múltiplos de `paso` (y el golden lo
   comprueba). Un portal debe usarlo como `step` del campo numérico y no esperar valores intermedios. Puede ser
   decimal (0,5). Ya no es un entero.
2. **Las ordinales traen `valores_permitidos`** (nuevo, obligatorio en el formato 3 para `tipo = "ordinal"`). Un portal
   debe ofrecer exactamente esos valores (lista desplegable o control deslizante discreto) y mostrar `etiqueta` cuando
   no es `null`. Antes había que deducir los niveles de `estados_permitidos`.
3. **Los límites de las ordinales están en valores originales.** En los formatos 1 y 2, `minimo`, `maximo` y
   `cambio_maximo` de una ordinal iban en **códigos** (posición del nivel): con créditos 8…22, «mínimo 2» significaba 10
   créditos. Ahora «mínimo 10» es 10 créditos, y `cambio_maximo = 6` son 6 créditos. Si las etiquetas son texto,
   el «valor original» es la posición (0 = el primer nivel). Al cargar un artefacto de formato 1 o 2, el núcleo
   convierte esos controles (`art.controles` ya los trae en valores originales; el archivo no se modifica).
4. **`prescribir` informa `solo_con_cambios_intermedios`** (booleano, siempre presente): `true` cuando el objetivo
   se alcanzaría con valores intermedios pero no con los permitidos por `paso` y `valores_permitidos`. Va junto con
   `alcanzado = false`, y su `explicacion` termina con «Alcanzable solo con cambios intermedios…». Un portal puede
   mostrarlo como «el objetivo exige un cambio más fino que la resolución configurada». Los resultados de `prescribir`
   y `acciones[].cambio`, `antes_numerico`, `despues_numerico` de una ordinal con muchos niveles (más de 10, que se
   resuelve como continua sobre su rejilla) también están en valores originales. El golden de un artefacto anterior no trae el campo: ausente equivale a `false`.

Los límites, el paso y los valores permitidos que cumple cada acción se verifican en `verificar_golden` (valor fuera de
la rejilla o de `valores_permitidos` = caso fallido), **solo en los artefactos de formato 3** (ver la tabla siguiente).

### Comportamiento por formato

El núcleo lee los formatos 1, 2, 3 y 4. Los artefactos antiguos se comportan como cuando se exportaron: los cambios de
comportamiento de la v0.7 (reglas de prescripción, margen de seguridad) **solo aplican al formato 4** y, dentro de él,
solo si su configuración dice `reglas = "v0.7"`.

| | Formato 1 | Formato 2 | Formato 3 | Formato 4 |
|---|---|---|---|---|
| Carga | Comprobación estricta (huella bit a bit), cualquier librería del manifest es estricta | Equivalente a 1 ULP; solo avisan python, pandas, pyarrow y networkx | Ídem formato 2 | Ídem formato 2 |
| `paso` de `controles.json` | **Informativo** (1 si en train solo hay enteros, `null` si no; solo continuas) | **Informativo**, igual que en el 1 | **Real**: el núcleo solo prescribe múltiplos del paso | Real |
| Rejilla al prescribir | No hay: se prescribe con lo que diga la configuración de `prescripcion.json` (normalmente sin paso, así que puede proponer 2,4975 o 0,5) | Ídem | Sí: `paso` y `valores_permitidos` | Sí |
| `verificar_golden` comprueba `paso` y `valores_permitidos` | **No** | **No** | **Sí** (un valor fuera de la rejilla es un caso fallido) | Sí |
| `valores_permitidos` de las ordinales | No existe | No existe | Obligatorio para `tipo = "ordinal"` | Obligatorio |
| Límites de las ordinales en `controles.json` | Códigos; al cargar se convierten a valores originales en memoria | Ídem | Valores originales | Valores originales |
| `solo_con_cambios_intermedios` en el golden | Ausente = `false` | Ausente = `false` | Siempre presente | Siempre presente |
| Reglas de prescripción (`configuracion.reglas`) | v0.6 (el campo no puede aparecer) | v0.6 | v0.6 | `"v0.7"` en lo exportado desde la v0.7; ausente = `"v0.6"` (configuraciones de la app que no se actualizaron) |
| Éxito de una prescripción | brecha ≤ 1e-12 | Ídem | Ídem | v0.6: ídem; v0.7: brecha ≤ −1e-4 respecto de la meta **pedida** |
| Meta efectiva y `metas` en `prescribir` | No | No | No | Con v0.7: apunta a min(meta + δ, techo) y cae a la pedida si no la alcanza; `metas` en cada resultado |
| `registro_decisiones.json`, `calidad.json` | No existen | No existen | No existen | Obligatorios |

`verificar_golden` mantiene en todos los formatos lo demás: límites (`minimo`, `maximo`), `cambio_maximo`, dirección y estados
permitidos de cada acción recalculada, y que alcance el objetivo con el motor exacto. El resultado de un artefacto de
formato 1, 2 o 3 es idéntico al de la versión con la que se exportó (golden idéntico en los 20 casos); está cubierto en
`pc-app/nucleo/tests/test_compatibilidad_formatos.py` con fixtures **sintéticos** exportados con los tags que producían
cada formato (v0.5.0, v0.5.2 y v0.6.2; `tests/fixtures/formatos/generar_fixtures.py`), que exige además que
`predecir`, `prescribir` y `contrafactual` den exactamente lo que daba v0.6.2 (`esperado.json`; todas las filas con
`pytest -m lento`). El formato 4 tiene su propio fixture congelado al cerrar la v0.7 (`formato4.scotty` y
`esperado_formato4.json`, `generar_fixtures.py --formato4`), con todos los campos opcionales de las fases 1 a 4: desde
entonces el núcleo debe dar exactamente lo mismo con él.

### Formato 4 (estable desde la v0.7.0)

**Estable:** desde la v0.7.0 su contenido no cambia. Un campo nuevo solo puede llegar como **opcional** (el lector lo
tolera ausente) o con un formato 5. Los artefactos de formato 4 exportados durante el desarrollo de la v0.7 (antes de la
fase 4) no traen `calidad.json` y no cargan: hay que volver a exportarlos. El resto del contenido es igual al del
formato 3.

Campos que solo existen en el formato 4 (un artefacto de formato 1 a 3 que los traiga se rechaza como alterado):

- **`prescripcion.json`, `configuracion.reglas` y `configuracion.margen_seguridad`** (v0.7 fase 4). `reglas`:
  `"v0.7"` (lo que exportan `entrenar` y la app con una configuración nueva) o `"v0.6"`; si falta, `"v0.6"` (una
  configuración guardada en la app antes de la v0.7 que no se actualizó: se comporta como entonces).
  `margen_seguridad` δ (0 a 1; mayor que 0 solo con `"v0.7"`). Con `"v0.7"`:
  - **cambio máximo por defecto** = max(25 % del rango, un paso): un paso en una ordinal es el mayor salto entre
    niveles consecutivos; en una numérica con `paso`, el paso. Ninguna accionable queda congelada por el valor por
    defecto;
  - **pérdida** = max(0, brecha + 1e-4) + μ·costo (bisagra lineal: μ es el precio máximo que se paga por punto de
    probabilidad); el éxito exige brecha ≤ −1e-4 respecto de la meta **pedida**;
  - **meta efectiva** = min(meta + δ, techo) (o max(meta − δ, piso) al bajar). Techo y piso: 0,99 y 0,01 en un
    objetivo binario; los percentiles 99 y 1 de train en uno continuo, con δ en fracción del rango. **Solo con una
    meta fijada explícitamente**: con la meta por defecto (umbral de decisión ± 0,1; mediana + 0,1·rango si es
    continuo; `prescripcion.configuracion.es_meta_por_defecto`) δ no se suma, porque esa meta ya deja un margen
    respecto del umbral; la efectiva es la pedida. Se optimiza la efectiva y, si no se alcanza, la pedida
    (`cae_a_meta_pedida`). «Ya cumple» y `alcanzado` se miden siempre contra la pedida;
  - **caída a la meta pedida**: si la mejor solución para la efectiva ya alcanza la pedida, se pule, se recorta y se
    hace un descenso en caliente desde ella (sin arranques al azar), y se queda la más barata que alcanza la pedida;
    si no la alcanza, un arranque en caliente desde ella; si tampoco, la pedida se da por inalcanzable (esa solución
    ya es la mejor posible para la efectiva). No se vuelve a optimizar desde cero. Validado contra la versión desde
    cero en permanencia, banco B y Factores: el mismo éxito caso por caso y el costo medio un 1 % menor
    (`docs/diagnostico_v07.md`).
- **`prescripcion.json`, `calibracion`** (v0.7): además de lo de antes, `reglas`, `casos_no_cumplen_train`,
  `tolerancia_meseta` (0,02), `exito_maximo`, `meseta` ([μ mínimo, μ máximo] con éxito ≥ máximo − 0,02), `borde`
  (`inferior`, `superior` o `null`), `ampliaciones` (textos) y `motivo`; cada punto de `rejilla` trae
  `costo_medio` (la curva μ–éxito–costo). Se elige el **mayor μ de la meseta**; si cae en un extremo, la rejilla
  (por defecto 10⁻³ a 1, 10 puntos) se amplía una década, hasta 3 veces. Se calibra sobre una submuestra estratificada
  de hasta 300 casos de train que no cumplen la meta. Si ningún μ alcanza `exito_calibracion`, se usa el de máximo
  éxito con una advertencia.
- **Resultado de `prescribir`, `metas`** (solo con reglas v0.7; con v0.6 la clave no aparece): `meta_pedida`,
  `meta_efectiva`, `margen_seguridad` (el δ **aplicado**: 0 con la meta por defecto), `meta_por_defecto`,
  `prediccion_antes`, `prediccion`, `alcanza_meta_pedida`, `alcanza_meta_efectiva` y `cae_a_meta_pedida`. En el
  golden de un artefacto v0.7 va tal cual.
- **`evaluacion.json`, `prescriptor.evaluacion`** (v0.7): `modo` (`rapida` por defecto en `entrenar`: hasta 200
  casos de test estratificados y solo la prescripción base, sin comparador ni sensibilidades; `completa`: todos),
  `casos_no_cumplen`, `costo_medio`, `porcentaje_sin_accion`, `tasa_meta_efectiva` y `porcentaje_cae_meta_pedida`.
  Con `modo = "rapida"`, `sensibilidad_*`, `comparacion_optimizadores` y `comparador` van vacíos.
- **`calidad.json`**: ver «Resumen de calidad».

- **Receta, `decisiones.conocimiento_previo`** (v0.7 fase 3): `{"inmutables": [...], "prohibidas": [{"origen",
  "destino", "justificacion"}], "obligatorias": [...]}`, tal como se declaró (las aristas derivadas están en el
  registro). Sin conocimiento previo la clave no aparece y la receta es la misma que antes.
- **Receta, codificación `agrupar_raras`** (v0.7 fase 3): `{"tipo": "agrupar_raras", "maximo_niveles",
  "frecuencia_minima"}` (los dos últimos solo si se fijaron; el esquema sugerido fija `maximo_niveles` cuando el
  presupuesto de 50 columnas de PC recortó categorías). Por defecto: como mucho 3 conservadas con al menos el 5 % de
  las filas. El mapeo está en
  `parametros_previos.codificaciones.<columna>` = `{"tipo": "agrupar_raras", "categorias": [conservadas, de más a
  menos frecuente], "otras": "(otras)", "agrupadas": [...], "frecuencias": {...}, "maximo_niveles",
  "frecuencia_minima"}`; las columnas preparadas son el one-hot de las conservadas («(otras)» es la referencia).
- **`esquema_entrada.json`, `agrupacion`** en la columna (categórica) con `agrupar_raras`: `{"otras", "conservadas",
  "agrupadas"}`. `categorias` lleva las conservadas y «(otras)». Al predecir o prescribir, un valor que no está en
  `categorias` va a «(otras)»: la fila es válida y el valor se informa en `categorias_no_vistas` (las columnas sin
  `agrupacion` siguen rechazando la fila).
- **`registro_decisiones.json`**: `pc/max_k` con su motivo (filas esperadas por celda con chisq, o sin límite con
  fisherz), las reglas de conocimiento previo (`pc/conocimiento:*`) y el mapeo de cada columna agrupada
  (`preparacion/agrupacion:<columna>`, con el motivo del presupuesto de columnas si lo hubo), una regla por nominal
  en one-hot (`pc/conocimiento:categorias:<columna>`: sin aristas entre sus indicadoras) y las columnas declaradas
  como posible fuga temporal (`pc/posible_fuga:<columna>`). Ver
  [`docs/entrenar_sin_interfaz.md`](entrenar_sin_interfaz.md), «Reglas automáticas de PC».

Añade `registro_decisiones.json`, que exporta `entrenar` (`pcapp_nucleo.entrenamiento`; ver
[`docs/entrenar_sin_interfaz.md`](entrenar_sin_interfaz.md)):

```json
{
  "version_formato": 4,
  "politicas": {"modificables": ["..."], "clases_positivas": null, "supuestos": "aceptar_y_registrar",
                "aristas_sin_orientar": "por_ajuste"},
  "decisiones": [
    {"etapa": "pc", "clave": "prueba", "valor": "fisherz", "motivo": "Recomendación de prueba vigente. ...",
     "alternativa": ["chisq", "kci"], "advertencia": false},
    {"etapa": "modelo_causal", "clave": "orientacion:A->B", "valor": {"origen": "A", "destino": "B", "diferencia_bic": 12.3},
     "motivo": "Orientada automáticamente: BIC ...", "alternativa": {"origen": "B", "destino": "A"}, "advertencia": true}
  ]
}
```

Cada decisión dice **qué** se decidió (`clave` = `valor`), **por qué** (`motivo`), la **alternativa** descartada si
la hay y si conviene **revisarla** (`advertencia`). Un artefacto exportado desde la app lleva el registro vacío
(allí las decisiones las toma una persona). `Artefacto.registro_decisiones` lo devuelve al cargar (`None` en los
formatos 1 a 3).

Claves de la fase 4: `configuracion_prescripcion/reglas` (`v0.7`, o `v0.6` con advertencia),
`configuracion_prescripcion/margen_seguridad` (δ, **provisional**), `configuracion_prescripcion/accion:<variable>` (con
el motivo del cambio máximo, p. ej. «subido a 1 para permitir al menos un paso»),
`configuracion_prescripcion/congelada:<variable>` (advertencia), `calibracion/mu` (con el motivo de la meseta y el
borde), `calibracion/ampliacion:<n>`, `evaluacion/modo`, `pc/corridas` (`{total, validas, descartadas,
con_columnas_quitadas, columnas, motivos_descarte}`), `pc/niveles` y `pc/niveles:<columna original>` (niveles
temporales escritos por columna original).

### Resumen de calidad (`calidad.json`, formato 4)

`pcapp_nucleo.calidad.resumen_calidad` lo calcula al exportar, con lo que ya se calculó al entrenar (no repite nada
costoso). `Artefacto.calidad` lo devuelve al cargar (`None` en los formatos 1 a 3).

```json
{"version": 1, "nivel": "amarillo",
 "motivos": [{"codigo": "mu_en_borde", "severidad": "media", "texto": "El ajuste automático ...", "detalle": {...}}],
 "nota": "Las estimaciones suponen que no hay causas comunes sin medir ..."}
```

`nivel`: `rojo` si algún motivo tiene severidad `alta`; `amarillo` si alguno es `media`; si no, `verde` (los `baja`
solo informan). `texto` está en lenguaje claro y se muestra tal cual. `nota` es fija (confusores sin medir).

| Código | Señal | Severidad |
|---|---|---|
| `modelo_debil` | AUC en test < 0,70 (binario) o R² < 0,30 (continuo) | `alta` si AUC < 0,60 o R² < 0,10; si no, `media` |
| `accionables_sin_camino` | Modificables sin camino causal al objetivo | `media` |
| `accionables_congeladas` | Prescriptivas que no se pueden mover con sus límites | `alta` si son todas; si no, `media` |
| `orientacion_por_ajuste` | Aristas orientadas por ajuste (no por PC) en un camino accionable → objetivo | `media` |
| `pocos_datos` | Casos de la clase menos frecuente (o filas, si es continuo) por variable < 10 | `alta` si < 5; si no, `media` |
| `mu_en_borde` | El μ calibrado quedó en un extremo tras ampliar la rejilla | `media` |
| `mu_sin_meseta` | Ningún μ alcanza `exito_calibracion` | `media` |
| `meta_inalcanzable` | Casos evaluados en que ninguna prescripción alcanza la meta **pedida** > 25 % (cualquier regla) | `alta` si > 50 %; si no, `media` |
| `meta_efectiva_inalcanzable` | Casos evaluados que alcanzan la pedida pero no la efectiva (solo falta el margen δ) > 25 % | `media` (nunca `alta`: la prescripción cumple lo pedido) |
| `bootstrap_descartadas` | Corridas de PC descartadas | `media` si > 5 %; si no, `baja` |
| `bootstrap_columnas_quitadas` | Corridas con columnas constantes o colineales dejadas fuera | `baja` |
| `posible_fuga_causa_directa` | Una columna marcada como posible fuga es causa directa del objetivo | `alta` si además es accionable y alguna prescripción evaluada la cambia (`cambio_medio`); si no (o sin evaluación del prescriptor), `media` |
| `posible_fuga` | Una columna marcada como posible fuga en otro lugar del grafo | `media` |
| `excluidas_por_presupuesto` | Columnas que no entraron por el máximo de 50 columnas de PC | `baja` |

Umbrales: AUC 0,7 es el mínimo convencional de una discriminación aceptable (Hosmer y Lemeshow) y por debajo de 0,6
apenas supera al azar; 10 eventos por variable es la regla clásica (Peduzzi et al., 1996). Meta pedida: con más de la
mitad de los casos sin una prescripción que la alcance, el prescriptor no cumple su función en la mayoría de los casos
(rojo); desde uno de cada cuatro, conviene revisar la meta o los límites (amarillo). Una fuga posible es roja solo si
se recomendaría actuar sobre ella; si solo distorsiona el modelo, es amarilla. Las señales del registro
(orientaciones, corridas, fugas, presupuesto) solo aparecen en artefactos de `entrenar`; uno exportado desde la app
tiene el registro vacío y esas señales no se evalúan.

## Cargar y usar

```python
from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden

art = cargar_artefacto("ruta.scotty")      # también acepta bytes
informe = verificar_golden(art)            # al arrancar el servicio
if not informe.correcto:
    raise SystemExit(informe.diferencias)
```

`cargar_artefacto` comprueba, en este orden: que sea un zip con los archivos esperados (ni más ni
menos, sin duplicados), el `formato` y la `version_formato`, el sha256 de cada archivo, las versiones de
las librerías (**una diferencia en pygam, scikit-learn, numpy o scipy es un error**; pyGAM está fijado en
0.12.0; en python, pandas, pyarrow y networkx solo agrega un aviso a `art.avisos_carga`), la versión del
núcleo (también solo un aviso), que `sha256_train(train)` sea el del modelo, que el modelo reconstruido
reproduzca su huella (exacta o equivalente, ver abajo), y que μ y las variables prescriptivas coincidan con el
manifest. Después construye una sola vez el modelo, la configuración, la referencia y el índice de vecinos.
Los errores son `ErrorArtefacto(mensaje, codigo)`, con `codigo` en `FORMATO`, `INTEGRIDAD`, `VERSIONES`
o `MODELO`.

### Carga exacta y equivalente

La huella del modelo es el sha256 de las predicciones (`eta`) de cada mecanismo sobre train. BLAS/LAPACK
distintos (por ejemplo Windows y Linux/Docker) pueden dar 1 ULP (~1e-16) de diferencia con las mismas versiones
de librerías, y entonces la huella no coincide aunque el modelo sea el mismo. Por eso un artefacto de formato 2
guarda en `predicciones_train.parquet` las predicciones del equipo que lo exportó y `cargar_artefacto` hace lo
siguiente:

1. Si la huella sha256 coincide: carga **exacta**.
2. Si no, compara las predicciones recalculadas con las guardadas con `rtol=1e-10` y `atol=1e-12`
   (`|a − b| ≤ atol + rtol·|b|`): si todas están dentro, carga **equivalente**; si alguna no, `ErrorArtefacto`
   (`MODELO`) con el mecanismo y la diferencia.

```python
art = cargar_artefacto("ruta.scotty", rtol=1e-10, atol=1e-12)   # la tolerancia es un parámetro
art.informe_carga.tipo          # "exacta" | "equivalente"
art.informe_carga.mecanismos    # por mecanismo: filas, filas_distintas, filas_fuera_de_tolerancia,
                                # diferencia_maxima_absoluta, diferencia_maxima_relativa
```

Una carga equivalente agrega un aviso a `art.avisos_carga`. Las predicciones guardadas solo valen de referencia si
su sha256 está en el manifest y reproducen la huella guardada del modelo. Scotty PC de escritorio sigue exigiendo igualdad bit a bit
(`modelo_desde_diccionario`). Los artefactos del formato 1 se siguen leyendo, con la comprobación estricta de siempre
(huella bit a bit y todas las librerías del manifest idénticas).

Todo se expresa en **unidades originales** (las del dataset tras la conversión de unidades de la
receta). Las filas son diccionarios `{nombre_exacto_de_columna: valor}`; los marcadores `NA`, `?`, `-`, `""`
y `None` cuentan como faltantes. El objetivo no se envía.

| Método | Devuelve |
|---|---|
| `art.manifest`, `art.esquema_entrada`, `art.controles` | Los datos del artefacto. |
| `validar_filas(df)` | `InformeValidacion`: columnas faltantes (con pista del nombre exacto), categorías no vistas, valores no numéricos, filas no preparables, valores fuera del rango de train (solo avisan). `fila` = posición en el archivo, desde 0. |
| `predecir(fila)` | `objetivo`, `medida`, `probabilidad`, `umbral_decision`, `clase`, `clase_etiqueta`, `probabilidad_clase_objetivo` (binario) o `valor` (continuo), `cumple_objetivo`, `causas` (`variable`, `categoria` directa/indirecta, `valor`, `valor_tipico`, `contribucion`, `prescriptiva`; de mayor a menor |contribución|), `extrapolacion`, `avisos`. |
| `prescribir(fila)` | Lo mismo que `ResultadoPrescripcion` de Scotty PC serializado (acciones, antes/después, `alcanzado`, `ya_cumple`, referencia, `requiere_revision`, `evidencia` de vecinos), con `caso = {"origen": "usuario", ...}`. |
| `contrafactual(fila, intervenciones)` | Con `intervenciones = [{"variable", "tipo": "fijar"\|"desplazar", "valor"}]`. Se puede intervenir cualquier variable del modelo, no solo las prescriptivas. |
| `prescribir_lote(df, progreso=None, cancelacion=None, procesos=1, tamano_bloque=...)` | `ResultadoLote`: un resultado por fila preparada (`fila`, `prescripcion`) y las filas que no se pudieron preparar. |

Los errores de la solicitud son `ErrorSolicitud(mensaje, campo, problemas)`; `campo` apunta a la columna
o a `intervenciones.<i>.<campo>`.

### Lotes y memoria

`prescribir_lote` procesa **por bloques, en secuencia**, liberando memoria entre bloques; `procesos=1`
es el valor por defecto. Con `procesos>1` usa un número acotado de procesos y envía cada bloque solo cuando
hay un trabajador libre. (El lote del sidecar, que envía todos los bloques de golpe y serializa el modelo y el
índice en cada uno, agotó la RAM con DropOut; el artefacto no repite ese diseño.)
`iterar_lote` entrega los bloques a medida que se calculan. `cancelacion.is_set()` se consulta entre
bloques y lanza `LoteCancelado`.

## Determinismo

El mismo artefacto con la misma fila da exactamente el mismo resultado. El optimizador usa una semilla
`SeedSequence([modelo.semilla, crc32(valores del caso redondeados)])`: **depende solo de los valores**, no
de la posición de la fila en el archivo (`semilla_por_valores=True`; Scotty PC conserva su comportamiento
anterior: para filas de test la semilla incluye el índice). El único campo no determinista de un resultado
es `segundos`, que el golden excluye.

## Golden y verificación

`golden.json` guarda hasta 20 casos de test (hasta 15 que no cumplen el objetivo y 5 que sí; si falta
un grupo, se completa con el otro). Cada caso trae `fila_original` (convertida a unidades originales),
`predecir`, `prescribir` y un `contrafactual` (fijar la primera variable prescriptiva en su máximo
permitido). Se calculan con la API de carga sobre el archivo recién escrito. `manifest.golden_sha256` es el
sha256 del JSON canónico (claves ordenadas, sin espacios) de los resultados.

`verificar_golden(art) -> InformeGolden` recalcula cada caso y compara. `predecir` y `contrafactual`: **igualdad
exacta** en lo discreto (textos, booleanos, enteros, claves y longitudes) y **≤ 1e-9** en los números. También
comprueba el sha256. Un microservicio debe llamarlo al arrancar y negarse a servir si `correcto` es falso.

`prescribir` se verifica por **resultado equivalente**. El optimizador usa arranques aleatorios y, si alguno no
converge (llega al tope de 300 iteraciones en un valle plano), 1 ULP de diferencia entre plataformas se amplifica
hasta ~1e-6 y el mínimo entre arranques puede elegir otro ganador, igual de válido. Por eso:

- Si el resultado coincide como antes (exacto en lo discreto, 1e-9 en los números), la trayectoria es **idéntica**.
- Si no, se acepta como **equivalente** cuando:
  - **Exacto:** `alcanzado`, `ya_cumple`, `requiere_revision`, `extrapolacion`, `aproximado`, los campos que solo
    dependen del caso (`antes`, `deseado`, `mu`…) y el **conjunto** de variables con cambio distinto de cero.
  - **Con tolerancia** (parámetros de `verificar_golden`, con estos valores por defecto): `costo_total` relativo
    ≤ 2 % (`costo_relativo`); `despues` (y `falta`) absoluto ≤ 0,01 (`despues_absoluto`); el `cambio` de cada acción
    ≤ 1,5 % del rango de train de su variable (`cambio_relativo_rango`).
  - **Válida:** la solución recalculada tiene cada valor final dentro de `[minimo, maximo]`, `|cambio| ≤
    cambio_maximo`, la dirección respetada, estados permitidos, y `alcanzado` con el motor exacto.
  - **No se comparan:** `traza`, `evidencia`, `referencia.despues`, `explicacion` ni `restricciones_activas`.

`InformeGolden` dice cuántos casos fueron `casos_identicos`, `casos_equivalentes` y `casos_fallidos`, en qué campo
falló cada uno (`campos_fallidos`: campo → índices de test) y, por caso, `trayectorias` (`resultado` y las
diferencias máximas `costo_relativo`, `despues_absoluto`, `cambio_relativo_rango`). El formato de `golden.json` no
cambia.

Además, al exportar se compara, de forma informativa y sin bloquear, con el flujo de Scotty PC
(`comparar_con_scotty_pc`): tasa de acuerdo en `alcanzado`, en las acciones y en `requiere_revision`, y
diferencia media y máxima de `despues`. Una tasa de acuerdo baja indica que la preparación o la semilla
difieren y conviene revisar antes de publicar.

## Decisiones de diseño

- **Parquet y la huella.** `sha256_train` incluye el índice y los nombres de columna; el viaje de ida y
  vuelta por Parquet los conserva (se probó con los dos proyectos reales) y el exportador lo verifica. Si
  no se conservara, la exportación falla: no se puede reconstruir el train desde receta y dataset, porque
  el artefacto no lleva el dataset.
- **`clase_objetivo`.** En objetivos binarios, la clase cuya probabilidad se predice (la positiva);
  `clase_positiva` conserva las etiquetas originales.
- **`permitida`.** Un control puede estar declarado pero desactivado; las prescripciones lo respetan.
- **Unidades.** Los límites del esquema y de los controles están en unidades originales (desde el formato 3 también
  los de las ordinales); las conversiones de la receta se aplican al preparar.
- **Versiones.** Un cambio en pygam, scikit-learn, numpy o scipy es un error (los parámetros del modelo dependen
  de ellas); un cambio en python, pandas, pyarrow, networkx o en la versión del núcleo es un aviso. En el formato 1
  toda librería del manifest es estricta.
- **Archivos desconocidos.** Un zip con archivos de más se rechaza, y también uno con campos
  desconocidos en el manifest, el esquema o los controles.

## Cómo verificar un artefacto

```bash
python -c "
from pcapp_nucleo.artefacto import cargar_artefacto, verificar_golden
a = cargar_artefacto('ruta.scotty'); print(a.avisos_carga); print(verificar_golden(a))"
```

Los informes (cifras agregadas) de los proyectos reales de ejemplo están en [`docs/artefactos/`](artefactos/).
Sus `.scotty` ya no están en el repositorio porque llevan el train preparado con filas reales (ver
[`DATOS.md`](../DATOS.md)): se regeneran desde los datasets públicos.
