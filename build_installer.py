"""Build the Windows app folder, prove it starts, then make the installer.

    .\\.venv\\Scripts\\python.exe build_installer.py [--skip-build] [--no-installer]

Steps (each prints what it did and stops on the first failure):
 1. PyInstaller one-folder, windowed build of main.py -> dist/Cutroom Local/
    (extension examples, the first-party extensions and skills included; every Qt module Cutroom does not
    import is excluded - QT_USED - to keep it small and ship no unused Qt part).
 2. The local FFmpeg (ffmpeg.exe, ffprobe.exe, its LICENSE) is copied into
    dist/Cutroom Local/ffmpeg/ - the app looks there first (media_engine.
    bundled_tool_dirs). FFmpeg is GPL; its licence travels with it.
 3. Smoke test: the frozen exe is started with --smoke <file> (off-screen);
    the file must say "ok" and name the bundled ffmpeg.
 4. Installer: Inno Setup (ISCC.exe) compiles installer/cutroom.iss into
    dist/CutroomLocal-Setup-<version>.exe. Without Inno Setup a portable zip
    dist/CutroomLocal-<version>-portable.zip is written instead.
Nothing here touches source media or the project files.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from version import APP_NAME, APP_VERSION  # noqa: E402

DIST = ROOT / "dist" / APP_NAME
EXE = DIST / f"{APP_NAME}.exe"
# The Qt modules Cutroom imports or loads (QtMultimedia loads QtNetwork itself; tests/test_installer_tooling.py
# checks both the code and a started window for any other): every other PySide6 module is left out of the build,
# so no unused - and possibly GPL-only - Qt part is shipped (plan v2, A5).
QT_USED = {"QtCore", "QtGui", "QtWidgets", "QtMultimedia", "QtNetwork", "QtSvg"}


def qt_excludes() -> list[str]:
    """--exclude-module for every installed PySide6 Qt module Cutroom does not import."""
    import PySide6
    folder = Path(PySide6.__file__).resolve().parent
    installed = {path.name.split(".")[0] for path in folder.glob("Qt*.pyd")} | {
        path.name.split(".")[0] for path in folder.glob("Qt*.pyi")}
    arguments = []
    for name in sorted(installed - QT_USED):
        arguments += ["--exclude-module", f"PySide6.{name}"]
    return arguments


INNO_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
]


def step(title):
    print(f"\n== {title}", flush=True)


def build_app():
    step("PyInstaller build")
    icon = ROOT / "installer" / "cutroom.ico"
    if not icon.is_file():
        make_icon(icon)
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", APP_NAME, "--icon", str(icon),
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
        "--add-data", f"{ROOT / 'extensions_examples'}{os.pathsep}extensions_examples",
        # The first-party extension packages (Template Studio): the Self-Test's extensions part installs them into
        # its own data folder and runs their install checks; the owner installs them with their own installer.
        "--add-data", f"{ROOT / 'extensions'}{os.pathsep}extensions",
        # Cutroom's own skills (Phase C, step 15: skills/<id>/ with skill.json, SKILL.md, examples): the window
        # installs them into the data folder on its first start (skills.SkillStore.first_party reads
        # sys._MEIPASS/skills), and the Self-Test's skills part checks them.
        "--add-data", f"{ROOT / 'skills'}{os.pathsep}skills",
        # The resources folder: the Auto Edit agent's display strings (vidu.py), the icons, the Quran text, the map
        # data and Cutroom's own fonts (resources/fonts with each family's OFL.txt; fonts.py reads
        # sys._MEIPASS/resources/fonts).
        # Also Voice denoise's RNNoise model, resources/models/rnnoise/std.rnnn with its BSD licence (decision 56).
        "--add-data", f"{ROOT / 'resources'}{os.pathsep}resources",
        # PyAV (instant paused frames, step 8): its compiled modules import each other and load bundled FFmpeg
        # libraries, which static analysis alone can miss.
        "--collect-all", "av",
        # ThorVG (the motion overlays, overlay_renderer.py): thorvg-python loads thorvg-1.dll from its own folder
        # with ctypes, which the analysis does not see. main.py calls multiprocessing.freeze_support() for its
        # drawing processes.
        "--collect-all", "thorvg_python",
        *opencolorio_binary(),
        *qt_excludes(),
        "--exclude-module", "tests", "--exclude-module", "benchmarks",
        str(ROOT / "main.py"),
    ]
    subprocess.run(command, check=True, cwd=ROOT)
    if not EXE.is_file():
        raise SystemExit(f"PyInstaller did not produce {EXE}")
    print(f"built {EXE}")


def opencolorio_binary() -> list[str]:
    """OpenColorIO (optional, colour management: colour_management.py) loads its DLL from PyOpenColorIO/bin, which
    PyInstaller's analysis of the .pyd does not find; only the DLL is bundled (not the ocio*.exe tools)."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("PyOpenColorIO")
    except (ImportError, ValueError):
        return []
    if spec is None or not spec.origin:
        return []
    dlls = sorted((Path(spec.origin).parent / "bin").glob("OpenColorIO*.dll"))
    return [argument for dll in dlls for argument in ("--add-binary", f"{dll}{os.pathsep}PyOpenColorIO/bin")]


