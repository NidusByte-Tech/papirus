"""Forms for the tests: ReportLab's acroform API plus pikepdf for what ReportLab cannot make."""

from __future__ import annotations

import io

import pikepdf
import pypdfium2 as pdfium
from PIL import ImageChops, ImageStat
from reportlab.pdfgen import canvas

TEXT_RECT = (20, 330, 220, 354)  # user space (y up) of the "ad" text field


def make_form(rotate: int = 0, pages: int = 1) -> bytes:
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(400, 400))
    sheet.drawString(20, 380, "Formu doldur")
    form = sheet.acroForm
    form.textfield(name="ad", x=20, y=330, width=200, height=24, value="", fieldFlags="required",
                   borderStyle="solid", fillColor=None, forceBorder=True)
    form.textfield(name="not", x=20, y=250, width=200, height=60, fieldFlags="multiline",
                   fillColor=None)
    form.checkbox(name="onay", x=20, y=210, size=18, checked=False, fieldFlags="")
    form.radio(name="cins", value="E", x=20, y=180, size=16, selected=False,
                fieldFlags="radio noToggleToOff")
    form.radio(name="cins", value="K", x=60, y=180, size=16, selected=False,
                fieldFlags="radio noToggleToOff")
    form.choice(name="il", x=20, y=140, width=120, height=22, options=["Ankara", "İzmir"],
                value="Ankara", fieldFlags="combo")
    form.listbox(name="lb", x=20, y=60, width=120, height=60, options=["a", "b", "c"], value="a")
    form.textfield(name="kilit", x=240, y=330, width=120, height=24, value="sabit",
                   fieldFlags="readOnly")
    form.textfield(name="kisa", x=240, y=290, width=120, height=24, maxlen=5)
    sheet.showPage()
    for number in range(pages - 1):
        sheet.drawString(20, 380, f"Sayfa {number + 2}")
        form.textfield(name=f"ek{number}", x=20, y=300, width=150, height=22)
        sheet.showPage()
    sheet.save()
    return finish(buffer.getvalue(), rotate)


def finish(data: bytes, rotate: int = 0, signature: bool = False, xfa: str = "") -> bytes:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        if rotate:
            for page in pdf.pages:
                page.Rotate = rotate
        if signature:
            widget = pdf.make_indirect(pikepdf.Dictionary(
                Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Sig,
                T=pikepdf.String("imza"), Rect=pikepdf.Array([240, 200, 360, 240]), F=4,
                V=pikepdf.Dictionary(Type=pikepdf.Name.Sig, Filter=pikepdf.Name.Adobe_PPKLite,
                                     SubFilter=pikepdf.Name("/adbe.pkcs7.detached"),
                                     Contents=pikepdf.String(b"\x00" * 8),
                                     ByteRange=pikepdf.Array([0, 0, 0, 0])),
                P=pdf.pages[0].obj,
            ))
            pdf.pages[0].obj.Annots.append(widget)
            pdf.Root.AcroForm.Fields.append(widget)
        if xfa == "hybrid":
            pdf.Root.AcroForm.XFA = pikepdf.Array([pikepdf.String("template"),
                                                   pdf.make_stream(b"<xdp/>")])
        if xfa == "only":
            pdf.Root.AcroForm = pikepdf.Dictionary(
                Fields=pikepdf.Array(),
                XFA=pikepdf.Array([pikepdf.String("template"), pdf.make_stream(b"<xdp/>")]),
            )
        output = io.BytesIO()
        pdf.save(output)
        return output.getvalue()


def render(data: bytes, scale: float = 2.0, forms: bool = False):
    """Page 1 as a PIL image; ``forms`` draws live widgets (as a viewer does before flattening)."""
    pdf = pdfium.PdfDocument(data)
    try:
        if forms:
            pdf.init_forms()
        page = pdf[0]
        try:
            return page.render(scale=scale, may_draw_forms=forms).to_pil().convert("RGB")
        finally:
            page.close()
    finally:
        pdf.close()


def dark_pixels(image, box, scale: float = 2.0, margin: int = 4, page_height: float = 400) -> int:
    """Dark pixels inside a user-space rectangle (y up) of an unrotated page."""
    x0, y0, x1, y1 = box
    left, right = int(x0 * scale) + margin, int(x1 * scale) - margin
    top, bottom = int((page_height - y1) * scale) + margin, int((page_height - y0) * scale) - margin
    crop = image.crop((left, top, right, bottom)).convert("L")
    return sum(1 for value in crop.getdata() if value < 110)


def mean_difference(first, second) -> float:
    return sum(ImageStat.Stat(ImageChops.difference(first, second)).mean) / 3
