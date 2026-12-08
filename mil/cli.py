"""MIL en ligne de commande.

    python -m mil                                   discussion interactive
    python -m mil web                               interface web et API
    python -m mil initialiser                       crée le compte de l'administrateur (une seule fois)
    python -m mil utilisateur ajouter <e-mail> [nom] | lister | reinitialiser <e-mail> | deverrouiller <e-mail> | desactiver <e-mail>
    python -m mil cle creer <nom> | lister | revoquer <n°>
    python -m mil journal [nombre]                  journal de sécurité
"""
from __future__ import annotations

import getpass
import sys
import uuid

from .agent import MILAgent
from .config import load_config

AIDE = """Commandes :
  /statut              état des moteurs d'IA, de la file d'attente et des applications
  /joindre <chemin>    joindre un document ou une photo à la prochaine question (PDF, Word, Excel,
                       PowerPoint, images, code…) · /pieces : voir · /retirer : tout retirer
  /connecteurs [reconnecter]          applications connectées (MCP)
  /mode auto|principal|secours   choisir le moteur pour cette session
  /ton <ton>           changer le ton : professionnel, pedagogique, concis, convivial,
                       technique, ou une description libre (ex. /ton formel pour la direction)
  /relecture toujours|secours|jamais   contrôle qualité avant affichage
  /indexer             (ré)indexer le dossier connaissances/

Apprentissage :
  /bien                         la dernière réponse est juste (elle devient un exemple validé)
  /mal <correction>             la dernière réponse est fausse : MIL en tire une leçon
  /apprendre <texte>            enseigner un texte (ajouté à la base de connaissances)
  /apprendre-fichier <chemin>   enseigner un fichier de l'espace de travail (pdf, md, txt…)
  /apprendre-web <sujet|URL>    apprendre sur Internet (fiche conservée pour l'usage hors ligne)
  /veille                       mettre à jour les sujets de veille de la configuration
  /regle <texte>                ajouter une règle permanente   · /regles · /oublier-regle <n°>
  /lecons [proposee|archivee]   lister les leçons  · /valider <n°> · /oublier <n°>
  /consolider                   autocritique de la mémoire (fusion des doublons, contradictions)
  /documents [filtre]           documents de la base de connaissances
  /archiver-doc <chemin>        retirer un document périmé (déplacé dans connaissances/_archives/)
  /exporter [tout]              exporter les réponses validées (JSONL) pour affiner un modèle
  /apprentissage                bilan de ce que MIL a appris
  /plustard <question> mettre une question en attente pour le moteur principal
  /sync                traiter la file d'attente (serveur principal revenu)
  /nouveau             nouvelle conversation
  /quitter             sortir"""


def _confirm(action: str) -> bool:
    return input(f"\n⚠  MIL veut {action}\n   Autoriser ? [o/N] ").strip().lower() in {"o", "oui", "y"}


def _print_status(agent: MILAgent) -> None:
    s = agent.status()
    p, c = s["principal"], s["secours"]
    print(f"  Mode          : {s['mode']}")
    print(f"  Principal     : {'✔' if p['ok'] else '✘'} {p['modele']} — {p['etat']}")
    print(f"  Secours       : {'✔' if c['ok'] else '✘'} {c['modele']} — {c['etat']}")
    print(f"  Recherche web : {'configurée' if s['recherche_web'] else 'non configurée'}   ·   "
          f"Relecture : {s['relecture']}   ·   En attente : {s['file_attente']}")
    for x in s["connecteurs"]:
        etat = f"✔ {x['outils']} outil(s)" if x["connecte"] else f"✘ {x['erreur']}"
        print(f"  Application   : {x['nom']} ({x['type']}) — {etat}")
    for name in s["api_externes"]:
        print(f"  API externe   : {name}")


AUTEUR = f"cli:{getpass.getuser()}"


def _lessons(agent, session, arg):
    statut = arg if arg in ("proposee", "archivee") else "active"
    items = agent.learning.lessons(statut)
    if not items:
        print(f"Aucune leçon ({statut}).")
    for x in items:
        print(f"  L{x['id']} [{x['type']}, {x['origine']}, utilisée {x['utilisations']}×] {x['texte']}")