def make_icon(path):
    """A simple generated icon (the owner can replace installer/cutroom.ico)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
    app = QGuiApplication.instance() or QGuiApplication([])
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#20242b"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QRectF(8, 8, 240, 240), 48, 48)
    painter.setBrush(QColor("#3d8bd9"))
    painter.drawRoundedRect(QRectF(40, 72, 176, 112), 16, 16)
    painter.setBrush(QColor("#ffffff"))
    painter.drawPolygon([QPointF(104, 100), QPointF(104, 156), QPointF(160, 128)])  # Play mark.
    painter.setPen(QColor("#e6eaf0"))
    painter.setFont(QFont("Segoe UI", 28, QFont.Weight.Bold))
    painter.drawText(QRectF(0, 192, 256, 48), Qt.AlignmentFlag.AlignCenter, "CUTROOM")
    painter.end()
    if not image.save(str(path), "ICO"):
        raise SystemExit("Could not write the icon")
    del app


def bundle_ffmpeg():
    step("Bundle FFmpeg")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise SystemExit("ffmpeg/ffprobe not found on PATH; install FFmpeg before building.")
    target = DIST / "ffmpeg"
    target.mkdir(parents=True, exist_ok=True)
    for source in (ffmpeg, ffprobe):
        shutil.copy2(source, target / Path(source).name)
        print(f"copied {source}")
    base = Path(ffmpeg).resolve().parent.parent
    for name in ("LICENSE", "LICENSE.txt", "README.txt"):
        if (base / name).is_file():
            shutil.copy2(base / name, target / f"FFMPEG-{name}")
    (target / "THIRD_PARTY_NOTICES.txt").write_text(
        f"{APP_NAME} {APP_VERSION} ships FFmpeg (ffmpeg.exe, ffprobe.exe) unmodified, as a separate\n"
        "program it calls for decoding, rendering and export. FFmpeg is licensed under the GNU GPL\n"
        "(see FFMPEG-LICENSE in this folder); its source is available from https://ffmpeg.org and the\n"
        "build's publisher. Replace the two executables with any other FFmpeg build if you prefer.\n",
        encoding="utf-8")


def smoke_test():
    step("Smoke test of the frozen app")
    marker = ROOT / "build" / "smoke.txt"
    marker.parent.mkdir(exist_ok=True)
    marker.unlink(missing_ok=True)
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                       CUTROOM_DATA_DIR=str(ROOT / "build" / "smoke-data"))
    process = subprocess.run([str(EXE), "--smoke", str(marker)], env=environment, timeout=120)
    text = marker.read_text(encoding="utf-8") if marker.is_file() else ""
    print(f"exit {process.returncode}: {text.strip()}")
    if process.returncode != 0 or not text.startswith("ok") or "ffmpeg missing" in text:
        raise SystemExit("The frozen app did not start cleanly; see above.")
    if str(DIST / "ffmpeg").lower() not in text.lower():
        raise SystemExit("The frozen app did not use the bundled FFmpeg.")


def make_installer():
    step("Installer")
    iscc = next((path for path in INNO_CANDIDATES if path.is_file()), None) or shutil.which("ISCC.exe")
    output_dir = ROOT / "dist"
    if iscc:
        script = ROOT / "installer" / "cutroom.iss"
        subprocess.run([str(iscc), f"/DAppVersion={APP_VERSION}", f"/DSourceDir={DIST}",
                        f"/DOutputDir={output_dir}", str(script)], check=True)
        print(f"installer: {output_dir / f'CutroomLocal-Setup-{APP_VERSION}.exe'}")
        return
    archive = output_dir / f"CutroomLocal-{APP_VERSION}-portable.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in DIST.rglob("*"):
            if path.is_file():
                bundle.write(path, Path(APP_NAME) / path.relative_to(DIST))
    print(f"Inno Setup not found; portable zip written: {archive}")


def main(argv):
    started = time.perf_counter()
    if "--skip-build" not in argv:
        build_app()
    bundle_ffmpeg()
    smoke_test()
    if "--no-installer" not in argv:
        make_installer()
    print(f"\nDone in {time.perf_counter() - started:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:])
