"""Sécurité et API de MIL, testées en HTTP réel : connexion en 3 étapes, comptes, sessions, clés, protections."""
import base64
import sqlite3
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from conftest import FakeEngine, make_agent
from mil.accounts import Accounts, password_problems
from mil.web import check_production, make_handler

ADMIN, ADMIN_TEMP, ADMIN_PW = "t.bakir@tb.tn", "Initial-10!", "Admin-Solide-2026"
STRONG = "Membre-Solide-2026"


class FakeMFA:
    """Deuxième identification simulée : enregistre les envois ; le bon code est 482913."""
    name = "supabase"

    def __init__(self):
        self.sent = []

    def send(self, email):
        self.sent.append(email)

    def verify(self, email, code):
        return code == "482913"


@pytest.fixture
def mil(cfg):
    cfg["web"]["origines_autorisees"] = ["https://crm.exemple.tn"]
    cfg["web"]["limite_requetes_minute"] = 30
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", ["## 1. Constat\nRéponse de MIL."] * 20))
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    acc.bootstrap_admin(ADMIN_TEMP, "Bakir T.")
    mfa = FakeMFA()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, acc, cfg, mfa))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{srv.server_port}", "acc": acc, "agent": agent, "mfa": mfa, "cfg": cfg}
    srv.shutdown()


def client():
    s = requests.Session()
    s.trust_env = False
    s.headers["X-MIL-Requete"] = "1"
    return s


def login(base, ident, pw, code="482913", new_pw=None):
    """Parcours complet : mot de passe -> code -> (nouveau mot de passe) -> session."""
    s = client()
    r = s.post(base + "/connexion", json={"identifiant": ident, "mot_de_passe": pw})
    assert r.status_code == 200, r.text
    assert r.json()["etape"] == "code"
    r = s.post(base + "/verification", json={"code": code})
    assert r.status_code == 200, r.text
    if r.json()["etape"] == "changer":
        r = s.post(base + "/changer-mot-de-passe", json={"nouveau": new_pw, "confirmation": new_pw})
        assert r.status_code == 200, r.text
    assert r.json()["etape"] == "fini"
    return s


def admin(m):
    return login(m["base"], ADMIN, ADMIN_TEMP, new_pw=ADMIN_PW)


def keyed(key):
    s = requests.Session()
    s.trust_env = False
    s.headers["Authorization"] = f"Bearer {key}"
    return s


# --- rien n'est accessible sans connexion complète ------------------------------------------------

def test_everything_requires_authentication(mil):
    base, anon = mil["base"], client()
    for path in ("/", "/api/docs", "/test"):
        r = anon.get(base + path, allow_redirects=False)
        assert r.status_code == 302 and r.headers["Location"] == "/connexion"
    assert anon.get(base + "/api/v1/openapi.json").status_code == 401
    assert anon.get(base + "/api/v1/statut").status_code == 401
    for private in ("/static/app.js", "/static/docs.js", "/static/test.js"):
        assert anon.get(base + private).status_code == 404  # le code de l'application n'est pas servi
    for public in ("/static/mil.css", "/static/login.js", "/static/fonts/inter.woff2"):
        assert anon.get(base + public).status_code == 200
    assert "Deuxième identification" in anon.get(base + "/connexion").text


def test_admin_first_login_code_then_forced_password_change(mil):
    base, s = mil["base"], client()
    r = s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
    assert r.json() == {"etape": "code", "email": "t.b***@tb.tn"} and mil["mfa"].sent == [ADMIN]
    assert "mil_session" not in r.headers["Set-Cookie"] and "mil_etape" in r.headers["Set-Cookie"]
    assert s.get(base + "/api/v1/moi").status_code == 401  # le mot de passe seul ne donne aucun accès
    assert s.post(base + "/changer-mot-de-passe", json={"nouveau": ADMIN_PW, "confirmation": ADMIN_PW}).status_code == 401
    bad = s.post(base + "/verification", json={"code": "000000"})
    assert bad.status_code == 401 and "4 essai(s) restant(s)" in bad.json()["erreur"]
    assert s.post(base + "/verification", json={"code": "482913"}).json() == {"etape": "changer"}
    assert s.get(base + "/api/v1/moi").status_code == 401  # toujours pas : mot de passe temporaire
    for weak, why in (("court", "12 caractères"), ("tbakir-Solide-2026", "identifiant"), ("motdepasse-ABC-1", "courant")):
        r = s.post(base + "/changer-mot-de-passe", json={"nouveau": weak, "confirmation": weak})
        assert r.status_code == 400 and why in r.json()["erreur"]
    assert s.post(base + "/changer-mot-de-passe", json={"nouveau": ADMIN_PW, "confirmation": "autre"}).status_code == 400
    r = s.post(base + "/changer-mot-de-passe", json={"nouveau": ADMIN_PW, "confirmation": ADMIN_PW})
    assert r.json() == {"etape": "fini"}
    cookies = r.headers["Set-Cookie"]
    assert "mil_session=" in cookies and "HttpOnly" in cookies and "SameSite=Strict" in cookies
    assert s.get(base + "/api/v1/moi").json() == {"nom": "Bakir T.", "role": "admin", "type": "utilisateur"}
    assert 'id="thread"' in s.get(base + "/").text
    old = client().post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
    assert old.status_code == 401  # le mot de passe initial ne fonctionne plus
    events = [e["evenement"] for e in mil["acc"].journal()]
    assert {"mot_de_passe_valide", "code_refuse", "code_valide", "mot_de_passe_initial_change", "session_ouverte"} <= set(events)


