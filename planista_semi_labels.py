"""Etykiety półproduktów A4. Czytają plan, nie zapisują produkcji ani statusu wydruków."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
import os
from pathlib import Path
import tempfile

from planista_order_parts import order_parts_for_mobile, saved_parts

LAYOUTS = {
    "8 małych • A4 (2 × 4)": (2, 4, 95, 65, 4, 5),
    "3 duże • A4": (1, 3, 194, 86, 0, 7),
}
MAX_LABELS = 1000


@dataclass(frozen=True)
class SemiLabel:
    order_id: str
    internal: str
    code: str
    name: str
    part: int | None
    part_count: int
    qty: float
    deadline: str
    revision: str
    product_name: str
    product_code: str

    @property
    def product_caption(self):
        if self.product_code and self.product_code.casefold() != self.product_name.casefold():
            return f"{self.product_code} · {self.product_name}"
        return self.product_name

    @property
    def key(self):
        return self.order_id, self.code, self.part

    @property
    def part_text(self):
        return f"Partia {self.part}/{self.part_count}" if self.part is not None else "Bez podziału"


def label_rows(orders):
    from gui_planista import _product_print_name
    from planista_work_revision import revision_label

    result = []
    for order in orders:
        oid = str(order.get("id") or "").strip()
        if not oid:
            continue
        plan = order.get("plan_polprodukty") or {}
        parts = saved_parts(order)
        if order.get("partie") and not parts:
            raise ValueError(f"WM {oid}: zapisany podział na partie nie jest prawidłowy.")
        product_name = _product_print_name(order)
        product_code = str(order.get("produkt") or order.get("product_code") or "").strip()
        scopes = [(row["numer"], row["polprodukty"]) for row in order_parts_for_mobile(order)] if parts else [(None, plan)]
        for part, quantities in scopes:
            for code, row in quantities.items():
                if not isinstance(row, dict):
                    continue
                try:
                    qty = float(row.get("potrzeba", row.get("ilosc", 0)) or 0)
                except (ValueError, TypeError):
                    continue
                if not isfinite(qty) or qty <= 0:
                    continue
                planned = plan.get(code) or {}
                result.append(SemiLabel(
                    oid, str(order.get("zlec_wew") or "").strip(),
                    str(code), str(planned.get("nazwa") or code), part, len(parts), qty,
                    str(order.get("termin") or ""), revision_label(order), product_name, product_code,
                ))
    return result


def expand_copies(rows, copies):
    result = []
    for row in rows:
        number = copies.get(row.key, 0)
        if not isinstance(number, int) or isinstance(number, bool) or not 0 <= number <= MAX_LABELS:
            raise ValueError("Liczba kopii musi być nieujemną liczbą całkowitą.")
        if len(result) + number > MAX_LABELS:
            raise ValueError(f"Jedna paczka może zawierać do {MAX_LABELS} etykiet. Podziel wydruk na mniejsze paczki.")
        result.extend([row] * number)
    return result


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    names = ("WMSemiRegular", "WMSemiBold")
    if set(names) <= set(pdfmetrics.getRegisteredFontNames()):
        return names
    fonts = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"
    linux = Path("/usr/share/fonts/truetype/dejavu")
    for folder, regular, bold in (
        (fonts, "arial.ttf", "arialbd.ttf"), (fonts, "segoeui.ttf", "segoeuib.ttf"),
        (linux, "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    ):
        if (folder / regular).is_file() and (folder / bold).is_file():
            pdfmetrics.registerFont(TTFont(names[0], str(folder / regular)))
            pdfmetrics.registerFont(TTFont(names[1], str(folder / bold)))
            return names
    raise RuntimeError("Nie znaleziono czcionki z polskimi znakami wymaganej do PDF etykiet.")


def _line_fit(text, size, width, font, min_size=7):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    text = " ".join(str(text).split())
    while size > min_size and stringWidth(text, font, size) > width:
        size -= .5
    if stringWidth(text, font, size) > width:
        while text and stringWidth(text + "…", font, size) > width:
            text = text[:-1]
        text += "…"
    return text, size


def _description(text, font, width, large, *, product=False):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.lib.units import mm

    words = str(text).split()
    steps = (23, 21, 19, 17, 15, 13, 11) if large else (15, 14, 13, 12, 11, 10, 9)
    max_lines = 2 if product else 3
    if product:
        steps = (11, 10.5, 10, 9.5, 9) if large else (9, 8.5, 8)
    for size in steps:
        lines = [""]
        for word in words:
            if lines[-1] and stringWidth(lines[-1] + " " + word, font, size) > width * mm:
                lines.append(word)
            else:
                lines[-1] = (lines[-1] + " " + word).strip()
        if not product and len(lines) == 3 and size > (17 if large else 13):
            continue
        if len(lines) <= max_lines and all(stringWidth(line, font, size) <= width * mm for line in lines):
            return lines, size
    if product:
        size = steps[-1]
        first = ""
        for idx, word in enumerate(words):
            candidate = (first + " " + word).strip()
            if stringWidth(candidate, font, size) > width * mm:
                break
            first = candidate
        else:
            return [first], size
        if first:
            second, _ = _line_fit(" ".join(words[idx:]), size, width * mm, font, min_size=size)
            return [first, second], size
    # Keep the identifier below the title and never let long text overlap the QR.
    fitted, size = _line_fit(text, steps[-1], width * mm, font, min_size=steps[-1])
    return [fitted], size


def _render_label(c, row, x, y, w, h, large, regular, bold):
    from reportlab.lib.units import mm
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics import renderPDF
    from gui_planista import _work_order_qr_payload
    from planista_labels_a5_runtime import _shipping_date

    def text(xx, yy, content, sz, *, weight=False, gray=0, center=False):
        c.setFont(bold if weight else regular, sz)
        c.setFillGray(gray)
        draw = c.drawCentredString if center else c.drawString
        draw((x+xx)*mm, (y+yy)*mm, content)

    c.saveState()
    c.setStrokeGray(.22)
    c.setLineWidth(.8 if large else .72)
    c.setDash(4, 3)
    c.rect(x*mm, y*mm, w*mm, h*mm, stroke=1, fill=0)
    c.restoreState()
    left, top, caption, line_y = (7, 74, 61, 23) if large else (5, 55, 46, 16)
    number_x = 43 if large else 34
    text(left, top, "ZLECENIE WEW." if row.internal else "ZLECENIE WM", 9 if large else 7.4, weight=True, gray=.3)
    number, sz = _line_fit(row.internal or row.order_id, 16 if large else 11, (w-number_x-6)*mm, bold)
    text(number_x, top-.35, number, sz, weight=True)
    text(left, caption, "PÓŁPRODUKT", 8 if large else 7.2, weight=True, gray=.3)

    width = 134 if large else 57
    lines, size = _description(row.name, bold, width, large)
    baseline = 51 if large else 38
    spacing = 6.5 if large else 4.9
    for i, line in enumerate(lines):
        text(left, baseline - i*spacing, line, size, weight=True)
    product_lines, product_size = _description(
        f"Do produktu: {row.product_caption}", regular, width, large, product=True
    )
    product_y = baseline - (len(lines)-1)*spacing - (5.4 if large else 4.2)
    product_spacing = 4.6 if large else 3.5
    for i, line in enumerate(product_lines):
        text(left, product_y - i*product_spacing, line, product_size, gray=.14)
    part_code = f"{row.code}  •  {row.part_text}" if row.part is not None else row.code
    part_code, sz = _line_fit(part_code, 9.5 if large else 7.5, width*mm, regular)
    text(left, product_y - len(product_lines)*product_spacing, part_code, sz, gray=.22)

    qr_x, qr_y, qr_size = (149, 24, 39) if large else (64, 24, 26)
    payload = _work_order_qr_payload({"id": row.order_id}, part_number=row.part)
    mark = QrCodeWidget(payload, barBorder=4)
    bx0, by0, bx1, by1 = mark.getBounds()
    dim = qr_size*mm
    drawing = Drawing(dim, dim, transform=[dim/(bx1-bx0),0,0,dim/(by1-by0),0,0])
    drawing.add(mark)
    renderPDF.draw(drawing, c, (x+qr_x)*mm, (y+qr_y)*mm)
    printed_id = f"WM {row.order_id}" + (f" · {row.revision}" if row.revision else "")
    printed_id, sz = _line_fit(printed_id, 9 if large else 7.4, (qr_size+5)*mm, bold)
    text(qr_x+qr_size/2, qr_y-3, printed_id, sz, weight=True, gray=.1, center=True)

    c.setStrokeGray(.65)
    c.setLineWidth(.45)
    c.line((x+left)*mm, (y+line_y)*mm, (x+(143 if large else w-left))*mm, (y+line_y)*mm)
    qx = 73 if large else 51
    text(left, line_y-6, "DATA WYSYŁKI", 8 if large else 7, weight=True, gray=.3)
    text(qx, line_y-6, "ILOŚĆ W PLANIE", 8 if large else 7, weight=True, gray=.3)
    deadline, sz = _line_fit(_shipping_date(row.deadline), 13 if large else 10, (qx-left-4)*mm, bold)
    text(left, 7 if large else 4.1, deadline, sz, weight=True)
    qty = f"{row.qty:g}".replace(".", ",") + " szt."
    text(qx, 7 if large else 4.1, qty, 13 if large else 10, weight=True)


def prepare_semi_labels_pdf(rows, layout, *, output_dir=None):
    """Write A4 portrait with either eight labels (2×4) or three larger ones."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from gui_planista import _work_order_output_path

    if not rows or len(rows) > MAX_LABELS:
        raise ValueError("Wybierz prawidłową liczbę etykiet.")
    cols, lines, w, h, gap_x, gap_y = LAYOUTS[layout]
    per_page = cols * lines
    regular, bold = _fonts()
    folder = Path(output_dir) if output_dir is not None else (
        _work_order_output_path({"id": rows[0].order_id}).parent / "etykiety"
    )
    folder.mkdir(parents=True, exist_ok=True)
    suffix = "2x4" if cols == 2 else "3"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output = folder / f"etykiety_polproduktow_{stamp}_A4_{suffix}.pdf"
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".pdf.tmp", delete=False) as handle:
        temp = Path(handle.name)
    try:
        c = canvas.Canvas(str(temp), pagesize=A4)
        c.setTitle("Warsztat Menager - etykiety półproduktów A4")
        c.setViewerPreference("PrintScaling", "None")
        for index, row in enumerate(rows):
            j = index % per_page
            if index and not j:
                c.showPage()
            x = 8 + (j % cols)*(w+gap_x)
            y = 286-h-(j//cols)*(h+gap_y)
            _render_label(c, row, x, y, w, h, cols == 1, regular, bold)
        c.save()
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return output
