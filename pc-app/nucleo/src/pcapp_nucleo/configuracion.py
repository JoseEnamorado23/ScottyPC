"""Configuración central del núcleo.

Todos los umbrales que usarán la validación y la revisión se definen aquí
para evitar números mágicos dispersos por el código. Los porcentajes se
expresan en escala 0–100.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfiguracionValidacion:
    """Valores configurables para la validación y revisión de datasets."""

    # Formato y tamaño
    formatos_aceptados: tuple[str, ...] = (".csv", ".xlsx")
    minimo_filas: int = 100
    maximo_columnas: int = 50

    # Lectura de CSV
    separadores_csv: tuple[str, ...] = (",", ";", "\t", "|")
    # Se prueban en orden; cp1252 cubre los CSV exportados por Excel en Windows.
    codificaciones_csv: tuple[str, ...] = ("utf-8-sig", "cp1252")
    filas_muestra_separador: int = 200

    # Perfilado preliminar de columnas
    # Una columna de texto con hasta este número de valores distintos se
    # considera categórica; con más, texto.
    maximo_valores_categorica: int = 20
    # Un objetivo numérico con más valores distintos que este se considera continuo.
    maximo_clases_objetivo: int = 10

    # Faltantes
    porcentaje_maximo_faltantes_advertencia: float = 40.0
    # Textos que se reportan como posibles faltantes (se comparan sin espacios
    # al inicio o al final). Nunca se convierten en NaN.
    valores_centinela_faltantes: tuple[str, ...] = ("NA", "?", "-")

    # Columnas casi constantes: porcentaje del valor más frecuente
    porcentaje_casi_constante: float = 99.0

    # Relaciones entre columnas
    # Correlación de Pearson: se reporta solo si |r| supera este valor.
    umbral_correlacion_casi_perfecta: float = 0.99
    # Tolerancias para comparar valores numéricos (como en numpy.isclose):
    # absorben errores de representación de punto flotante sin aceptar
    # diferencias reales.
    tolerancia_relativa_relaciones: float = 1e-9
    tolerancia_absoluta_relaciones: float = 1e-9
    # Filas comparables mínimas (sin faltantes en las columnas implicadas).
    minimo_filas_relacion: int = 3
    # Filas usadas para descartar rápidamente relaciones de suma/resta antes
    # de verificarlas sobre todas las filas.
    filas_muestra_relaciones: int = 50

    # Variable objetivo: clase minoritaria por debajo de este porcentaje
    porcentaje_desbalance_clase: float = 20.0

    # Faltantes que dependen del objetivo: se informan si la prueba es
    # significativa y (objetivo categórico) la diferencia del porcentaje de
    # faltantes entre clases es de al menos estos puntos porcentuales.
    alfa_faltantes_objetivo: float = 0.05
    diferencia_minima_faltantes_objetivo: float = 10.0

    # Grupos de variables redundantes: |correlación de Spearman| mínima
    umbral_spearman_grupo_redundante: float = 0.8

    # Tamaño efectivo de la muestra (objetivo categórico)
    minimo_casos_clase_minoritaria: int = 50
    minimo_casos_por_variable: int = 10

    # Asimetría fuerte en variables positivas (sugerencia de logaritmo)
    umbral_asimetria: float = 2.0

    # Preparación: rondas de la imputación multivariada (regresión iterativa)
    rondas_imputacion_multivariada: int = 10

    # Selección de la prueba de independencia para PC
    # Intervalos (cuantiles de entrenamiento) para evaluar la forma de la relación.
    intervalos_no_linealidad: int = 6
    # Significación de la dependencia por intervalos y de cada tramo de subida o bajada.
    alfa_no_linealidad: float = 0.01
    # Una curva "sube y baja" si ambos tramos miden al menos esta fracción de su amplitud.
    proporcion_minima_inversion: float = 0.2
    # Tamaño de efecto mínimo, en desviaciones estándar del objetivo: lo que
    # debe medir el tramo que invierte la tendencia (y la amplitud de la
    # curva en el criterio de Spearman débil). Evita que, con muchas filas,
    # ondulaciones pequeñas pero significativas cuenten como no linealidad.
    efecto_minimo_no_linealidad: float = 0.3
    # Correlación de Spearman considerada débil.
    spearman_debil: float = 0.1
    # Proporción de variables categóricas o binarias a partir de la cual se avisa si se elige fisherz a mano
    # (desde v0.7 ya no decide la prueba: con relaciones monótonas fisherz rinde más, ver el banco v0.7).
    proporcion_maxima_categoricas: float = 0.5
    # v0.7 — Regla de prueba (validada con el banco de validación v0.7, pc-app/datasets_sinteticos/banco_v07):
    # chisq solo si TODAS las variables son discretas, hay dependencias no monótonas entre ellas y quedan al
    # menos ``esperado_minimo_por_celda`` filas esperadas por celda con un condicionante.
    # Un par de discretas es «no monótono» si es dependiente (χ², p < alfa_no_monotonia) y la correlación de
    # Spearman explica poco de esa dependencia: |ρ| < proporcion_monotona · V de Cramér.
    alfa_no_monotonia: float = 0.001
    proporcion_monotona: float = 0.5
    esperado_minimo_por_celda: float = 5.0
    # v0.7 — max_k de chisq: el mayor k (como mucho ``max_k_maximo_chisq``) con al menos
    # ``esperado_minimo_por_celda`` filas esperadas por celda en una prueba con k condicionantes.
    max_k_maximo_chisq: int = 3
    # Intervalos para discretizar variables continuas cuando se usa chisq.
    intervalos_chisq: int = 5
    # KCI solo se menciona como alternativa con menos filas y pocas variables.
    filas_maximas_kci: int = 500
    variables_maximas_kci: int = 10
    # Estimación del tiempo de PC.
    alfa_pc: float = 0.05
    ejecuciones_estimacion_tiempo: int = 2
    fraccion_submuestra_tiempo: float = 0.8
    corridas_bootstrap: int = 100
    segundos_limite_por_ejecucion: float = 300.0
    # Hasta v0.7 fase 2 el tiempo estimado decidía max_k (dependía de la máquina). Ya no decide nada: el tiempo se
    # estima y se registra solo para informar.
    segundos_maximos_chisq: float = 600.0
    max_k_sugerido: int = 3

    # Texto libre: deben cumplirse los tres criterios
    porcentaje_unicos_texto_libre: float = 50.0
    longitud_media_minima_texto_libre: int = 30
    promedio_minimo_palabras_texto_libre: float = 4.0

    # Ceros sospechosos: solo en variables numéricas con al menos este número
    # de valores distintos (consideradas continuas)
    minimo_valores_distintos_continua: int = 10

    # Posibles identificadores: filas mínimas para considerar el patrón
    minimo_filas_identificador: int = 5

    # Fechas escritas como texto: porcentaje mínimo de valores que deben
    # interpretarse con un mismo formato
    porcentaje_minimo_fechas_convertibles: float = 90.0

    # Categóricas enteras: rango de valores distintos
    minimo_valores_categorica_entera: int = 3
    maximo_valores_categorica_entera: int = 10

    # Número máximo de ejemplos incluidos en la evidencia de un hallazgo
    maximo_ejemplos_evidencia: int = 5

    # Binaria derivada de una variable numérica mediante un umbral
    # Valores distintos mínimos de la variable numérica.
    minimo_valores_distintos_umbral: int = 3
    # Observaciones mínimas de cada una de las dos clases.
    minimo_por_clase_binaria_derivada: int = 3
    # Acierto balanceado mínimo de la regla de umbral: media del porcentaje de
    # acierto de cada clase (no del total de filas, para no aceptar reglas que
    # solo aciertan la clase mayoritaria).
    porcentaje_minimo_acierto_umbral: float = 99.0

    # Posible mezcla de unidades o escalas (dos grupos de valores separados)
    minimo_observaciones_mezcla: int = 10
    # Cada grupo debe contener al menos este porcentaje de las observaciones.
    porcentaje_minimo_grupo_mezcla: float = 10.0
    # La brecha entre grupos debe ser al menos esta fracción del rango total...
    proporcion_minima_brecha_mezcla: float = 0.25
    # ...y al menos este múltiplo de la desviación estándar del grupo más disperso.
    factor_brecha_dispersion_mezcla: float = 2.0

