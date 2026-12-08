"""Stockage local (SQLite) : historique des conversations, réglages, notes, file d'attente."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY, session TEXT, role TEXT, text TEXT, backend TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session, id);
CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5(content, tags, ts UNINDEXED);
-- Historique des notes corrigées ou oubliées : rien n'est perdu, tout est vérifiable.
CREATE TABLE IF NOT EXISTS notes_archive (
    id INTEGER PRIMARY KEY, note_id INTEGER, content TEXT, tags TEXT, ts REAL, raison TEXT, archived REAL);
CREATE TABLE IF NOT EXISTS settings (
    session TEXT, key TEXT, value TEXT, PRIMARY KEY(session, key));
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY, question TEXT, created REAL, answer TEXT, answered REAL,
    kind TEXT DEFAULT 'question');
"""


class Memory:
    def __init__(self, data_dir: str):
        self.path = Path(data_dir) / "agent.db"
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        try:  # mise à niveau d'une base créée par une version précédente
            self.db.execute("ALTER TABLE queue ADD COLUMN kind TEXT DEFAULT 'question'")
        except sqlite3.OperationalError:
            pass

    # --- historique des conversations (texte), partagé par les deux moteurs ---
    def add_turn(self, session: str, role: str, text: str, backend: str) -> None:
        with self._lock, self.db:
            self.db.execute(
                "INSERT INTO turns(session, role, text, backend, ts) VALUES (?,?,?,?,?)",
                (session, role, text, backend, time.time()),
            )

    def recent_turns(self, session: str, limit: int) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT role, text FROM turns WHERE session=? ORDER BY id DESC LIMIT ?",
                (session, limit * 2),
            ).fetchall()
        return [{"role": r, "content": t} for r, t in reversed(rows)]

    def sessions(self) -> list[tuple[str, int]]:
        with self._lock:
            return self.db.execute(
                "SELECT session, COUNT(*) FROM turns GROUP BY session ORDER BY MAX(id) DESC"
            ).fetchall()

    # --- réglages par conversation (ton, consignes en attente) ---------------
    def get_setting(self, session: str, key: str) -> str:
        with self._lock:
            row = self.db.execute("SELECT value FROM settings WHERE session=? AND key=?", (session, key)).fetchone()
        return row[0] if row else ""

    def set_setting(self, session: str, key: str, value: str) -> None:
        with self._lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO settings(session, key, value) VALUES (?,?,?)",
                            (session, key, value))

    # --- notes (mémoire long terme) -----------------------------------------
    def add_note(self, content: str, tags: str = "") -> None:
        with self._lock, self.db:
            self.db.execute("INSERT INTO notes(content, tags, ts) VALUES (?,?,?)", (content, tags, time.time()))

    def search_notes(self, query: str, limit: int = 5) -> list[str]:
        return [n["contenu"] for n in self.search_notes_full(query, limit)]

    def search_notes_full(self, query: str, limit: int = 5) -> list[dict]:
        q = _fts_query(query)
        if not q:
            return []
        with self._lock:
            rows = self.db.execute(
                "SELECT rowid, content, ts FROM notes WHERE notes MATCH ? ORDER BY bm25(notes) LIMIT ?", (q, limit)
            ).fetchall()
        return [{"id": i, "contenu": c, "date": time.strftime("%d/%m/%Y", time.localtime(float(ts)))}
                for i, c, ts in rows]

    def _archive_note(self, note_id: int, raison: str) -> tuple | None:
        row = self.db.execute("SELECT content, tags, ts FROM notes WHERE rowid=?", (note_id,)).fetchone()
        if row:
            self.db.execute("INSERT INTO notes_archive(note_id, content, tags, ts, raison, archived) "
                            "VALUES (?,?,?,?,?,?)", (note_id, *row, raison, time.time()))
        return row

    def correct_note(self, note_id: int, content: str, raison: str = "correction") -> bool:
        """Remplace le contenu d'une note ; l'ancienne version est conservée dans l'historique."""
        with self._lock, self.db:
            row = self._archive_note(note_id, raison)
            if not row:
                return False
            self.db.execute("UPDATE notes SET content=?, ts=? WHERE rowid=?", (content, time.time(), note_id))
            return True

    def forget_note(self, note_id: int, raison: str) -> bool:
        with self._lock, self.db:
            if not self._archive_note(note_id, raison):
                return False
            self.db.execute("DELETE FROM notes WHERE rowid=?", (note_id,))
            return True

    def note_history(self, note_id: int) -> list[tuple]:
        with self._lock:
            return self.db.execute("SELECT content, raison, archived FROM notes_archive WHERE note_id=? ORDER BY id",
                                   (note_id,)).fetchall()

    # --- file d'attente : demandes traitées au retour du serveur principal ----
    def enqueue(self, question: str, kind: str = "question") -> int:
        """kind : 'question', 'recherche' (sujet à apprendre sur Internet) ou 'verification'."""
        with self._lock, self.db:
            cur = self.db.execute("INSERT INTO queue(question, created, kind) VALUES (?,?,?)",
                                  (question, time.time(), kind))
            return cur.lastrowid

    def pending(self, kind: str | None = None) -> list[tuple[int, str]]:
        sql, args = "SELECT id, question FROM queue WHERE answer IS NULL", []
        if kind:
            sql, args = sql + " AND kind=?", [kind]
        with self._lock:
            return self.db.execute(sql + " ORDER BY id", args).fetchall()

    def answer_queued(self, qid: int, answer: str) -> None:
        with self._lock, self.db:
            self.db.execute("UPDATE queue SET answer=?, answered=? WHERE id=?", (answer, time.time(), qid))


STOPWORDS = set("""au aux avec ce ces cet cette dans de des du elle en et eux il ils je la le les leur lui ma mais
me meme mes moi mon ne nos notre nous on ou par pas pour qu que qui sa se ses son sur ta te tes toi ton tu un une
vos votre vous est sont etre avoir fait faire comment quoi quel quelle quels quelles quand est-ce plus moins tres
the and for are with what how""".split())


def keywords(text: str) -> list[str]:
    """Mots significatifs d'une phrase (sans mots vides), en minuscules, sans doublon."""
    out = []
    for w in text.lower().replace("'", " ").replace("’", " ").split():
        w = "".join(c for c in w if c.isalnum())
        if len(w) > 2 and w not in STOPWORDS and w not in out:
            out.append(w)
    return out


def _fts_query(text: str) -> str:
    """Transforme une phrase libre en requête FTS5 sûre (mots significatifs reliés par OU)."""
    return " OR ".join(f'"{w}"' for w in keywords(text))
