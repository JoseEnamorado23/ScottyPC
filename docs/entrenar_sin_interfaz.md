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
| `pc` | Cambios sobre la plantilla de PC de la app (todas las variables en un nivel y el objetivo al final, con la prueba recomendada): `prueba`, `alpha`, `corridas_bootstrap`, `max_k`, `niveles`, `umbral_frecuencia`, `semilla`... `procesos` y `modificables` no van aquí. | La plantilla; la prueba y `max_k` quedan en el registro con el motivo de la recomendación. |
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

    El conocimiento previo (fase 3 de la v0.7) se aplicará antes que esta política.

### Esquema

`pcapp_nucleo.esquema.sugerir_esquema` propone el tipo de cada columna (continua, discreta, ordinal, nominal,
binaria, fecha, texto libre, identificador, dato personal, constante o casi constante) con una confianza
(`alta`, `media`, `baja`), los motivos y, si no es `alta`, una pregunta con opciones. Es la misma función que usa
la pantalla de decisiones de la app y `pcapp plantilla`. Una sugerencia de confianza alta se basa siempre en los
valores (el nombre de la columna es solo una señal más).

| Clave | Qué es |
|---|---|
| `esquema.politica` | `null` (por defecto, para que los `decisiones.json` existentes sigan funcionando): el resto de columnas queda como lo dejan los hallazgos y queda una **advertencia** en el registro (`esquema:politica`). `aplicar_confianza_alta`: se aplican las sugerencias que no preguntan; si alguna columna pregunta y no tiene decisión, **error** que lista las columnas, su pregunta y sus opciones. `exigir_todo`: toda columna (menos el objetivo y las de identidad) necesita decisión. |
| `esquema.decisiones` | `{columna: tratamiento}` con `numerica`, `ordinal`, `one_hot`, `binaria`, `excluir` o `fecha`. Siempre manda. |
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

### Opciones

| Opción | Qué hace | Por defecto |
|---|---|---|
| `max_procesos` | Tope de procesos de trabajo (gana sobre el cálculo; también `SCOTTY_MAX_PROCESOS`). | Calculado por memoria. |
| `reserva_mb` | Memoria que se deja libre al calcular los procesos. | 512 |
| `estimar_tiempo` | La recomendación de prueba estima el tiempo del bootstrap, como la app por defecto. Con `chisq` y un bootstrap estimado de más de 10 min sugiere `max_k = 3`, que cambia el grafo (puede conservar aristas que solo se eliminan con conjuntos de condicionamiento mayores). `false` (o `--sin-estimacion`) es más rápido, pero nunca sugiere `max_k` y el grafo puede diferir del de la app; queda como advertencia en el registro. | `true` |
| `evaluar` | Evalúa el prescriptor en test (la evaluación va en el artefacto). | `true` |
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
- `seleccion_prueba/estimacion_tiempo`: la estimación del bootstrap (tiempo por ejecución, total, total con
  `max_k`) con la nota de la recomendación, o una advertencia si se desactivó;
- `pc/prueba` (con el motivo de la recomendación y las alternativas), `pc/max_k` (el elegido y por qué; con
  advertencia si limita el condicionamiento), `pc/modo_ejecucion`;
- `modelo_causal/orientacion:<origen>-><destino>`: aristas orientadas por la política `por_ajuste`;
- `configuracion_prescripcion/accion:<variable>`, `objetivo`, `mu`: valores por defecto que nadie fijó;
  `supuestos:<variable>` con la política `aceptar_y_registrar`;
- `calibracion/mu`: el μ calibrado, con advertencia si la calibración no alcanzó el éxito pedido.
