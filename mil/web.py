"""Serveur web de MIL : interface de l'équipe et API v1.

Accès uniquement après authentification : mot de passe PUIS code à usage unique (Supabase), et changement
obligatoire du mot de passe temporaire à la 1re connexion. Les applications utilisent des clés d'API.
Bibliothèque standard uniquement. En production : derrière un proxy HTTPS (Caddy, nginx) sur 127.0.0.1.
"""
from __future__ import annotations

import base64
import binascii
import collections
import http.cookies
import ipaddress
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .accounts import RESEND_S, Accounts, mask_email
from .agent import MILAgent
from .mfa import MFAError, NoMFA, SupabaseOTP
from .openapi import spec

STATIC = Path(__file__).parent / "static"
CONV_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_BODY = 45 * 1024 * 1024  # pièces jointes encodées en base64 (≈ 30 Mo de fichiers)
STATIC_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".woff2": "font/woff2", ".svg": "image/svg+xml", ".png": "image/png"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
                               "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'; object-src 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
}
PUBLIC_STATIC = {"mil.css", "login.js", "logo.svg"}  # seuls fichiers lisibles avant connexion (+ polices)


class ApiError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class RateLimiter:
    """Fenêtre glissante d'une minute par clé (adresse IP, utilisateur, clé d'API)."""

    def __init__(self):
        self.hits: dict[str, collections.deque] = collections.defaultdict(collections.deque)
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > 20_000:  # beaucoup d'adresses différentes : on purge les fenêtres expirées
                for k in [k for k, q in self.hits.items() if not q or now - q[-1] > 60]:
                    del self.hits[k]
            q = self.hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


def _reply_json(r) -> dict:
    q = r.qualite
    return {"reponse": r.text, "moteur": r.backend, "info": r.notice, "experience_id": r.experience_id,
            "appris": r.appris,
            "sources": [{k: v for k, v in s.items() if k in ("type", "ref", "titre")} for s in r.sources],
            "qualite": {"relecture": bool(q and q.effectuee), "verdict": q.verdict if q else "",
                        "confiance": q.confiance if q else "", "alertes": q.alertes if q else [],
                        "non_verifiees": q.non_verifiees if q else []}}


def _conv(data: dict) -> str:
    conv = str(data.get("conversation", ""))
    if not CONV_RE.match(conv):
        raise ApiError(400, "conversation invalide (lettres, chiffres, - et _, 64 caractères au plus)")
    return conv


def _text(data: dict, key: str, limit: int = 100_000) -> str:
    value = str(data.get(key, "")).strip()
    if not value:
        raise ApiError(400, f"« {key} » est obligatoire")
    return value[:limit]


def make_mfa(cfg: dict):
    conf = cfg["double_authentification"]
    if conf["mode"] == "supabase":
        return SupabaseOTP.from_config(conf)
    if conf["mode"] == "aucune":
        return NoMFA()
    raise ValueError("[double_authentification] mode : supabase ou aucune")


