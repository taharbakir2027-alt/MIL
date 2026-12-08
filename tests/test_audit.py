"""Fiabilité : actions non répétées, correction des informations, revérification, contrôles automatiques."""
from pathlib import Path

from conftest import FakeEngine, down, make_agent, review


def test_no_rerun_after_actions_were_taken(cfg):
    p = FakeEngine("principal", [[("ecrire_fichier", {"chemin": "devis.txt", "contenu": "Devis n°1"})], down()])
    agent, _, s = make_agent(cfg, principal=p)
    r = agent.ask("s", "Rédige le devis et envoie-le")
    assert "interrompu" in r.text and "fichier créé : devis.txt" in r.text
    assert s.calls == []  # le moteur de secours n'a PAS refait la demande
    assert (Path(agent.tools.workspace) / "devis.txt").read_text() == "Devis n°1"


def test_rerun_when_nothing_was_done(cfg):
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", [down()]),
                             secours=FakeEngine("secours", ["Réponse de secours."]))
    assert agent.ask("s", "Question simple").backend == "secours"


def test_memory_notes_corrected_and_forgotten_with_history(cfg):
    agent, _, _ = make_agent(cfg)
    T = agent.tools
    T.run("memoriser", {"contenu": "Le comité de pilotage se réunit le mardi."})
    assert T.run("rappeler", {"requete": "comité pilotage"})[0].startswith("- [N1, ")
    assert not T.run("corriger_note", {"numero": 1, "contenu": "Le comité de pilotage se réunit le jeudi.",
                                       "raison": "rectifié par l'utilisateur"})[1]
    assert "jeudi" in T.run("rappeler", {"requete": "comité pilotage"})[0]
    assert agent.memory.note_history(1)[0][:2] == ("Le comité de pilotage se réunit le mardi.", "rectifié par l'utilisateur")
    assert not T.run("oublier_note", {"numero": 1, "raison": "comité dissous"})[1]
    assert T.run("rappeler", {"requete": "comité pilotage"})[0] == "Rien trouvé en mémoire."
    assert T.run("corriger_note", {"numero": 99, "contenu": "x", "raison": "y"})[1]


def test_outdated_document_reported_and_archived(cfg):
    agent, _, _ = make_agent(cfg)
    path = agent.teach_text("Tarif 2025 : 80 dinars par heure.", "cli:test", "Tarifs")
    out, err = agent.tools.run("signaler_document", {"document": path.name, "probleme": "tarif 2026 = 95 dinars/h"})
    assert not err and agent.learning.lessons()[0]["origine"] == "signalement"
    agent.archive_document(f"appris/{path.name}")
    assert "80 dinars" not in agent.tools.run("rechercher_documents", {"requete": "tarif heure"})[0]
    for bad in ("../config.toml", f"_archives/appris/{path.name}"):
        try:
            agent.archive_document(bad)
            raise AssertionError("archivage interdit accepté")
        except FileNotFoundError:
            pass


def test_uncertain_backup_answer_rechecked_by_principal(cfg):
    cfg["qualite"]["relecture"] = "secours"
    s = FakeEngine("secours", ["## 1. Constat\nRéponse de secours."], structured=[review(confiance="faible")])
    p = FakeEngine("principal", ["## 1. Constat\nRéponse vérifiée par le moteur principal."])
    agent, _, _ = make_agent(cfg, principal=p, secours=s, online=False)
    r = agent.ask("s", "Quelle est la procédure de sauvegarde ?")
    assert any("revérifiée" in a for a in r.appris)
    agent.net.online = True
    done = agent.sync_queue()
    assert done[0][0].startswith("[Vérification") and "moteur principal" in done[0][1]


def test_confident_or_confidential_answers_not_rechecked(cfg):
    cfg["qualite"]["relecture"] = "secours"
    s = FakeEngine("secours", ["Réponse.", "Réponse."], structured=[review(confiance="elevee"), review(confiance="faible")])
    agent, _, _ = make_agent(cfg, secours=s, online=False)
    assert agent.ask("s", "Question sûre").appris == []
    agent.mode = "secours"  # choisi pour la confidentialité : rien ne doit partir vers le serveur principal
    agent.ask("s", "Question confidentielle")
    assert agent.memory.pending() == []


def test_claimed_passing_tests_without_execution_is_flagged(cfg):
    agent, _, _ = make_agent(cfg, principal=FakeEngine("principal", ["## 4. Vérification\nTous les tests passent."]))
    r = agent.ask("s", "Corrige le bug")
    assert "Contrôle automatique" in r.text and r.qualite.alertes


def test_claimed_passing_tests_with_traced_success_not_flagged(cfg):
    cfg["securite"].update(allow_shell=True, confirm_shell=False)
    p = FakeEngine("principal", [[("executer_commande", {"commande": "true"})], "## 4. Vérification\nTous les tests passent."])
    agent, _, _ = make_agent(cfg, principal=p)
    r = agent.ask("s", "Corrige le bug")
    assert r.qualite.alertes == [] and "Commande exécutée — `true` (code retour 0)" in r.text
