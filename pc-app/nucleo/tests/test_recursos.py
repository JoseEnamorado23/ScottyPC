"""Procesos limitados por memoria (con un límite de cgroup simulado) y ventana de tareas en vuelo."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from pcapp_nucleo.recursos import (
    VARIABLE_LIMITE_MEMORIA, VARIABLE_MAX_PROCESOS, calcular_procesos, ejecutar_en_ventana, memoria_cgroup_mb,
    memoria_disponible_mb,
)

MB = 1024 * 1024


@pytest.fixture(autouse=True)
def sin_variables(monkeypatch):
    monkeypatch.delenv(VARIABLE_MAX_PROCESOS, raising=False)
    monkeypatch.delenv(VARIABLE_LIMITE_MEMORIA, raising=False)


def test_regla_con_memoria_indicada():
    # piso((2560 − 512) / 250) = 8 < 15
    calculo = calcular_procesos(cpu=16, memoria_mb=2560)
    assert calculo.procesos == 8 and "limita la memoria" in calculo.motivo
    assert calcular_procesos(cpu=4, memoria_mb=64000).procesos == 3  # limitan los núcleos
    assert calcular_procesos(cpu=16, memoria_mb=300).procesos == 1  # nunca menos de 1
    assert calcular_procesos(cpu=1, memoria_mb=64000).procesos == 1


def test_reserva_y_memoria_por_proceso_configurables():
    assert calcular_procesos(cpu=16, memoria_mb=2560, reserva_mb=1060).procesos == 6
    assert calcular_procesos(cpu=16, memoria_mb=2560, memoria_por_proceso_mb=500).procesos == 4


def test_max_procesos_gana_sobre_el_calculo(monkeypatch):
    calculo = calcular_procesos(2, cpu=16, memoria_mb=64000)
    assert calculo.procesos == 2 and "max_procesos" in calculo.motivo and "el cálculo daba 15" in calculo.motivo
    monkeypatch.setenv(VARIABLE_MAX_PROCESOS, "3")
    calculo = calcular_procesos(cpu=16, memoria_mb=64000)
    assert calculo.procesos == 3 and VARIABLE_MAX_PROCESOS in calculo.motivo
    assert calcular_procesos(5, cpu=16, memoria_mb=64000).procesos == 5  # la opción gana a la variable


def test_variable_de_entorno_no_valida(monkeypatch):
    monkeypatch.setenv(VARIABLE_MAX_PROCESOS, "cero")
    with pytest.raises(ValueError, match="entero positivo"):
        calcular_procesos(cpu=4, memoria_mb=4000)


def test_cgroup_v2_simulado(tmp_path):
    (tmp_path / "memory.max").write_text(str(2560 * MB))
    (tmp_path / "memory.current").write_text(str(500 * MB))
    assert memoria_cgroup_mb(tmp_path) == (2060, "cgroup v2")
    disponible, origen = memoria_disponible_mb(tmp_path)
    assert disponible <= 2060
    calculo = calcular_procesos(cpu=16, raiz_cgroup=tmp_path)
    assert calculo.procesos <= (2060 - 512) // 250  # 6: el cgroup manda aunque el anfitrión tenga más
    if origen == "cgroup v2":
        assert "cgroup v2" in calculo.motivo


def test_cgroup_v2_sin_limite(tmp_path):
    (tmp_path / "memory.max").write_text("max\n")
    assert memoria_cgroup_mb(tmp_path) == (None, None)


def test_cgroup_v1_simulado(tmp_path):
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "memory.limit_in_bytes").write_text(str(3000 * MB))
    (tmp_path / "memory" / "memory.usage_in_bytes").write_text(str(1000 * MB))
    assert memoria_cgroup_mb(tmp_path) == (2000, "cgroup v1")
    (tmp_path / "memory" / "memory.limit_in_bytes").write_text(str(2 ** 63 - 4096))  # sin límite en v1
    assert memoria_cgroup_mb(tmp_path) == (None, None)


def test_tope_por_variable_de_entorno(monkeypatch, tmp_path):
    monkeypatch.setenv(VARIABLE_LIMITE_MEMORIA, "1200")
    disponible, _ = memoria_disponible_mb(tmp_path)
    assert disponible <= 1200
    assert calcular_procesos(cpu=16, raiz_cgroup=tmp_path).procesos <= 2


def test_ventana_limita_las_tareas_en_vuelo_y_conserva_los_resultados():
    en_vuelo, maximo, candado = [0], [0], threading.Lock()
    liberar = threading.Event()

    def tarea(i):
        with candado:
            en_vuelo[0] += 1
            maximo[0] = max(maximo[0], en_vuelo[0])
        liberar.wait(0.01)
        with candado:
            en_vuelo[0] -= 1
        return i * i

    class Ejecutor(ThreadPoolExecutor):
        procesos = 2

    resultados = {}
    enviados = []
    with Ejecutor(max_workers=8) as ejecutor:
        original = ejecutor.submit

        def submit(fn, *args):
            enviados.append(args[0])
            return original(fn, *args)

        ejecutor.submit = submit
        assert ejecutar_en_ventana(ejecutor, tarea, [(i,) for i in range(30)], resultados.__setitem__, lambda: False)
    assert resultados == {i: i * i for i in range(30)}
    assert maximo[0] <= 4  # ventana = 2 × procesos
    assert sorted(enviados) == list(range(30))


def test_ventana_cancelada_no_envia_mas_tareas():
    llamadas = []
    with ThreadPoolExecutor(max_workers=1) as ejecutor:
        completo = ejecutar_en_ventana(
            ejecutor, lambda i: llamadas.append(i), [(i,) for i in range(50)], lambda i, r: None,
            lambda: len(llamadas) >= 1, ventana=2,
        )
    assert completo is False and len(llamadas) <= 3
