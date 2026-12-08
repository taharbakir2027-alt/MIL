"""Auto-apprentissage de MIL : corrections, exemples validés, règles, autocritique, textes, Internet."""
import json

import pytest

from conftest import FakeEngine, SearxStub, down, make_agent, review, serve


def test_correction_becomes_lesson_used_by_both_engines(cfg):
    p = FakeEngine("principal", ["La réunion budgétaire a lieu le lundi.", "Noté."],
                   structured=[{"lecon": "La réunion budgétaire de l'équipe a lieu le jeudi à 10 h.", "type": "fait"}])
    s = FakeEngine("secours", ["Le jeudi à 10 h."])
    agent, _, _ = make_agent(cfg, principal=p, secours=s)
    agent.ask("s1", "Quand a lieu la réunion budgétaire ?")
    r = agent.feedback("s1", False, "Non, c'est le jeudi à 10 h.", auteur="cli:test")
    assert r["ok"] and "jeudi" in r["lecon"] and agent.learning.lessons()[0]["origine"] == "correction"
    agent.ask("s1", "Merci")  # même conversation : la correction figure dans l'historique
    assert "[Correction] Non, c'est le jeudi à 10 h." in [m["content"] for m in p.calls[-1]["history"]]
    agent.net.online = False  # autre conversation, moteur de secours : la leçon et l'erreur passée sont fournies
    agent.ask("s2", "C'est quel jour la réunion budgétaire déjà ?")
    sys = s.calls[0]["system"]
    assert "Leçons tirées" in sys and "jeudi à 10 h" in sys and "Erreur passée" in sys


def test_validated_answer_reused_as_example_and_exported(cfg):
    agent, _, s = make_agent(cfg, principal=FakeEngine("principal", ["## 1. Constat\nLe serveur de sauvegarde s'appelle ATLAS."]),
                             secours=FakeEngine("secours", ["ATLAS."]))
    agent.ask("a", "Comment s'appelle le serveur de sauvegarde ?")
    assert agent.feedback("a", True)["ok"]
    agent.net.online = False
    r = agent.ask("b", "Quel est le nom du serveur de sauvegarde ?")
    assert "ATLAS" in s.calls[0]["system"] and "Réponse validée" in s.calls[0]["system"]
    assert any(x["type"] == "experience" for x in r.sources)
    path, n = agent.export_training()
    line = json.loads(path.read_text().splitlines()[0])
    assert n == 1 and line["messages"][1]["content"].startswith("Comment s'appelle")


def test_irrelevant_lessons_are_not_injected(cfg):
    agent, p, _ = make_agent(cfg, principal=FakeEngine("principal", ["ok"]))
    agent.learning.add_lesson("Les congés se posent dans l'outil RH avant le 15 du mois.", "fait", "utilisateur", "t")
    agent.ask("x", "Quelle est la capitale du Portugal ?")
    assert "congés" not in p.calls[0]["system"]


def test_feedback_cannot_target_another_session(cfg):
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", ["Réponse."]))
    agent.ask("alice", "Question")
    eid = int(agent.memory.get_setting("alice", "derniere_experience"))
    assert agent.feedback("bob", True, experience_id=eid)["ok"] is False


def test_rules_always_given_to_engines(cfg):
    p = FakeEngine("principal", ["1", "2"])
    agent, _, _ = make_agent(cfg, principal=p)
    agent.learning.add_rule("Toujours donner les montants en dinars HT.", "cli:test")
    agent.ask("r", "Premier")
    agent.learning.add_rule("Signaler les échéances à moins de 7 jours.", "cli:test")
    agent.ask("r", "Deuxième")
    assert "dinars HT" in p.calls[0]["system"] and "7 jours" not in p.calls[0]["system"]
    assert "dinars HT" in p.calls[1]["system"] and "7 jours" in p.calls[1]["system"]


@pytest.mark.parametrize("validation, statut", [(False, "active"), (True, "proposee")])
def test_self_critique_produces_lessons(cfg, validation, statut):
    cfg["qualite"]["relecture"] = "toujours"
    cfg["apprentissage"]["validation_humaine"] = validation
    p = FakeEngine("principal", ["Brouillon"], structured=[review("corrige", "Corrigé", ["x"], "moyenne",
                                                                  ["Vérifier les dates dans la source."])])
    agent, _, _ = make_agent(cfg, principal=p)
    r = agent.ask("c", "Question sur les dates de livraison")
    assert r.appris == ["Leçon (autocritique) : Vérifier les dates dans la source."]
    assert agent.learning.lessons(statut)[0]["origine"] == "autocritique"


