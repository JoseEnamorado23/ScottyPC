"""Única fuente de la versión de ``pcapp_nucleo`` (la lee también ``pyproject.toml``).

Sigue los tags del repositorio (``v0.6.2`` → ``0.6.2``); durante el desarrollo de una versión lleva el
sufijo ``.devN`` (PEP 440). El manifest de los artefactos guarda este valor en ``version_nucleo``.
"""

__version__ = "0.7.0.dev0"
