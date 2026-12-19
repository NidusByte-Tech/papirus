"""Build the desktop app and its installer for the current platform.

    python scripts/build.py            # PyInstaller build + platform package
    python scripts/build.py --skip-package

Outputs (in dist/):
  Windows  Papirus-<v>-windows-x64-setup.exe   and  Papirus-<v>-windows-x64-portable.zip
  macOS    Papirus-<v>-macos-<arch>.dmg
  Linux    Papirus-<v>-linux-x86_64.AppImage    and  Papirus-<v>-linux-x86_64.tar.gz
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_NAME = "Papirus"
# Standard (integerised "best") models: the same data Linux distributions ship.
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata/raw/main/{lang}.traineddata"
OCR_LANGUAGES = ("eng", "tur", "osd")
PDF_TTF_URL = "https://github.com/tesseract-ocr/tesseract/raw/main/tessdata/pdf.ttf"
APPIMAGETOOL_URL = (
    "https://github.com/AppImage/appimagetool/releases/download/continuous/"
    "appimagetool-{arch}.AppImage"
)


def version() -> str:
    text = (ROOT / "src" / "papirus" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def arch() -> str:
    machine = platform.machine().lower()
    return {"amd64": "x64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "aarch64"}.get(
        machine, machine
    )


def run(*command: str | Path, **kwargs) -> None:
    printable = " ".join(str(part) for part in command)
    print(f"\n$ {printable}", flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def env(name: str) -> str:
    """Read a setting; GitHub passes unset secrets as empty strings."""
    return os.environ.get(name, "").strip()


def pyinstaller() -> None:
    run(
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", DIST, "--workpath", BUILD / "pyinstaller",
        ROOT / "papirus.spec",
    )


# ───────────── Embedded Tesseract OCR ─────────────
# The OCR engine ships inside every package so users never install anything:
#   build/tesseract/tesseract(.exe)   program
#   build/tesseract/*.dll | lib/*     its shared libraries
#   build/tesseract/tessdata/         eng, tur, osd + pdf.ttf
LIBRARY_SOURCES: dict[str, str] = {}  # bundled library name -> original system path
VCPKG_COMPONENTS: list = []  # components statically linked into a vcpkg-built tesseract
COVERED_FILES: set[str] = set()  # bundled files already accounted for by VCPKG_COMPONENTS
GLIBC_LIBS = {
    "libc.so", "libm.so", "libdl.so", "libpthread.so", "librt.so", "ld-linux",
    "linux-vdso", "libresolv.so", "libutil.so",
}


def find_tesseract_exe() -> Path | None:
    if env("TESSERACT_EXE"):
        return Path(env("TESSERACT_EXE")).resolve()
    if sys.platform == "win32":
        for root in (env("TESSERACT_DIR"), env("PROGRAMFILES"), r"C:\Program Files"):
            if not root:
                continue
            folder = Path(root)
            for candidate in (folder / "tesseract.exe", folder / "Tesseract-OCR" / "tesseract.exe"):
                if candidate.is_file():
                    return candidate
        return None
    found = env("TESSERACT_EXE") or shutil.which("tesseract")
    return Path(found).resolve() if found else None


def installed_tessdata(exe: Path) -> Path | None:
    """Ask Tesseract where its language data lives."""
    result = subprocess.run([str(exe), "--list-langs"], capture_output=True, text=True, check=False)
    match = re.search(r'"(.+?)"', (result.stdout or "") + (result.stderr or ""))
    if match and Path(match.group(1)).is_dir():
        return Path(match.group(1))
    sibling = exe.parent / "tessdata"
    return sibling if sibling.is_dir() else None


def windows_dll_closure(exe: Path) -> list[Path]:
    """DLLs from the Tesseract folder that tesseract.exe actually loads (recursively).

    The installer folder also holds training tools and their dependencies; copying
    only the import closure keeps the bundle small.
    """
    from PyInstaller.depend.bindepend import get_imports

    available = {item.name.lower(): item for item in exe.parent.glob("*.dll")}
    needed: dict[str, Path] = {}
    pending = [exe]
    while pending:
        binary = pending.pop()
        for name, _resolved in get_imports(str(binary)):
            dll = available.get(Path(name).name.lower())
            if dll and dll.name.lower() not in needed:
                needed[dll.name.lower()] = dll
                pending.append(dll)
    return list(needed.values())


def copy_linux_libraries(exe: Path, lib_dir: Path) -> None:
    output = subprocess.run(["ldd", str(exe)], capture_output=True, text=True, check=True).stdout
    for line in output.splitlines():
        match = re.search(r"=>\s+(/\S+)", line)
        if not match:
            continue
        library = Path(match.group(1))
        if any(library.name.startswith(name) for name in GLIBC_LIBS):
            continue
        shutil.copy2(library.resolve(), lib_dir / library.name)
        LIBRARY_SOURCES[library.name] = str(library)


def macos_library_sources(exe: Path) -> None:
    """Remember which Homebrew dylib each bundled library came from (for licenses)."""
    LIBRARY_SOURCES[exe.name] = str(exe.resolve())  # the program itself belongs to its keg too
    pending, seen = [exe], set()
    while pending:
        binary = pending.pop()
        output = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True,
                                check=False).stdout
        for line in output.splitlines()[1:]:
            path = line.strip().split(" (", 1)[0]
            if not path or path.startswith(("/usr/lib/", "/System/")) or path in seen:
                continue
            seen.add(path)
            resolved = Path(path).resolve()
            if resolved.is_file():
                LIBRARY_SOURCES[Path(path).name] = str(resolved)
                LIBRARY_SOURCES[resolved.name] = str(resolved)
                pending.append(resolved)


def bundle_macos_libraries(exe: Path, lib_dir: Path) -> None:
    # dylibbundler copies every non-system dylib and rewrites install names
    # to @executable_path/lib/, so the program runs from any folder.
    run("dylibbundler", "-od", "-b", "-x", exe, "-d", lib_dir, "-p", "@executable_path/lib/")
    for binary in [exe, *lib_dir.glob("*.dylib")]:
        run("codesign", "--force", "-s", "-", binary)  # re-sign after rewriting (arm64)


def check_macos_static(exe: Path) -> None:
    """A vcpkg engine must load nothing but macOS system libraries."""
    output = subprocess.run(["otool", "-L", str(exe)], capture_output=True, text=True,
                            check=True).stdout
    foreign = [
        line.strip() for line in output.splitlines()[1:]
        if line.strip() and not line.strip().startswith(("/usr/lib/", "/System/"))
    ]
    if foreign:
        raise SystemExit("Tesseract links non-system libraries:\n" + "\n".join(foreign))
    run("codesign", "--force", "-s", "-", exe)


def prepare_tesseract() -> None:
    target = BUILD / "tesseract"
    shutil.rmtree(target, ignore_errors=True)
    exe = find_tesseract_exe()
    if exe is None:
        message = "Tesseract OCR bulunamadı; OCR motoru pakete eklenemedi."
        if env("CI"):
            raise SystemExit(message)  # release builds must contain the engine
        print(f"! {message}")
        return
    vcpkg_dir = env("VCPKG_INSTALLED_DIR")
    # A vcpkg-built engine ships no language data; download the standard models instead.
    source_data = None if vcpkg_dir else installed_tessdata(exe)
    target.mkdir(parents=True)
    program = target / exe.name
    shutil.copy2(exe, program)
    program.chmod(0o755)

    if sys.platform == "win32":
        for dll in windows_dll_closure(exe):
            shutil.copy2(dll, target / dll.name)
    else:
        lib_dir = target / "lib"
        lib_dir.mkdir()
        if sys.platform == "darwin" and vcpkg_dir:
            check_macos_static(program)  # vcpkg links every library statically
        elif sys.platform == "darwin":
            macos_library_sources(exe)
            bundle_macos_libraries(program, lib_dir)
        else:
            copy_linux_libraries(exe, lib_dir)

    tessdata = target / "tessdata"
    tessdata.mkdir()
    if source_data and (source_data / "pdf.ttf").is_file():
        shutil.copy2(source_data / "pdf.ttf", tessdata / "pdf.ttf")
    for lang in OCR_LANGUAGES:
        name = f"{lang}.traineddata"
        installed = source_data / name if source_data else None
        if installed and installed.is_file():
            shutil.copy2(installed, tessdata / name)
        else:
            print(f"Downloading {name}…")
            urllib.request.urlretrieve(TESSDATA_URL.format(lang=lang), tessdata / name)
    if not (tessdata / "pdf.ttf").is_file():
        print("Downloading pdf.ttf…")
        urllib.request.urlretrieve(PDF_TTF_URL, tessdata / "pdf.ttf")

    if vcpkg_dir:
        sys.path.insert(0, str(ROOT / "src"))
        from papirus.third_party import vcpkg_components

        VCPKG_COMPONENTS[:] = vcpkg_components(Path(vcpkg_dir))
        COVERED_FILES.add(program.name)
        print("vcpkg components: " + ", ".join(item.name for item in VCPKG_COMPONENTS))

    # Fail early if the copied engine cannot start on its own.
    probe_env = {**os.environ, "TESSDATA_PREFIX": str(tessdata)}
    if sys.platform.startswith("linux"):
        probe_env["LD_LIBRARY_PATH"] = str(target / "lib")
    probe = subprocess.run(
        [str(program), "--tessdata-dir", str(tessdata), "--list-langs"],
        capture_output=True, text=True, env=probe_env, check=False,
    )
    if probe.returncode != 0 or "tur" not in probe.stdout:
        raise SystemExit(f"Gömülü Tesseract çalışmadı:\n{probe.stdout}\n{probe.stderr}")
    size = sum(path.stat().st_size for path in target.rglob("*") if path.is_file())
    print(f"Bundled Tesseract from {exe} ({size / 1024 / 1024:.1f} MB)")


def write_tesseract_meta() -> None:
    """Hand the OCR bundle details to the notices step that runs inside PyInstaller."""
    meta = {
        "library_sources": LIBRARY_SOURCES,
        "vcpkg_dir": env("VCPKG_INSTALLED_DIR") if VCPKG_COMPONENTS else "",
        "covered_files": sorted(COVERED_FILES),
    }
    BUILD.mkdir(exist_ok=True)
    (BUILD / "tesseract-meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def publish_notices(v: str) -> Path:
    platform_name = {"win32": f"windows-{arch()}", "darwin": f"macos-{arch()}"}.get(
        sys.platform, f"linux-{arch()}"
    )
    target = DIST / f"Papirus-{v}-{platform_name}-THIRD_PARTY_NOTICES.txt"
    shutil.copy2(BUILD / "third_party" / "THIRD_PARTY_NOTICES.txt", target)
    return target


def restore_tesseract_permissions() -> None:
    """PyInstaller copies data files without the executable bit; put it back."""
    if sys.platform == "win32":
        return
    for program in DIST.rglob("tesseract/tesseract"):
        if program.is_file():
            program.chmod(0o755)


# ───────────── Windows ─────────────
def find_signtool() -> Path | None:
    found = shutil.which("signtool")
    if found:
        return Path(found)
    kits = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    candidates = sorted(kits.glob("10.*/x64/signtool.exe"), reverse=True)
    return candidates[0] if candidates else None


def sign_windows(*files: Path) -> None:
    """Authenticode-sign files when WINDOWS_CERTIFICATE_PFX is configured."""
    pfx, password = env("WINDOWS_CERTIFICATE_PFX"), env("WINDOWS_CERTIFICATE_PASSWORD")
    if not pfx:
        return
    signtool = find_signtool()
    if signtool is None:
        raise SystemExit("signtool.exe bulunamadı (Windows SDK gerekli).")
    timestamp = env("WINDOWS_TIMESTAMP_URL") or "http://timestamp.digicert.com"
    for file in files:
        run(
            signtool, "sign", "/f", pfx, "/p", password, "/fd", "sha256",
            "/tr", timestamp, "/td", "sha256", "/d", APP_NAME, file,
        )


def find_iscc() -> Path | None:
    candidates = [
        shutil.which("iscc"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def package_windows(v: str) -> list[Path]:
    app_dir = DIST / APP_NAME
    sign_windows(app_dir / f"{APP_NAME}.exe")
    outputs = []
    portable = DIST / f"Papirus-{v}-windows-{arch()}-portable"
    archive = shutil.make_archive(str(portable), "zip", root_dir=DIST, base_dir=APP_NAME)
    outputs.append(Path(archive))

    iscc = find_iscc()
    if iscc is None:
        print("! Inno Setup (ISCC.exe) bulunamadı; kurulum sihirbazı atlandı.")
        return outputs
    run(
        iscc, f"/DAppVersion={v}", f"/DSourceDir={app_dir}", f"/DOutputDir={DIST}",
        ROOT / "packaging" / "windows" / "installer.iss",
    )
    setup = DIST / f"Papirus-{v}-windows-x64-setup.exe"
    sign_windows(setup)
    outputs.append(setup)
    return outputs


# ───────────── macOS ─────────────
def package_macos(v: str) -> list[Path]:
    app = DIST / f"{APP_NAME}.app"
    # Unset GitHub secrets arrive as empty strings; fall back to ad-hoc signing.
    identity = env("MACOS_CODESIGN_IDENTITY") or "-"
    sign = ["codesign", "--force", "--deep", "--timestamp", "--options", "runtime", "-s", identity]
    if identity == "-":
        sign = ["codesign", "--force", "--deep", "-s", "-"]  # ad-hoc: required on Apple Silicon
    # --deep does not reach Mach-O files kept as resources (the OCR engine): sign them first.
    for program in app.rglob("tesseract/tesseract"):
        if program.is_file() and not program.is_symlink():
            for binary in [program, *program.parent.glob("lib/*.dylib")]:
                run(*[part for part in sign if part != "--deep"], binary)
    run(*sign, app)

    staging = BUILD / "dmg"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    shutil.copytree(app, staging / app.name, symlinks=True)
    (staging / "Applications").symlink_to("/Applications")
    dmg = DIST / f"Papirus-{v}-macos-{arch()}.dmg"
    dmg.unlink(missing_ok=True)
    run(
        "hdiutil", "create", "-volname", APP_NAME, "-srcfolder", staging,
        "-ov", "-format", "UDZO", "-fs", "HFS+", dmg,
    )
    if identity != "-":
        run("codesign", "--force", "--timestamp", "-s", identity, dmg)
        apple_id = env("APPLE_ID")
        if apple_id:
            run(
                "xcrun", "notarytool", "submit", dmg, "--wait",
                "--apple-id", apple_id,
                "--team-id", os.environ["APPLE_TEAM_ID"],
                "--password", os.environ["APPLE_APP_PASSWORD"],
            )
            run("xcrun", "stapler", "staple", dmg)
    return [dmg]


# ───────────── Linux ─────────────
def package_linux(v: str) -> list[Path]:
    bundle = DIST / "papirus"
    outputs = []

    tarball = DIST / f"Papirus-{v}-linux-{arch()}.tar.gz"
    with tarfile.open(tarball, "w:gz") as archive:
        archive.add(bundle, arcname=f"papirus-{v}")
    outputs.append(tarball)

    appdir = BUILD / "AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    (appdir / "usr" / "lib").mkdir(parents=True)
    shutil.copytree(bundle, appdir / "usr" / "lib" / "papirus", symlinks=True)
    packaging = ROOT / "packaging" / "linux"
    shutil.copy(packaging / "AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    shutil.copy(packaging / "papirus.desktop", appdir / "papirus.desktop")
    for size in (48, 128, 256, 512):
        icons = appdir / "usr" / "share" / "icons" / "hicolor" / f"{size}x{size}" / "apps"
        icons.mkdir(parents=True)
        shutil.copy(ROOT / "assets" / "Desktop" / f"papirus-{size}.png", icons / "papirus.png")
    shutil.copy(ROOT / "assets" / "Desktop" / "papirus-256.png", appdir / "papirus.png")
    (appdir / ".DirIcon").symlink_to("papirus.png")

    machine = platform.machine()
    tool = BUILD / f"appimagetool-{machine}.AppImage"
    if not tool.exists():
        print(f"Downloading appimagetool for {machine}…")
        urllib.request.urlretrieve(APPIMAGETOOL_URL.format(arch=machine), tool)
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    image = DIST / f"Papirus-{v}-linux-{arch()}.AppImage"
    env = {**os.environ, "ARCH": machine, "APPIMAGE_EXTRACT_AND_RUN": "1"}
    run(tool, "--no-appstream", appdir, image, env=env)
    outputs.append(image)
    return outputs


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-package", action="store_true", help="Only run PyInstaller.")
    parser.add_argument(
        "--no-tesseract", action="store_true", help="Do not bundle the Tesseract OCR engine."
    )
    args = parser.parse_args()

    v = version()
    print(f"Building {APP_NAME} {v} for {sys.platform}/{arch()}")
    if not args.no_tesseract:
        prepare_tesseract()
    write_tesseract_meta()  # always, so a stale file from an earlier build is replaced
    pyinstaller()
    restore_tesseract_permissions()
    if args.skip_package:
        return
    if sys.platform == "win32":
        outputs = package_windows(v)
    elif sys.platform == "darwin":
        outputs = package_macos(v)
    else:
        outputs = package_linux(v)
    outputs.append(publish_notices(v))
    print("\nArtifacts:")
    for output in outputs:
        size = output.stat().st_size / 1024 / 1024 if output.exists() else 0
        print(f"  {output.relative_to(ROOT)}  ({size:.1f} MB)")


if __name__ == "__main__":
    main()
