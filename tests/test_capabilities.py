"""Capacités de MIL : documents et photos, développement, design, applications (MCP), API externes, web."""
import io
import sys
from pathlib import Path

import pytest

from conftest import FakeEngine, SearxStub, _Stub, make_agent, review, serve
from mil import attachments as A
from mil.connectors import MCPManager

FIXTURES = Path(__file__).parent / "fixtures"


def png_bytes(size=(40, 20), color=(200, 30, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()

def make_office_files(folder: Path):
    import docx
    import openpyxl
    from pptx import Presentation
    d = docx.Document()
    d.add_paragraph("Contrat de maintenance : durée 24 mois.")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Montant", "12 000 €"
    d.save(folder / "contrat.docx")
    wb = openpyxl.Workbook()
    wb.active.title = "Budget"
    wb.active.append(["Poste", "Montant"])
    wb.active.append(["Serveurs", 8500])
    wb.save(folder / "budget.xlsx")
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Feuille de route 2027"
    prs.save(folder / "plan.pptx")

def test_scanned_pdf_detection(tmp_path):
    assert not A.is_scanned(A.load(FIXTURES / "note.pdf"))  # PDF texte, même très court
    from PIL import Image
    Image.new("RGB", (600, 800), "white").save(tmp_path / "scan.pdf")  # PDF ne contenant qu'une image
    scan = A.load(tmp_path / "scan.pdf")
    assert A.is_scanned(scan) and len(A.pdf_page_images(scan.data)) == 1

def test_office_documents_text_extraction(tmp_path):
    make_office_files(tmp_path)
    assert "12 000 €" in A.load(tmp_path / "contrat.docx").text
    assert "Serveurs | 8500" in A.load(tmp_path / "budget.xlsx").text
    assert "Feuille de route 2027" in A.load(tmp_path / "plan.pptx").text
    (tmp_path / "page.html").write_text("<style>x{}</style><h1>Titre</h1><p>Paragraphe</p>")
    assert A.load(tmp_path / "page.html").text.split() == ["Titre", "Paragraphe"]
    (tmp_path / "archive.bin").write_bytes(b"\x00\x01")
    with pytest.raises(ValueError):
        A.load(tmp_path / "archive.bin")

def test_large_photo_is_downscaled_and_reported(tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"")
    from PIL import Image
    Image.new("RGB", (5000, 3000), (10, 120, 200)).save(tmp_path / "photo.jpg", "JPEG")
    a = A.load(tmp_path / "photo.jpg")
    assert a.kind == "image" and a.media_type == "image/png"
    assert Image.open(io.BytesIO(a.data)).size == (2048, 1229)  # bord long ramené à 2048 px
    assert "réduite" in a.notes[0]

def test_photo_and_pdf_without_native_vision_are_described(cfg):
    cfg["qualite"]["relecture"] = "toujours"
    p = FakeEngine("principal", ["## 1. Constat\nTotal : 1 250,00 € TTC (facture.png)."], structured=[review()])
    agent, _, _ = make_agent(cfg, principal=p)
    photo = agent.attach_bytes("facture.png", png_bytes())
    pdf = agent.attach_bytes("note.pdf", (FIXTURES / "note.pdf").read_bytes())
    r = agent.ask("v", "Quel est le total, et que dit la note ?", [photo, pdf])
    user = p.calls[0]["user"]
    assert "1 250,00 €" in user and "migration du serveur" in user and "pieces/" in user
    assert p.described == [1] and p.calls[0]["images"] == []
    assert "1 250,00 €" in p.structured_calls[0]["content"]  # le relecteur voit aussi les pièces jointes
    assert {"facture.png", "note.pdf"} <= {s["ref"] for s in r.sources if s["type"] == "piece_jointe"}


def test_multimodal_engine_receives_images_directly(cfg):
    cfg["qualite"]["relecture"] = "toujours"
    p = FakeEngine("principal", ["Une image rouge."], structured=[review()], native_vision=True)
    agent, _, _ = make_agent(cfg, principal=p)
    agent.ask("m", "Décris", [agent.attach_bytes("photo.png", png_bytes())])
    assert len(p.calls[0]["images"]) == 1 and p.described == []
    assert len(p.structured_calls[0]["images"]) == 1  # le relecteur voit la même image


def test_scanned_pdf_pages_rendered_for_vision(cfg, tmp_path):
    from PIL import Image
    Image.new("RGB", (600, 800), "white").save(tmp_path / "scan.pdf")
    p = FakeEngine("principal", ["Lu."])
    agent, _, _ = make_agent(cfg, principal=p)
    agent.ask("s", "Lis ce scan", [agent.attach_path(str(tmp_path / "scan.pdf"))])
    assert p.described == [1]


def test_zoom_tool_returns_image(cfg):
    agent, _, _ = make_agent(cfg)
    plan = agent.attach_bytes("plan.png", png_bytes((400, 300)))
    rel = str(plan.path.relative_to(agent.tools.workspace))
    out, err, images = agent.tools.run_full("zoomer_image", {"chemin": rel, "gauche": 0, "haut": 0, "droite": .5, "bas": .5})
    assert not err and images[0][0] == "image/png" and "Zone agrandie" in out


def test_dev_tools_edit_search_and_validation(cfg, tmp_path):
    agent, _, _ = make_agent(cfg)
    T = agent.tools
    T.run("ecrire_fichier", {"chemin": "app/main.py", "contenu": "def total(x):\n    return x * 1.2\n"})
    assert T.run("modifier_fichier", {"chemin": "app/main.py", "ancien": "1.2", "nouveau": "1.25"}) == \
        ("Fichier modifié : app/main.py", False)
    out, err = T.run("modifier_fichier", {"chemin": "app/main.py", "ancien": "inexistant", "nouveau": "x"})
    assert err and "0 fois" in out
    assert T.run("rechercher_fichiers", {"motif": r"def \w+"})[0] == "app/main.py:1: def total(x):"
    assert "manquant" in T.run("lire_fichier", {})[0]
    assert "type string" in T.run("lire_fichier", {"chemin": 3})[0]
    assert [s["type"] for s in T.sources] == ["modification", "modification"]


# --- design : aperçu visuel réel ------------------------------------------------------------------

def _browser_ok(path):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(executable_path=path).close()
        return True
    except Exception:
        return False


BROWSER = "/opt/pw-browsers/chromium" if Path("/opt/pw-browsers/chromium").exists() else ""


BROWSER = "/opt/pw-browsers/chromium" if Path("/opt/pw-browsers/chromium").exists() else ""


@pytest.mark.skipif(not _browser_ok(BROWSER or None), reason="Playwright/Chromium non disponible")
def test_page_preview_screenshot_and_console_errors(cfg):
    cfg["outils"]["navigateur"] = BROWSER
    agent, _, _ = make_agent(cfg)
    agent.tools.run("ecrire_fichier", {"chemin": "site/index.html", "contenu":
                    "<h1 style='color:#0B5'>Accueil</h1><script>nexistepas()</script>"})
    out, err, images = agent.tools.run_full("apercu_page", {"cible": "site/index.html", "largeur": 390})
    assert not err and images[0][0] == "image/png" and "nexistepas" in out
    assert (Path(agent.tools.workspace) / "apercus" / "index-390.png").exists()
    out, err, _ = agent.tools.run_full("apercu_page", {"cible": "https://exemple.com"})
    assert err and "localhost" in out


# --- applications connectées (vrai serveur MCP) ------------------------------------------------

@pytest.fixture
def tickets():
    m = MCPManager([{"nom": "tickets", "commande": sys.executable,
                     "args": [str(FIXTURES / "mcp_demo_server.py")]}], str(FIXTURES.parent))
    yield m
    m.close()


def test_connected_app_with_write_confirmation(cfg, tickets):
    p = FakeEngine("principal", [[("tickets__lire_ticket", {"numero": 42}), ("tickets__creer_ticket", {"titre": "Toner"})],
                                 "Le ticket 42 concerne l'imprimante du 2e étage."])
    asked = []
    agent, _, _ = make_agent(cfg, principal=p, connectors=tickets, confirm=lambda a: asked.append(a) or False)
    r = agent.ask("m", "Que dit le ticket 42 ? Crée aussi un ticket toner.")
    assert "tickets__lire_ticket" in p.calls[0]["tools"]
    (_, lire, lire_err, _), (_, creer, creer_err, _) = p.tool_results
    assert "imprimante du 2e étage" in lire and not lire_err
    assert creer_err and "refusée" in creer
    assert len(asked) == 1 and "creer_ticket" in asked[0]
    assert any(s["type"] == "application" for s in r.sources)


def test_connected_app_works_with_backup_engine(cfg, tickets):
    s = FakeEngine("secours", [[("tickets__lire_ticket", {"numero": 7})], "Le ticket 7 concerne une imprimante."])
    agent, _, _ = make_agent(cfg, secours=s, connectors=tickets, online=False)
    agent.ask("off", "Que dit le ticket 7 ?")
    assert "Ticket 7" in s.tool_results[0][1]


def test_unreachable_app_is_reported_not_fatal(tmp_path):
    m = MCPManager([{"nom": "absente", "commande": "commande-qui-nexiste-pas"}], str(tmp_path), timeout_s=10)
    try:
        st = m.status()[0]
        assert not st["connecte"] and st["erreur"] and m.tool_defs() == []
    finally:
        m.close()


# --- API d'autres applications (appeler_api) -----------------------------------------------------

class CRMStub(_Stub):
    calls = []

    def do_GET(self):
        CRMStub.calls.append(("GET", self.path, dict(self.headers)))
        self._send({"client": 42, "impayes": 2, "montant": "3 400 TND"})

    def do_POST(self):
        CRMStub.calls.append(("POST", self.path, self._read()))
        self._send({"cree": True})


@pytest.fixture
def crm(cfg, monkeypatch):
    srv = serve(CRMStub)
    CRMStub.calls = []
    monkeypatch.setenv("CRM_TOKEN", "secret-crm")
    cfg["api_externes"] = [{"nom": "crm", "description": "Gestion clients", "url_base": f"http://127.0.0.1:{srv.server_port}/api",
                            "methodes": ["GET", "POST"], "en_tetes": {"Authorization": "Bearer ${CRM_TOKEN}"}}]
    yield cfg
    srv.shutdown()


def test_external_api_read_and_confirmed_write(crm):
    asked = []
    agent, _, _ = make_agent(crm, confirm=lambda a: asked.append(a) or True)
    T = agent.tools
    tool = next(d for d in T.definitions() if d["name"] == "appeler_api")
    assert "crm : Gestion clients" in tool["description"] and tool["input_schema"]["properties"]["api"]["enum"] == ["crm"]
    out, err = T.run("appeler_api", {"api": "crm", "methode": "GET", "chemin": "clients/42", "parametres": {"annee": 2026}})
    assert not err and out.startswith("HTTP 200") and "3 400 TND" in out
    assert CRMStub.calls[0][1] == "/api/clients/42?annee=2026" and CRMStub.calls[0][2]["Authorization"] == "Bearer secret-crm"
    assert asked == []  # lecture : pas de confirmation
    out, err = T.run("appeler_api", {"api": "crm", "methode": "POST", "chemin": "relances", "corps": {"client": 42}})
    assert not err and len(asked) == 1 and CRMStub.calls[1][2] == {"client": 42}
    assert T.side_effects == ["API « crm » : POST relances"]


def test_external_api_guards(crm):
    agent, _, _ = make_agent(crm, confirm=None)
    T = agent.tools
    assert "refusée" in T.run("appeler_api", {"api": "crm", "methode": "POST", "chemin": "x", "corps": {}})[0]
    assert "non autorisée" in T.run("appeler_api", {"api": "crm", "methode": "DELETE", "chemin": "clients/42"})[0]
    for bad in ("../admin", "https://ailleurs.test/x", "//ailleurs.test/x"):
        assert "chemin invalide" in T.run("appeler_api", {"api": "crm", "methode": "GET", "chemin": bad})[0]
    out, err = T.run("appeler_api", {"api": "autre", "methode": "GET", "chemin": "x"})
    assert err and "API inconnue : autre" in out
    assert len(CRMStub.calls) == 0


# --- outils web : recherche, lecture, protection SSRF ------------------------------------------------

def test_web_search_tool(cfg):
    srv = serve(SearxStub)
    cfg["internet"]["recherche_url"] = f"http://127.0.0.1:{srv.server_port}/search"
    try:
        agent, _, _ = make_agent(cfg)
        out, err = agent.tools.run("rechercher_web", {"requete": "sécurité"})
        assert not err and "ISO/IEC 27001" in out and agent.tools.sources[0]["ref"] == "https://www.iso.org/fr/standard/27001"
    finally:
        srv.shutdown()


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/", "http://localhost/", "http://10.0.0.5/admin",
                                 "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd", "ftp://exemple.com/"])
