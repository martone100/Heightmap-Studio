"""Construcción de los binarios Windows con el entorno fijado en requirements-build.txt."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
name = "Heightmap Studio_Windows_ALPHA_1.0_"
metadata_args = []
for package in ("numpy", "opencv-python-headless", "Pillow", "PySide6-Essentials", "shiboken6", "pypng"):
    metadata_args.extend(("--copy-metadata", package))


def run(*args):
    subprocess.run(args, check=True, cwd=root)


run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v")
run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
    "--noupx", "--name", name + "Portable", "--distpath", "Windows_Builds",
    "--workpath", ".build", "--specpath", ".", "--add-data", "ImportHeightmapTerrain.cs.txt;.",
    "--add-data", "Manual.md;.", "--add-data", "logo.png;.", "--add-data", "logo.ico;.",
    "--icon", "logo.ico", *metadata_args, "studio.py")
portable = root / "Windows_Builds" / (name + "Portable.exe")
installer = portable.with_name(name + "Installer.exe")
digest = root / ".build" / "portable.sha256"
with portable.open("rb") as source:
    digest.write_text(hashlib.file_digest(source, "sha256").hexdigest(), encoding="ascii")
compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
run(compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/utf8output",
    "/win32icon:" + str(root / "logo.ico"), "/reference:System.Windows.Forms.dll", "/resource:" + str(portable) + ",Studio.exe",
    "/resource:" + str(digest) + ",sha256", "/out:" + str(installer), root / "packaging" / "Installer.cs")
run(sys.executable, "tests/check_builds.py")
