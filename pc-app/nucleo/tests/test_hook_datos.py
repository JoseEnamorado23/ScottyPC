"""El pre-commit de .githooks impide versionar datos reales (ver DATOS.md).

Se prueba en un repositorio temporal con una copia del hook, y se comprueba que la lista de datos
permitidos del repositorio coincide con DATOS.md y con lo que está versionado.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[3]
HOOKS = RAIZ / ".githooks"
EXTENSIONES = (".csv", ".parquet", ".scotty", ".xlsx", ".xls")
CARPETAS_PERMITIDAS = ("pc-app/datasets_sinteticos/", "pc-app/nucleo/tests/fixtures/")

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("sh") is None, reason="hace falta git y sh"
)


def leer_lista(ruta: Path) -> list[str]:
    lineas = ruta.read_text(encoding="utf-8").splitlines()
    return [linea.strip() for linea in lineas if linea.strip() and not linea.strip().startswith("#")]


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "prueba@ejemplo.invalid")
    git(tmp_path, "config", "user.name", "Prueba")
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    destino = tmp_path / ".githooks"
    destino.mkdir()
    shutil.copy(HOOKS / "pre-commit", destino / "pre-commit")
    (destino / "grandes_permitidos.txt").write_text("# vacía\n", encoding="utf-8")
    (destino / "datos_permitidos.txt").write_text(
        "# lista\r\npc-app/datasets_prueba/publico.csv\r\n", encoding="utf-8"  # con \r: escrita en Windows
    )
    (tmp_path / "DATOS.md").write_text("| `pc-app/datasets_prueba/publico.csv` | Público. |\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    assert git(tmp_path, "commit", "-qm", "base").returncode == 0
    return tmp_path


def commitear(repo: Path, ruta: str, contenido: bytes = b"a,b\n1,2\n") -> subprocess.CompletedProcess:
    archivo = repo / ruta
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.write_bytes(contenido)
    git(repo, "add", "-f", ruta)
    return git(repo, "commit", "-qm", f"agrega {ruta}")


@pytest.mark.parametrize("ruta", ["datos.csv", "docs/modelo.scotty", "pc-app/datasets_prueba/otro.CSV",
                                  "a/b.parquet", "notas.XLSX", "viejo.xls"])
def test_rechaza_datos_fuera_de_las_carpetas_permitidas(repo, ruta):
    resultado = commitear(repo, ruta)
    assert resultado.returncode != 0
    assert "commit rechazado" in resultado.stderr and ruta in resultado.stderr


@pytest.mark.parametrize("ruta", ["pc-app/datasets_sinteticos/x/datos.csv",
                                  "pc-app/nucleo/tests/fixtures/formatos/f.scotty",
                                  "pc-app/datasets_prueba/publico.csv", "codigo.py"])
def test_acepta_carpetas_permitidas_la_lista_y_lo_que_no_son_datos(repo, ruta):
    assert commitear(repo, ruta).returncode == 0


def test_la_lista_exige_la_entrada_en_datos_md(repo):
    (repo / ".githooks" / "datos_permitidos.txt").write_text(
        "pc-app/datasets_prueba/publico.csv\npc-app/datasets_prueba/nuevo.csv\n", encoding="utf-8")
    git(repo, "add", ".githooks/datos_permitidos.txt")
    resultado = commitear(repo, "pc-app/datasets_prueba/nuevo.csv")
    assert resultado.returncode != 0
    assert "sin su entrada en DATOS.md" in resultado.stderr and "nuevo.csv" in resultado.stderr
    # Una entrada solo en el disco no basta: cuenta la versión del índice.
    (repo / "DATOS.md").write_text("| `pc-app/datasets_prueba/publico.csv` |\n| `pc-app/datasets_prueba/nuevo.csv` |\n",
                                   encoding="utf-8")
    assert git(repo, "commit", "-qm", "intento").returncode != 0
    git(repo, "add", "DATOS.md")
    assert git(repo, "commit", "-qm", "con su entrada").returncode == 0


def test_rechaza_archivos_grandes_no_listados(repo):
    grande = b"x" * (5 * 1024 * 1024 + 1)
    resultado = commitear(repo, "binario.bin", grande)
    assert resultado.returncode != 0 and "más de 5 MB" in resultado.stderr
    (repo / ".githooks" / "grandes_permitidos.txt").write_text("binario.bin\r\n", encoding="utf-8")
    git(repo, "add", ".githooks/grandes_permitidos.txt")
    assert git(repo, "commit", "-qm", "listado").returncode == 0


def test_no_verify_lo_salta(repo):
    (repo / "datos.csv").write_bytes(b"a\n1\n")
    git(repo, "add", "-f", "datos.csv")
    assert git(repo, "commit", "-qm", "consciente", "--no-verify").returncode == 0


# --- El repositorio real ---------------------------------------------------------------------------------------


def test_cada_archivo_permitido_esta_en_datos_md_y_existe():
    datos_md = (RAIZ / "DATOS.md").read_text(encoding="utf-8")
    permitidos = leer_lista(HOOKS / "datos_permitidos.txt")
    assert permitidos
    assert [r for r in permitidos if f"`{r}`" not in datos_md] == []
    assert [r for r in permitidos if not (RAIZ / r).is_file()] == []


def test_no_hay_datos_versionados_fuera_de_lo_permitido():
    versionados = git(RAIZ, "-c", "core.quotepath=off", "ls-files").stdout.splitlines()
    datos = [r for r in versionados if r.lower().endswith(EXTENSIONES)]
    permitidos = set(leer_lista(HOOKS / "datos_permitidos.txt"))
    # El xlsx de PRV-FCM sigue versionado hasta confirmar su origen (ver DATOS.md, «Otros archivos»).
    pendientes = {"Supplementary data - PRV-FCM.xlsx"}
    fuera = [r for r in datos if not r.startswith(CARPETAS_PERMITIDAS) and r not in permitidos | pendientes]
    assert fuera == []