def test_consolidation_merges_and_refuses_new_information(cfg):
    agent, p, _ = make_agent(cfg)
    L = agent.learning
    a = L.add_lesson("Citer le fichier source.", "methode", "utilisateur", "t")
    b = L.add_lesson("Toujours citer le nom du fichier source.", "methode", "utilisateur", "t")
    c = L.add_lesson("Pour la question X de mardi, répondre Y.", "fait", "utilisateur", "t")
    p.structured_replies = [{
        "fusions": [{"texte": "Toujours citer le nom du fichier source.", "type": "methode", "remplace": [a, b, 99]},
                    {"texte": "Information inventée", "type": "fait", "remplace": []}],
        "archiver": [c], "remarques": ["Aucune contradiction."]}]
    r = agent.consolidate()
    assert r["fusions"] == 1 and r["archivees"] == 3
    assert [x["texte"] for x in L.lessons()] == ["Toujours citer le nom du fichier source."]


def test_teach_text_file_and_upload_are_searchable(cfg, tmp_path):
    agent, _, _ = make_agent(cfg)
    agent.teach_text("Procédure d'astreinte : appeler le 71 000 000 en premier.", "cli:test", "Astreinte")
    (tmp_path / "espace_travail" / "tarifs.md").write_text("Tarif horaire consultant senior : 950 dinars.")
    agent.teach_file("tarifs.md", "cli:test")
    agent.teach_bytes("grille.txt", "Grille 2026 : stagiaire 15 dinars/heure.".encode(), "api:crm")
    assert "71 000 000" in agent.tools.run("rechercher_documents", {"requete": "astreinte"})[0]
    assert "950" in agent.tools.run("rechercher_documents", {"requete": "tarif consultant"})[0]
    assert "stagiaire" in agent.tools.run("rechercher_documents", {"requete": "grille stagiaire"})[0]
    with pytest.raises(ValueError):
        agent.teach_bytes("virus.exe", b"MZ", "api:crm")
    with pytest.raises(PermissionError):
        agent.teach_file("../../etc/passwd", "cli:test")


def test_learn_web_with_own_search_engine(cfg, tmp_path, monkeypatch):
    srv = serve(SearxStub)
    cfg["internet"]["recherche_url"] = f"http://127.0.0.1:{srv.server_port}/search"
    p = FakeEngine("principal", [[("rechercher_web", {"requete": "ISO 27001"})],
                                 "## 1. Résumé\nL'ISO 27001 encadre le management de la sécurité de l'information."])
    agent, _, _ = make_agent(cfg, principal=p, online=False)
    try:
        assert "mise en attente" in agent.learn_web("norme ISO 27001", "cli:test")["message"]
        agent.net.online = True
        done = agent.sync_queue()
        assert done and done[0][0] == "[Recherche] norme ISO 27001"
        assert set(p.calls[0]["tools"]) <= {"rechercher_web", "lire_page_web", "date_heure"}  # outils web seulement
        note = next((tmp_path / "connaissances" / "web").glob("*.md")).read_text()
        assert "management de la sécurité" in note and "https://www.iso.org/fr/standard/27001" in note
        assert "source: recherche Internet par MIL" in note
        assert "management" in agent.tools.run("rechercher_documents", {"requete": "ISO 27001 sécurité"})[0]
    finally:
        srv.shutdown()


def test_learn_web_without_search_engine_needs_an_address(cfg):
    agent, _, _ = make_agent(cfg)
    assert "Aucun moteur de recherche" in agent.learn_web("actualité fiscale", "t")["message"]
    assert "rechercher_web" not in [d["name"] for d in agent.tools.definitions()]


def test_pages_read_are_kept_for_offline_use(cfg, tmp_path, monkeypatch):
    import mil.tools as T

    class Resp:
        url, headers, is_redirect, is_permanent_redirect = "https://www.service-public.tn/smig", {
            "Content-Type": "text/html"}, False, False
        text = "<title>SMIG 2026</title><p>Montant du SMIG horaire</p>"
        content = text.encode()
    monkeypatch.setattr(T, "safe_get", lambda url, hosts: Resp())
    p = FakeEngine("principal", [[("lire_page_web", {"url": "https://www.service-public.tn/smig"})], "Réponse sourcée."])
    agent, _, _ = make_agent(cfg, principal=p)
    r = agent.ask("w", "Quel est le montant du SMIG ?")
    assert any("hors ligne" in a for a in r.appris)
    note = next((tmp_path / "connaissances" / "web" / "auto").glob("*.md")).read_text()
    assert "Montant du SMIG horaire" in note and "service-public.tn" in note


def test_failed_lesson_extraction_keeps_raw_correction(cfg):
    p = FakeEngine("principal", ["Faux."], structured=[down()])
    agent, _, _ = make_agent(cfg, principal=p, secours=FakeEngine("secours", structured=[down()]))
    agent.ask("f", "Question")
    r = agent.feedback("f", False, "La bonne réponse est 12.")
    assert "La bonne réponse est 12." in r["lecon"]
