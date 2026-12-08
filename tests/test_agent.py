"""Cœur de MIL : choix du moteur, basculement, contrôle qualité, ton, sources (sans réseau)."""
from conftest import FakeEngine, down, make_agent, review
from mil.quality import unverified_citations


def test_principal_engine_answers_with_tools_and_sources(cfg, tmp_path):
    (tmp_path / "connaissances" / "proc.md").write_text("La procédure de sauvegarde se fait le vendredi.")
    p = FakeEngine("principal", [[("rechercher_documents", {"requete": "sauvegarde"})], "## 1. Constat\nLe vendredi (proc.md)."])
    agent, _, s = make_agent(cfg, principal=p)
    agent.knowledge.index()
    r = agent.ask("s1", "Quand fait-on la sauvegarde ?")
    assert r.backend == "principal" and "vendredi" in r.text and s.calls == []
    assert "vendredi" in p.tool_results[0][1]
    assert r.sources[0] == {"type": "document", "ref": "proc.md", "extrait": "La procédure de sauvegarde se fait le vendredi."}
    assert "Tu es MIL" in p.calls[0]["system"]


def test_principal_down_switches_to_backup_then_back(cfg):
    p = FakeEngine("principal", [down(), "Réponse du principal."])
    s = FakeEngine("secours", [[("calculer", {"expression": "6*7"})], "Le résultat est 42."])
    agent, _, _ = make_agent(cfg, principal=p, secours=s)
    r = agent.ask("s2", "Combien font 6*7 ?")
    assert r.backend == "secours" and r.text.startswith("Le résultat est 42.") and "moteur de secours" in r.notice
    assert s.tool_results[0][1] == "42" and agent.net.online is False
    agent.net.online = True  # le serveur principal revient : il reprend avec tout l'historique
    assert agent.ask("s2", "Et maintenant ?").backend == "principal"
    assert [m["content"] for m in p.calls[-1]["history"]] == ["Combien font 6*7 ?", "Le résultat est 42."]


def test_backup_mode_never_calls_principal(cfg):
    cfg["general"]["mode"] = "secours"
    agent, p, s = make_agent(cfg, secours=FakeEngine("secours", ["Bonjour !"]))
    assert agent.ask("s3", "Salut").text == "Bonjour !" and p.calls == []


def test_principal_mode_reports_error_instead_of_switching(cfg):
    cfg["general"]["mode"] = "principal"
    agent, _, s = make_agent(cfg, principal=FakeEngine("principal", [down()]))
    r = agent.ask("s", "Question")
    assert r.backend == "aucun" and "indisponible" in r.text and s.calls == []


def test_no_engine_at_all(cfg):
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", [down()]), secours=FakeEngine("secours", [down()]))
    r = agent.ask("s", "Question")
    assert r.backend == "aucun" and "Aucun moteur" in r.text


def test_queue_processed_when_principal_returns(cfg):
    agent, p, _ = make_agent(cfg, principal=FakeEngine("principal", ["Réponse différée."]), online=False)
    agent.queue("Question pour plus tard")
    assert agent.sync_queue() == []
    agent.net.online = True
    assert agent.sync_queue() == [("Question pour plus tard", "Réponse différée.")]
    assert agent.memory.pending() == []


def test_workspace_sandbox(cfg):
    agent, _, _ = make_agent(cfg)
    out, err = agent.tools.run("lire_fichier", {"chemin": "../../etc/passwd"})
    assert err and "refusé" in out
    assert agent.tools.run("executer_commande", {"commande": "ls"})[1]  # désactivé par défaut
    assert agent.tools.run("calculer", {"expression": "__import__('os')"})[1]


# --- contrôle qualité ------------------------------------------------------------------------

def test_review_corrects_draft_and_history_keeps_corrected_version(cfg, tmp_path):
    cfg["qualite"]["relecture"] = "toujours"
    (tmp_path / "connaissances" / "proc.md").write_text("La sauvegarde a lieu le vendredi à 18 h.")
    draft = "## 1. Constat\nSauvegarde le vendredi à 20 h (proc.md, annexe.pdf)."
    fixed = "## 1. Constat\nSauvegarde le vendredi à 18 h (proc.md)."
    p = FakeEngine("principal", [[("rechercher_documents", {"requete": "sauvegarde"})], draft, "Bien noté."],
                   structured=[review("corrige", fixed, ["Heure erronée : 18 h selon proc.md"]), review()])
    agent, _, _ = make_agent(cfg, principal=p)
    agent.knowledge.index()
    r = agent.ask("q1", "Quand a lieu la sauvegarde ?")
    assert r.text.startswith(fixed) and "## 2. Contrôle qualité" in r.text and "corrigée après relecture" in r.text
    assert r.qualite.verdict == "corrige" and "Document interne — proc.md" in r.text
    request = p.structured_calls[0]["content"]
    assert "annexe.pdf" in request and "18 h" in request  # le relecteur voit le brouillon ET les sources
    agent.ask("q1", "Merci")
    assert p.calls[-1]["history"][1]["content"] == fixed  # la suite de la conversation part de la version corrigée


def test_review_failure_keeps_draft_and_says_so(cfg):
    cfg["qualite"]["relecture"] = "toujours"
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", ["Réponse."], structured=[down()]))
    r = agent.ask("q2", "Question")
    assert r.text.startswith("Réponse.") and "non effectuée" in r.text and "## 5." in r.text


def test_backup_only_review_policy(cfg):
    cfg["qualite"]["relecture"] = "secours"
    p = FakeEngine("principal", ["Réponse principale."])
    agent, _, _ = make_agent(cfg, principal=p)
    agent.ask("x", "Question")
    assert p.structured_calls == []


def test_tone_change_applies_to_following_turns(cfg):
    p = FakeEngine("principal", ["A", "B"])
    agent, _, _ = make_agent(cfg, principal=p)
    agent.ask("t1", "Un")
    assert "pédagogique" in agent.set_tone("t1", "pedagogique")
    agent.ask("t1", "Deux")
    assert "professionnel" in p.calls[0]["system"] and "pédagogique" in p.calls[1]["system"]
    assert "Constat" in p.calls[0]["system"]


def test_quality_section_follows_answer_numbering(cfg):
    dev = "\n".join(f"## {i}. Section" for i in range(1, 7))
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", [dev]))
    assert "## 7. Contrôle qualité" in agent.ask("n", "Crée une application de notes").text


def test_citation_check():
    sources = [{"type": "web", "ref": "https://www.insee.fr/fr/statistiques/1"},
               {"type": "document", "ref": "rh/conges.md", "extrait": ""}]
    text = "Voir https://www.insee.fr/fr/statistiques/1, conges.md, budget.xlsx et https://exemple.com/x."
    assert unverified_citations(text, sources) == ["budget.xlsx", "https://exemple.com/x."]
