"""Create PDF, Word, Excel and CSV files from the assistant's content."""
import io
import os
import re

import pandas as pd
from docx import Document
from fpdf import FPDF

from core import dashboard as dash
from core import security

WINDOWS = "C:/Windows/Fonts/"
LINUX = "/usr/share/fonts/truetype/"
MAIN_FONTS = [(WINDOWS + "arial.ttf", WINDOWS + "arialbd.ttf"),
              (LINUX + "dejavu/DejaVuSans.ttf", LINUX + "dejavu/DejaVuSans-Bold.ttf")]
EXTRA_FONTS = [WINDOWS + "Nirmala.ttf", WINDOWS + "Nirmala.ttc"] + [
    LINUX + f"noto/NotoSans{s}-Regular.ttf"
    for s in ("Devanagari", "Kannada", "Tamil", "Telugu", "Malayalam", "Bengali", "Gujarati", "Arabic")]


def new_pdf():
    pdf = FPDF()
    for regular, bold in MAIN_FONTS:
        if os.path.exists(regular):
            pdf.add_font("main", "", regular)
            pdf.add_font("main", "B", bold)
            break
    else:
        raise RuntimeError("No suitable font found for PDF.")
    extras = []
    for number, path in enumerate(EXTRA_FONTS):
        if os.path.exists(path):
            try:
                pdf.add_font(f"extra{number}", "", path)
                extras.append(f"extra{number}")
            except Exception:
                pass
    if extras:
        pdf.set_fallback_fonts(extras, exact_match=False)
    pdf.set_text_shaping(True)  # needed for Indian and Arabic scripts
    pdf.add_page()
    return pdf


def clean(text):
    return "".join(c for c in str(text) if ord(c) < 0x10000)  # PDF fonts have no emoji


def line(pdf, text, size=11, bold=False, gap=6):
    pdf.set_font("main", "B" if bold else "", size)
    pdf.multi_cell(0, gap, clean(text), new_x="LMARGIN", new_y="NEXT", wrapmode="WORD")


def table(pdf, rows):
    width = max(len(r) for r in rows)
    rows = [[clean(c) for c in r] + [""] * (width - len(r)) for r in rows]
    pdf.set_font("main", "", 9 if width <= 6 else 7)
    with pdf.table() as grid:
        for values in rows:
            grid.row(values)
    pdf.ln(3)


def markdown_to_pdf(content):
    pdf, rows, code = new_pdf(), [], False
    for raw in content.replace("\t", "    ").split("\n") + [""]:
        text = raw.strip()
        if text.startswith("```"):
            code = not code
            continue
        if not code and text.startswith("|"):
            cells = [c.strip().replace("**", "") for c in text.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append(cells)
            continue
        if rows:
            table(pdf, rows)
            rows = []
        if code:
            line(pdf, raw or " ", 9, gap=5)
        elif not text:
            pdf.ln(3)
        elif text.startswith("#"):
            level = len(text) - len(text.lstrip("#"))
            line(pdf, text.lstrip("# ").replace("**", ""), max(18 - 2 * level, 12), True, 8)
        else:
            text = re.sub(r"^[-*] ", "• ", text).replace("**", "").replace("`", "")
            line(pdf, text)
    return bytes(pdf.output())


def dashboard_to_pdf(df, spec):
    pdf = new_pdf()
    df = dash.apply_where(df, spec)
    line(pdf, spec["title"], 18, True, 10)
    if spec["kpis"]:
        table(pdf, [[k["label"] for k in spec["kpis"][:4]],
                    [dash.kpi_value(df, k) for k in spec["kpis"][:4]]])
    for chart in spec["charts"]:
        x, y = chart["x"], chart.get("y")
        if chart["type"] not in ("bar", "pie", "line", "area"):
            continue
        keys = df[x]
        if pd.api.types.is_datetime64_any_dtype(keys):
            keys = keys.dt.strftime("%Y-%m")
        groups = df.groupby(keys, observed=True)
        values = groups.size() if chart["agg"] == "count" or not y else groups[y].agg(chart["agg"])
        if chart["type"] in ("bar", "pie"):
            values = values.sort_values(ascending=False)
        values = values.head(12)
        if values.empty:
            continue
        if pdf.get_y() + 12 + 7 * len(values) > 280:
            pdf.add_page()
        line(pdf, chart["title"], 12, True, 8)
        biggest = max(values.abs().max(), 1e-9)
        pdf.set_fill_color(74, 58, 167)
        pdf.set_font("main", "", 9)
        for label, value in values.items():
            top = pdf.get_y()
            pdf.cell(40, 6, clean(label)[:24])
            pdf.rect(52, top + 1, 110 * abs(value) / biggest, 4, style="F")
            pdf.set_x(165)
            pdf.cell(30, 6, f"{value:,.0f}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
    return bytes(pdf.output())


def to_docx(content):
    doc = Document()
    for raw in content.split("\n"):
        text = raw.strip().replace("**", "")
        if text.startswith("#"):
            doc.add_heading(text.lstrip("# "), min(len(text) - len(text.lstrip("#")), 4))
        elif text.startswith(("- ", "* ")):
            doc.add_paragraph(text[2:], style="List Bullet")
        elif text and not re.fullmatch(r"[|:\- ]+", text):
            doc.add_paragraph(text)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def make(kind, content, frame=None):
    """Return the bytes of a file. frame, if given, is the full data to export."""
    if kind == "pdf":
        if frame is not None:
            content = "| " + " | ".join(map(str, frame.columns)) + " |\n" + "\n".join(
                "| " + " | ".join(map(str, row)) + " |" for row in frame.head(1000).fillna("").values)
        return markdown_to_pdf(content)
    if kind == "docx":
        return to_docx(frame.to_csv(index=False) if frame is not None else content)
    if kind in ("csv", "xlsx"):
        if frame is None:
            text = re.sub(r"^```(?:csv)?\s*|\s*```$", "", content.strip())
            frame = pd.read_csv(io.StringIO(text))
        frame = security.safe_cells(frame)
        if kind == "csv":
            return frame.to_csv(index=False).encode("utf-8-sig")
        out = io.BytesIO()
        frame.to_excel(out, index=False)
        return out.getvalue()
    return content.encode("utf-8")
