"""Comptes, connexion en plusieurs étapes, sessions, clés d'API et journal de sécurité de MIL.

Principes :
- un seul administrateur (déclaré dans config.toml) ; lui seul crée les comptes ;
- tout mot de passe attribué par l'administrateur est temporaire : changement obligatoire à la 1re connexion ;
- mots de passe hachés avec scrypt (sel unique, coût OWASP N=2^17), recalculés si le coût était plus faible ;
- jetons de session, d'étape de connexion et clés d'API stockés uniquement sous forme d'empreinte SHA-256 ;
- verrouillage après 5 échecs, expiration des sessions (inactivité et durée maximale), journal des événements.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import string
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS utilisateurs (
    id INTEGER PRIMARY KEY, identifiant TEXT UNIQUE COLLATE NOCASE, nom TEXT, role TEXT,
    empreinte BLOB, sel BLOB, cout INTEGER DEFAULT 17, cree REAL, actif INTEGER DEFAULT 1,
    echecs INTEGER DEFAULT 0, bloque_jusqua REAL DEFAULT 0, doit_changer INTEGER DEFAULT 1, mdp_change REAL);
CREATE TABLE IF NOT EXISTS sessions (
    empreinte TEXT PRIMARY KEY, utilisateur INTEGER, cree REAL, vu REAL, expire REAL, ip TEXT);
CREATE TABLE IF NOT EXISTS attentes (
    empreinte TEXT PRIMARY KEY, utilisateur INTEGER, etape TEXT, expire REAL, tentatives INTEGER DEFAULT 0,
    envoye REAL DEFAULT 0, ip TEXT);
CREATE TABLE IF NOT EXISTS cles_api (
    id INTEGER PRIMARY KEY, nom TEXT, prefixe TEXT, empreinte TEXT UNIQUE, role TEXT, cree REAL,
    derniere_utilisation REAL, revoquee INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY, ts REAL, ip TEXT, acteur TEXT, evenement TEXT, detail TEXT);
"""
SCRYPT_N = 17
MAX_FAILURES, LOCK_S = 5, 15 * 60
PENDING_S, MAX_CODE_ATTEMPTS, RESEND_S = 10 * 60, 5, 60
MIN_INITIAL, MIN_PASSWORD = 10, 12
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
COMMON = {"motdepasse", "password", "azerty", "qwerty", "123456", "admin", "bienvenue", "soleil", "tunisie",
          "secret", "changeme", "welcome", "letmein", "mil", "milsolutions"}


def _scrypt(password: str, salt: bytes, n: int = SCRYPT_N) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** n, r=8, p=1, dklen=32, maxmem=256 * 1024 * 1024)


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_problems(pw: str, identifiant: str = "") -> list[str]:
    """Règles d'un mot de passe choisi par l'utilisateur. Liste vide = conforme."""
    problems = []
    if len(pw) < MIN_PASSWORD:
        problems.append(f"au moins {MIN_PASSWORD} caractères")
    classes = sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 3:
        problems.append("au moins 3 types de caractères parmi minuscules, majuscules, chiffres et symboles")
    low = pw.lower()
    alnum = re.sub(r"[^a-z0-9]", "", low)
    local = identifiant.split("@")[0].lower()
    joined = re.sub(r"[^a-z0-9]", "", local)
    parts = [p for p in re.split(r"[^a-z0-9]+", local) if len(p) >= 4] + ([joined] if len(joined) >= 3 else [])
    if any(p in alnum for p in parts):  # « t.bakir » : refuse tbakir, t.bakir, Bakir…
        problems.append("ne pas contenir votre identifiant")
    core = re.sub(r"[^a-z]", "", low)  # lettres seules : « Password2026! » -> « password »
    if core in COMMON or any(core.startswith(w) and len(core) - len(w) <= 3 for w in COMMON if len(w) >= 5):
        problems.append("ne pas reposer sur un mot de passe courant")
    if re.search(r"(.)\1{3,}", pw):
        problems.append("pas plus de 3 caractères identiques à la suite")
    return problems


def temporary_password() -> str:
    """Mot de passe temporaire robuste (16 caractères, 4 types)."""
    alphabet = string.ascii_letters + string.digits + "-_.!?"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(16))
        if not password_problems(pw) and re.search(r"[-_.!?]", pw):
            return pw


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return (local[:3] + "***@" + domain) if domain else "***"