def _rules(agent, session, arg):
    rules = agent.learning.rules()
    print("\n".join(f"  R{i} {t}" for i, t in rules) if rules else "Aucune règle.")


def _print_result(r: dict):
    print(r["message"])


def _consolidate(agent, session, arg):
    print("Consolidation de la mémoire en cours…")
    r = agent.consolidate()
    print(f"{r['fusions']} fusion(s), {r['archivees']} leçon(s) archivée(s).")
    for x in r["remarques"]:
        print(f"  • {x}")


def _export(agent, session, arg):
    path, n = agent.export_training(include_auto=(arg == "tout"))
    print(f"{n} exemple(s) exporté(s) dans {path}")


def _stats(agent, session, arg):
    s = agent.learning.stats()
    print(f"  Règles actives        : {s['regles']}")
    print(f"  Leçons actives        : {s['lecons']}  (en attente de validation : {s['lecons_proposees']})")
    print(f"  Expériences           : {s['experiences']}  (validées 👍 : {s['validees']}, corrigées 👎 : {s['corrigees']})")


def _documents(agent, session, arg):
    root = agent.knowledge.root
    files = sorted(str(f.relative_to(root)) for f in root.rglob("*")
                   if f.is_file() and "_archives" not in f.relative_to(root).parts and arg.lower() in str(f).lower())
    print("\n".join(f"  {f}" for f in files[-100:]) or "Aucun document.")


def _num(arg: str) -> int:
    return int(arg.strip().lstrip("RrLl"))


LEARNING_COMMANDS = {
    "/bien": lambda a, s, arg: _print_result(a.feedback(s, True, auteur=AUTEUR)),
    "/mal": lambda a, s, arg: _print_result(a.feedback(s, False, arg, auteur=AUTEUR)),
    "/apprendre": lambda a, s, arg: print(f"Appris : {a.teach_text(arg, AUTEUR).name}" if arg
                                          else "Usage : /apprendre <texte>"),
    "/apprendre-fichier": lambda a, s, arg: print(f"Appris : {a.teach_file(arg, AUTEUR).name}"),
    "/apprendre-web": lambda a, s, arg: _print_result(a.learn_web(arg, AUTEUR)) if arg
                                        else print("Usage : /apprendre-web <sujet ou URL>"),
    "/veille": lambda a, s, arg: [_print_result(r) for r in a.veille()] or print("Aucun sujet de veille configuré."),
    "/regle": lambda a, s, arg: print(f"Règle R{a.learning.add_rule(arg, AUTEUR)} ajoutée." if arg
                                      else "Usage : /regle <texte>"),
    "/regles": _rules,
    "/oublier-regle": lambda a, s, arg: print("Règle retirée." if a.learning.forget_rule(_num(arg)) else "Introuvable."),
    "/lecons": _lessons,
    "/valider": lambda a, s, arg: print("Leçon activée." if a.learning.set_lesson_status(_num(arg), "active")
                                        else "Introuvable."),
    "/oublier": lambda a, s, arg: print("Leçon archivée." if a.learning.set_lesson_status(_num(arg), "archivee")
                                        else "Introuvable."),
    "/consolider": _consolidate,
    "/exporter": _export,
    "/apprentissage": _stats,
    "/documents": _documents,
    "/archiver-doc": lambda a, s, arg: print(f"Document archivé : {a.archive_document(arg.strip())}"),
}