def test_code_attempts_are_limited(mil):
    base, s = mil["base"], client()
    s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
    for _ in range(4):
        s.post(base + "/verification", json={"code": "111111"})
    r = s.post(base + "/verification", json={"code": "111111"})
    assert "recommencez la connexion" in r.json()["erreur"]
    assert s.post(base + "/verification", json={"code": "482913"}).status_code == 401  # même le bon code : étape annulée


def test_resend_is_throttled(mil):
    base, s = mil["base"], client()
    s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
    r = s.post(base + "/verification/renvoyer")
    assert r.status_code == 429 and "patientez" in r.json()["erreur"]


def test_password_lockout_and_no_account_enumeration(mil):
    base, s = mil["base"], client()
    for _ in range(4):
        assert s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": "faux"}).status_code == 401
    assert "verrouillé" in s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": "faux"}).json()["erreur"]
    assert "verrouillé" in s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP}).json()["erreur"]
    unknown = s.post(base + "/connexion", json={"identifiant": "inconnu@tb.tn", "mot_de_passe": "x"}).json()["erreur"]
    assert unknown == "Identifiant ou mot de passe incorrect."
    assert mil["mfa"].sent == []  # aucun code envoyé sans mot de passe valide


def test_login_rate_limited_per_ip(mil):
    base, s = mil["base"], client()
    codes = [s.post(base + "/connexion", json={"identifiant": f"x{i}@tb.tn", "mot_de_passe": "x"}).status_code
             for i in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


# --- l'administrateur crée les comptes --------------------------------------------------------------

def test_admin_creates_member_who_must_change_password(mil):
    base, a = mil["base"], admin(mil)
    r = a.post(base + "/api/v1/admin/utilisateurs", json={"identifiant": "lea@tb.tn", "nom": "Léa"}).json()
    temp = r["mot_de_passe_temporaire"]
    assert len(temp) == 16 and "une seule fois" not in r["message"] or "Il ne sera plus" in r["message"]
    m = login(base, "lea@tb.tn", temp, new_pw=STRONG)
    assert m.get(base + "/api/v1/moi").json()["role"] == "membre"
    assert m.post(base + "/api/v1/admin/utilisateurs", json={"identifiant": "pirate@tb.tn"}).status_code == 403
    assert m.post(base + "/api/v1/admin/regle", json={"texte": "x"}).status_code == 403
    assert m.get(base + "/test").status_code == 403
    assert "acces_refuse" in [e["evenement"] for e in mil["acc"].journal()]
    users = a.get(base + "/api/v1/admin/utilisateurs").json()["utilisateurs"]
    assert {u["identifiant"]: u["doit_changer"] for u in users} == {ADMIN: False, "lea@tb.tn": False}
    assert a.post(base + "/api/v1/admin/utilisateurs", json={"identifiant": "pas-un-email"}).status_code == 400


def test_reset_and_deactivation_close_sessions(mil):
    base, a = mil["base"], admin(mil)
    temp = a.post(base + "/api/v1/admin/utilisateurs", json={"identifiant": "sami@tb.tn"}).json()["mot_de_passe_temporaire"]
    m = login(base, "sami@tb.tn", temp, new_pw=STRONG)
    new_temp = a.post(base + "/api/v1/admin/utilisateurs/reinitialiser", json={"identifiant": "sami@tb.tn"}).json()
    assert m.get(base + "/api/v1/moi").status_code == 401  # session fermée par la réinitialisation
    m = login(base, "sami@tb.tn", new_temp["mot_de_passe_temporaire"], new_pw="Autre-Solide-2027")
    assert a.post(base + "/api/v1/admin/utilisateurs/activer", json={"identifiant": "sami@tb.tn", "actif": False}).json()["ok"]
    assert m.get(base + "/api/v1/moi").status_code == 401
    assert "désactivé" in client().post(base + "/connexion", json={"identifiant": "sami@tb.tn",
                                                                    "mot_de_passe": "Autre-Solide-2027"}).json()["erreur"]
    r = a.post(base + "/api/v1/admin/utilisateurs/activer", json={"identifiant": ADMIN, "actif": False})
    assert r.status_code == 400  # l'administrateur ne peut pas être désactivé


def test_change_own_password(mil):
    base, a = mil["base"], admin(mil)
    assert a.post(base + "/api/v1/mot-de-passe", json={"actuel": "faux", "nouveau": "Nouveau-Solide-2028"}).status_code == 400
    assert a.post(base + "/api/v1/mot-de-passe", json={"actuel": ADMIN_PW, "nouveau": "Nouveau-Solide-2028"}).json()["ok"]
    assert a.get(base + "/api/v1/moi").status_code == 401  # reconnexion exigée
    login(base, ADMIN, "Nouveau-Solide-2028")


def test_session_expires_after_inactivity(cfg):
    acc = Accounts(cfg["general"]["data_dir"], ADMIN, session_idle_s=1)
    uid = acc.bootstrap_admin(ADMIN_TEMP)
    acc.change_password(uid, ADMIN_PW)
    token = acc.create_session(uid, "127.0.0.1")
    assert acc.session_user(token)
    time.sleep(1.2)
    assert acc.session_user(token) is None


def test_temporary_password_never_opens_a_session(cfg):
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    uid = acc.bootstrap_admin(ADMIN_TEMP)
    assert acc.session_user(acc.create_session(uid, "x")) is None  # doit_changer : refusé même avec un jeton


# --- protections du navigateur et de l'API ------------------------------------------------------------

def test_csrf_and_foreign_origin_rejected(mil):
    base = mil["base"]
    anon = requests.Session()
    anon.trust_env = False
    assert anon.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP}).status_code == 403
    s = client()
    r = s.post(base + "/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP},
               headers={"Origin": "https://pirate.test"})
    assert r.status_code == 403
    a = admin(mil)
    assert a.post(base + "/api/v1/plustard", json={"message": "x"}, headers={"X-MIL-Requete": ""}).status_code == 403


