"""Routeur de MIL : moteur principal (serveur d'IA) et moteur de secours (poste), basculement automatique.

Chaque tour : contexte appris (règles, leçons, expériences) → réponse → contrôle qualité → apprentissage.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import attachments as att_mod
from . import quality
from .attachments import Attachment
from .backends.base import EngineUnavailable
from .backends.openai_backend import make_engine
from .connectivity import Connectivity
from .knowledge import KnowledgeBase
from .learning import Learning
from .memory import Memory
from .prompts import (CONSOLIDATION_SCHEMA, CONSOLIDATION_SYSTEM, LESSON_SCHEMA, LESSON_SYSTEM,
                      RESEARCH_SYSTEM, describe_tone, system_prompt)
from .tools import RestrictedTools, ToolBox


@dataclass
class Reply:
    text: str
    backend: str                  # "principal", "secours" ou "aucun"
    notice: str = ""              # message d'information (bascule, erreur...)
    sources: list[dict] = field(default_factory=list)
    qualite: quality.QualityReport | None = None
    experience_id: int = 0        # pour le retour 👍/👎 de l'utilisateur
    appris: list[str] = field(default_factory=list)  # ce que MIL a appris pendant ce tour


VISION_PROMPT = ("Décris précisément ce document ou cette image : recopie mot pour mot tout texte lisible "
                 "(titres, chiffres, tableaux, légendes), décris les graphiques (axes, valeurs), schémas, photos et "
                 "éléments visuels importants. N'invente rien ; signale ce qui est illisible ou incertain.")
WEB_TOOLS = {"rechercher_web", "lire_page_web", "date_heure"}


def _now() -> str:
    return dt.datetime.now().strftime("%d/%m/%Y %H:%M")


class MILAgent:
    def __init__(self, cfg: dict, confirm=None, principal=None, secours=None, connectivity=None, connectors=None):
        g, a = cfg["general"], cfg["apprentissage"]
        self.cfg = cfg
        self.mode = g["mode"]
        self.max_iter = g["max_tool_iterations"]
        self.history_turns = g["historique_tours"]
        self.default_tone = cfg["style"]["ton"]
        self.structure = cfg["style"]["structure"]
        self.relecture = cfg["qualite"]["relecture"]
        self.capture_web = a["capture_web"]
        self.autocritique = a["lecons_autocritique"]
        self.memory = Memory(g["data_dir"])
        self.knowledge = KnowledgeBase(g["data_dir"], g["knowledge_dir"])
        self.learning = Learning(g["data_dir"], g["knowledge_dir"], self.knowledge, a["validation_humaine"])
        if connectors is None and cfg["connecteurs"]:
            from .connectors import MCPManager
            connectors = MCPManager(cfg["connecteurs"], g["data_dir"])
        self.connectors = connectors
        self.tools = ToolBox(cfg, self.memory, self.knowledge, confirm, connectors)
        self.tools.learning = self.learning
        self.principal = principal or make_engine(cfg["moteurs"]["principal"], "principal")
        self.secours = secours or make_engine(cfg["moteurs"]["secours"], "secours")
        # « En ligne » = le serveur d'IA principal répond (test HTTP avec cache).
        self.net = connectivity or Connectivity(self.principal.health_url, g["verification_ttl_s"])

    # ======================================================================= réglages
    def status(self) -> dict:
        reachable = self.net.is_online(force=True)
        p_ok, p_msg = self.principal.status() if reachable else (False, "serveur principal injoignable")
        s_ok, s_msg = self.secours.status()
        return {"mode": self.mode, "serveur_principal": reachable,
                "principal": {"ok": p_ok, "modele": self.principal.model, "etat": p_msg},
                "secours": {"ok": s_ok, "modele": self.secours.model, "etat": s_msg},
                "recherche_web": bool(self.tools.search_url),
                "file_attente": len(self.memory.pending()), "relecture": self.relecture,
                "apprentissage": self.learning.stats(),
                "connecteurs": self.connectors.status() if self.connectors else [],
                "api_externes": [x["nom"] for x in self.cfg["api_externes"]]}

    def close(self) -> None:
        if self.connectors:
            self.connectors.close()

    # ======================================================================= pièces jointes
    def attach_bytes(self, name: str, data: bytes) -> Attachment:
        """Enregistre un fichier reçu (ex. téléversé) dans l'espace de travail, puis le prépare."""
        safe = re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "fichier"
        folder = Path(self.tools.workspace) / "pieces"
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{safe}"
        dest.write_bytes(data)
        try:
            a = att_mod.load(dest, safe)
        except Exception:
            dest.unlink(missing_ok=True)  # fichier refusé : il ne reste pas sur le serveur
            raise
        a.path = dest
        return a

    def attach_path(self, path: str) -> Attachment:
        src = Path(path).expanduser()
        if not src.is_file():
            raise FileNotFoundError(f"fichier introuvable : {path}")
        return self.attach_bytes(src.name, src.read_bytes())

    def _attachment_note(self, atts: list[Attachment]) -> str:
        rel = [f"{a.name} (copie : {a.path.relative_to(self.tools.workspace)})" for a in atts if a.path]
        return "Pièces jointes : " + "; ".join(rel)

    def _attachment_context(self, engine, atts: list[Attachment]) -> tuple[str, list[str]]:
        """Texte des pièces jointes + images. Un moteur sans vision reçoit une description des images."""
        budget = int(engine.num_ctx * 1.5)  # ≈ moitié du contexte, en caractères
        parts, images, per = [], [], max(2_000, budget // max(len(atts), 1))
        for a in atts:
            pics = [a.b64] if a.kind == "image" else (
                att_mod.pdf_page_images(a.data) if a.kind == "pdf" and att_mod.is_scanned(a) else [])
            if pics and engine.native_vision:
                images += pics
                body = a.text or "(image transmise au modèle)"
            elif pics:
                body = engine.describe_images(pics, VISION_PROMPT)
            else:
                body = a.text
            if len(body) > per:
                body = body[:per] + f"\n[… document tronqué : {len(body) - per} caractères non transmis]"
            parts.append(f"### {a.name}\n{body}")
        return "## Contenu des pièces jointes\n" + "\n\n".join(parts), images

    def tone(self, session: str) -> str:
        return self.memory.get_setting(session, "ton") or self.default_tone

    def set_tone(self, session: str, ton: str) -> str:
        ton = ton.strip() or self.default_tone
        self.memory.set_setting(session, "ton", ton)
        return describe_tone(ton)

    def _principal_available(self) -> bool:
        if self.mode == "secours":
            return False
        return self.mode == "principal" or self.net.is_online()

    def _should_review(self, backend: str) -> bool:
        return self.relecture == "toujours" or (self.relecture == "secours" and backend == "secours")

    # ======================================================================= un tour
    def ask(self, session: str, text: str, attachments: list[Attachment] | None = None) -> Reply:
        atts = attachments or []
        notice = "; ".join(n for a in atts for n in a.notes)
        self.tools.reset_sources()
        if self._principal_available():
            try:
                return self._run(self.principal, session, text, atts, notice)
            except EngineUnavailable as e:
                if e.network:
                    self.net.mark_offline()
                if self.mode == "principal":
                    return Reply(f"Moteur principal indisponible : {e}", "aucun", "erreur")
                if self.tools.side_effects:
                    return self._interrupted(session, text, e)
                notice = "; ".join(x for x in (notice, f"Serveur principal indisponible ({e}) → moteur de secours.") if x)
                self.tools.reset_sources()
        try:
            return self._run(self.secours, session, text, atts, notice)
        except EngineUnavailable as e:
            if self.tools.side_effects:
                return self._interrupted(session, text, e)
            return Reply(f"Aucun moteur d'IA disponible. {e}", "aucun", notice)

    def _run(self, engine, session: str, text: str, atts: list[Attachment], notice: str) -> Reply:
        learned, exp_sources = self.learning.context_block(text, session, include_rules=True)
        system = system_prompt(self.tone(session), self.structure) + ("\n\n" + learned if learned else "")
        att_context, images = self._attachment_context(engine, atts) if atts else ("", [])
        prompt = text + (f"\n\n{self._attachment_note(atts)}\n\n{att_context}" if atts else "")
        draft = engine.run_turn(self.memory.recent_turns(session, self.history_turns), prompt, system,
                                self.tools, self.max_iter, images=images)
        return self._finish(session, text, draft, engine, [a.source() for a in atts] + self.tools.sources + exp_sources,
                            notice, atts, att_context, images)

    def _interrupted(self, session: str, text: str, error) -> Reply:
        """Moteur interrompu APRÈS avoir agi : ne pas tout relancer (actions en double)."""
        done = "\n".join(f"- {a}" for a in self.tools.side_effects)
        msg = (f"Le traitement a été interrompu ({error}) alors que ces actions avaient déjà été effectuées :\n"
               f"{done}\n\nPour ne pas les exécuter une seconde fois, la demande n'a pas été relancée "
               "automatiquement. Vérifiez le résultat de ces actions, puis indiquez ce qu'il reste à faire.")
        self._record(session, text, msg, "aucun")
        return Reply(msg, "aucun", "interrompu après des actions", quality.dedupe(self.tools.sources))

    def _finish(self, session, question, draft, engine, sources, notice, atts=None, att_context="",
                images=None) -> Reply:
        backend = engine.name
        sources = quality.dedupe(sources)
        if atts:  # l'historique garde la trace des pièces jointes
            question = f"{question}\n[Pièces jointes : {att_mod.describe_list(atts)}]"
        if self._should_review(backend):
            final, report = quality.review(engine, question, draft, sources, describe_tone(self.tone(session)),
                                           att_context, images)
        else:
            final = draft
            report = quality.QualityReport(False, non_verifiees=quality.unverified_citations(draft, sources),
                                           note="désactivée dans la configuration",
                                           alertes=quality.unsupported_claims(draft, sources))
        self._record(session, question, final, backend)

        # --- apprentissage automatique ------------------------------------------------
        appris = []
        eid = self.learning.record_experience(session, question, final, backend, report.verdict,
                                              report.confiance)
        self.memory.set_setting(session, "derniere_experience", str(eid))
        if self.autocritique:
            for lecon in report.lecons:
                self.learning.add_lesson(lecon, "erreur", "autocritique", f"relecteur ({backend})", question)
                appris.append(f"Leçon (autocritique) : {lecon}")
        if backend == "secours" and not atts and self._needs_recheck(report):
            self.memory.enqueue(question, kind="verification")
            appris.append("Réponse du moteur de secours incertaine : elle sera revérifiée par le moteur principal "
                          "dès son retour (/sync), et la réponse validée servira d'exemple.")
        if self.capture_web:
            path = self._capture_web(question, sources)
            if path:
                appris.append(f"Pages web lues conservées pour l'usage hors ligne : {path.name}")

        review_failed = self._should_review(backend) and not report.effectuee
        substantive = ("## " in final or sources or report.problemes or report.non_verifiees or report.alertes
                       or report.verdict != "valide" or review_failed)
        numbers = [int(n) for n in re.findall(r"^## (\d+)\.", final, re.M)]
        section = report.as_markdown(sources, max(numbers, default=4) + 1)
        shown = final + (section if self.structure and substantive else "")
        return Reply(shown, backend, notice, sources, report, eid, appris)

    def _needs_recheck(self, report: quality.QualityReport) -> bool:
        """Faut-il faire revérifier par le moteur principal une réponse du moteur de secours ?

        Uniquement en mode auto (panne) : en mode « secours » choisi pour la confidentialité (données qui ne
        doivent pas quitter le poste), rien n'est envoyé au serveur principal, même plus tard."""
        policy = self.cfg["apprentissage"]["reverifier_hors_ligne"]
        if self.mode != "auto" or policy == "jamais":
            return False
        return policy == "toutes" or not report.effectuee or report.confiance in ("faible", "moyenne")

    def _record(self, session: str, question: str, answer: str, backend: str) -> None:
        self.memory.add_turn(session, "user", question, backend)
        self.memory.add_turn(session, "assistant", answer, backend)

    def _capture_web(self, question: str, sources: list[dict]) -> Path | None:
        """Conserve les extraits des pages web lues pour les réutiliser sans Internet."""
        cited = [s for s in sources if s["type"] == "web" and s.get("cite") and s.get("extrait")]
        if not cited:
            return None
        body = "\n\n".join(f"> {s['extrait']}\n\nSource : {s.get('titre') or 'page web'} — {s['ref']}" for s in cited)
        return self.learning.save_note("web/auto", question[:80], body, {
            "source": "pages web lues par MIL", "date": _now(), "question": question[:200].replace("\n", " ")})

    # ======================================================================= apprentissage
    def _structured(self, system: str, content: str, schema: dict) -> dict:
        """Appel JSON : moteur principal si disponible, sinon moteur de secours."""
        if self._principal_available():
            try:
                return self.principal.structured(system, content, schema)
            except EngineUnavailable as e:
                if e.network:
                    self.net.mark_offline()
        return self.secours.structured(system, content, schema)

    def feedback(self, session: str, positive: bool, correction: str = "", auteur: str = "",
                 experience_id: int = 0) -> dict:
        """Retour de l'utilisateur sur une réponse : 👍 (exemple validé) ou 👎 + correction (leçon)."""
        eid = experience_id or int(self.memory.get_setting(session, "derniere_experience") or 0)
        exp = self.learning.experience(eid)
        if not exp or exp["session"] != session:
            return {"ok": False, "message": "Aucune réponse à évaluer."}
        if positive:
            self.learning.rate(eid, 1)
            return {"ok": True, "message": "Merci : cette réponse servira d'exemple validé pour les questions proches."}
        correction = correction.strip()
        self.learning.rate(eid, -1, correction)
        if not correction:
            return {"ok": True, "message": "Réponse marquée comme incorrecte. Ajoutez une correction pour que "
                                           "l'agent en tire une leçon."}
        try:
            data = self._structured(LESSON_SYSTEM, f"Question : {exp['question']}\n\nRéponse de l'assistant :\n"
                                    f"{exp['reponse'][:4000]}\n\nCorrection de l'utilisateur :\n{correction}",
                                    LESSON_SCHEMA)
            texte, type_ = data["lecon"].strip(), data["type"]
        except Exception:  # sans moteur disponible, on garde la correction brute
            texte, type_ = f"Pour « {exp['question'][:120]} » : {correction}", "erreur"
        lid = self.learning.add_lesson(texte, type_, "correction", auteur or session, exp["question"])
        # La conversation en cours tient compte de la correction, quel que soit le moteur.
        self.memory.add_turn(session, "user", f"[Correction] {correction}", "feedback")
        self.memory.add_turn(session, "assistant", "Correction prise en compte.", "feedback")
        statut = "en attente de validation" if self.learning.validation_humaine else "active"
        return {"ok": True, "message": f"Leçon n°{lid} apprise ({statut}) : {texte}", "lecon": texte}

    def archive_document(self, chemin: str) -> Path:
        """Retire un document périmé de la base de connaissances (déplacé dans _archives/, non indexé)."""
        root = Path(self.knowledge.root).resolve()
        src = (root / chemin).resolve()
        if root not in src.parents or not src.is_file() or "_archives" in src.relative_to(root).parts:
            raise FileNotFoundError(f"document introuvable dans la base de connaissances : {chemin}")
        dest = root / "_archives" / src.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(src, dest)
        self.knowledge.index()
        return dest

    def teach_text(self, texte: str, auteur: str, titre: str = "") -> Path:
        titre = titre or texte.strip().splitlines()[0][:80]
        return self.learning.save_note("appris", titre, texte, {
            "source": "texte fourni par un utilisateur", "auteur": auteur, "date": _now()})

    def teach_file(self, chemin: str, auteur: str) -> Path:
        src = self.tools._safe_path(chemin)
        if not src.is_file():
            raise FileNotFoundError(f"fichier introuvable dans l'espace de travail : {chemin}")
        dest_dir = Path(self.knowledge.root) / "appris" / "fichiers"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{src.name}"
        shutil.copy2(src, dest)
        self.knowledge.index()
        return dest

    def teach_bytes(self, name: str, data: bytes, auteur: str) -> Path:
        """Ajoute un fichier reçu (ex. par l'API) à la base de connaissances, puis l'indexe."""
        from .knowledge import INDEXED_EXT
        safe = re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "document.txt"
        if Path(safe).suffix.lower() not in INDEXED_EXT:
            raise ValueError(f"format non indexable : {Path(safe).suffix or 'sans extension'}")
        if len(data) > att_mod.MAX_FILE_BYTES:
            raise ValueError("fichier trop volumineux (30 Mo maximum)")
        dest = Path(self.knowledge.root) / "appris" / "fichiers" / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{safe}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        self.knowledge.index()
        return dest

    def learn_web(self, sujet: str, auteur: str) -> dict:
        """Apprend un sujet (ou une page) sur Internet et en fait une fiche disponible hors ligne."""
        is_url = bool(re.match(r"^https?://", sujet.strip()))
        if not self.tools.search_url and not is_url:
            return {"ok": False, "message": "Aucun moteur de recherche configuré ([internet] recherche_url) : "
                                            "indiquez l'adresse d'une page à apprendre."}
        if not self._principal_available():
            qid = self.memory.enqueue(sujet, kind="recherche")
            return {"ok": False, "message": f"Serveur principal indisponible : recherche n°{qid} mise en attente "
                                            "(/sync à son retour)."}
        self.tools.reset_sources()
        try:
            fiche = self.principal.run_turn([], f"Sujet ou page à étudier : {sujet}", RESEARCH_SYSTEM,
                                            RestrictedTools(self.tools, WEB_TOOLS), self.max_iter)
        except EngineUnavailable as e:
            if e.network:
                self.net.mark_offline()
            qid = self.memory.enqueue(sujet, kind="recherche")
            return {"ok": False, "message": f"Serveur principal indisponible ({e}) : recherche n°{qid} mise en attente."}
        web = quality.dedupe([s for s in self.tools.sources if s["type"] == "web"])
        if not web:
            return {"ok": False, "message": "Recherche impossible : aucune page n'a pu être consultée "
                                            "(Internet indisponible ?)."}
        if web:
            fiche += "\n\n## Pages consultées (traçabilité automatique)\n" + "\n".join(
                f"- {s.get('titre') or 'page'} — {s['ref']}" for s in web)
        path = self.learning.save_note("web", sujet[:80], fiche, {
            "source": "recherche Internet par MIL", "sujet": sujet[:200].replace("\n", " "),
            "demande_par": auteur, "date": _now()})
        return {"ok": True, "message": f"Fiche apprise : {path.name} ({len(web)} page(s) consultée(s)).",
                "chemin": str(path)}

    def veille(self) -> list[dict]:
        """Met à jour les fiches des sujets de veille définis dans la configuration."""
        return [self.learn_web(s, "veille automatique") for s in self.cfg["apprentissage"]["sujets_veille"]]

    def consolidate(self) -> dict:
        """Autocritique de la mémoire : fusionne les doublons, archive le superflu, signale les contradictions."""
        lessons = self.learning.lessons("active")
        if len(lessons) < 2:
            return {"fusions": 0, "archivees": 0, "remarques": ["Pas assez de leçons à consolider."]}
        listing = "\n".join(f"{x['id']}. [{x['type']}] {x['texte']}" for x in lessons[:300])
        data = self._structured(CONSOLIDATION_SYSTEM, listing, CONSOLIDATION_SCHEMA)
        ids, used, fusions = {x["id"] for x in lessons}, set(), 0
        for f in data.get("fusions", []):
            remp = [i for i in f.get("remplace", []) if i in ids and i not in used]
            if not remp or not f.get("texte", "").strip():
                continue  # une « fusion » qui ne remplace rien serait une information nouvelle : refusée
            self.learning.add_lesson(f["texte"], f.get("type", "methode"), "consolidation", "consolidation",
                                     statut="active")
            for i in remp:
                self.learning.set_lesson_status(i, "archivee")
            used.update(remp)
            fusions += 1
        archived = [i for i in data.get("archiver", []) if i in ids and i not in used]
        for i in archived:
            self.learning.set_lesson_status(i, "archivee")
        return {"fusions": fusions, "archivees": len(archived) + len(used), "remarques": data.get("remarques", [])}

    def export_training(self, include_auto: bool = False) -> tuple[Path, int]:
        path = Path(self.tools.workspace) / f"entrainement-{dt.datetime.now():%Y%m%d-%H%M%S}.jsonl"
        n = self.learning.export_training(path, system_prompt(self.default_tone, self.structure), include_auto)
        return path, n

    # ======================================================================= file d'attente
    def queue(self, question: str) -> int:
        return self.memory.enqueue(question)

    def sync_queue(self) -> list[tuple[str, str]]:
        """Au retour du serveur principal : traite les questions, recherches et vérifications en attente."""
        if self.mode == "secours" or not self.net.is_online(force=True):
            return []
        done = []
        for qid, sujet in self.memory.pending(kind="recherche"):
            r = self.learn_web(sujet, "file d'attente")
            if not r["ok"]:
                break
            self.memory.answer_queued(qid, r["message"])
            done.append((f"[Recherche] {sujet}", r["message"]))
        for kind, label in (("question", ""), ("verification", "[Vérification d'une réponse hors ligne] ")):
            for qid, question in self.memory.pending(kind=kind):
                self.tools.reset_sources()
                try:
                    reply = self._run(self.principal, f"{kind}-{qid}", question, [], "")
                except EngineUnavailable:
                    return done
                self.memory.answer_queued(qid, reply.text)
                done.append((label + question, reply.text))
        return done