def chat(agent: MILAgent) -> None:
    session = uuid.uuid4().hex[:8]
    pending = []  # pièces jointes pour la prochaine question
    print("MIL — assistant IA de MIL Solutions. Tapez /aide pour les commandes.")
    _print_status(agent)
    while True:
        try:
            text = input("\nvous › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.startswith("/"):
            cmd, _, arg = text.partition(" ")
            if cmd in ("/quitter", "/exit", "/q"):
                return
            elif cmd == "/aide":
                print(AIDE)
            elif cmd == "/statut":
                _print_status(agent)
            elif cmd == "/mode" and arg in ("auto", "principal", "secours"):
                agent.mode = arg
                print(f"Mode : {arg}")
            elif cmd == "/joindre" and arg:
                try:
                    a = agent.attach_path(arg.strip().strip('"'))
                    pending.append(a)
                    print(f"📎 {a.name} ({a.kind}) joint à la prochaine question." + "".join(f"\n   {n}" for n in a.notes))
                except (OSError, ValueError, ImportError) as e:
                    print(f"Impossible de joindre ce fichier : {e}")
            elif cmd == "/pieces":
                print("\n".join(f"  📎 {a.name} ({a.kind})" for a in pending) or "Aucune pièce jointe.")
            elif cmd == "/retirer":
                pending.clear()
                print("Pièces jointes retirées.")
            elif cmd == "/connecteurs":
                if arg.strip() == "reconnecter" and agent.connectors:
                    print("Reconnexion des applications…")
                    agent.connectors.reconnect(agent.cfg["connecteurs"])
                st = agent.connectors.status() if agent.connectors else []
                if not st:
                    print("Aucune application configurée (section [[connecteurs]] de config.toml).")
                for c in st:
                    etat = f"connectée, {c['outils']} outil(s)" if c["connecte"] else f"erreur : {c['erreur']}"
                    print(f"  {c['nom']} ({c['type']}) — {etat}")
            elif cmd == "/ton":
                print(f"Ton : {agent.set_tone(session, arg)}" if arg else f"Ton actuel : {agent.tone(session)}")
            elif cmd == "/relecture" and arg in ("toujours", "secours", "jamais"):
                agent.relecture = arg
                print(f"Relecture : {arg}")
            elif cmd in LEARNING_COMMANDS:
                try:
                    LEARNING_COMMANDS[cmd](agent, session, arg)
                except Exception as e:  # une commande ratée ne doit pas fermer la session
                    print(f"Erreur : {e}")
            elif cmd == "/indexer":
                n, r = agent.knowledge.index()
                print(f"{n} fichier(s) indexé(s), {r} retiré(s).")
            elif cmd == "/plustard" and arg:
                print(f"Question n°{agent.queue(arg)} mise en attente.")
            elif cmd == "/sync":
                done = agent.sync_queue()
                if not done:
                    print("Rien traité (serveur principal injoignable ou file vide).")
                for q, a in done:
                    print(f"\n❓ {q}\n💬 {a}")
            elif cmd == "/nouveau":
                session = uuid.uuid4().hex[:8]
                print("Nouvelle conversation.")
            else:
                print(AIDE)
            continue
        print("  … analyse" + (", puis contrôle qualité" if agent.relecture != "jamais" else "") + " en cours")
        reply = agent.ask(session, text, list(pending))
        pending.clear()
        if reply.notice:
            print(f"  ({reply.notice})")
        tag = {"principal": "MIL", "secours": "MIL (secours)"}.get(reply.backend, "✘")
        print(f"\n{tag} ›\n{reply.text}")
        for a in reply.appris:
            print(f"  🧠 {a}")
        if reply.experience_id:
            print("  (/bien si la réponse est juste, /mal <correction> sinon : MIL apprend de votre avis)")


def _accounts(cfg: dict):
    from .accounts import Accounts
    sec = cfg["securite"]
    return Accounts(cfg["general"]["data_dir"], sec["administrateur"])


def _initialiser(cfg: dict) -> None:
    """Crée le compte de l'administrateur. Le mot de passe initial est saisi (ou lu dans MIL_MOT_DE_PASSE_INITIAL),
    jamais écrit dans le code ni dans la configuration ; il devra être changé à la première connexion."""
    import os
    acc = _accounts(cfg)
    pw = os.environ.get("MIL_MOT_DE_PASSE_INITIAL") or getpass.getpass(
        f"Mot de passe initial de l'administrateur {acc.admin_id} : ")
    if not os.environ.get("MIL_MOT_DE_PASSE_INITIAL") and pw != getpass.getpass("Confirmez : "):
        raise SystemExit("Erreur : les deux mots de passe diffèrent.")
    try:
        acc.bootstrap_admin(pw)
    except ValueError as e:
        raise SystemExit(f"Erreur : {e}")
    acc.log("console", "installation", "administrateur_cree", acc.admin_id)
    print(f"Administrateur {acc.admin_id} créé. À la première connexion : code de vérification, puis "
          "changement obligatoire du mot de passe.")


def _admin_command(cfg: dict, argv: list[str]) -> None:
    """Gestion des comptes et des clés d'API, sur le serveur (accès réservé à l'administrateur système)."""
    acc = _accounts(cfg)
    what, action = argv[0], (argv[1] if len(argv) > 1 else "lister")
    names = [x for x in argv[2:] if not x.startswith("--")]
    try:
        if what == "utilisateur" and action == "ajouter" and names:
            uid, temp = acc.add_user(names[0], " ".join(names[1:]))
            acc.log("console", "administrateur", "utilisateur_cree", names[0])
            print(f"Compte n°{uid} créé. Mot de passe temporaire (à transmettre par un canal sûr, "
                  f"changement obligatoire à la 1re connexion) :\n\n  {temp}\n")
        elif what == "utilisateur" and action == "lister":
            for u in acc.users():
                etat = "désactivé" if not u["actif"] else "verrouillé" if u["verrouille"] else \
                    "mot de passe à changer" if u["doit_changer"] else "actif"
                print(f"  {u['id']:>3}  {u['identifiant']:<32} {u['role']:<7} {etat}")
        elif what == "utilisateur" and action == "reinitialiser" and names:
            temp = acc.reset_password(names[0])
            acc.log("console", "administrateur", "mot_de_passe_reinitialise", names[0])
            print(f"Nouveau mot de passe temporaire pour {names[0]} :\n\n  {temp}\n")
        elif what == "utilisateur" and action == "deverrouiller" and names:
            ok = acc.unlock(names[0])
            acc.log("console", "administrateur", "compte_deverrouille", names[0])
            print("Compte déverrouillé." if ok else "Compte introuvable.")
        elif what == "utilisateur" and action in ("desactiver", "activer") and names:
            print("Fait." if acc.set_active(names[0], action == "activer") else "Compte introuvable.")
        elif what == "cle" and action == "creer" and names:
            kid, key = acc.create_api_key(" ".join(names))
            acc.log("console", "administrateur", "cle_api_creee", f"n°{kid}")
            print(f"Clé n°{kid} créée. Conservez-la, elle ne sera plus affichée :\n\n  {key}\n")
        elif what == "cle" and action == "lister":
            for k in acc.api_keys():
                print(f"  {k['id']:>3}  {k['prefixe']}…  {k['nom']:<30} {'révoquée' if k['revoquee'] else 'active'}")
        elif what == "cle" and action == "revoquer" and names:
            print("Clé révoquée." if acc.revoke_api_key(int(names[0])) else "Clé introuvable ou déjà révoquée.")
        elif what == "journal":
            import datetime as dt
            for e in reversed(acc.journal(int(names[0]) if names else 50)):
                print(f"  {dt.datetime.fromtimestamp(e['ts']):%d/%m %H:%M:%S}  {e['ip']:<15} {e['acteur']:<28} "
                      f"{e['evenement']}  {e['detail']}")
        else:
            print(__doc__)
    except ValueError as e:
        raise SystemExit(f"Erreur : {e}")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    cfg = load_config()
    if argv and argv[0] == "web":
        from .web import serve
        serve(cfg)
        return
    if argv and argv[0] == "initialiser":
        _initialiser(cfg)
        return
    if argv and argv[0] in ("utilisateur", "cle", "journal"):
        _admin_command(cfg, argv)
        return
    if argv:
        print(__doc__)
        raise SystemExit(f"Commande inconnue : {argv[0]}")
    agent = MILAgent(cfg, confirm=_confirm)
    agent.knowledge.index()
    try:
        chat(agent)
    finally:
        agent.close()


if __name__ == "__main__":
    main()
