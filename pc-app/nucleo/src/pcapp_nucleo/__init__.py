"""Núcleo de análisis para la aplicación de investigación sobre modelos prescriptivos."""

from pcapp_nucleo._version import __version__
from pcapp_nucleo.configuracion import ConfiguracionValidacion
from pcapp_nucleo.modelos import (
    CodigoValidacion,
    Hallazgo,
    InformeRevision,
    NivelProblema,
    PerfilColumna,
    ProblemaValidacion,
    ResultadoAnalisis,
    ResultadoValidacion,
    Severidad,
)


__all__ = [
    "__version__",
    "CodigoValidacion",
    "ConfiguracionValidacion",
    "Hallazgo",
    "InformeRevision",
    "NivelProblema",
    "PerfilColumna",
    "ProblemaValidacion",
    "ResultadoAnalisis",
    "ResultadoValidacion",
    "Severidad",
]
