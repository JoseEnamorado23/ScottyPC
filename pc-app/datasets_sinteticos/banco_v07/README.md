# Banco de validación v0.7 (fases 3 y 4)

Datasets **sintéticos** con su grafo causal verdadero, para validar el descubrimiento causal en modo automático
(prueba de independencia, `max_k`, umbral de frecuencia, conocimiento previo y agrupación de nominales). No hay
datos reales aquí.

| Dataset | Qué representa | Tamaños | Columnas | Aristas verdaderas | Latente |
|---|---|---|---:|---:|---|
| `a` | Todo discreto, 2 a 4 niveles, relaciones monótonas | 300, 2000 | 12 | 15 | — |
| `b` | Mixto: ordinales de 5 a 12 niveles, continuas y una nominal | 500, 3000 | 13 | 18 | `motivacion` → horas_estudio, asistencia |
| `c` | Casi todo continuo, no linealidades suaves (U invertida parcial) | 1000 | 12 | 15 | — |
| `d` | Nominales de 15 a 40 categorías (frecuencias Zipf), unas causales y otra de ruido | 2000 | 11 | 12 | — |
| `e` | Todo discreto (3 a 5 niveles) con relaciones **no monótonas** (en U) | 800, 3000 | 9 | 8 | — |

Además, `evaluar.py` usa `../permanencia_ucc` (3000 filas, latente `motivacion`).

## Archivos

- `generar_<x>.py`: genera `<x>_n<n>.csv` y `<x>_verdad.json` con una semilla fija (701 a 705). `comun.py` tiene
  las utilidades (ordinales por cuantiles, binarias logísticas, nominales con nombres sin números).
- `<x>_verdad.json`: objetivo, tipo de cada columna, aristas verdaderas, latentes, exógenas (sin padres, sin
  padre latente y que no son el objetivo: se usan como inmutables), modificables, el modelo en palabras y la
  semilla.
- `evaluar.py`: corre `entrenar()` hasta el modelo causal (`opciones.hasta = "modelo_causal"`) con cada
  configuración y mide el grafo final contra la verdad. Cada corrida va en un subproceso que mide el pico de
  memoria. Los resultados se añaden a `resultados/*.jsonl` (se puede reanudar).
- `resultados/linea_base.jsonl`: el comportamiento hasta la fase 2 (regla de prueba anterior, `max_k` por tiempo
  estimado) y las pruebas fijas (chisq, fisherz, mv_fisherz; sin límite y `max_k = 3`).
- `generar_b.py`, **verdad de la prescripción** (fase 4): `generar_ruido(n, semilla)` sortea todo lo aleatorio de
  cada fila (la latente incluida, en el mismo orden de siempre) y `simular(ruido, do, constantes)` aplica las
  ecuaciones. Sin `do` da exactamente los mismos datos (los CSV son idénticos byte a byte) y devuelve las
  `constantes` de la muestra: medias y desviaciones de cada estandarización y cortes de cada ordinal. Con un `do`
  ({variable: valor}) esas constantes quedan fijas, así que intervenir una fila no cambia cómo se discretizan las
  demás. `Verdad().p(fila, acciones)` es la P verdadera de aprobar de una fila del CSV con las acciones prescritas,
  con su propio ruido y su motivación (contrafactual a nivel de unidad), y `Verdad().antes(fila)`, sin intervenir.
  Solo B tiene verdad de prescripción (es el del confusor latente); la usa
  `pc-app/herramientas/medicion/validar_fase4.py verdad`.
- `resultados/nueva.jsonl`: las reglas de la fase 3, sin y con conocimiento previo, y `d` con one-hot completo
  (no terminó en una hora). `d` se repitió con 3 categorías por nominal agrupada (el valor final);
  `resultados/d_agrupada_6_niveles.jsonl` guarda la primera prueba, con 5 categorías.

```
python generar_a.py                                   # (y b, c, d, e) regenera los CSV y la verdad
python evaluar.py --casos todos --configs linea_base --salida resultados/linea_base.jsonl
python evaluar.py --casos todos --configs nueva --salida resultados/nueva.jsonl
python evaluar.py --tabla resultados/linea_base.jsonl resultados/nueva.jsonl
```

Métricas (sobre las columnas originales; las one-hot se pliegan en su columna): precisión, recall y F1 del
esqueleto y de las orientaciones, SHD (faltantes + sobrantes + mal orientadas), aristas sin orientar que dejó PC y
cuántas orientó `por_ajuste`, causas directas del objetivo, violaciones del conocimiento previo, un barrido del
umbral de frecuencia (0,40 a 0,70, reagregando sin repetir el bootstrap) y la frecuencia de cada arista.

Las reglas que se eligieron con este banco y su justificación están en
[`docs/entrenar_sin_interfaz.md`](../../../docs/entrenar_sin_interfaz.md), «Reglas automáticas de PC (v0.7)».
