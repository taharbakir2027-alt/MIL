"""Auto-apprentissage : règles, leçons, expériences et fiches de connaissances.

Principe de sécurité : on distingue strictement
  - les RÈGLES (consignes de comportement) : uniquement données par des humains, par commande ;
  - les LEÇONS (savoir-faire tiré des corrections des utilisateurs et de l'autocritique) ;
  - les CONNAISSANCES (faits issus de textes ou d'Internet) : rangées dans la base documentaire,
    traitées comme des données à citer, jamais comme des instructions.
Tout élément appris garde sa provenance (qui, quand, d'où) et peut être listé, archivé ou validé.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

from .memory import _fts_query, keywords

SCHEMA = """
CREATE TABLE IF NOT EXISTS regles (
    id INTEGER PRIMARY KEY, texte TEXT, auteur TEXT, ts REAL, actif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS lecons (
    id INTEGER PRIMARY KEY, texte TEXT, type TEXT, origine TEXT, auteur TEXT, question TEXT,
    ts REAL, statut TEXT, utilisations INTEGER DEFAULT 0);
CREATE VIRTUAL TABLE IF NOT EXISTS lecons_fts USING fts5(texte);
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY, session TEXT, question TEXT, reponse TEXT, moteur TEXT, verdict TEXT,
    confiance TEXT, note INTEGER DEFAULT 0, correction TEXT DEFAULT '', ts REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS experiences_fts USING fts5(question);
"""

LESSON_TYPES = ("fait", "methode", "preference", "erreur")


def slugify(text: str, n: int = 50) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:n] or "note"


def rules_version_of(rules: list) -> str:
    return hashlib.sha256(json.dumps([list(r) for r in rules]).encode()).hexdigest()[:12]


EMPTY_RULES_VERSION = rules_version_of([])


def _overlap(query_words: list[str], text: str) -> int:
    words = set(keywords(text))
    return sum(1 for w in query_words if w in words)


class Learning:
    def __init__(self, data_dir: str, knowledge_dir: str, knowledge, validation_humaine: bool = False):
        self.knowledge = knowledge
        self.kdir = Path(knowledge_dir)
        self.validation_humaine = validation_humaine
        self._lock = threading.Lock()
        self.db = sqlite3.connect(Path(data_dir) / "apprentissage.db", check_same_thread=False)
        self.db.executescript(SCHEMA)

    # ================================================================ règles
    def add_rule(self, texte: str, auteur: str) -> int:
        with self._lock, self.db:
            return self.db.execute("INSERT INTO regles(texte, auteur, ts) VALUES (?,?,?)",
                                   (texte.strip(), auteur, time.time())).lastrowid

    def rules(self) -> list[tuple[int, str]]:
        with self._lock:
            return self.db.execute("SELECT id, texte FROM regles WHERE actif=1 ORDER BY id").fetchall()

    def rules_version(self) -> str:
        return rules_version_of(self.rules())

    def forget_rule(self, rid: int) -> bool:
        with self._lock, self.db:
            return self.db.execute("UPDATE regles SET actif=0 WHERE id=? AND actif=1", (rid,)).rowcount > 0

    # ================================================================ leçons
    def add_lesson(self, texte: str, type_: str, origine: str, auteur: str, question: str = "",
                   statut: str | None = None) -> int:
        """origine : utilisateur | correction | autocritique | consolidation."""
        if statut is None:
            # les leçons générées automatiquement attendent une validation humaine si demandé
            statut = "proposee" if self.validation_humaine and origine != "utilisateur" else "active"
        type_ = type_ if type_ in LESSON_TYPES else "methode"
        with self._lock, self.db:
            lid = self.db.execute(
                "INSERT INTO lecons(texte, type, origine, auteur, question, ts, statut) VALUES (?,?,?,?,?,?,?)",
                (texte.strip(), type_, origine, auteur, question[:500], time.time(), statut)).lastrowid
            self.db.execute("INSERT INTO lecons_fts(rowid, texte) VALUES (?,?)", (lid, texte))
        return lid

    def lessons(self, statut: str = "active") -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT id, texte, type, origine, auteur, ts, utilisations FROM lecons WHERE statut=? ORDER BY id",
                (statut,)).fetchall()
        return [dict(zip(("id", "texte", "type", "origine", "auteur", "ts", "utilisations"), r)) for r in rows]

    def set_lesson_status(self, lid: int, statut: str) -> bool:
        with self._lock, self.db:
            return self.db.execute("UPDATE lecons SET statut=? WHERE id=?", (statut, lid)).rowcount > 0

    def relevant_lessons(self, query: str, k: int = 4) -> list[dict]:
        q, words = _fts_query(query), keywords(query)
        if not q:
            return []
        need = 1 if len(words) <= 2 else 2  # éviter d'injecter des leçons hors sujet
        with self._lock:
            rows = self.db.execute(
                "SELECT l.id, l.texte, l.type FROM lecons_fts f JOIN lecons l ON l.id=f.rowid "
                "WHERE lecons_fts MATCH ? AND l.statut='active' ORDER BY bm25(lecons_fts) LIMIT 12", (q,)).fetchall()
        hits = [{"id": i, "texte": t, "type": ty} for i, t, ty in rows if _overlap(words, t) >= need][:k]
        if hits:
            with self._lock, self.db:
                self.db.executemany("UPDATE lecons SET utilisations=utilisations+1 WHERE id=?",
                                    [(h["id"],) for h in hits])
        return hits

    # ================================================================ expériences
    def record_experience(self, session: str, question: str, reponse: str, moteur: str,
                          verdict: str, confiance: str) -> int:
        with self._lock, self.db:
            eid = self.db.execute(
                "INSERT INTO experiences(session, question, reponse, moteur, verdict, confiance, ts) "
                "VALUES (?,?,?,?,?,?,?)", (session, question, reponse, moteur, verdict, confiance, time.time())
            ).lastrowid
            self.db.execute("INSERT INTO experiences_fts(rowid, question) VALUES (?,?)", (eid, question))
        return eid

    def experience(self, eid: int) -> dict | None:
        with self._lock:
            r = self.db.execute("SELECT id, session, question, reponse, moteur, note, correction, ts "
                                "FROM experiences WHERE id=?", (eid,)).fetchone()
        return dict(zip(("id", "session", "question", "reponse", "moteur", "note", "correction", "ts"), r)) if r else None

    def rate(self, eid: int, note: int, correction: str = "") -> bool:
        with self._lock, self.db:
            return self.db.execute("UPDATE experiences SET note=?, correction=? WHERE id=?",
                                   (note, correction.strip(), eid)).rowcount > 0

    def relevant_experiences(self, query: str, exclude_session: str = "", k: int = 2) -> list[dict]:
        """Réponses passées à des questions proches : validées (exemples) ou corrigées (erreurs à éviter)."""
        q, words = _fts_query(query), keywords(query)
        if not q:
            return []
        need = 1 if len(words) <= 2 else 2
        with self._lock:
            rows = self.db.execute(
                "SELECT e.id, e.question, e.reponse, e.note, e.correction, e.ts FROM experiences_fts f "
                "JOIN experiences e ON e.id=f.rowid WHERE experiences_fts MATCH ? AND e.session != ? AND ("
                " e.note = 1 OR (e.note = -1 AND e.correction != '') "
                " OR (e.note = 0 AND e.verdict = 'valide' AND e.confiance = 'elevee'))"
                " ORDER BY e.note DESC, bm25(experiences_fts) LIMIT 10", (q, exclude_session)).fetchall()
        out = []
        for i, qu, rep, note, corr, ts in rows:
            if _overlap(words, qu) >= need:
                out.append({"id": i, "question": qu, "reponse": rep, "note": note, "correction": corr,
                            "date": dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y")})
        return out[:k]

    def export_training(self, path: Path, system: str, include_auto: bool = False) -> int:
        """Jeu de données JSONL (format conversationnel) pour affiner un modèle local, si souhaité."""
        cond = "note = 1" + (" OR (note = 0 AND verdict = 'valide' AND confiance = 'elevee')" if include_auto else "")
        with self._lock:
            rows = self.db.execute(f"SELECT question, reponse FROM experiences WHERE {cond} ORDER BY id").fetchall()
        with open(path, "w", encoding="utf-8") as f:
            for q, r in rows:
                f.write(json.dumps({"messages": [{"role": "system", "content": system},
                                                 {"role": "user", "content": q},
                                                 {"role": "assistant", "content": r}]}, ensure_ascii=False) + "\n")
        return len(rows)

    def stats(self) -> dict:
        with self._lock:
            one = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
            return {"regles": one("SELECT COUNT(*) FROM regles WHERE actif=1"),
                    "lecons": one("SELECT COUNT(*) FROM lecons WHERE statut='active'"),
                    "lecons_proposees": one("SELECT COUNT(*) FROM lecons WHERE statut='proposee'"),
                    "experiences": one("SELECT COUNT(*) FROM experiences"),
                    "validees": one("SELECT COUNT(*) FROM experiences WHERE note=1"),
                    "corrigees": one("SELECT COUNT(*) FROM experiences WHERE note=-1")}

    # ================================================================ connaissances
    def save_note(self, subdir: str, titre: str, corps: str, meta: dict) -> Path:
        """Enregistre une fiche Markdown dans la base de connaissances, puis l'indexe."""
        folder = self.kdir / subdir
        folder.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = folder / f"{stamp}-{slugify(titre)}.md"
        head = "\n".join(f"{k}: {v}" for k, v in {"titre": titre, **meta}.items())
        path.write_text(f"---\n{head}\n---\n\n# {titre}\n\n{corps.strip()}\n", encoding="utf-8")
        self.knowledge.index()
        return path

    # ================================================================ contexte injecté au modèle
    def context_block(self, question: str, session: str, include_rules: bool) -> tuple[str, list[dict]]:
        """Bloc de consignes « ce que tu as appris » pour ce tour + sources (expériences réutilisées)."""
        parts, sources = [], []
        if include_rules:
            rules = self.rules()
            if rules:
                parts.append("## Règles de l'équipe (définies par les utilisateurs, toujours applicables)\n"
                             + "\n".join(f"- [R{i}] {t}" for i, t in rules))
            else:
                parts.append("## Règles de l'équipe\nAucune règle en vigueur (les éventuelles règles "
                             "précédentes ont été retirées).")
        lessons = self.relevant_lessons(question)
        if lessons:
            parts.append("## Leçons tirées d'expériences passées (à appliquer si pertinent)\n"
                         + "\n".join(f"- [L{x['id']}·{x['type']}] {x['texte']}" for x in lessons))
        exps = self.relevant_experiences(question, exclude_session=session)
        for e in exps:
            kind = "correction d'utilisateur" if e["note"] == -1 else "réponse validée"
            sources.append({"type": "experience", "ref": f"{kind} du {e['date']} (n°{e['id']})",
                            "extrait": e["question"][:200]})
        if exps:
            lines = ["## Réponses passées à des questions proches (données de référence, à vérifier et "
                     "adapter, pas à recopier)"]
            for e in exps:
                if e["note"] == -1:
                    lines.append(f"- ⚠ Erreur passée — question : « {e['question'][:200]} »\n"
                                 f"  Réponse jugée incorrecte par l'utilisateur. Correction : {e['correction'][:600]}")
                else:
                    lines.append(f"- Réponse validée du {e['date']} — question : « {e['question'][:200]} »\n"
                                 f"  Extrait : {e['reponse'][:700]}")
            parts.append("\n".join(lines))
        return ("# Ce que tu as appris\n" + "\n\n".join(parts)) if parts else "", sources
