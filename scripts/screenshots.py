"""Take the README screenshots.

Starts Pavrelio's server, drives a headless Edge / Chrome over the DevTools protocol and writes
PNG files to docs/screenshots. Everything stays on this computer.

    python scripts/screenshots.py [--browser PATH] [--out docs/screenshots]
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT, SCALE = 1120, 720, 2
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome", "chromium", "chromium-browser", "microsoft-edge",
]


# ───────────── Sample document ─────────────

def photo(seed: int) -> bytes:
    """A soft landscape-like picture, so compression has something to do."""
    w, h = 1800, 1100
    image = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(image)
    top, bottom = [(35, 166, 146), (36, 84, 120), (219, 140, 72)][seed % 3], (249, 246, 238)
    for y in range(h):
        t = y / h
        colour = tuple(int(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        draw.line([(0, y), (w, y)], fill=colour)
    for i in range(5):
        x = (seed * 280 + i * 420) % w
        shade = (25 + i * 12, 35 + i * 14, 45 + i * 10)
        draw.ellipse([x - 380, h * 0.55 - i * 30, x + 520, h * 1.4], fill=shade)
    noise = Image.effect_noise((w, h), 28).convert("RGB")
    image = Image.blend(image, noise, 0.08).filter(ImageFilter.GaussianBlur(1))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=96)
    return out.getvalue()


def sample_pdf() -> bytes:
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4)
    pdf.setTitle("Annual report 2026")
    width, height = A4
    titles = ["Annual report 2026", "Highlights", "Our year in numbers", "Projects",
              "Sustainability", "Outlook"]
    body = [
        "This year we opened two new studios and welcomed fourteen people to the team.",
        "Revenue grew steadily in every quarter, led by our design and print services.",
        "Most of the growth came from returning clients and long-term partnerships.",
        "We moved our archive to open formats and cut paper use by a third.",
        "Every project now ships with an accessible PDF and a searchable archive copy.",
        "The workshop programme reached more than four hundred students.",
        "Next year we will focus on smaller teams, shorter feedback loops and quality.",
        "Thank you to everyone who worked with us, visited us and shared our work.",
    ]
    for page, title in enumerate(titles, start=1):
        pdf.setFillColor(HexColor("#19232d"))
        pdf.rect(0, height - 70, width, 70, stroke=0, fill=1)
        pdf.setFillColor(HexColor("#f9f6ee"))
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(48, height - 42, "NORTHWIND STUDIO")
        pdf.setFont("Helvetica", 10)
        pdf.drawRightString(width - 48, height - 42, f"{page} / {len(titles)}")
        pdf.setFillColor(HexColor("#19232d"))
        pdf.setFont("Helvetica-Bold", 28)
        pdf.drawString(48, height - 130, title)
        pdf.drawImage(ImageReader(io.BytesIO(photo(page))), 48, height - 420, width - 96, 260)
        pdf.setFont("Helvetica", 11)
        pdf.setFillColor(HexColor("#3d4852"))
        y = height - 455
        for line in range(8):
            pdf.drawString(48, y, body[(line + page) % len(body)])
            y -= 17
        for i, value in enumerate([42, 68, 55, 90, 74, 61]):
            pdf.setFillColor(HexColor("#23a692" if i % 2 else "#cfe9e3"))
            pdf.rect(48 + i * 82, 90, 56, value * 1.4, stroke=0, fill=1)
        pdf.showPage()
    pdf.save()
    return out.getvalue()


# ───────────── Browser ─────────────

def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def find_browser(given: str | None) -> str:
    for candidate in [given, *BROWSERS]:
        if candidate and (Path(candidate).exists() or shutil.which(candidate)):
            return candidate
    sys.exit("No Edge / Chrome / Chromium found; pass --browser")


def wait_for(url: str, seconds: float = 60) -> bytes:
    deadline = time.time() + seconds
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return response.read()
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.3)


class Page:
    def __init__(self, socket_) -> None:
        self.socket, self.next_id = socket_, 0

    async def call(self, method: str, **params):
        self.next_id += 1
        await self.socket.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        while True:
            message = json.loads(await self.socket.recv())
            if message.get("id") == self.next_id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})

    async def run(self, script: str):
        result = await self.call("Runtime.evaluate", expression=f"(async () => {{ {script} }})()",
                                 awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    async def open(self, url: str, theme: str) -> None:
        await self.call("Emulation.setEmulatedMedia",
                        features=[{"name": "prefers-color-scheme", "value": theme}])
        await self.call("Page.navigate", url=url)
        await asyncio.sleep(2.0)
        await self.run("""
            document.documentElement.classList.add('custom-frame');
            document.querySelector('#titlebar-controls').hidden = false;
            await document.fonts.ready; return true;""")

    async def shot(self, path: Path) -> None:
        await asyncio.sleep(0.8)
        data = await self.call("Page.captureScreenshot", format="png")
        window(base64.b64decode(data["data"])).save(path, optimize=True)
        print("wrote", path.relative_to(ROOT))


def window(png: bytes) -> Image.Image:
    """Round the corners like the app window and add a thin outline."""
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    radius = 10 * SCALE
    mask = Image.new("L", image.size, 0)
    box = [0, 0, image.width - 1, image.height - 1]
    ImageDraw.Draw(mask).rounded_rectangle(box, radius, fill=255)
    image.putalpha(mask)
    ImageDraw.Draw(image).rounded_rectangle(box, radius,
                                            outline=(25, 35, 45, 40), width=SCALE)
    return image


# ───────────── Scenes ─────────────

RECENT = [
    ("annual-report-2026-compressed.pdf", "compress", 6),
    ("contract-signed.pdf", "sign", 40),
    ("invoices-merged.pdf", "merge", 180),
    ("scan-0412-ocr.pdf", "ocr", 1500),
]


async def scenes(page: Page, base: str, pdf: bytes, out: Path) -> None:
    encoded = base64.b64encode(pdf).decode()
    load = f"""
        const bytes = Uint8Array.from(atob('{encoded}'), c => c.charCodeAt(0));
        window.__sample = new File([bytes], 'annual-report-2026.pdf',
                                   {{ type: 'application/pdf' }});
        window.downloadBlob = () => {{}};
        window.__open = async (tool) => {{
          selectTool(tool); clearFiles(); addFiles([window.__sample]);
          await new Promise(r => setTimeout(r, 2500));
        }};"""
    recent = json.dumps([{"filename": n, "tool": t, "time": int(time.time() * 1000) - m * 60000}
                         for n, t, m in RECENT])

    async def start(theme: str, rail: bool = False) -> None:
        await page.open(base, theme)
        await page.run(f"""
            localStorage.setItem('pav-lang', 'en');
            localStorage.setItem('pav-theme', '{theme}');
            localStorage.setItem('pavrelio.rail', '{1 if rail else 0}');
            localStorage.setItem('pavrelio.recent', {json.dumps(recent)});""")
        await page.open(base, theme)
        await page.run(load)

    for theme in ("light", "dark"):
        await start(theme)
        await page.shot(out / f"home-{theme}.png")

    await start("light")
    await page.run("""
        await __open('compress');
        document.querySelector('#upload-form').requestSubmit();
        await new Promise(r => setTimeout(r, 6000));""")
    await page.shot(out / "compress.png")

    await start("dark", rail=True)
    await page.run("await __open('stamp');")
    await page.shot(out / "rail-dark.png")

    await start("light")
    await page.run("""
        selectTool('batch'); await new Promise(r => setTimeout(r, 1500));""")
    await page.shot(out / "batch.png")

    await start("dark")
    await page.run("""
        await __open('split');
        openSearch();
        const input = document.querySelector('#search-input');
        input.value = 'pass'; input.dispatchEvent(new Event('input', { bubbles: true }));""")
    await page.shot(out / "search-dark.png")


async def capture(browser: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    app_port, debug_port = free_port(), free_port()
    base = f"http://127.0.0.1:{app_port}/"
    server = subprocess.Popen(
        [sys.executable, "-m", "pavrelio", "--no-browser", "--port", str(app_port)], cwd=ROOT)
    profile = tempfile.mkdtemp(prefix="pavrelio-shots-")
    edge = subprocess.Popen(
        [browser, "--headless=new", f"--remote-debugging-port={debug_port}",
         f"--user-data-dir={profile}", "--hide-scrollbars", "--no-first-run",
         "--disable-extensions", f"--window-size={WIDTH},{HEIGHT}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(base + "api/health")
        targets = json.loads(wait_for(f"http://127.0.0.1:{debug_port}/json/list"))
        target = next(t for t in targets if t["type"] == "page")
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as socket_:
            page = Page(socket_)
            await page.call("Page.enable")
            await page.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT,
                            deviceScaleFactor=SCALE, mobile=False)
            await scenes(page, base, sample_pdf(), out)
    finally:
        edge.terminate()
        server.terminate()
        edge.wait(10)
        server.wait(10)
        shutil.rmtree(profile, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--browser")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "screenshots")
    args = parser.parse_args()
    asyncio.run(capture(find_browser(args.browser), args.out.resolve()))


if __name__ == "__main__":
    main()
