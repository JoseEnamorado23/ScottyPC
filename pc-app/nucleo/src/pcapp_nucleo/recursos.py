"""Cuántos procesos de trabajo caben en la memoria disponible.

Regla (diagnóstico v0.7, sección de medición)::

    procesos = max(1, min(cpu − 1, piso((memoria_disponible − reserva) / memoria_por_proceso)))

- ``memoria_por_proceso``: cada proceso ``spawn`` costó entre 150 y 200 MB con DropOut (1000 filas y
  completo; pico de 1496 MB con 6 procesos ≈ 210 MB por proceso contando el principal). Se usa
  **250 MB**, por encima de lo medido, para cubrir datasets algo más anchos.
- ``reserva``: memoria que se deja libre para el proceso principal, el sistema y otros programas
  (512 MB por defecto; configurable).
- ``memoria_disponible``: la que psutil ve libre, o la que queda bajo el límite del cgroup si el
  proceso corre en un contenedor (dentro de Docker psutil informa la RAM del anfitrión): se usa la
  menor.
- ``max_procesos`` (opción o variable de entorno ``SCOTTY_MAX_PROCESOS``) gana sobre el cálculo.
- ``SCOTTY_LIMITE_MEMORIA_MB`` simula un tope de memoria (pruebas y mediciones).

``calcular_procesos`` devuelve también el motivo en texto, para el registro de decisiones.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MEMORIA_POR_PROCESO_MB = 250
RESERVA_MB = 512
VARIABLE_MAX_PROCESOS = "SCOTTY_MAX_PROCESOS"
VARIABLE_LIMITE_MEMORIA = "SCOTTY_LIMITE_MEMORIA_MB"
_MB = 1024 * 1024
# cgroup v1 usa un valor enorme (≈ 2^63) para "sin límite".
_SIN_LIMITE_V1 = 1 << 60


@dataclass(frozen=True)
class CalculoProcesos:
    procesos: int
    motivo: str
    cpu: int
    memoria_disponible_mb: int | None
    origen_memoria: str  # "psutil", "cgroup v2", "cgroup v1", "variable de entorno" o "desconocida"


def _leer_entero(ruta: Path) -> int | None:
    try:
        texto = ruta.read_text(encoding="ascii").strip()
    except OSError:
        return None
    if not texto or texto == "max":
        return None
    try:
        return int(texto)
    except ValueError:
        return None


def memoria_cgroup_mb(raiz: str | Path = "/sys/fs/cgroup") -> tuple[int | None, str | None]:
    """Memoria libre bajo el límite del cgroup (MB) y su versión, o ``(None, None)`` si no hay límite.

    v2: ``memory.max`` − ``memory.current``; v1: ``memory/memory.limit_in_bytes`` − ``memory/memory.usage_in_bytes``.
    """
    raiz = Path(raiz)
    limite = _leer_entero(raiz / "memory.max")
    if limite is not None:
        uso = _leer_entero(raiz / "memory.current") or 0
        return max(0, (limite - uso) // _MB), "cgroup v2"
    limite = _leer_entero(raiz / "memory" / "memory.limit_in_bytes")
    if limite is not None and limite < _SIN_LIMITE_V1:
        uso = _leer_entero(raiz / "memory" / "memory.usage_in_bytes") or 0
        return max(0, (limite - uso) // _MB), "cgroup v1"
    return None, None


def memoria_disponible_mb(raiz_cgroup: str | Path = "/sys/fs/cgroup") -> tuple[int | None, str]:
    """Memoria disponible (MB) y de dónde sale: la menor entre psutil, el cgroup y ``SCOTTY_LIMITE_MEMORIA_MB``.

    ``SCOTTY_LIMITE_MEMORIA_MB`` es un tope total: lo disponible es el tope menos lo que ya usa este proceso.
    """
    candidatos: list[tuple[int, str]] = []
    try:
        import psutil

        candidatos.append((psutil.virtual_memory().available // _MB, "psutil"))
        uso_propio = psutil.Process().memory_info().rss // _MB
    except Exception:  # psutil ausente o sin permisos
        uso_propio = 0
    cgroup, version = memoria_cgroup_mb(raiz_cgroup)
    if cgroup is not None:
        candidatos.append((cgroup, version))
    tope = os.environ.get(VARIABLE_LIMITE_MEMORIA, "").strip()
    if tope:
        try:
            candidatos.append((max(0, int(tope) - uso_propio), "variable de entorno"))
        except ValueError:
            pass
    if not candidatos:
        return None, "desconocida"
    return min(candidatos)


def _max_procesos_de_entorno() -> int | None:
    texto = os.environ.get(VARIABLE_MAX_PROCESOS, "").strip()
    if not texto:
        return None
    try:
        valor = int(texto)
    except ValueError:
        raise ValueError(f"{VARIABLE_MAX_PROCESOS} debe ser un entero positivo (vale '{texto}').") from None
    if valor < 1:
        raise ValueError(f"{VARIABLE_MAX_PROCESOS} debe ser al menos 1 (vale {valor}).")
    return valor


def calcular_procesos(
    max_procesos: int | None = None, reserva_mb: int = RESERVA_MB, memoria_por_proceso_mb: int = MEMORIA_POR_PROCESO_MB,
    *, cpu: int | None = None, memoria_mb: int | None = None, raiz_cgroup: str | Path = "/sys/fs/cgroup",
) -> CalculoProcesos:
    """Procesos de trabajo según la regla del módulo. ``cpu`` y ``memoria_mb`` sustituyen la medición (pruebas)."""
    nucleos = cpu if cpu is not None else (os.cpu_count() or 2)
    if memoria_mb is not None:
        memoria, origen = memoria_mb, "indicada"
    else:
        memoria, origen = memoria_disponible_mb(raiz_cgroup)
    por_cpu = max(1, nucleos - 1)
    if memoria is None:
        por_memoria = por_cpu
        base = f"{por_cpu} (núcleos − 1; no se pudo medir la memoria disponible)"
    else:
        por_memoria = max(0, (memoria - reserva_mb) // memoria_por_proceso_mb)
        calculado = max(1, min(por_cpu, por_memoria))
        limita = "la memoria" if por_memoria < por_cpu else "los núcleos"
        base = (
            f"{calculado}: mín(núcleos − 1 = {por_cpu}, piso(({memoria} MB disponibles según {origen} − {reserva_mb} MB "
            f"de reserva) / {memoria_por_proceso_mb} MB por proceso) = {por_memoria}); limita {limita}"
        )
    calculado = max(1, min(por_cpu, por_memoria))
    externo = max_procesos if max_procesos is not None else _max_procesos_de_entorno()
    if externo is not None:
        if externo < 1:
            raise ValueError(f"max_procesos debe ser al menos 1 (vale {externo}).")
        fuente = "la opción max_procesos" if max_procesos is not None else f"la variable {VARIABLE_MAX_PROCESOS}"
        return CalculoProcesos(externo, f"{externo}, fijado por {fuente} (el cálculo daba {base}).", nucleos, memoria, origen)
    return CalculoProcesos(calculado, base + ".", nucleos, memoria, origen)


# --- Ventana de tareas en vuelo ------------------------------------------------------------------------------


def trabajadores_de(ejecutor) -> int:
    """Procesos de un ejecutor (``ProcessPoolExecutor`` o uno que exponga ``procesos``); 1 si no se sabe."""
    for atributo in ("procesos", "_max_workers"):
        valor = getattr(ejecutor, atributo, None)
        if isinstance(valor, int) and valor >= 1:
            return valor
    return 1


def ejecutar_en_ventana(ejecutor, funcion, argumentos: list[tuple], al_terminar, cancelado, ventana: int | None = None) -> bool:
    """Envía ``funcion(*argumentos[i])`` al ejecutor con como mucho ``ventana`` tareas en vuelo (por defecto, el
    doble de sus procesos: los bloques pendientes no se serializan todos a la vez en la cola del ejecutor).

    ``al_terminar(i, resultado)`` se llama a medida que terminan (en cualquier orden). Revisa ``cancelado()``
    cada 0,5 s; si se cancela, descarta lo pendiente y devuelve ``False``.
    """
    from concurrent.futures import FIRST_COMPLETED, wait

    limite = ventana or 2 * trabajadores_de(ejecutor)
    siguiente, en_vuelo = 0, {}

    def enviar() -> None:
        nonlocal siguiente
        while len(en_vuelo) < limite and siguiente < len(argumentos):
            en_vuelo[ejecutor.submit(funcion, *argumentos[siguiente])] = siguiente
            siguiente += 1

    enviar()
    while en_vuelo:
        if cancelado():
            for futuro in en_vuelo:
                futuro.cancel()
            return False
        listos, _ = wait(en_vuelo, timeout=0.5, return_when=FIRST_COMPLETED)
        for futuro in listos:
            al_terminar(en_vuelo.pop(futuro), futuro.result())
        if not cancelado():
            enviar()
    return True
