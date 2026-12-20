"""Build the Publishing extension package and its installer.

    .\\.venv\\Scripts\\python.exe build_publishing.py [--no-installer] [--skip-tests]

 0. The extension's tests run first (extensions/publishing/tests, offscreen); a failure stops the build.
 1. dist/CutroomPublishing-<version>.zip: the package folder extensions/publishing (one wrapping folder "publishing/"
    inside, as Extensions > Manage Extensions > Install expects) without tests and __pycache__. The extension is
    plain Python files: no PyInstaller.
 2. dist/CutroomPublishing-Setup-<version>.exe: Inno Setup (ISCC.exe, found as build_installer.py finds it) compiles
    installer/publishing.iss from a staged copy of the package; it installs into
    %LOCALAPPDATA%\\Cutroom Local\\extensions\\publishing. Without Inno Setup only the zip is made.
Prints what it made. The version comes from extensions/publishing/VERSION and must match extension.json.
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
PACKAGE = ROOT / "extensions" / "publishing"
PACKAGE_NAME = "CutroomPublishing"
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


def run_tests(package: Path = PACKAGE) -> bool:
    """The extension's own tests, offscreen, as the README runs them; False on any failure."""
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    completed = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(package / "tests"),
                                "-t", str(package)], cwd=ROOT, env=environment)
    return completed.returncode == 0


def package_files(package: Path = PACKAGE):
    """The files that ship: everything except tests and compiled files."""
    for path in sorted(package.rglob("*")):
        relative = path.relative_to(package)
        if any(part in EXCLUDED_DIRS for part in relative.parts) or path.suffix in EXCLUDED_SUFFIXES:
            continue
        if path.is_file():
            yield path, relative


def build_zip(out_dir: Path, package: Path = PACKAGE) -> Path:
    """dist/CutroomPublishing-<version>.zip with one wrapping folder named after the extension id."""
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
    stage = stage_package(ROOT / "build" / "publishing", package)
    script = ROOT / "installer" / "publishing.iss"
    subprocess.run([str(iscc), f"/DAppVersion={version}", f"/DSourceDir={stage}", f"/DOutputDir={out_dir}",
                    str(script)], check=True)
    return Path(out_dir) / f"{PACKAGE_NAME}-Setup-{version}.exe"


def main(argv) -> None:
    if "--skip-tests" not in argv:
        print("Running the Publishing extension's tests first...")
        if not run_tests():
            raise SystemExit("The Publishing extension's tests failed: nothing was built. Fix them, then build again.")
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
