"""Pièces jointes : documents de tous types et photos.

Le texte est extrait localement (PDF, Word, Excel, PowerPoint, HTML, code…). Les images (photos, PDF
scannés) sont lues directement par un modèle multimodal, ou décrites par le modèle de vision du moteur.
"""
from __future__ import annotations

import base64
import csv
import html.parser
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp"}
CONVERTIBLE_IMAGES = {".bmp", ".tif", ".tiff", ".heic"}  # converties en PNG si Pillow sait les lire
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".toml", ".ini", ".log", ".rst",
            ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".cs", ".php",
            ".rb", ".swift", ".sql", ".sh", ".ps1", ".css", ".scss", ".vue", ".svelte", ".svg", ".tex"}
MAX_IMAGE_EDGE = 2048          # au-delà, l'image est réduite (gain de mémoire, lisibilité conservée)
MAX_TEXT_CHARS = 400_000       # au-delà, le texte est tronqué (et c'est signalé)
MAX_FILE_BYTES = 30 * 1024 * 1024


@dataclass
class Attachment:
    name: str
    kind: str                  # "image" | "pdf" | "texte"
    media_type: str
    data: bytes                # contenu (images redimensionnées si nécessaire)
    text: str = ""             # texte extrait (PDF, bureautique, texte)
    truncated: bool = False
    path: Path | None = None   # copie dans l'espace de travail (accessible aux outils)
    notes: list[str] = field(default_factory=list)

    @property
    def b64(self) -> str:
        return base64.standard_b64encode(self.data).decode()

    def source(self) -> dict:
        extrait = self.text[:800] if self.text else f"({self.kind} « {self.name} »)"
        return {"type": "piece_jointe", "ref": self.name, "extrait": extrait}


# ------------------------------------------------------------------------------- chargement
def load(path: Path, name: str | None = None) -> Attachment:
    path = Path(path)
    name = name or path.name
    raw = path.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"{name} : fichier trop volumineux ({len(raw) // 1_000_000} Mo, maximum 30 Mo)")
    ext = Path(name).suffix.lower()
    if ext in IMAGE_TYPES or ext in CONVERTIBLE_IMAGES:
        att = _load_image(name, raw, ext)
    elif ext == ".pdf":
        att = Attachment(name, "pdf", "application/pdf", raw, text=pdf_text(raw))
    else:
        text = extract_text(name, raw)
        if text is None:
            raise ValueError(f"{name} : format non pris en charge")
        att = Attachment(name, "texte", "text/plain", b"", text=text)
    if len(att.text) > MAX_TEXT_CHARS:
        att.text, att.truncated = att.text[:MAX_TEXT_CHARS], True
        att.notes.append(f"{name} : texte tronqué à {MAX_TEXT_CHARS:,} caractères".replace(",", " "))
    att.path = path
    return att


def _load_image(name: str, raw: bytes, ext: str) -> Attachment:
    try:
        from PIL import Image
    except ImportError:
        if ext in IMAGE_TYPES:
            return Attachment(name, "image", IMAGE_TYPES[ext], raw)
        raise ValueError(f"{name} : installez Pillow pour ce format d'image")
    img = Image.open(io.BytesIO(raw))
    img.load()
    notes = []
    w, h = img.size
    if max(w, h) > MAX_IMAGE_EDGE or ext not in IMAGE_TYPES or ext == ".gif":
        if max(w, h) > MAX_IMAGE_EDGE:
            img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
            notes.append(f"{name} : image réduite de {w}×{h} à {img.size[0]}×{img.size[1]} pixels")
        buf = io.BytesIO()
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGBA")
        img.save(buf, "PNG")
        return Attachment(name, "image", "image/png", buf.getvalue(), notes=notes)
    return Attachment(name, "image", IMAGE_TYPES[ext], raw, notes=notes)


# ------------------------------------------------------------------------------- extraction de texte
class _HTMLText(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        self._skip += tag in ("script", "style")

    def handle_endtag(self, tag):
        self._skip -= tag in ("script", "style") and self._skip > 0
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(raw)).pages
        return "\n\n".join(f"[Page {i}]\n{p.extract_text() or ''}" for i, p in enumerate(pages, 1))
    except Exception:
        return ""


def extract_text(name: str, raw: bytes) -> str | None:
    """Texte d'un document. None si le format n'est pas pris en charge."""
    ext = Path(name).suffix.lower()
    if ext in (".html", ".htm"):
        p = _HTMLText()
        p.feed(raw.decode("utf-8", errors="replace"))
        return "".join(p.parts)
    if ext in TEXT_EXT:
        return raw.decode("utf-8", errors="replace")
    if ext == ".pdf":
        return pdf_text(raw)
    if ext == ".docx":
        import docx  # python-docx
        d = docx.Document(io.BytesIO(raw))
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for t, table in enumerate(d.tables, 1):
            parts.append(f"\n[Tableau {t}]")
            parts += [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
        return "\n".join(parts)
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"\n## Feuille « {ws.title} »")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 5000:
                    parts.append("[… lignes suivantes non incluses]")
                    break
                if any(v is not None for v in row):
                    parts.append(" | ".join("" if v is None else str(v) for v in row))
        return "\n".join(parts)
    if ext == ".pptx":
        from pptx import Presentation
        prs = Presentation(io.BytesIO(raw))
        parts = []
        for i, slide in enumerate(prs.slides, 1):
            parts.append(f"\n## Diapositive {i}")
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    parts.append(shape.text_frame.text)
                if getattr(shape, "has_table", False) and shape.has_table:
                    parts += [" | ".join(c.text for c in r.cells) for r in shape.table.rows]
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
                parts.append(f"[Notes] {slide.notes_slide.notes_text_frame.text}")
        return "\n".join(parts)
    if ext == ".ipynb":
        nb = json.loads(raw)
        return "\n\n".join("".join(c.get("source", [])) for c in nb.get("cells", []))
    if ext == ".tsv":
        return "\n".join(" | ".join(r) for r in csv.reader(io.StringIO(raw.decode()), delimiter="\t"))
    return None


def pdf_page_images(raw: bytes, max_pages: int = 8) -> list[str]:
    """Rend les premières pages d'un PDF en images PNG (base64), pour les PDF scannés hors ligne."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    out = []
    pdf = pdfium.PdfDocument(raw)
    for i in range(min(len(pdf), max_pages)):
        img = pdf[i].render(scale=1.6).to_pil()
        buf = io.BytesIO()
        img.save(buf, "PNG")
        out.append(base64.standard_b64encode(buf.getvalue()).decode())
    return out


def is_scanned(att: Attachment) -> bool:
    if att.kind != "pdf":
        return False
    pages = max(att.text.count("[Page "), 1)
    content = len("".join(att.text.split())) - pages * len("[Page1]")  # caractères utiles, hors marqueurs
    return content / pages < 25  # quasiment aucun texte extractible : document numérisé (image)


def describe_list(atts: list[Attachment]) -> str:
    return ", ".join(a.name for a in atts)