class Accounts:
    def __init__(self, data_dir: str, administrateur: str = "", session_idle_s: int = 30 * 60,
                 session_max_s: int = 8 * 3600):
        self.admin_id = administrateur.strip().lower()
        self.idle_s, self.max_s = session_idle_s, session_max_s
        self._lock = threading.Lock()
        self.db = sqlite3.connect(Path(data_dir) / "comptes.db", check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._dummy_salt = secrets.token_bytes(16)

    # ------------------------------------------------------------------ journal de sécurité
    def log(self, ip: str, acteur: str, evenement: str, detail: str = "") -> None:
        with self._lock, self.db:
            self.db.execute("INSERT INTO journal(ts, ip, acteur, evenement, detail) VALUES (?,?,?,?,?)",
                            (time.time(), ip, acteur, evenement, detail[:300]))

    def journal(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT ts, ip, acteur, evenement, detail FROM journal ORDER BY id DESC LIMIT ?",
                                   (limit,)).fetchall()
        return [dict(zip(("ts", "ip", "acteur", "evenement", "detail"), r)) for r in rows]

    # ------------------------------------------------------------------ comptes
    def _insert(self, identifiant: str, nom: str, role: str, password: str) -> int:
        salt = secrets.token_bytes(16)
        try:
            with self._lock, self.db:
                return self.db.execute(
                    "INSERT INTO utilisateurs(identifiant, nom, role, empreinte, sel, cout, cree, doit_changer) "
                    "VALUES (?,?,?,?,?,?,?,1)",
                    (identifiant, nom.strip() or identifiant, role, _scrypt(password, salt), salt, SCRYPT_N, time.time()),
                ).lastrowid
        except sqlite3.IntegrityError:
            raise ValueError(f"le compte « {identifiant} » existe déjà")

    def bootstrap_admin(self, mot_de_passe_initial: str, nom: str = "Administrateur") -> int:
        """Crée le compte administrateur (une seule fois). Son mot de passe devra être changé à la 1re connexion."""
        if not self.admin_id or not EMAIL_RE.match(self.admin_id):
            raise ValueError("adresse de l'administrateur invalide ([securite] administrateur)")
        if self.has_admin():
            raise ValueError("l'administrateur existe déjà")
        if len(mot_de_passe_initial) < MIN_INITIAL:
            raise ValueError(f"mot de passe initial trop court ({MIN_INITIAL} caractères minimum)")
        return self._insert(self.admin_id, nom, "admin", mot_de_passe_initial)

    def has_admin(self) -> bool:
        with self._lock:
            return self.db.execute("SELECT 1 FROM utilisateurs WHERE role='admin'").fetchone() is not None

    def add_user(self, identifiant: str, nom: str = "") -> tuple[int, str]:
        """Crée un compte membre avec un mot de passe temporaire. Retourne (id, mot de passe temporaire)."""
        identifiant = identifiant.strip().lower()
        if not EMAIL_RE.match(identifiant):
            raise ValueError("l'identifiant doit être une adresse e-mail valide (elle reçoit le code de vérification)")
        if identifiant == self.admin_id:
            raise ValueError("ce compte est celui de l'administrateur")
        temp = temporary_password()
        return self._insert(identifiant, nom, "membre", temp), temp

    def reset_password(self, identifiant: str) -> str:
        """Nouveau mot de passe temporaire, déverrouillage, fermeture de toutes les sessions."""
        temp, salt = temporary_password(), secrets.token_bytes(16)
        with self._lock, self.db:
            row = self.db.execute("SELECT id FROM utilisateurs WHERE identifiant=?", (identifiant.lower(),)).fetchone()
            if not row:
                raise ValueError("compte introuvable")
            self.db.execute("UPDATE utilisateurs SET empreinte=?, sel=?, cout=?, doit_changer=1, echecs=0, "
                            "bloque_jusqua=0 WHERE id=?", (_scrypt(temp, salt), salt, SCRYPT_N, row[0]))
            self.db.execute("DELETE FROM sessions WHERE utilisateur=?", (row[0],))
            self.db.execute("DELETE FROM attentes WHERE utilisateur=?", (row[0],))
        return temp

    def change_password(self, uid: int, nouveau: str, actuel: str | None = None) -> list[str]:
        """Change le mot de passe (vérifie l'actuel s'il est fourni). Retourne la liste des problèmes (vide = fait)."""
        with self._lock:
            row = self.db.execute("SELECT identifiant, empreinte, sel, cout FROM utilisateurs WHERE id=?", (uid,)).fetchone()
        if not row:
            return ["compte introuvable"]
        ident, digest, salt, cout = row
        if actuel is not None and not hmac.compare_digest(_scrypt(actuel, salt, cout), digest):
            return ["mot de passe actuel incorrect"]
        problems = password_problems(nouveau, ident)
        if hmac.compare_digest(_scrypt(nouveau, salt, cout), digest):
            problems.append("différent du mot de passe actuel")
        if problems:
            return problems
        salt = secrets.token_bytes(16)
        with self._lock, self.db:
            self.db.execute("UPDATE utilisateurs SET empreinte=?, sel=?, cout=?, doit_changer=0, mdp_change=? WHERE id=?",
                            (_scrypt(nouveau, salt), salt, SCRYPT_N, time.time(), uid))
            self.db.execute("DELETE FROM sessions WHERE utilisateur=?", (uid,))  # déconnecte les autres appareils
        return []

    def unlock(self, identifiant: str) -> bool:
        with self._lock, self.db:
            return self.db.execute("UPDATE utilisateurs SET echecs=0, bloque_jusqua=0 WHERE identifiant=?",
                                   (identifiant.lower(),)).rowcount > 0

    def users(self) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT id, identifiant, nom, role, actif, doit_changer, bloque_jusqua "
                                   "FROM utilisateurs ORDER BY id").fetchall()
        return [{"id": r[0], "identifiant": r[1], "nom": r[2], "role": r[3], "actif": bool(r[4]),
                 "doit_changer": bool(r[5]), "verrouille": r[6] > time.time()} for r in rows]

    def set_active(self, identifiant: str, actif: bool) -> bool:
        if identifiant.lower() == self.admin_id and not actif:
            raise ValueError("le compte administrateur ne peut pas être désactivé")
        with self._lock, self.db:
            row = self.db.execute("SELECT id FROM utilisateurs WHERE identifiant=?", (identifiant.lower(),)).fetchone()
            if not row:
                return False
            self.db.execute("UPDATE utilisateurs SET actif=? WHERE id=?", (int(actif), row[0]))
            if not actif:
                self.db.execute("DELETE FROM sessions WHERE utilisateur=?", (row[0],))
                self.db.execute("DELETE FROM attentes WHERE utilisateur=?", (row[0],))
            return True

    def authenticate(self, identifiant: str, mot_de_passe: str) -> tuple[dict | None, str]:
        """1re étape : mot de passe. Retourne (utilisateur, '') ou (None, raison). Durée identique si le compte
        n'existe pas (ne révèle pas quels comptes existent)."""
        now = time.time()
        with self._lock:
            row = self.db.execute(
                "SELECT id, identifiant, nom, role, empreinte, sel, cout, actif, echecs, bloque_jusqua, doit_changer "
                "FROM utilisateurs WHERE identifiant=?", (identifiant.strip().lower(),)).fetchone()
        if row is None:
            _scrypt(mot_de_passe, self._dummy_salt)
            return None, "Identifiant ou mot de passe incorrect."
        uid, ident, nom, role, digest, salt, cout, actif, echecs, bloque, doit = row
        if bloque > now:
            return None, f"Compte temporairement verrouillé (réessayez dans {int((bloque - now) // 60) + 1} min)."
        ok = hmac.compare_digest(_scrypt(mot_de_passe, salt, cout), digest)
        with self._lock, self.db:
            if not ok:
                echecs += 1
                lock = now + LOCK_S if echecs >= MAX_FAILURES else 0
                self.db.execute("UPDATE utilisateurs SET echecs=?, bloque_jusqua=? WHERE id=?",
                                (0 if lock else echecs, lock, uid))
                return None, ("Trop d'essais : compte verrouillé 15 minutes." if lock
                              else "Identifiant ou mot de passe incorrect.")
            self.db.execute("UPDATE utilisateurs SET echecs=0 WHERE id=?", (uid,))
            if cout < SCRYPT_N:  # ancien coût : on recalcule avec le coût actuel
                salt = secrets.token_bytes(16)
                self.db.execute("UPDATE utilisateurs SET empreinte=?, sel=?, cout=? WHERE id=?",
                                (_scrypt(mot_de_passe, salt), salt, SCRYPT_N, uid))
        if not actif:
            return None, "Compte désactivé. Contactez l'administrateur."
        return {"id": uid, "identifiant": ident, "nom": nom, "role": role, "doit_changer": bool(doit)}, ""

    def user(self, uid: int) -> dict | None:
        with self._lock:
            r = self.db.execute("SELECT id, identifiant, nom, role, actif, doit_changer FROM utilisateurs WHERE id=?",
                                (uid,)).fetchone()
        return {"id": r[0], "identifiant": r[1], "nom": r[2], "role": r[3], "actif": bool(r[4]),
                "doit_changer": bool(r[5])} if r else None

    # ------------------------------------------------------------------ étapes de connexion (code, changement)
    def create_pending(self, uid: int, etape: str, ip: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock, self.db:
            self.db.execute("DELETE FROM attentes WHERE expire < ? OR utilisateur=?", (time.time(), uid))
            self.db.execute("INSERT INTO attentes(empreinte, utilisateur, etape, expire, envoye, ip) VALUES (?,?,?,?,?,?)",
                            (_sha(token), uid, etape, time.time() + PENDING_S, time.time(), ip))
        return token

    def pending(self, token: str) -> dict | None:
        if not token:
            return None
        with self._lock:
            r = self.db.execute("SELECT utilisateur, etape, tentatives, envoye FROM attentes WHERE empreinte=? AND expire>?",
                                (_sha(token), time.time())).fetchone()
        return {"uid": r[0], "etape": r[1], "tentatives": r[2], "envoye": r[3]} if r else None

    def pending_failed(self, token: str) -> int:
        """Enregistre un code erroné ; retourne le nombre d'essais restants (0 : étape annulée)."""
        with self._lock, self.db:
            self.db.execute("UPDATE attentes SET tentatives=tentatives+1 WHERE empreinte=?", (_sha(token),))
            r = self.db.execute("SELECT tentatives FROM attentes WHERE empreinte=?", (_sha(token),)).fetchone()
            left = MAX_CODE_ATTEMPTS - (r[0] if r else MAX_CODE_ATTEMPTS)
            if left <= 0:
                self.db.execute("DELETE FROM attentes WHERE empreinte=?", (_sha(token),))
        return max(left, 0)

    def pending_update(self, token: str, etape: str | None = None, resent: bool = False) -> None:
        with self._lock, self.db:
            if etape:
                self.db.execute("UPDATE attentes SET etape=? WHERE empreinte=?", (etape, _sha(token)))
            if resent:
                self.db.execute("UPDATE attentes SET envoye=? WHERE empreinte=?", (time.time(), _sha(token)))

    def delete_pending(self, token: str) -> None:
        with self._lock, self.db:
            self.db.execute("DELETE FROM attentes WHERE empreinte=?", (_sha(token),))

    # ------------------------------------------------------------------ sessions
    def create_session(self, uid: int, ip: str) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self._lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE expire < ? OR vu < ?", (now, now - self.idle_s))
            self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (_sha(token), uid, now, now, now + self.max_s, ip))
        return token

    def session_user(self, token: str) -> dict | None:
        """Utilisateur d'une session valide (durée maximale ET inactivité), sinon None."""
        if not token:
            return None
        now = time.time()
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT u.id, u.identifiant, u.nom, u.role FROM sessions s JOIN utilisateurs u ON u.id=s.utilisateur "
                "WHERE s.empreinte=? AND s.expire>? AND s.vu>? AND u.actif=1 AND u.doit_changer=0",
                (_sha(token), now, now - self.idle_s)).fetchone()
            if row:
                self.db.execute("UPDATE sessions SET vu=? WHERE empreinte=?", (now, _sha(token)))
        return dict(zip(("id", "identifiant", "nom", "role"), row)) if row else None

    def delete_session(self, token: str) -> None:
        with self._lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE empreinte=?", (_sha(token),))

    # ------------------------------------------------------------------ clés d'API (rôle membre uniquement)
    def create_api_key(self, nom: str) -> tuple[int, str]:
        """Retourne (id, clé). La clé n'est affichée qu'une fois : seule son empreinte est conservée.
        Une clé d'API n'a jamais les droits d'administration."""
        key = "mil_" + secrets.token_urlsafe(32)
        with self._lock, self.db:
            kid = self.db.execute("INSERT INTO cles_api(nom, prefixe, empreinte, role, cree) VALUES (?,?,?,?,?)",
                                  (nom.strip() or "sans nom", key[:10], _sha(key), "membre", time.time())).lastrowid
        return kid, key

    def api_key_info(self, key: str) -> dict | None:
        if not key.startswith("mil_"):
            return None
        with self._lock, self.db:
            row = self.db.execute("SELECT id, nom, role FROM cles_api WHERE empreinte=? AND revoquee=0",
                                  (_sha(key),)).fetchone()
            if row:
                self.db.execute("UPDATE cles_api SET derniere_utilisation=? WHERE id=?", (time.time(), row[0]))
        return dict(zip(("id", "nom", "role"), row)) if row else None

    def api_keys(self) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT id, nom, prefixe, role, cree, derniere_utilisation, revoquee "
                                   "FROM cles_api ORDER BY id").fetchall()
        return [dict(zip(("id", "nom", "prefixe", "role", "cree", "derniere_utilisation", "revoquee"), r))
                for r in rows]

    def revoke_api_key(self, kid: int) -> bool:
        with self._lock, self.db:
            return self.db.execute("UPDATE cles_api SET revoquee=1 WHERE id=? AND revoquee=0", (kid,)).rowcount > 0
