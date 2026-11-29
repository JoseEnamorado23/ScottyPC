# Entrenar sin interfaz

`entrenar` lleva un dataset a un artefacto `.scotty` sin la app: recorre las mismas 10 etapas y llama a las
mismas funciones del núcleo que el servidor (`pcapp_nucleo.etapas`), así que con las mismas decisiones da un
artefacto equivalente al de la app según el criterio del golden
(`pc-app/sidecar/tests/test_equivalencia_entrenar.py`).

Lo que en la app decide una persona, aquí lo deciden **decisiones explícitas** o **políticas explícitas**.
Nada se elige en silencio: cada valor elegido sin un humano queda en el registro de decisiones del artefacto
(`registro_decisiones.json`, formato 4; ver [`artefacto.md`](artefacto.md#formato-4-en-desarrollo)).

> La v0.7 está en desarrollo: esta fase no cambia los valores por defecto de la prescripción
> (`cambio_maximo`, μ, margen) ni del descubrimiento (prueba, conocimiento previo); llegan en las fases 3 y 4.

## Uso

Desde la terminal (en `pc-app/nucleo`, con el entorno del núcleo):

```bash
python -m pcapp_nucleo entrenar --csv datos.csv --decisiones decisiones.json --salida modelo.scotty
```

Opciones: `--max-procesos N` (tope de procesos; gana sobre el cálculo por memoria), `--sin-evaluacion`
(no evalúa el prescriptor en test) y `--sin-estimacion` (no estima el tiempo del bootstrap; ver «Opciones»). Muestra el avance por etapa en la salida de error y, al terminar, el
tiempo por etapa y las decisiones que conviene revisar. Códigos de salida: `0` completado, `1` error (el
mensaje dice la etapa y qué falta), `130` cancelado (Ctrl+C; no queda ningún archivo a medias). Nunca
sobrescribe: si `--salida` existe, añade `_2`, `_3`...

Desde Python:

```python
import threading
from pcapp_nucleo.entrenamiento import entrenar

cancelar = threading.Event()
resultado = entrenar(
    "datos.csv", decisiones,                       # el contenido de decisiones.json
    progreso=lambda etapa, avance, mensaje: print(etapa, f"{avance:.0%}", mensaje),
    cancelar=cancelar, salida="modelo.scotty",
)
resultado.ruta, resultado.metricas, resultado.registro.advertencias
```

`progreso(etapa, avance_0_a_1, mensaje)` se llama al empezar (0) y al terminar (1) cada etapa, tras cada
corrida del bootstrap, cada mecanismo del modelo causal y cada bloque de casos de la calibración y de la
evaluación (el avance es el de la etapa). `cancelar` es cualquier objeto con `is_set()`: se revisa entre
etapas, entre corridas del bootstrap y entre bloques de la calibración y la evaluación; al cancelar se lanza
`EntrenamientoCancelado`, se terminan los procesos y se borran los temporales.

## Etapas

1. `carga` · 2. `revision` · 3. `preparacion` · 4. `seleccion_prueba` · 5. `pc` · 6. `modelo_causal` ·
7. `configuracion_prescripcion` · 8. `calibracion` · 9. `evaluacion` · 10. `exportacion`.

## `decisiones.json`

```json
{
  "objetivo": "permanece",
  "hoja": null,

  "preparacion": {
    "elecciones": {"ceros_sospechosos:horas_trabajo_semana": "conservar", "valores_faltantes:puntaje_saber11": "imputar_mediana"},
    "separacion": null
  },

  "esquema": {
    "politica": "aplicar_confianza_alta",
    "decisiones": {"estrato": "ordinal", "programa": "excluir", "materias_reprobadas": "numerica"},
    "ordenes": {"estrato": [1, 2, 3, 4, 5, 6]}
  },

  "pc": {"corridas_bootstrap": 100, "alpha": 0.05,
         "niveles": [["estrato", "genero", "edad_ingreso", "primera_generacion", "vive_con_familia", "puntaje_saber11"],
                     ["horas_trabajo_semana", "apoyo_financiero", "apoyo_bienestar", "creditos_matriculados"],
                     ["asistencia_pct", "horas_estudio_semana", "tutorias_asistidas"],
                     ["promedio_semestre", "materias_reprobadas"],
                     ["permanece"]]},

  "conocimiento_previo": {
    "inmutables": ["estrato", "genero", "edad_ingreso"],
    "prohibidas": [["apoyo_bienestar", "estrato"]],
    "obligatorias": [{"origen": "horas_estudio_semana", "destino": "promedio_semestre",
                      "justificacion": "Estudiar sube el promedio (literatura)."}]
  },

  "modelo_causal": null,

  "prescripcion": {
    "configuracion": {"objetivo": {"direccion": "subir", "valor": 0.8},
                      "acciones": {"horas_estudio_semana": {"direccion": "subir", "cambio_maximo": 6}}},
    "supuestos_confirmados": ["horas_estudio_semana", "tutorias_asistidas"]
  },

  "politicas": {
    "modificables": ["horas_estudio_semana", "tutorias_asistidas", "asistencia_pct", "apoyo_bienestar"],
    "clases_positivas": null,
    "supuestos": "exigir_confirmacion",
    "aristas_sin_orientar": "por_ajuste"
  },

  "opciones": {"max_procesos": null, "reserva_mb": 512, "estimar_tiempo": true, "evaluar": true, "nombre": "permanencia"}
}
```

Solo `objetivo` y `politicas.modificables` son obligatorios; el resto toma el valor que propone la app (y,
si nadie lo fijó, queda en el registro).

| Clave | Qué es | Si falta |
|---|---|---|
| `objetivo` | Columna objetivo. | Error. |
| `hoja` | Hoja, si el dataset es un Excel. | La primera. |
| `preparacion.decisiones` | Las decisiones de preparación **completas**, como las guarda la app (`decisiones.json` de un proyecto). | — |
| `preparacion.elecciones` | `{identificador del hallazgo: acción}`; los hallazgos sin elección usan la acción sugerida (como la plantilla de la app) y **cada uno queda en el registro**, como advertencia si la app pide confirmarla. Use `decisiones` o `elecciones`, no ambas. | Todas las sugeridas. |
| `preparacion.separacion` | Separación train/test (`ConfiguracionSeparacion`). | La sugerida por las decisiones (registrada). |
| `esquema` | Tipo de cada columna (ver «Esquema» abajo). No se usa con `preparacion.decisiones`. | Solo se excluyen identificadores y datos personales. |
| `pc` | Cambios sobre la plantilla de PC de la app (todas las variables en un nivel y el objetivo al final, con la prueba recomendada): `prueba`, `alpha`, `corridas_bootstrap`, `max_k`, `niveles` (se pueden escribir con las columnas **originales**: ver «Niveles temporales por columna original»), `umbral_frecuencia`, `semilla`... `procesos` y `modificables` no van aquí. `posible_fuga`: columnas que pueden medirse al final del período, después del resultado (ver abajo). | La plantilla; la prueba y `max_k` quedan en el registro con el motivo de la recomendación. |
| `conocimiento_previo` | Lo que se sabe antes de ver los datos (ver «Conocimiento previo» abajo): `inmutables`, `prohibidas`, `obligatorias`. No se usa con `preparacion.decisiones` (allí va dentro de las decisiones). | Solo la regla del objetivo. |
| `modelo_causal` | `ConfiguracionModeloCausal` (p. ej. `umbral_parsimonia`). | La de la app. |
| `prescripcion.configuracion` | Cambios sobre la configuración por defecto de la prescripción (se mezclan: basta lo que cambia). | La de la app; cada acción, el objetivo y μ por defecto quedan en el registro. |
| `prescripcion.supuestos_confirmados` | Variables prescriptivas cuyos supuestos confirmó una persona. | Ver la política `supuestos`. |
| `politicas` | Ver abajo. | Error (faltan las modificables). |
| `opciones` | Ver abajo. | Los valores por defecto. |

### Políticas

- **`modificables`** (obligatoria, no vacía): las variables que una decisión real puede cambiar. Nunca se
  eligen automáticamente (en la app se marcan a mano). Si alguna no existe tras la preparación, el error lista
  las disponibles. Se usan como `modificables` de PC y de la prescripción.
- **`clases_positivas`**: obligatoria si el objetivo tiene más de dos clases; las que forman la clase positiva
  (subconjunto propio y no vacío). Sin ella, el error lista las clases: **nunca se agrupa en silencio**. No hace
  falta si `preparacion.decisiones` ya trae una codificación `agrupacion` del objetivo.
- **`supuestos`**:
  - `exigir_confirmacion` (por defecto): cada variable prescriptiva debe estar en
    `prescripcion.supuestos_confirmados`; si falta alguna, el error las lista con las tres declaraciones
    (*se puede modificar mediante una decisión real*, *se mide antes del resultado*, *no es parte de la definición
    del objetivo*).
  - `aceptar_y_registrar`: se aceptan; cada variable no confirmada queda en el registro, como advertencia, con
    las tres declaraciones como motivo.
- **`aristas_sin_orientar`**: qué hacer si PC deja aristas sin orientar en el subgrafo del objetivo.
  - `fallar` (por defecto): como la app, que exige orientarlas a mano; el error lista las aristas.
  - `por_ajuste`: cada arista se orienta en la dirección con mejor ajuste en train del modelo estructural,
    por **BIC** (`pcapp_nucleo/orientacion_ajuste.py`). En detalle:
    - se descartan las direcciones que crean un ciclo o contradicen los niveles;
    - el BIC es descomponible por nodo (solo cambian las familias de los dos extremos) y es el criterio estándar
      de la búsqueda por puntaje (GES); como las dos direcciones añaden un solo coeficiente, equivale a comparar la
      log-verosimilitud, pero queda bien definido si las familias tienen distinto número de parámetros;
    - familias: logística si la variable tiene dos valores, lineal gaussiana si no (aproximan el modelo estructural
      sin ajustar los GAM, para que sea rápido y determinista), sobre las mismas filas de train en ambas direcciones;
    - empates: dos grafos Markov-equivalentes tienen el mismo BIC gaussiano, así que el empate es esperable; se
      desempata por la frecuencia de cada dirección en el bootstrap y luego por orden alfabético, y queda como
      advertencia;
    - cada arista queda en el registro como «orientada automáticamente» con la diferencia de BIC, y como
      advertencia si está en un camino de una variable modificable al objetivo.

    El conocimiento previo se aplica antes que esta política: `por_ajuste` nunca elige una dirección prohibida.

### Esquema

`pcapp_nucleo.esquema.sugerir_esquema` propone el tipo de cada columna (continua, discreta, ordinal, nominal,
binaria, fecha, texto libre, identificador, dato personal, constante o casi constante) con una confianza
(`alta`, `media`, `baja`), los motivos y, si no es `alta`, una pregunta con opciones. Es la misma función que usa
la pantalla de decisiones de la app y `pcapp plantilla`. Una sugerencia de confianza alta se basa siempre en los
valores (el nombre de la columna es solo una señal más).

| Clave | Qué es |
|---|---|
| `esquema.politica` | `null` (por defecto, para que los `decisiones.json` existentes sigan funcionando): el resto de columnas queda como lo dejan los hallazgos y queda una **advertencia** en el registro (`esquema:politica`). `aplicar_confianza_alta`: se aplican las sugerencias que no preguntan; si alguna columna pregunta y no tiene decisión, **error** que lista las columnas, su pregunta y sus opciones. `exigir_todo`: toda columna (menos el objetivo y las de identidad) necesita decisión. |
| `esquema.decisiones` | `{columna: tratamiento}` con `numerica`, `ordinal`, `one_hot`, `agrupar_raras`, `binaria`, `excluir` o `fecha`. Siempre manda. |
| `esquema.ordenes` | `{columna: [valores de menor a mayor]}` para las ordinales; sin él se usa el orden sugerido. |

- Los **identificadores y datos personales** (correos, nombres, teléfonos, documentos, consecutivos, UUID) se
  excluyen siempre, también sin política. Incluir uno exige ponerlo en `esquema.decisiones` y queda como
  advertencia en el registro.
- Una elección explícita en un hallazgo de tipo (categórica, ordinal, identificador, texto libre, fecha,
  constante) se respeta: el esquema no cambia esa columna.
- El logaritmo sugerido por la asimetría se quita si la columna no es una cantidad con confianza alta (salvo que
  se haya elegido explícitamente).
- Cada sugerencia aplicada queda en el registro (`preparacion`, clave `esquema:<columna>`) con su tipo, confianza y
  motivos; los faltantes disfrazados detectados (999, -1, "-") quedan como advertencia (`faltantes:<columna>`):
  se informan, no se convierten solos.
- La app y `pcapp plantilla` usan siempre `aplicar_confianza_alta` y lo escriben en `notas` de las decisiones
  («Tipos de columna: política aplicar_confianza_alta…», con cuántas columnas se eligieron a mano y cuáles
  quedaron por confirmar).
- Con `preparacion.decisiones` (completas) no se cambia nada; solo se registra como advertencia cada columna de
  identidad que quede incluida.
- **Nominales de varias categorías** (más de 5): la columna siempre **pregunta** (nunca se decide en silencio) y la
  opción sugerida es `agrupar_raras`: se conservan las categorías con al menos el 5 % de las filas, como mucho 3
  (las más frecuentes), y el resto va a «(otras)», que es la referencia del one-hot. Si menos de dos categorías llegan
  al 5 %, la sugerida es `excluir` (incluso agrupando aportaría poca información). El texto de la pregunta dice qué categorías se conservarían y `agrupacion_sugerida`
  trae el mapeo. Con `aplicar_confianza_alta` hay que decidirla en `esquema.decisiones` (la app y `pcapp plantilla`
  la prellenan con la sugerida). El mapeo queda en la receta y se aplica igual al predecir y al prescribir: una
  categoría que no se vio en train va a «(otras)» (no es un error). Solo existe en el formato 4 del artefacto.
- **Presupuesto de columnas de PC** (50, objetivo incluido). Si las opciones sugeridas dan más:
  1. se quitan categorías conservadas de las nominales agrupadas, empezando por las menos frecuentes de todo el
     dataset, sin bajar de 1 categoría por nominal (más «(otras)»);
  2. si ni así cabe, la sugerida de la nominal menos informativa (menor información mutua con el objetivo) pasa a
     `excluir`, una a una hasta caber. Sigue siendo una **pregunta** con esa respuesta sugerida.

  El motivo va en el texto de la pregunta y en los motivos de la columna; al entrenar, `preparacion/agrupacion:<col>`
  guarda el mapeo (conservadas, otras, agrupadas) con ese motivo y `preparacion/presupuesto:<col>` la exclusión,
  también cuando la decisión fue explícita.

  Por qué 5 %, 3 categorías y más de 5: con 5 categorías por nominal (lo que se probó primero) DropOut quedaba en 62
  columnas y no corría; con 3 queda en 49 (47 + `Marital status` agrupada) sin recortes del presupuesto y `Course`
  conserva sus 3 programas más frecuentes. Subir la frecuencia mínima al 10 % habría excluido `Course` (solo uno
  llega al 10 %). En el banco (dataset d, nominales de 15 a 40 categorías con frecuencias Zipf) el one-hot completo
  (108 variables) no terminó en una hora y pasó de 4,7 GB; agrupando con 3 categorías da F1 0,96 (con 5: 0,92) en
  24 s y 240 MB, y las causas nominales verdaderas (ciudad, programa) siguen apareciendo. Una categoría con menos
  del 5 % de las filas deja celdas casi vacías en las pruebas de independencia y su columna one-hot casi nunca
  supera el umbral del bootstrap.

### Posible fuga temporal (`pc.posible_fuga`)

`"pc": {"posible_fuga": ["Debtor", "Tuition fees up to date"]}` declara columnas que pueden medirse al final del
período, después del resultado (en DropOut, la deuda y las cuotas al día). No cambian el análisis: siguen en el modelo
y cada una queda en el registro (`pc/posible_fuga:<columna>`, con advertencia). Las columnas que la sugerencia de
esquema marca como posteriores al resultado (`posterior_al_resultado`) se **proponen** en las notas de la plantilla
(`pcapp plantilla` y la app); nunca se declaran solas. La fase 4 usará esta lista en el resumen de calidad.

### Conocimiento previo

```json
"conocimiento_previo": {
  "inmutables": ["edad", "sexo"],
  "prohibidas": [["A", "B"], {"origen": "C", "destino": "D", "justificacion": "..."}],
  "obligatorias": [["E", "F"]]
}
```

- **Inmutables**: variables que nunca cambian (edad, sexo, lugar de origen). Se derivan las aristas prohibidas
  `X → inmutable` para toda variable X **no inmutable**. Entre dos inmutables (p. ej. la educación de la madre y la
  del padre) la arista se permite y se orienta como cualquier otra (conocimiento previo, PC y `por_ajuste`); su
  orientación por ajuste no es advertencia, porque no está en un camino de una variable accionable al objetivo. En
  una categórica en one-hot se aplica a cada una de sus columnas. Antes de este cambio dos inmutables quedaban sin
  arista: en DropOut, con 10 inmutables, se perdían 29 aristas entre ellos.
- **Objetivo**: regla automática, siempre activa: el objetivo no causa nada (`objetivo → X` prohibida para toda X).
- **Categorías de una misma variable**: regla automática, siempre activa (con o sin conocimiento previo, en análisis
  de la v0.7, formato 4): no hay aristas entre las columnas one-hot de una misma columna original, en ningún
  sentido. Las categorías de una misma variable son excluyentes, así que sus indicadoras siempre dependen entre sí,
  pero esa dependencia no es causal. Sin esta regla PC las unía y `por_ajuste` tenía que orientarlas (en el banco,
  b y d pasaban de 0 a 6-7 aristas sin orientar). Los indicadores de faltante no son categorías y no entran.
- **Prohibidas**: un sentido concreto (`A → B`); para prohibir la arista entera, se declaran los dos sentidos.
- **Obligatorias**: `A → B` queda en el grafo final orientada así, aunque PC la encuentre en menos corridas que el
  umbral (la justificación lo dice). Cada extremo debe ser una sola variable de PC (no una categórica en one-hot).
- **Niveles temporales**: siguen en `pc.niveles` (causal-learn los admite como capas; `conocimiento_previo` no los
  repite y una clave `niveles` aquí da error con esa indicación).

### Niveles temporales por columna original

`pc.niveles` admite los nombres de las columnas **originales** (v0.7 fase 4). El núcleo
(`pc_config.expandir_niveles`) reemplaza cada columna que la preparación convirtió en varias variables (las
indicadoras de una nominal, el indicador de faltante) por todas ellas, en el mismo nivel. Un nombre que ya es una
variable de PC se deja igual, y una variable de PC escrita explícitamente en un nivel se queda allí (no la arrastra
su columna original), así que los `niveles` de antes valen igual. El objetivo, si no está, va en un nivel final;
una columna que no entró al análisis se ignora (con advertencia). Una columna del análisis que no esté en ningún
nivel, o un nombre que no existe, es un error que lo nombra. Queda en el registro: `pc/niveles` (los niveles
expandidos), `pc/niveles:<columna>` (cada expansión), `pc/niveles:excluidas` y `pc/niveles:objetivo`.

```json
"pc": {"niveles": [["Edad", "Genero", "Region"], ["Asistencia", "Horas"], ["Nota"]]}
```

En la app (Configuración de PC), mover una ficha de una columna que se preparó como varias variables mueve el grupo
entero (el servidor devuelve `grupos` con la configuración), así que la app y `entrenar` dan los mismos niveles.

Se aplica **dentro de cada corrida del bootstrap** (el `BackgroundKnowledge` de causal-learn: Meek y la
orientación de colisionadores lo respetan) y otra vez al agregar (la mayoría podría dejar sin orientar una arista
con un sentido prohibido, y el esqueleto de causal-learn no protege las obligatorias), y antes de `por_ajuste`.
Ninguna arista del grafo final contradice el conocimiento previo. Una contradicción (una obligatoria hacia un
inmutable o que sale del objetivo, obligatoria y prohibida a la vez, obligatorias en los dos sentidos, contra los
niveles) es un **error claro** antes de correr PC, que nombra la arista y las reglas que chocan. Cada regla queda
en el registro (`pc/conocimiento:*`, ver abajo). En la app se marcan los inmutables en Decisiones, que muestra las
aristas prohibidas que se derivan.

## Reglas automáticas de PC (v0.7)

Todas dependen solo de propiedades medibles de los datos (no de la máquina ni del tiempo estimado), son las mismas
en la app y en `entrenar` (`pcapp_nucleo.seleccion_prueba`) y quedan en el registro con su motivo. Se validaron con
el banco de validación (`pc-app/datasets_sinteticos/banco_v07`, cinco datasets sintéticos con su grafo verdadero
más permanencia; `evaluar.py` reproduce las tablas).

**Prueba de independencia**

1. Si quedan faltantes: `mv_fisherz`.
2. `chisq` solo si **todas** las variables (y el objetivo) son discretas —binarias, one-hot o ordinales de hasta 10
   niveles—, hay al menos un par de ellas con dependencia **no monótona** y con un condicionante quedan al menos
   5 filas esperadas por celda. Un par es no monótono si χ² da p < 0,001 y la correlación de Spearman explica poco
   de esa dependencia: |ρ| < 0,5 · V de Cramér (una relación en U, que fisherz no ve).
3. Si no, `fisherz`. Una continua con relación no monótona con el objetivo se informa, pero no lleva a chisq.

Antes (hasta la fase 2) se elegía chisq si más de la mitad de las variables eran categóricas o si alguna continua
era no monótona. En el banco eso eligió chisq donde fisherz era mejor: dataset a (todo discreto y monótono) F1 0,75
frente a 0,93; b (mixto, 500 filas) 0,44 frente a 0,97; permanencia 0,63 frente a 0,85. Discretizar una continua
en quintiles pierde más de lo que gana: en c (continuas con una U parcial) fisherz da 0,93 y chisq 0,85. Chisq solo
gana cuando todo es discreto y hay relaciones en U (dataset e: 0,86 y 1,0 frente a 0,57 y 0,67).

**max_k** (condicionamiento máximo)

- Con `chisq`: el mayor k, como mucho 3, con al menos 5 filas esperadas por celda en una prueba con k
  condicionantes: `n / L^(k+2) ≥ 5`, siendo L la media geométrica del número de niveles de las variables.
- Con `fisherz` y `mv_fisherz`: sin límite (cada prueba usa todas las filas; en el banco limitar a 3 no cambió
  ningún grafo).

Hasta la fase 2, max_k = 3 se sugería si el bootstrap con chisq se estimaba en más de 10 minutos: el mismo dataset
podía dar otro grafo en otra máquina. Ahora el tiempo se estima (con `estimar_tiempo`) y se registra **solo para
informar**.

**Umbral de frecuencia del bootstrap**: se mantiene en 0,6 con 100 corridas. En el banco se reagregó cada
análisis con umbrales de 0,40 a 0,70 sin repetir el bootstrap: entre 0,50 y 0,70 el F1 del esqueleto es idéntico
en todos los casos menos uno (d con conocimiento: 0,92 hasta 0,50 y 0,96 desde 0,55); por debajo de 0,50 solo
mejora a_n300 (300 filas: 0,93 → 1,0 en 0,40), a costa de admitir aristas que aparecen en menos de la mitad de las
corridas. 0,6 queda en la zona estable, por encima de la mayoría simple.

**Ciclos de la orientación por mayoría.** Cada arista se orienta por la mayoría de las corridas, y juntas pueden
formar un ciclo (pasa con confusores latentes). Mientras haya un ciclo, su flecha menos respaldada (menor
diferencia entre corridas a favor y en contra) queda sin orientar, con el motivo en su justificación y como
advertencia; luego la orienta `por_ajuste` (que nunca crea ciclos) o una persona. Solo en análisis de la v0.7 en
adelante (los resultados anteriores se reagregan igual que antes).

### Opciones

| Opción | Qué hace | Por defecto |
|---|---|---|
| `max_procesos` | Tope de procesos de trabajo (gana sobre el cálculo; también `SCOTTY_MAX_PROCESOS`). | Calculado por memoria. |
| `reserva_mb` | Memoria que se deja libre al calcular los procesos. | 512 |
| `estimar_tiempo` | La recomendación de prueba estima el tiempo del bootstrap, como la app por defecto. Desde la v0.7 **solo informa** (queda en el registro): la prueba y `max_k` salen de los datos y son los mismos con o sin estimación. `false` (o `--sin-estimacion`) es más rápido. | `true` |
| `evaluar` | Evalúa el prescriptor en test (la evaluación va en el artefacto). | `true` |
| `evaluacion` | `"rapida"`: hasta 200 casos de test que no cumplen la meta, estratificados por la distancia a la meta, y solo la prescripción base (éxito, costo medio, cambio medio por acción, % sin acción, % que cae a la meta pedida); la exportación no hace la comparación informativa con el flujo de Scotty PC (`resultado.comparacion` = `null`). `"completa"`: todos los casos, con el comparador de métodos, las sensibilidades, los dos optimizadores y la comparación (lo que hace la app). En los dos modos, el golden y su verificación se reparten entre los procesos. | `"rapida"` |
| `nombre` | Nombre del proyecto en el manifest. | El del archivo. |

## Procesos y memoria

```
procesos = max(1, min(núcleos − 1, piso((memoria_disponible − reserva) / memoria_por_proceso)))
```

`memoria_por_proceso` = 250 MB (lo medido con DropOut fue 150-210 MB por proceso; se deja margen).
`memoria_disponible` es la menor entre la que informa psutil, la que queda bajo el límite del cgroup
(`/sys/fs/cgroup/memory.max` en v2, `memory/memory.limit_in_bytes` en v1: dentro de un contenedor psutil
informa la RAM del anfitrión) y `SCOTTY_LIMITE_MEMORIA_MB` (un tope total, útil para simular un contenedor).
`max_procesos` / `SCOTTY_MAX_PROCESOS` ganan sobre el cálculo. Los procesos usados y el motivo quedan en el
registro. La calibración y la evaluación envían los bloques de casos en una ventana (como mucho el doble de
procesos en vuelo), no todos a la vez. La app usa el mismo cálculo para su grupo de procesos.

## Registro de decisiones

`resultado.registro` (y `registro_decisiones.json` dentro del artefacto) tiene las políticas y una lista de
decisiones con `etapa`, `clave`, `valor`, `motivo`, `alternativa` y `advertencia`. Lo que se registra:

- `recursos/procesos`: cuántos y por qué;
- `preparacion/hallazgo:<id>`: acciones sugeridas aplicadas sin elección explícita; `preparacion/separacion`;
- `preparacion/origen:<columna>`: una por columna (menos el objetivo), con `{"origen", "tratamiento", "confianza"}`.
  `origen` dice quién decidió el tratamiento: `preparacion_explicita` (una persona: `preparacion.decisiones`
  completas, `esquema.decisiones` o la elección de un hallazgo de tipo), `esquema_automatico` (el sistema, con la
  sugerencia de esquema; `confianza` es la de la sugerencia) o `revision_automatica` (el sistema, sin política de
  esquema: la acción sugerida por la revisión). El portal la usa para separar lo que decidió una persona de lo que
  decidió el sistema;
- `seleccion_prueba/estimacion_tiempo`: la estimación del bootstrap (tiempo por ejecución y total, con el `max_k`
  de la regla) con la nota de la recomendación, o una advertencia si se desactivó; solo informa;
- `pc/prueba` (con el motivo de la recomendación y las alternativas), `pc/max_k` (el elegido y por qué —las filas
  esperadas por celda con chisq—; con advertencia si limita el condicionamiento), `pc/modo_ejecucion`;
- `pc/conocimiento:objetivo`, `pc/conocimiento:inmutable:<X>`, `pc/conocimiento:prohibida:A -> B` y
  `pc/conocimiento:obligatoria:A -> B`: cada regla de conocimiento previo con sus aristas
  (`{"regla", "derivada", "aristas_prohibidas" | "aristas_obligatorias"}`); `derivada` = `true` si la dedujo el
  sistema (objetivo, inmutables) y no se declaró arista por arista;
- `preparacion/agrupacion:<columna>`: el mapeo de `agrupar_raras` (`{"conservadas", "otras", "agrupadas"}`) con el
  motivo del presupuesto de columnas si lo cambió; `preparacion/presupuesto:<columna>`: una nominal excluida por el
  presupuesto;
- `pc/conocimiento:categorias:<columna>`: una por nominal en one-hot, con las aristas prohibidas entre sus
  indicadoras;
- `pc/posible_fuga:<columna>` (advertencia): cada columna de `pc.posible_fuga`;
- `modelo_causal/orientacion:<origen>-><destino>`: aristas orientadas por la política `por_ajuste`;
- `pc/corridas`: `{total, validas, descartadas, con_columnas_quitadas, columnas, motivos_descarte}`. Desde la v0.7,
  una columna constante o colineal en la submuestra de una corrida se deja fuera **solo en esa corrida** (no tiene
  aristas en ella) en lugar de descartar la corrida; solo se descarta si el objetivo es constante o PC falla por
  otra causa (advertencia si hubo descartadas);
- `pc/niveles`, `pc/niveles:<columna>`: niveles temporales escritos por columna original (ver arriba);
- `configuracion_prescripcion/reglas`: `v0.7` (o `v0.6`, con advertencia, si se pidió en las decisiones);
- `configuracion_prescripcion/margen_seguridad`: δ = 0,10, **provisional** (pendiente de confirmar con el asesor),
  con su motivo: las estimaciones suponen que no hay confusores sin medir y el sistema apunta a min(meta + δ, techo);
- `configuracion_prescripcion/margen_aplicado`: 0 si la meta es la de por defecto (ya incluye un margen respecto del
  umbral), δ si se fijó explícitamente, con el motivo;
- `configuracion_prescripcion/accion:<variable>`, `objetivo`, `mu`: valores por defecto que nadie fijó (la acción dice
  si el cambio máximo se subió a un paso para no congelar la variable); `supuestos:<variable>` con la política
  `aceptar_y_registrar`; `congelada:<variable>` (advertencia): una prescriptiva que no se puede mover con sus límites;
- `calibracion/mu`: el μ calibrado con su motivo (el mayor μ de la meseta de máximo éxito, sobre cuántos casos) y
  advertencia si ningún μ alcanzó el éxito pedido o quedó en el borde de la rejilla; `calibracion/ampliacion:<n>`:
  cada ampliación de la rejilla;
- `evaluacion/modo`: con la evaluación rápida, cuántos casos y de cuántos.

`resultado.metricas` trae también `evaluacion` (el modo) y `calidad` (el resumen de calidad, el mismo de
`calidad.json`: ver [`docs/artefacto.md`](artefacto.md), «Resumen de calidad»).

## Reglas de prescripción (v0.7)

`configuracion_por_defecto` usa las reglas **v0.7** (`configuracion.reglas = "v0.7"`); una configuración sin el campo
es **v0.6** y se comporta exactamente como antes (los artefactos de formato 1 a 3, y las configuraciones guardadas en
la app antes de la v0.7, que muestra «Esta configuración usa los valores por defecto anteriores» con la opción de
actualizarla: `actualizar_reglas` cambia las reglas y solo los valores que eran el valor por defecto anterior).

| | v0.6 | v0.7 |
|---|---|---|
| Cambio máximo por defecto | 25 % del rango (en una ordinal de 4 niveles, 0,75: congelada) | max(25 % del rango, un paso) |
| Pérdida | max(0, brecha)² + μ·costo | max(0, brecha + 1e-4) + μ·costo |
| Éxito | brecha ≤ 1e-12 | brecha ≤ −1e-4 respecto de la meta pedida |
| Meta | la pedida | con una meta explícita, la efectiva = min(pedida + δ, techo) y, si no se alcanza, la pedida (partiendo de la solución de la efectiva); con la meta por defecto, la pedida (ya incluye un margen) |
| Rejilla de μ | 10⁻³ a 10⁻¹, 9 puntos | 10⁻³ a 1, 10 puntos, ampliable una década en el borde (hasta 3 veces) |
| μ elegido | el mayor con éxito ≥ 95 % de los alcanzables | el mayor de la meseta (éxito ≥ máximo − 2 pp); si ninguno llega al 95 %, el de máximo éxito con advertencia |
| Casos de calibración | todos los de train que no cumplen | submuestra estratificada de hasta 300 |

Por qué: con la pérdida cuadrática, un caso apenas por debajo de la meta pagaba más por moverse que lo que ganaba
(brecha² ≪ μ·costo) y quedaba **sin acción**; con la bisagra lineal μ es el precio máximo por punto de probabilidad y
cualquier caso con una acción factible la recibe. El techo es 0,99 en un objetivo binario y el percentil 99 de train
en uno continuo (δ en fracción del rango). Las cifras de validación (banco, permanencia, Factores, xAPI, DropOut y la
curva de δ contra la verdad) están en `docs/diagnostico_v07.md`, sección «Fase 4».
