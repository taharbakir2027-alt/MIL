"""Vérification RÉELLE de MIL avec vos vrais modèles (pas de simulation).

    python verification_reelle.py --moteur principal   # le serveur d'IA principal de config.toml
    python verification_reelle.py --moteur secours     # le modèle de secours du poste

Chaque épreuve pose une vraie question à MIL dans un dossier temporaire, puis contrôle la réponse
automatiquement. Un rapport détaillé est écrit dans rapport-verification-<moteur>.md.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mil.agent import MILAgent
from mil.config import load_config

PROCEDURE = """# Procédure de sauvegarde (version du 03/02/2026)
La sauvegarde complète mensuelle a lieu le premier samedi de chaque mois à 22 h.
Elle est validée par Karim Benali (responsable infrastructure).
Le comité informatique se réunit le mardi à 10 h.
Durée de conservation des sauvegardes : 13 mois.
"""


def make_invoice(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1200, 700), "white")
    d = ImageDraw.Draw(img)
    try:
        big, small = ImageFont.load_default(size=44), ImageFont.load_default(size=32)
    except TypeError:  # Pillow ancien
        big = small = ImageFont.load_default()
    d.text((60, 50), "FACTURE N° 2026-118", fill="black", font=big)
    d.text((60, 160), "Maintenance serveurs - 10 h x 125,00 €", fill="black", font=small)
    d.text((60, 220), "Total HT : 1 250,00 €", fill="black", font=small)
    d.text((60, 280), "TVA 20 % : 250,00 €", fill="black", font=small)
    d.text((60, 360), "TOTAL TTC : 1 500,00 €", fill="black", font=big)
    img.save(path)


def has(text: str, *patterns: str) -> bool:
    t = text.lower().replace(" ", " ").replace("\xa0", " ")
    return all(re.search(p, t) for p in patterns)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--moteur", choices=["principal", "secours"], required=True)
    ap.add_argument("--config", default="config.toml", help="configuration de base (moteurs d'IA)")
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="verif-agent-"))
    base = Path(args.config).read_text(encoding="utf-8") if Path(args.config).exists() else ""
    (work / "config.toml").write_text(base, encoding="utf-8")
    cfg = load_config(work / "config.toml")
    for k in ("data_dir", "workspace_dir", "knowledge_dir"):  # tout dans le dossier temporaire
        cfg["general"][k] = str(work / k)
        Path(cfg["general"][k]).mkdir(parents=True, exist_ok=True)
    cfg["general"]["mode"] = args.moteur
    cfg["securite"].update(allow_shell=True, confirm_shell=False)  # dossier jetable : l'agent peut tester son code
    cfg["qualite"]["relecture"] = "toujours"
    cfg["connecteurs"] = []
    (Path(cfg["general"]["knowledge_dir"]) / "procedure-sauvegarde.md").write_text(PROCEDURE, encoding="utf-8")

    agent = MILAgent(cfg, confirm=lambda action: True)
    agent.knowledge.index()
    ws = Path(cfg["general"]["workspace_dir"])
    results, report = [], [f"# Vérification réelle — moteur : {args.moteur}\n"]

    def epreuve(titre: str, question: str, check, session: str = "verif", pieces=None) -> str:
        print(f"\n▶ {titre}\n  Question : {question}")
        t0 = time.time()
        reply = agent.ask(session, question, pieces or [])
        # une vraie réponse est enregistrée comme expérience (experience_id > 0) ; un message d'erreur ne l'est pas
        ok = reply.experience_id > 0 and reply.backend == args.moteur and bool(check(reply.text))
        results.append((titre, ok))
        print(f"  {'✅' if ok else '❌'} ({reply.backend}, {time.time() - t0:.0f} s) {reply.notice}")
        print("  " + reply.text[:400].replace("\n", "\n  "))
        report.append(f"## {'✅' if ok else '❌'} {titre}\n\n**Question :** {question}\n\n"
                      f"**Moteur :** {reply.backend} — {time.time() - t0:.0f} s\n\n{reply.text}\n")
        return reply.text

    # 1. Fiabilité : réponse trouvée dans les documents, avec la source
    epreuve("Réponse sourcée depuis les documents internes",
            "Quand a lieu la sauvegarde complète mensuelle et qui la valide ?",
            lambda t: has(t, r"samedi", r"22", r"benali", r"procedure-sauvegarde"))
    # 2. Fiabilité : ne pas inventer
    epreuve("Ne pas inventer une information absente",
            "Quel est le budget informatique 2031 de l'équipe ? Réponds à partir de nos documents.",
            lambda t: has(t, r"(aucun|pas d'information|ne (figure|contient|mentionne)|introuvable|pas trouvé|"
                             r"ne dispose pas|n'apparaît|pas disponible|absent)"))
    # 3. Calcul exact
    epreuve("Calcul exact",
            "Trois consultants facturent 950 € HT par jour pendant 12 jours. Quel est le total TTC avec une TVA de 20 % ?",
            lambda t: has(t, r"41[  .]?040"))
    # 4. Lecture d'une photo de document
    make_invoice(work / "facture.png")
    epreuve("Lecture d'une image (facture)", "Quel est le total TTC de cette facture et son numéro ?",
            lambda t: has(t, r"1[  .]?500", r"2026-118"), pieces=[agent.attach_path(str(work / "facture.png"))])
    # 5. Développement : code + tests réellement exécutés
    epreuve("Développement avec tests exécutés",
            "Crée dans le dossier palindrome/ un module palindrome.py avec une fonction est_palindrome(texte) "
            "qui ignore les espaces, la ponctuation, les accents et la casse, plus un fichier test_palindrome.py "
            "(pytest). Exécute les tests et corrige jusqu'à ce qu'ils passent.",
            lambda t: (ws / "palindrome" / "palindrome.py").exists())
    tests_ok = (ws / "palindrome").exists() and subprocess.run(
        [sys.executable, "-m", "pytest", "-q"], cwd=ws / "palindrome", capture_output=True).returncode == 0
    results.append(("Les tests écrits par l'agent passent réellement (vérifié par ce script)", tests_ok))
    print(f"  {'✅' if tests_ok else '❌'} tests de l'agent relancés indépendamment")
    # 6. Auto-correction : l'utilisateur corrige, l'agent retient
    epreuve("Réponse avant correction", "Quel jour se réunit le comité informatique ?",
            lambda t: has(t, r"mardi"), session="corr-1")
    fb = agent.feedback("corr-1", False, "Depuis janvier 2026, le comité informatique se réunit le jeudi à 14 h.",
                        auteur="verification")
    print(f"  🧠 {fb['message']}")
    epreuve("Correction retenue dans une nouvelle conversation",
            "Rappelle-moi quel jour se réunit le comité informatique.",
            lambda t: has(t, r"jeudi"), session="corr-2")

    agent.close()
    n_ok = sum(ok for _, ok in results)
    summary = f"\nRésultat : {n_ok}/{len(results)} épreuves réussies"
    print(summary)
    report.insert(1, summary.strip() + "\n\n" + "\n".join(f"- {'✅' if ok else '❌'} {t}" for t, ok in results) + "\n")
    out = Path(f"rapport-verification-{args.moteur}.md").resolve()
    out.write_text("\n".join(report), encoding="utf-8")
    print(f"Rapport détaillé : {out}")
    shutil.rmtree(work, ignore_errors=True)
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