def make_handler(agent: MILAgent, accounts: Accounts, cfg: dict, mfa=None):
    w = cfg["web"]
    origins, secure, limit = set(w["origines_autorisees"]), w["cookie_securise"], int(w["limite_requetes_minute"])
    trusted_proxy = bool(w["proxy_de_confiance"])
    # En HTTPS, préfixe __Host- : le cookie ne peut être ni posé ni écrasé par un sous-domaine.
    SESSION, PENDING = ("__Host-mil_session", "__Host-mil_etape") if secure else ("mil_session", "mil_etape")
    mfa = mfa or make_mfa(cfg)
    turn_lock = threading.Lock()  # un tour à la fois : les modèles locaux gèrent mal le parallélisme
    limiter = RateLimiter()

    def cookie(name: str, value: str, max_age: int | None) -> str:
        c = f"{name}={value}; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if secure else "")
        return c + (f"; Max-Age={max_age}" if max_age is not None else "")

    # ------------------------------------------------------------------ actions de l'API
    def chat(p, d):
        conv = _conv(d)
        try:
            atts = [agent.attach_bytes(str(x.get("nom", "fichier")), base64.b64decode(x.get("donnees", ""), validate=True))
                    for x in (d.get("pieces") or [])[:10]]
        except (ValueError, OSError, ImportError, binascii.Error) as e:
            raise ApiError(400, f"pièce jointe refusée : {e}")
        with turn_lock:
            return _reply_json(agent.ask(f"{p['ns']}-{conv}", _text(d, "message"), atts))

    def avis(p, d):
        with turn_lock:
            return agent.feedback(f"{p['ns']}-{_conv(d)}", bool(d.get("positif")), str(d.get("correction", ""))[:4000],
                                  p["auteur"], int(d.get("experience_id") or 0))

    def documents(p, d):
        try:
            data = base64.b64decode(d.get("donnees", ""), validate=True)
            path = agent.teach_bytes(_text(d, "nom", 200), data, p["auteur"])
        except (ValueError, binascii.Error) as e:
            raise ApiError(400, str(e))
        return {"ok": True, "message": f"Document ajouté et indexé : {path.name}"}

    def apprentissage(p, d):
        L = agent.learning
        return {"stats": L.stats(), "regles": [{"id": i, "texte": t} for i, t in L.rules()],
                "lecons": L.lessons("active")[-50:], "proposees": L.lessons("proposee")}

    def lecon(p, d):
        statut = str(d.get("statut"))
        if statut not in ("active", "archivee"):
            raise ApiError(400, "statut : active ou archivee")
        return {"ok": agent.learning.set_lesson_status(int(d["id"]), statut)}

    def archiver_doc(p, d):
        try:
            return {"archive": str(agent.archive_document(_text(d, "chemin", 500)))}
        except FileNotFoundError as e:
            raise ApiError(404, str(e))

    def sync(p, d):
        with turn_lock:
            return {"traitees": [{"question": q, "reponse": a} for q, a in agent.sync_queue()]}

    def apprendre_web(p, d):
        with turn_lock:
            return agent.learn_web(_text(d, "sujet", 500), p["auteur"])

    def mot_de_passe(p, d):
        problems = accounts.change_password(p["uid"], str(d.get("nouveau", "")), str(d.get("actuel", "")))
        if problems:
            raise ApiError(400, "Mot de passe refusé : " + " ; ".join(problems) + ".")
        accounts.log(p["ip"], p["auteur"], "mot_de_passe_change")
        return {"ok": True, "message": "Mot de passe changé. Reconnectez-vous."}

    # actions d'administration : session de l'administrateur uniquement (jamais une clé d'API)
    def creer_utilisateur(p, d):
        try:
            uid, temp = accounts.add_user(_text(d, "identifiant", 200), str(d.get("nom", ""))[:100])
        except ValueError as e:
            raise ApiError(400, str(e))
        accounts.log(p["ip"], p["auteur"], "utilisateur_cree", d["identifiant"])
        return {"id": uid, "mot_de_passe_temporaire": temp,
                "message": "Transmettez ce mot de passe temporaire à la personne par un canal sûr. Il ne sera plus "
                           "affiché ; elle devra le changer à sa première connexion."}

    def reinitialiser(p, d):
        try:
            temp = accounts.reset_password(_text(d, "identifiant", 200))
        except ValueError as e:
            raise ApiError(404, str(e))
        accounts.log(p["ip"], p["auteur"], "mot_de_passe_reinitialise", d["identifiant"])
        return {"mot_de_passe_temporaire": temp, "message": "Nouveau mot de passe temporaire (affiché une seule fois)."}

    def activer(p, d):
        try:
            ok = accounts.set_active(_text(d, "identifiant", 200), bool(d.get("actif")))
        except ValueError as e:
            raise ApiError(400, str(e))
        accounts.log(p["ip"], p["auteur"], "compte_" + ("active" if d.get("actif") else "desactive"), d["identifiant"])
        return {"ok": ok}

    def creer_cle(p, d):
        kid, key = accounts.create_api_key(_text(d, "nom", 100))
        accounts.log(p["ip"], p["auteur"], "cle_api_creee", f"n°{kid} {d['nom']}")
        return {"id": kid, "cle": key, "message": "Conservez cette clé : elle ne sera plus jamais affichée."}

    def revoquer_cle(p, d):
        ok = accounts.revoke_api_key(int(d["id"]))
        accounts.log(p["ip"], p["auteur"], "cle_api_revoquee", f"n°{d['id']}")
        return {"ok": ok}

    routes = {  # (méthode, chemin) -> (action, niveau requis : membre | admin | session | session-admin)
        ("POST", "chat"): (chat, "membre"),
        ("POST", "avis"): (avis, "membre"),
        ("POST", "ton"): (lambda p, d: {"ton": agent.set_tone(f"{p['ns']}-{_conv(d)}", _text(d, "ton", 200))}, "membre"),
        ("POST", "plustard"): (lambda p, d: {"id": agent.queue(_text(d, "message"))}, "membre"),
        ("POST", "sync"): (sync, "membre"),
        ("POST", "apprendre"): (lambda p, d: {"ok": True, "message": "Appris : " + agent.teach_text(
            _text(d, "texte", 200_000), p["auteur"], str(d.get("titre", ""))[:120]).name}, "membre"),
        ("POST", "apprendre-web"): (apprendre_web, "membre"),
        ("POST", "documents"): (documents, "membre"),
        ("POST", "indexer"): (lambda p, d: dict(zip(("indexes", "retires"), agent.knowledge.index())), "membre"),
        ("GET", "apprentissage"): (apprentissage, "membre"),
        ("GET", "statut"): (lambda p, d: agent.status(), "membre"),
        ("GET", "moi"): (lambda p, d: {"nom": p["nom"], "role": p["role"], "type": p["kind"]}, "membre"),
        ("POST", "mot-de-passe"): (mot_de_passe, "session"),
        ("POST", "admin/regle"): (lambda p, d: {"id": agent.learning.add_rule(_text(d, "texte", 1000), p["auteur"])},
                                  "session-admin"),
        ("POST", "admin/oublier-regle"): (lambda p, d: {"ok": agent.learning.forget_rule(int(d["id"]))}, "session-admin"),
        ("POST", "admin/lecon"): (lecon, "session-admin"),
        ("POST", "admin/consolider"): (lambda p, d: agent.consolidate(), "session-admin"),
        ("POST", "admin/archiver-doc"): (archiver_doc, "session-admin"),
        ("GET", "admin/cles"): (lambda p, d: {"cles": accounts.api_keys()}, "session-admin"),
        ("POST", "admin/cles"): (creer_cle, "session-admin"),
        ("POST", "admin/cles/revoquer"): (revoquer_cle, "session-admin"),
        ("GET", "admin/utilisateurs"): (lambda p, d: {"utilisateurs": accounts.users()}, "session-admin"),
        ("POST", "admin/utilisateurs"): (creer_utilisateur, "session-admin"),
        ("POST", "admin/utilisateurs/reinitialiser"): (reinitialiser, "session-admin"),
        ("POST", "admin/utilisateurs/activer"): (activer, "session-admin"),
        ("GET", "admin/journal"): (lambda p, d: {"journal": accounts.journal(200)}, "session-admin"),
    }

    class Handler(BaseHTTPRequestHandler):
        server_version = "MIL"
        sys_version = ""
        timeout = 30  # un client trop lent est déconnecté (protection contre l'épuisement des connexions)

        # -------------------------------------------------------------- réponses
        def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            extra = {"Strict-Transport-Security": "max-age=31536000; includeSubDomains"} if secure else {}
            for k, v in {**SECURITY_HEADERS, **extra, **(headers or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj, headers: dict | None = None):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                       {"Cache-Control": "no-store", **self._cors(), **(headers or {})})

        def _redirect(self, to: str):
            self._send(302, b"", "text/plain", {"Location": to, "Cache-Control": "no-store"})

        def _page(self, name: str):
            self._send(200, (STATIC / name).read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})

        def _cors(self) -> dict:
            origin = self.headers.get("Origin", "")
            if origin and origin in origins and self.path.startswith("/api/v1/"):
                return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                        "Access-Control-Allow-Headers": "Authorization, Content-Type",
                        "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Max-Age": "600"}
            return {}

        # -------------------------------------------------------------- identité
        def _ip(self) -> str:
            """Adresse du client. Derrière un proxy de confiance (Caddy sur la même machine), dernière adresse
            ajoutée à X-Forwarded-For ; jamais un en-tête fourni par le client sans proxy."""
            direct = self.client_address[0]
            if trusted_proxy and ipaddress.ip_address(direct).is_loopback:
                forwarded = [x.strip() for x in self.headers.get("X-Forwarded-For", "").split(",") if x.strip()]
                if forwarded:
                    return forwarded[-1]
            return direct

        def _cookie(self, name: str) -> str:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return ""
            return jar[name].value if name in jar else ""

        def _principal(self) -> dict | None:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                key = accounts.api_key_info(auth[7:].strip())
                return key and {"kind": "cle", "nom": key["nom"], "role": "membre", "ns": f"k{key['id']}",
                                "auteur": f"api:{key['nom']}", "rate": f"k{key['id']}", "ip": self._ip()}
            user = accounts.session_user(self._cookie(SESSION))
            return user and {"kind": "utilisateur", "nom": user["nom"], "role": user["role"], "ns": f"u{user['id']}",
                             "uid": user["id"], "auteur": f"web:{user['identifiant']}", "rate": f"u{user['id']}",
                             "ip": self._ip()}

        def _same_origin(self) -> None:
            """Protection CSRF des actions faites avec le cookie : en-tête personnalisé + même origine."""
            if self.headers.get("X-MIL-Requete") != "1":
                raise ApiError(403, "requête refusée")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host", ""):
                raise ApiError(403, "requête refusée (origine différente)")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n > MAX_BODY:
                raise ApiError(413, "envoi trop volumineux (30 Mo de pièces jointes au maximum)")
            data = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if not isinstance(data, dict):
                raise ApiError(400, "objet JSON attendu")
            return data

        # -------------------------------------------------------------- aiguillage
        def do_GET(self):
            self._safe("GET")

        def do_HEAD(self):
            self._safe("GET")

        def do_POST(self):
            self._safe("POST")

        def do_OPTIONS(self):
            self._send(204, b"", "text/plain", self._cors())

        def _safe(self, method: str):
            try:
                self._dispatch(method)
            except ApiError as e:
                self._json(e.code, {"erreur": str(e)})
            except MFAError as e:
                self._json(503, {"erreur": str(e)})
            except (ValueError, KeyError, TypeError) as e:
                self._json(400, {"erreur": f"requête invalide : {e}"})
            except Exception as e:  # noqa: BLE001
                self._json(500, {"erreur": f"erreur interne : {type(e).__name__}"})

        def _dispatch(self, method: str):
            path = urlsplit(self.path).path
            if method == "GET" and path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if method == "GET" and path == "/connexion":
                return self._redirect("/") if self._principal() else self._page("login.html")
            if method == "POST" and path in ("/connexion", "/verification", "/verification/renvoyer",
                                             "/changer-mot-de-passe", "/deconnexion"):
                self._same_origin()
                return {"/connexion": self._login, "/verification": self._verify, "/changer-mot-de-passe": self._change,
                        "/verification/renvoyer": self._resend, "/deconnexion": self._logout}[path]()
            # ---- tout le reste exige d'être authentifié ----
            p = self._principal()
            if p is None:
                if path.startswith("/api/v1/"):
                    return self._json(401, {"erreur": "authentification requise"}, {"WWW-Authenticate": 'Bearer realm="MIL"'})
                return self._redirect("/connexion")
            if method == "GET" and path == "/":
                return self._page("app.html")
            if method == "GET" and path == "/api/docs":
                return self._page("docs.html")
            if method == "GET" and path == "/api/v1/openapi.json":
                return self._json(200, spec())
            if method == "GET" and path == "/test":
                if p["kind"] != "utilisateur" or p["role"] != "admin":
                    raise ApiError(403, "banc d'essai réservé à l'administrateur")
                return self._page("test.html")
            if path.startswith("/api/v1/"):
                return self._api(p, method, path[len("/api/v1/"):])
            raise ApiError(404, "introuvable")

        def _static(self, rel: str):
            target = (STATIC / rel).resolve()
            if STATIC.resolve() not in target.parents or not target.is_file() or target.suffix not in STATIC_TYPES:
                raise ApiError(404, "introuvable")
            real = target.relative_to(STATIC.resolve()).as_posix()  # chemin RÉEL (pas « fonts/../app.js »)
            public = real in PUBLIC_STATIC or real.startswith("fonts/")
            if not public and self._principal() is None:  # le code de l'application n'est servi qu'après connexion
                raise ApiError(404, "introuvable")
            cache = "public, max-age=3600" if public else "private, no-store"
            self._send(200, target.read_bytes(), STATIC_TYPES[target.suffix], {"Cache-Control": cache})

        # -------------------------------------------------------------- connexion en plusieurs étapes
        def _login(self):
            ip = self._ip()
            if not limiter.allow(f"login:{ip}", 10):
                raise ApiError(429, "trop de tentatives depuis cette adresse, patientez une minute")
            d = self._body()
            ident = str(d.get("identifiant", ""))[:200]
            user, why = accounts.authenticate(ident, str(d.get("mot_de_passe", ""))[:200])
            if not user:
                accounts.log(ip, ident.lower(), "connexion_refusee", why)
                raise ApiError(401, why)
            mfa.send(user["identifiant"])  # MFAError -> 503 : l'étape suivante est impossible sans code
            etape = "code" if mfa.name != "aucune" else ("changer" if user["doit_changer"] else "fini")
            accounts.log(ip, user["identifiant"], "mot_de_passe_valide", f"étape suivante : {etape}")
            if etape == "fini":
                return self._open_session(user["id"], user["identifiant"], ip)
            token = accounts.create_pending(user["id"], etape, ip)
            self._json(200, {"etape": etape, "email": mask_email(user["identifiant"])},
                       {"Set-Cookie": cookie(PENDING, token, 600)})

        def _pending(self, etape: str) -> tuple[str, dict, dict]:
            token = self._cookie(PENDING)
            pend = accounts.pending(token)
            if not pend or pend["etape"] != etape:
                raise ApiError(401, "étape de connexion expirée : recommencez la connexion")
            user = accounts.user(pend["uid"])
            if not user or not user["actif"]:
                accounts.delete_pending(token)
                raise ApiError(401, "compte désactivé")
            return token, pend, user

        def _verify(self):
            ip = self._ip()
            if not limiter.allow(f"code:{ip}", 10):
                raise ApiError(429, "trop de tentatives depuis cette adresse, patientez une minute")
            token, pend, user = self._pending("code")
            code = str(self._body().get("code", ""))[:20]
            if not mfa.verify(user["identifiant"], code):
                left = accounts.pending_failed(token)
                accounts.log(ip, user["identifiant"], "code_refuse", f"essais restants : {left}")
                if left == 0:
                    raise ApiError(401, "trop de codes erronés : recommencez la connexion")
                raise ApiError(401, f"code incorrect ou expiré ({left} essai(s) restant(s))")
            accounts.log(ip, user["identifiant"], "code_valide")
            if user["doit_changer"]:
                accounts.pending_update(token, etape="changer")
                return self._json(200, {"etape": "changer"})
            accounts.delete_pending(token)
            self._open_session(user["id"], user["identifiant"], ip)

        def _resend(self):
            token, pend, user = self._pending("code")
            wait = int(pend["envoye"] + RESEND_S - time.time())
            if wait > 0:
                raise ApiError(429, f"patientez {wait} s avant de demander un nouveau code")
            mfa.send(user["identifiant"])
            accounts.pending_update(token, resent=True)
            accounts.log(self._ip(), user["identifiant"], "code_renvoye")
            self._json(200, {"ok": True, "message": f"Nouveau code envoyé à {mask_email(user['identifiant'])}."})

        def _change(self):
            token, pend, user = self._pending("changer")
            d = self._body()
            nouveau = str(d.get("nouveau", ""))[:200]
            if nouveau != str(d.get("confirmation", ""))[:200]:
                raise ApiError(400, "les deux mots de passe ne sont pas identiques")
            problems = accounts.change_password(user["id"], nouveau)
            if problems:
                raise ApiError(400, "Mot de passe refusé : " + " ; ".join(problems) + ".")
            accounts.delete_pending(token)
            accounts.log(self._ip(), user["identifiant"], "mot_de_passe_initial_change")
            self._open_session(user["id"], user["identifiant"], self._ip())

        def _open_session(self, uid: int, ident: str, ip: str):
            token = accounts.create_session(uid, ip)
            accounts.log(ip, ident, "session_ouverte")
            self.send_response(200)  # deux cookies : session ouverte, étape de connexion effacée
            body = json.dumps({"etape": "fini"}).encode()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            if secure:
                self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            self.send_header("Set-Cookie", cookie(SESSION, token, None))
            self.send_header("Set-Cookie", cookie(PENDING, "", 0))
            self.end_headers()
            self.wfile.write(body)

        def _logout(self):
            user = accounts.session_user(self._cookie(SESSION))
            accounts.delete_session(self._cookie(SESSION))
            accounts.delete_pending(self._cookie(PENDING))
            if user:
                accounts.log(self._ip(), user["identifiant"], "deconnexion")
            self._json(200, {"ok": True}, {"Set-Cookie": cookie(SESSION, "", 0)})

        # -------------------------------------------------------------- API
        def _api(self, p: dict, method: str, route: str):
            if p["kind"] == "utilisateur" and method == "POST":
                self._same_origin()
            if not limiter.allow(p["rate"], limit):
                return self._json(429, {"erreur": "trop de requêtes, réessayez dans une minute"}, {"Retry-After": "60"})
            action = routes.get((method, route))
            if action is None:
                raise ApiError(404, "point d'API inconnu (voir /api/docs)")
            fn, level = action
            if level.startswith("session") and p["kind"] != "utilisateur":
                raise ApiError(403, "action réservée à une session ouverte dans l'interface")
            if level.endswith("admin") and p["role"] != "admin":
                accounts.log(p["ip"], p["auteur"], "acces_refuse", route)
                raise ApiError(403, "action réservée à l'administrateur")
            self._json(200, fn(p, self._body() if method == "POST" else {}))

        def log_message(self, fmt, *args):  # le journal de sécurité est tenu dans la base (accounts.log)
            pass

    return Handler


