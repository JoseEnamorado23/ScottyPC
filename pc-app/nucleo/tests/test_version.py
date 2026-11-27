"""Una sola fuente de la versión de pcapp_nucleo: ``_version.py`` (la lee pyproject.toml y la usa el manifest)."""

import importlib.metadata
import re
from pathlib import Path

import pcapp_nucleo
from pcapp_nucleo._version import __version__


def test_la_version_tiene_una_sola_fuente():
    assert pcapp_nucleo.__version__ == __version__
    assert importlib.metadata.version("pcapp_nucleo") == __version__  # instalado en modo editable desde pyproject
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in pyproject and "pcapp_nucleo._version.__version__" in pyproject
    assert not re.search(r'^version\s*=\s*"', pyproject, re.M)  # ninguna versión fija escrita a mano


def test_version_de_desarrollo_de_la_v07():
    assert __version__ == "0.7.0.dev0"
