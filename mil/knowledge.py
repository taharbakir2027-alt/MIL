"""Base de connaissances 100 % locale : indexation plein texte (SQLite FTS5) de vos documents.

Fonctionne sans Internet ni GPU. Formats : texte, Markdown, CSV, JSON, HTML, PDF, Word, Excel, PowerPoint.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .attachments import extract_text
from .memory import _fts_query

INDEXED_EXT = {".txt", ".md", ".csv", ".json", ".py", ".html", ".htm", ".xml", ".yaml", ".yml", ".toml", ".rst",
               ".pdf", ".docx", ".xlsx", ".pptx", ".tsv", ".log"}
CHUNK = 1200
OVERLAP = 200


def _read(path: Path) -> str:
    try:
        return extract_text(path.name, path.read_bytes()) or ""
    except Exception:  # fichier corrompu ou protégé : ignoré plutôt que bloquer l'indexation
        return ""


def _chunks(text: str):
    text = text.strip()
    i = 0
    while i < len(text):
        yield text[i : i + CHUNK]
        i += CHUNK - OVERLAP


class KnowledgeBase:
    def __init__(self, data_dir: str, knowledge_dir: str):
        self.root = Path(knowledge_dir)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(Path(data_dir) / "connaissances.db", check_same_thread=False)
        self.db.executescript(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(path UNINDEXED, text);"
            "CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL);"
        )

    def index(self) -> tuple[int, int]:
        """Indexe les fichiers nouveaux ou modifiés. Retourne (fichiers indexés, fichiers supprimés)."""
        seen, updated = set(), 0
        with self._lock, self.db:
            known = dict(self.db.execute("SELECT path, mtime FROM files"))
            for f in self.root.rglob("*"):
                if not f.is_file() or f.suffix.lower() not in INDEXED_EXT or "_archives" in f.relative_to(self.root).parts:
                    continue
                rel = str(f.relative_to(self.root))
                seen.add(rel)
                mtime = f.stat().st_mtime
                if known.get(rel) == mtime:
                    continue
                self.db.execute("DELETE FROM chunks WHERE path=?", (rel,))
                self.db.executemany(
                    "INSERT INTO chunks(path, text) VALUES (?,?)", [(rel, c) for c in _chunks(_read(f))]
                )
                self.db.execute("INSERT OR REPLACE INTO files(path, mtime) VALUES (?,?)", (rel, mtime))
                updated += 1
            removed = [p for p in known if p not in seen]
            for p in removed:
                self.db.execute("DELETE FROM chunks WHERE path=?", (p,))
                self.db.execute("DELETE FROM files WHERE path=?", (p,))
        return updated, len(removed)

    def search(self, query: str, limit: int = 5) -> list[dict]:
        q = _fts_query(query)
        if not q:
            return []
        with self._lock:
            rows = self.db.execute(
                "SELECT path, text FROM chunks WHERE chunks MATCH ? ORDER BY bm25(chunks) LIMIT ?", (q, limit)
            ).fetchall()
        return [{"source": p, "extrait": t} for p, t in rows]