def check_production(cfg: dict) -> None:
    """Refuse de démarrer avec une configuration dangereuse hors du poste de développement."""
    w, mode = cfg["web"], cfg["double_authentification"]["mode"]
    exposed = w["host"] not in ("127.0.0.1", "localhost", "::1") or w["proxy_de_confiance"]
    if exposed and not w["cookie_securise"]:
        raise SystemExit("Sécurité : MIL est exposé au réseau sans HTTPS. Placez-le derrière un proxy HTTPS et "
                         "réglez [web] cookie_securise = true.")
    if exposed and mode != "supabase":
        raise SystemExit("Sécurité : la deuxième identification (Supabase) est obligatoire dès que MIL est exposé "
                         "au réseau ([double_authentification] mode = \"supabase\").")
    if mode == "supabase":
        conf = cfg["double_authentification"]
        import os
        if not os.environ.get(conf["supabase_url_env"]) or not os.environ.get(conf["supabase_cle_env"]):
            raise SystemExit(f"Sécurité : variables {conf['supabase_url_env']} et {conf['supabase_cle_env']} "
                             "requises pour la deuxième identification (voir deploy/mil.env.exemple).")


def serve(cfg: dict) -> None:
    w, sec = cfg["web"], cfg["securite"]
    accounts = Accounts(cfg["general"]["data_dir"], sec["administrateur"],
                        int(sec["session_inactivite_min"]) * 60, int(sec["session_max_h"]) * 3600)
    if not accounts.has_admin():
        raise SystemExit("Aucun administrateur : lancez d'abord « python -m mil initialiser ».")
    check_production(cfg)
    agent = MILAgent(cfg, confirm=None)  # pas de confirmation interactive en web : écritures refusées
    agent.knowledge.index()
    httpd = ThreadingHTTPServer((w["host"], w["port"]), make_handler(agent, accounts, cfg))
    httpd.daemon_threads = True
    print(f"MIL : http://{w['host']}:{w['port']}   ·   deuxième identification : "
          f"{cfg['double_authentification']['mode']}   (Ctrl+C pour arrêter)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        agent.close()
