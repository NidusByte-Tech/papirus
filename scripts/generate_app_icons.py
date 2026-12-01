from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "assets"
STATIC_DIR = ROOT / "src" / "pavrelio" / "static"
SOURCE = OUTPUT_DIR / "brand" / "pavrelio-app-icon.png"


def main() -> None:
    image = Image.open(SOURCE).convert("RGBA")
    big = image.resize((1024, 1024), Image.Resampling.LANCZOS)
    big.save(OUTPUT_DIR / "app-icon.png", format="PNG", optimize=True)
    big.save(
        OUTPUT_DIR / "app-icon.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    big.save(OUTPUT_DIR / "app-icon.icns", format="ICNS")
    small = image.resize((256, 256), Image.Resampling.LANCZOS)
    small.save(OUTPUT_DIR / "app-icon-256.png", format="PNG", optimize=True)
    # Window/taskbar icon used by the Linux (Qt/GTK) webview at runtime.
    small.save(STATIC_DIR / "app-icon.png", format="PNG", optimize=True)


if __name__ == "__main__":
    main()
