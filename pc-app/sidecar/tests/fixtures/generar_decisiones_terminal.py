"""Regenera decisiones_terminal_ceros.json: las decisiones de la TERMINAL para el dataset sintético.

Ejecuta la CLI real (``python -m pcapp_nucleo plantilla``) sobre el dataset de ``datos_ceros.py`` en
una carpeta temporal y aplica la misma edición que se hacía a mano en la terminal: marcar como
faltantes los ceros de las columnas de ``CEROS_FALTANTES`` (sin indicador ni imputación).
Uso, desde pc-app/sidecar: python tests/fixtures/generar_decisiones_terminal.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

from fixtures.datos_ceros import CEROS_FALTANTES, escribir_dataset_ceros  # noqa: E402

SALIDA = AQUI / "decisiones_terminal_ceros.json"


def main() -> None:
    with tempfile.TemporaryDirectory() as carpeta:
        csv = escribir_dataset_ceros(Path(carpeta))
        subprocess.run([sys.executable, "-m", "pcapp_nucleo", "plantilla", str(csv), "--objetivo", "Resultado"],
                       check=True, capture_output=True)
        decisiones = json.loads(csv.with_name(f"{csv.stem}_decisiones.json").read_text(encoding="utf-8"))
    # La edición manual de la terminal.
    for columna in CEROS_FALTANTES:
        decisiones["faltantes"][columna] = {"ceros_como_faltantes": True, "indicador_medido": False, "imputacion": None}
    SALIDA.write_text(json.dumps(decisiones, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Guardado en {SALIDA}")


if __name__ == "__main__":
    main()
