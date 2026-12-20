"""Build the AI Template Studio extension package and its installer.

    .\\.venv\\Scripts\\python.exe build_template_studio.py [--no-installer]

 1. dist/CutroomTemplateStudio-<version>.zip: the package folder extensions/template-studio (one wrapping folder
    "template-studio/" inside, as Extensions > Manage Extensions > Install expects) without tests and __pycache__.
    The extension is plain Python files: no PyInstaller.
 2. dist/CutroomTemplateStudio-Setup-<version>.exe: Inno Setup (ISCC.exe, found as build_installer.py finds it)
    compiles installer/template-studio.iss from a staged copy of the package; it installs into
    %LOCALAPPDATA%\\Cutroom Local\\extensions\\template-studio. Without Inno Setup only the zip is made.
Prints what it made. The version comes from extensions/template-studio/VERSION and must match extension.json.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "extensions" / "template-studio"
PACKAGE_NAME = "CutroomTemplateStudio"
EXCLUDED_DIRS = {"tests", "__pycache__"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}
INNO_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
]


def package_version(package: Path = PACKAGE) -> str:
    """The version of VERSION, checked against extension.json."""
    version = (package / "VERSION").read_text(encoding="utf-8").strip()
    manifest = json.loads((package / "extension.json").read_text(encoding="utf-8"))
    if manifest.get("version") != version:
        raise SystemExit(f"VERSION says {version} but extension.json says {manifest.get('version')}: make them match.")
    return version


def package_files(package: Path = PACKAGE):
    """The files that ship: everything except tests and compiled files."""
    for path in sorted(package.rglob("*")):
        relative = path.relative_to(package)
        if any(part in EXCLUDED_DIRS for part in relative.parts) or path.suffix in EXCLUDED_SUFFIXES:
            continue
        if path.is_file():
            yield path, relative


def build_zip(out_dir: Path, package: Path = PACKAGE) -> Path:
    """dist/CutroomTemplateStudio-<version>.zip with one wrapping folder named after the extension id."""
    version = package_version(package)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{PACKAGE_NAME}-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path, relative in package_files(package):
            bundle.write(path, (Path(package.name) / relative).as_posix())
    return archive


def stage_package(stage: Path, package: Path = PACKAGE) -> Path:
    """A clean copy of the shipped files for the installer."""
    if stage.exists():
        shutil.rmtree(stage)
    for path, relative in package_files(package):
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return stage


def find_iscc() -> Path | None:
    found = next((path for path in INNO_CANDIDATES if path.is_file()), None)
    if found is None:
        which = shutil.which("ISCC.exe")
        found = Path(which) if which else None
    return found


def make_installer(out_dir: Path, package: Path = PACKAGE) -> Path | None:
    version = package_version(package)
    iscc = find_iscc()
    if iscc is None:
        print("Inno Setup (ISCC.exe) not found: the installer was not built; the zip installs through "
              "Extensions > Manage Extensions > Install.")
        return None
    stage = stage_package(ROOT / "build" / "template-studio", package)
    script = ROOT / "installer" / "template-studio.iss"
    subprocess.run([str(iscc), f"/DAppVersion={version}", f"/DSourceDir={stage}", f"/DOutputDir={out_dir}",
                    str(script)], check=True)
    return Path(out_dir) / f"{PACKAGE_NAME}-Setup-{version}.exe"


def main(argv) -> None:
    out_dir = ROOT / "dist"
    archive = build_zip(out_dir)
    print(f"package: {archive} ({archive.stat().st_size / 1024:.0f} KB)")
    if "--no-installer" not in argv:
        installer = make_installer(out_dir)
        if installer is not None:
            print(f"installer: {installer}")
    print("Done.")


if __name__ == "__main__":
    main(sys.argv[1:])
