"""Per-page tasks of the PDF comparison, run by ``workers`` (child processes or inline).

Top-level and picklable; lazy imports; ``source`` is bytes or a file path like in
``parallel_tasks``.
"""

from __future__ import annotations

from collections import deque
from io import BytesIO

GRID = 8  # pixels per cell when grouping changed pixels
MIN_CHANGED_PIXELS = 10


def extract_words(indexes: list[int], source: bytes | str):
    """Words of pages (0-based) with boxes in displayed points (origin top left of the page).

    Returns ``(index, width, height, [(text, x0, top, x1, bottom), ...])`` per page; words come
    in the order of the content stream (reading order of the author, so columns stay apart).
    """
    import pdfplumber

    stream = BytesIO(source) if isinstance(source, bytes) else source
    found = []
    with pdfplumber.open(stream) as pdf:
        for index in indexes:
            page = pdf.pages[index]
            try:
                words = page.extract_words(
                    use_text_flow=True, keep_blank_chars=False, x_tolerance=1.5, y_tolerance=3
                )
            except Exception:
                words = []
            left, top = float(page.bbox[0]), float(page.bbox[1])
            found.append((
                index, float(page.width), float(page.height),
                [
                    (word["text"], word["x0"] - left, word["top"] - top,
                     word["x1"] - left, word["bottom"] - top)
                    for word in words if word["text"].strip()
                ],
            ))
    return found


def _render(page, scale: float):
    import numpy as np

    bitmap = page.render(scale=scale, draw_annots=True)
    try:
        return np.asarray(bitmap.to_pil().convert("RGB"))
    finally:
        bitmap.close()


def changed_regions(
    old, new, tolerance: int, grow: int = 2, ignore: list[tuple[int, int, int, int]] | None = None
) -> list[tuple[int, int, int, int]]:
    """Boxes (x0, y0, x1, y1 in pixels) around the differing pixels of two RGB arrays.

    The pictures are put on a common white canvas. Pixels differ when any channel differs by more
    than ``tolerance``. Differences are grouped morphologically: the mask is reduced to a grid of
    ``GRID`` px cells, dilated by ``grow`` cells and split into 8-connected components; each box is
    then trimmed back to the real changed pixels.
    """
    import numpy as np

    height, width = max(old.shape[0], new.shape[0]), max(old.shape[1], new.shape[1])

    def canvas(image):
        full = np.full((height, width, 3), 255, dtype=np.int16)
        full[: image.shape[0], : image.shape[1]] = image
        return full

    mask = np.abs(canvas(old) - canvas(new)).max(axis=2) > tolerance
    for x0, y0, x1, y1 in ignore or []:  # areas already reported as text changes
        mask[max(y0, 0):max(y1, 0), max(x0, 0):max(x1, 0)] = False
    if not mask.any():
        return []
    rows, cols = -(-height // GRID), -(-width // GRID)
    padded = np.zeros((rows * GRID, cols * GRID), dtype=bool)
    padded[:height, :width] = mask
    cells = padded.reshape(rows, GRID, cols, GRID).any(axis=(1, 3))
    grown = cells.copy()
    for _ in range(grow):
        step = grown.copy()
        step[1:, :] |= grown[:-1, :]
        step[:-1, :] |= grown[1:, :]
        grown = step
        step = grown.copy()
        step[:, 1:] |= grown[:, :-1]
        step[:, :-1] |= grown[:, 1:]
        grown = step
    seen = np.zeros_like(grown)
    boxes = []
    for r0, c0 in zip(*np.nonzero(grown), strict=True):
        if seen[r0, c0]:
            continue
        queue = deque([(r0, c0)])
        seen[r0, c0] = True
        lo_r, hi_r, lo_c, hi_c = r0, r0, c0, c0
        while queue:
            r, c = queue.popleft()
            lo_r, hi_r, lo_c, hi_c = min(lo_r, r), max(hi_r, r), min(lo_c, c), max(hi_c, c)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < rows and 0 <= nc < cols and grown[nr, nc] and not seen[nr, nc]:
                        seen[nr, nc] = True
                        queue.append((nr, nc))
        y0, y1 = lo_r * GRID, min((hi_r + 1) * GRID, height)
        x0, x1 = lo_c * GRID, min((hi_c + 1) * GRID, width)
        part = mask[y0:y1, x0:x1]
        if int(part.sum()) < MIN_CHANGED_PIXELS:
            continue
        ys = np.nonzero(part.any(axis=1))[0]
        xs = np.nonzero(part.any(axis=0))[0]
        boxes.append((
            int(max(x0 + int(xs[0]) - 2, 0)), int(max(y0 + int(ys[0]) - 2, 0)),
            int(min(x0 + int(xs[-1]) + 3, width)), int(min(y0 + int(ys[-1]) + 3, height)),
        ))
    return boxes


def visual_diff(
    pairs: list[tuple[int, int, list]],
    old_source: bytes | str,
    new_source: bytes | str,
    dpi: int = 100,
    tolerance: int = 40,
):
    """Render matched page pairs and find the visual differences.

    ``pairs`` are (old index, new index, boxes to ignore in points), all 0-based.

    Returns ``(old_index, new_index, [box, ...], (old_w, old_h), (new_w, new_h))`` with boxes in
    points (displayed, origin top left) and the page sizes in points.
    """
    import pypdfium2 as pdfium

    scale = dpi / 72.0
    to_points = 72.0 / dpi
    result = []
    old_pdf, new_pdf = pdfium.PdfDocument(old_source), pdfium.PdfDocument(new_source)
    try:
        for old_index, new_index, ignore in pairs:
            old_page, new_page = old_pdf[old_index], new_pdf[new_index]
            try:
                old_size, new_size = old_page.get_size(), new_page.get_size()
                boxes = changed_regions(
                    _render(old_page, scale), _render(new_page, scale), tolerance,
                    ignore=[
                        (int(box[0] * scale) - 3, int(box[1] * scale) - 3,
                         int(box[2] * scale) + 4, int(box[3] * scale) + 4)
                        for box in ignore
                    ],
                )
            finally:
                old_page.close()
                new_page.close()
            result.append((
                old_index, new_index,
                [tuple(round(value * to_points, 2) for value in box) for box in boxes],
                old_size, new_size,
            ))
    finally:
        old_pdf.close()
        new_pdf.close()
    return result