def test_page_reader_refuses_internal_addresses(cfg, url):
    agent, _, _ = make_agent(cfg)
    out, err = agent.tools.run("lire_page_web", {"url": url})
    assert err and ("refusée" in out or "autorisées" in out)


def test_page_reader_checks_each_redirect(monkeypatch):
    import mil.tools as T

    class R:
        is_redirect, is_permanent_redirect, headers = True, False, {"Location": "http://127.0.0.1/secret"}
        def close(self): pass
    monkeypatch.setattr(T, "_check_public", lambda url, hosts: (_ for _ in ()).throw(PermissionError("adresse interne refusée"))
                        if "127.0.0.1" in url else None)
    monkeypatch.setattr(T.requests, "get", lambda *a, **k: R())
    with pytest.raises(PermissionError):
        T.safe_get("https://public.example/", set())



# --- connexion OAuth des applications distantes ---------------------------------------------------

def test_oauth_token_storage_roundtrip(tmp_path):
    import asyncio
    import os
    from mcp.shared.auth import OAuthToken
    from mil.connectors import FileTokenStorage
    store = FileTokenStorage(tmp_path / "oauth" / "notion.json")
    assert asyncio.run(store.get_tokens()) is None
    asyncio.run(store.set_tokens(OAuthToken(access_token="abc", token_type="Bearer", refresh_token="r1")))
    tok = asyncio.run(FileTokenStorage(tmp_path / "oauth" / "notion.json").get_tokens())
    assert tok.access_token == "abc" and tok.refresh_token == "r1"
    assert oct(os.stat(tmp_path / "oauth" / "notion.json").st_mode)[-3:] == "600"  # lisible par le seul utilisateur


def test_oauth_browser_callback_is_received():
    import asyncio
    from mil.connectors import wait_for_oauth_callback

    async def scenario():
        waiting = asyncio.create_task(wait_for_oauth_callback(33499, timeout_s=10))
        await asyncio.sleep(0.2)
        reader, writer = await asyncio.open_connection("127.0.0.1", 33499)
        writer.write(b"GET /callback?code=XYZ&state=s1 HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        page = (await reader.read()).decode()
        writer.close()
        return await waiting, page

    result, page = asyncio.run(scenario())
    assert result.code == "XYZ" and result.state == "s1" and "Connexion réussie" in page


def test_oauth_provider_configured_for_remote_app(tmp_path):
    m = MCPManager([], str(tmp_path))
    try:
        from mil.connectors import _Server
        p = m._oauth(_Server({"nom": "notion", "url": "https://exemple.com/mcp", "oauth": True}))
        assert str(p.context.client_metadata.redirect_uris[0]) == "http://127.0.0.1:33418/callback"
    finally:
        m.close()