def test_security_headers(mil):
    base, a = mil["base"], admin(mil)
    h = a.get(base + "/").headers
    assert "default-src 'self'" in h["Content-Security-Policy"] and "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"
    assert "camera=()" in h["Permissions-Policy"] and h["Cross-Origin-Opener-Policy"] == "same-origin"
    assert h["Cache-Control"] == "no-store"


def test_hsts_and_secure_cookie_in_production(cfg):
    cfg["web"]["cookie_securise"] = True
    agent, _, _ = make_agent(cfg)
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    acc.bootstrap_admin(ADMIN_TEMP)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, acc, cfg, FakeMFA()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = client().post(f"http://127.0.0.1:{srv.server_port}/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
        assert "Secure" in r.headers["Set-Cookie"] and "max-age=31536000" in r.headers["Strict-Transport-Security"]
    finally:
        srv.shutdown()


def test_forwarded_ip_only_trusted_behind_proxy(cfg):
    cfg["web"]["proxy_de_confiance"] = True
    agent, _, _ = make_agent(cfg)
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, acc, cfg, FakeMFA()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base, s = f"http://127.0.0.1:{srv.server_port}", client()
    try:
        for _ in range(10):
            s.post(base + "/connexion", json={"identifiant": "a@b.tn", "mot_de_passe": "x"}, headers={"X-Forwarded-For": "1.1.1.1"})
        assert s.post(base + "/connexion", json={"identifiant": "a@b.tn", "mot_de_passe": "x"},
                      headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 429
        assert s.post(base + "/connexion", json={"identifiant": "a@b.tn", "mot_de_passe": "x"},
                      headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 401  # autre client : non bloqué
        assert acc.journal()[0]["ip"] == "2.2.2.2"
    finally:
        srv.shutdown()


@pytest.mark.parametrize("change, message", [
    ({"host": "0.0.0.0"}, "HTTPS"),
    ({"host": "0.0.0.0", "cookie_securise": True}, "deuxième identification"),
    ({"proxy_de_confiance": True, "cookie_securise": True}, "deuxième identification"),
])
def test_refuses_insecure_production_config(cfg, change, message):
    cfg["double_authentification"]["mode"] = "aucune"
    cfg["web"].update(change)
    with pytest.raises(SystemExit) as e:
        check_production(cfg)
    assert message in str(e.value)


def test_supabase_mode_requires_its_settings(cfg, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    cfg["double_authentification"]["mode"] = "supabase"
    with pytest.raises(SystemExit) as e:
        check_production(cfg)
    assert "SUPABASE_URL" in str(e.value)


def test_server_refuses_to_start_without_admin(cfg):
    from mil.web import serve
    with pytest.raises(SystemExit) as e:
        serve(cfg)
    assert "initialiser" in str(e.value)


# --- clés d'API ---------------------------------------------------------------------------------------

def test_api_keys_member_only_chat_revocation_and_isolation(mil):
    base, acc, agent = mil["base"], mil["acc"], mil["agent"]
    kid, key = acc.create_api_key("CRM")
    c = keyed(key)
    body = c.post(base + "/api/v1/chat", json={"conversation": "client-42", "message": "Secret de A"}).json()
    assert body["moteur"] == "principal" and set(body) >= {"experience_id", "sources", "qualite", "appris"}
    for route in ("admin/utilisateurs", "admin/regle", "admin/cles", "mot-de-passe"):
        assert c.post(base + "/api/v1/" + route, json={}).status_code == 403  # jamais de droits d'administration
    b = keyed(acc.create_api_key("B")[1])
    b.post(base + "/api/v1/chat", json={"conversation": "client-42", "message": "Question de B"})
    assert "Secret de A" not in [x["content"] for x in agent.principal.calls[-1]["history"]]
    assert c.get(base + "/api/v1/openapi.json").json()["paths"]["/api/v1/chat"]
    acc.revoke_api_key(kid)
    assert c.get(base + "/api/v1/moi").status_code == 401
    assert keyed("mil_faux").get(base + "/api/v1/moi").status_code == 401


def test_admin_creates_key_from_interface_only(mil):
    base, a = mil["base"], admin(mil)
    r = a.post(base + "/api/v1/admin/cles", json={"nom": "ERP", "role": "admin"}).json()
    assert r["cle"].startswith("mil_") and keyed(r["cle"]).get(base + "/api/v1/moi").json()["role"] == "membre"


def test_rate_limit_and_cors(mil):
    base, acc = mil["base"], mil["acc"]
    c = keyed(acc.create_api_key("Pressé")[1])
    ok = c.get(base + "/api/v1/moi", headers={"Origin": "https://crm.exemple.tn"})
    assert ok.headers["Access-Control-Allow-Origin"] == "https://crm.exemple.tn"
    assert "Access-Control-Allow-Origin" not in c.get(base + "/api/v1/moi", headers={"Origin": "https://pirate.test"}).headers
    codes = [c.get(base + "/api/v1/moi").status_code for _ in range(29)]
    assert codes[-1] == 429


def test_uploads_and_invalid_inputs(mil):
    base, acc, agent = mil["base"], mil["acc"], mil["agent"]
    c = keyed(acc.create_api_key("GED")[1])
    note = (Path(__file__).parent / "fixtures" / "note.pdf").read_bytes()
    r = c.post(base + "/api/v1/chat", json={"conversation": "d1", "message": "Résume", "pieces": [
        {"nom": "../../note.pdf", "donnees": base64.b64encode(note).decode()}]})
    assert r.status_code == 200 and "migration du serveur" in agent.principal.calls[-1]["user"]
    assert [p.name.endswith("note.pdf") for p in (Path(agent.tools.workspace) / "pieces").iterdir()] == [True]
    assert c.post(base + "/api/v1/chat", json={"conversation": "d1", "message": "x", "pieces": [
        {"nom": "a.pdf", "donnees": "%%%"}]}).status_code == 400
    assert c.post(base + "/api/v1/avis", json={"conversation": "a", "experience_id": "abc"}).status_code == 400
    assert c.post(base + "/api/v1/chat", json={"conversation": "../x", "message": "m"}).status_code == 400
    assert c.post(base + "/api/v1/chat", data=b"{pas du json", headers={"Content-Type": "application/json"}).status_code == 400
    r = c.post(base + "/api/v1/documents", json={"nom": "tarifs.txt", "donnees": base64.b64encode(b"Tarif senior : 950.").decode()})
    assert r.json()["ok"]


def test_test_bench_admin_only(mil):
    base, a = mil["base"], admin(mil)
    assert "Banc d'essai de MIL" in a.get(base + "/test").text
    assert a.get(base + "/static/test.js").status_code == 200


# --- stockage des secrets et politique de mot de passe ------------------------------------------------

def test_secrets_stored_only_as_hashes(mil):
    admin(mil)  # crée le mot de passe définitif
    _, key = mil["acc"].create_api_key("CRM")
    raw = (Path(mil["cfg"]["general"]["data_dir"]) / "comptes.db").read_bytes()
    for secret in (ADMIN_PW, ADMIN_TEMP, key):
        assert secret.encode() not in raw
    db = sqlite3.connect(Path(mil["cfg"]["general"]["data_dir"]) / "comptes.db")
    assert db.execute("SELECT cout FROM utilisateurs").fetchone()[0] == 17  # scrypt N = 2^17 (OWASP)


def test_password_policy():
    assert password_problems("Correct-Cheval-42", "lea@tb.tn") == []
    assert password_problems("tout en minuscules", "x@y.tn")
    assert password_problems("Lea-Est-Forte-2026", "lea@tb.tn")  # contient l'identifiant
    assert password_problems("Aaaaaaa-111111", "x@y.tn")


def test_bootstrap_rules(cfg):
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    with pytest.raises(ValueError):
        acc.bootstrap_admin("court")
    acc.bootstrap_admin(ADMIN_TEMP)
    with pytest.raises(ValueError):
        acc.bootstrap_admin(ADMIN_TEMP)  # une seule fois
    with pytest.raises(ValueError):
        acc.add_user(ADMIN)  # personne d'autre ne peut prendre l'identité de l'administrateur


# --- corrections issues de la revue de sécurité ---------------------------------------------------------

def test_static_public_check_uses_real_path(mil):
    anon = requests.Session()
    anon.trust_env = False
    for sneaky in ("/static/fonts/../app.js", "/static/fonts/../docs.js", "/static/fonts/%2e%2e/app.js"):
        assert anon.get(mil["base"] + sneaky).status_code == 404


def test_host_prefixed_cookies_in_https(cfg):
    cfg["web"]["cookie_securise"] = True
    agent, _, _ = make_agent(cfg)
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    acc.bootstrap_admin(ADMIN_TEMP)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, acc, cfg, FakeMFA()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = client().post(f"http://127.0.0.1:{srv.server_port}/connexion", json={"identifiant": ADMIN, "mot_de_passe": ADMIN_TEMP})
        assert r.headers["Set-Cookie"].startswith("__Host-mil_etape=")
    finally:
        srv.shutdown()


def test_rejected_upload_is_not_kept(mil):
    c = keyed(mil["acc"].create_api_key("X")[1])
    r = c.post(mil["base"] + "/api/v1/chat", json={"conversation": "u", "message": "x", "pieces": [
        {"nom": "programme.exe", "donnees": base64.b64encode(b"MZ\x00\x01").decode()}]})
    assert r.status_code == 400
    folder = Path(mil["agent"].tools.workspace) / "pieces"
    assert not folder.exists() or list(folder.iterdir()) == []


def test_rate_limiter_memory_is_bounded():
    from mil.web import RateLimiter
    rl = RateLimiter()
    for i in range(20_050):
        rl.allow(f"ip:{i}", 10)
    rl.hits["ip:0"][0] -= 120  # fenêtres anciennes
    for k in list(rl.hits)[:20_040]:
        rl.hits[k][-1] -= 120
    rl.allow("nouvelle", 10)
    assert len(rl.hits) < 100


def test_unlock_account(cfg):
    acc = Accounts(cfg["general"]["data_dir"], ADMIN)
    acc.bootstrap_admin(ADMIN_TEMP)
    for _ in range(5):
        acc.authenticate(ADMIN, "faux")
    assert "verrouillé" in acc.authenticate(ADMIN, ADMIN_TEMP)[1]
    assert acc.unlock(ADMIN) and acc.authenticate(ADMIN, ADMIN_TEMP)[0]
