"""Outils de MIL, exécutés sur son serveur, identiques pour les deux moteurs (principal et secours)."""
from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import os
import socket
import io
import json
import re
import subprocess
from urllib.parse import urljoin, urlsplit

import requests
from pathlib import Path
from typing import Callable

# Définitions (nom, description, schéma JSON) ; converties au format « function » dans to_ollama().
TOOL_DEFS: list[dict] = [
    {
        "name": "rechercher_documents",
        "description": "Recherche plein texte dans la base de connaissances locale (documents de l'équipe). "
        "À utiliser pour toute question sur les procédures, projets ou documents internes.",
        "input_schema": {
            "type": "object",
            "properties": {"requete": {"type": "string", "description": "Mots-clés à chercher"}},
            "required": ["requete"],
        },
    },
    {
        "name": "memoriser",
        "description": "Enregistre une information durable (préférence, décision, fait) dans la mémoire locale.",
        "input_schema": {
            "type": "object",
            "properties": {"contenu": {"type": "string"}, "tags": {"type": "string"}},
            "required": ["contenu"],
        },
    },
    {
        "name": "rappeler",
        "description": "Cherche dans la mémoire locale les informations enregistrées auparavant.",
        "input_schema": {
            "type": "object",
            "properties": {"requete": {"type": "string"}},
            "required": ["requete"],
        },
    },
    {
        "name": "corriger_note",
        "description": "Corrige une note de la mémoire (numéro N… donné par rappeler) quand l'utilisateur "
        "rectifie une information enregistrée, ou qu'une source plus fiable et plus récente la contredit. "
        "L'ancienne version est conservée dans l'historique.",
        "input_schema": {
            "type": "object",
            "properties": {"numero": {"type": "integer"}, "contenu": {"type": "string",
                                                                   "description": "Nouvelle version complète"},
                           "raison": {"type": "string"}},
            "required": ["numero", "contenu", "raison"],
        },
    },
    {
        "name": "oublier_note",
        "description": "Retire de la mémoire une note fausse ou périmée (numéro N… donné par rappeler), à la "
        "demande de l'utilisateur ou si elle est démontrée fausse. Elle reste consultable dans l'historique.",
        "input_schema": {
            "type": "object",
            "properties": {"numero": {"type": "integer"}, "raison": {"type": "string"}},
            "required": ["numero", "raison"],
        },
    },
    {
        "name": "signaler_document",
        "description": "Signale qu'un document de la base de connaissances contient une information inexacte "
        "ou périmée. Le signalement est rappelé lors des questions sur ce sujet et visible des responsables.",
        "input_schema": {
            "type": "object",
            "properties": {"document": {"type": "string", "description": "Nom du fichier"},
                           "probleme": {"type": "string",
                                        "description": "Ce qui est faux et l'information correcte, avec sa source"}},
            "required": ["document", "probleme"],
        },
    },
    {
        "name": "lister_fichiers",
        "description": "Liste les fichiers d'un dossier de l'espace de travail.",
        "input_schema": {
            "type": "object",
            "properties": {"chemin": {"type": "string", "description": "Chemin relatif, '.' par défaut"}},
            "required": [],
        },
    },
    {
        "name": "lire_fichier",
        "description": "Lit un fichier texte de l'espace de travail.",
        "input_schema": {
            "type": "object",
            "properties": {"chemin": {"type": "string"}},
            "required": ["chemin"],
        },
    },
    {
        "name": "ecrire_fichier",
        "description": "Crée ou remplace un fichier texte dans l'espace de travail.",
        "input_schema": {
            "type": "object",
            "properties": {"chemin": {"type": "string"}, "contenu": {"type": "string"}},
            "required": ["chemin", "contenu"],
        },
    },
    {
        "name": "modifier_fichier",
        "description": "Modifie un fichier de l'espace de travail en remplaçant un passage exact par un autre. "
        "Le passage 'ancien' doit apparaître une seule fois : inclure assez de contexte. Préférer cet outil à "
        "ecrire_fichier pour modifier un fichier existant (code, configuration, texte).",
        "input_schema": {
            "type": "object",
            "properties": {"chemin": {"type": "string"}, "ancien": {"type": "string"},
                           "nouveau": {"type": "string"}},
            "required": ["chemin", "ancien", "nouveau"],
        },
    },
    {
        "name": "rechercher_fichiers",
        "description": "Recherche une expression régulière dans les fichiers texte de l'espace de travail "
        "(code source, configuration…). Retourne fichier:ligne: contenu.",
        "input_schema": {
            "type": "object",
            "properties": {"motif": {"type": "string", "description": "Expression régulière (Python)"},
                           "dossier": {"type": "string", "description": "Dossier relatif, '.' par défaut"}},
            "required": ["motif"],
        },
    },
    {
        "name": "zoomer_image",
        "description": "Agrandit une zone d'une image de l'espace de travail (photo, plan, capture, graphique, "
        "page de PDF rendue) pour lire un détail : petit texte, chiffre, légende. Coordonnées en fractions de "
        "0 à 1 depuis le coin supérieur gauche. À utiliser dès qu'un détail visuel est incertain.",
        "input_schema": {
            "type": "object",
            "properties": {"chemin": {"type": "string"}, "gauche": {"type": "number"},
                           "haut": {"type": "number"}, "droite": {"type": "number"},
                           "bas": {"type": "number"}},
            "required": ["chemin", "gauche", "haut", "droite", "bas"],
        },
    },
    {
        "name": "apercu_page",
        "description": "Affiche le rendu réel d'une page HTML de l'espace de travail (ou d'une application "
        "locale sur http://localhost) et renvoie une capture d'écran ainsi que les erreurs de la console. "
        "Indispensable pour vérifier visuellement un design ou une interface avant de la livrer.",
        "input_schema": {
            "type": "object",
            "properties": {"cible": {"type": "string", "description": "Chemin HTML relatif ou URL localhost"},
                           "largeur": {"type": "integer", "description": "1280 par défaut ; 390 pour mobile"},
                           "hauteur": {"type": "integer", "description": "800 par défaut"},
                           "pleine_page": {"type": "boolean"}},
            "required": ["cible"],
        },
    },
    {
        "name": "rechercher_web",
        "description": "Recherche sur Internet (moteur de recherche configuré pour MIL). Retourne titres, adresses "
        "et résumés. À utiliser pour l'actualité et toute information susceptible d'avoir changé ; lire ensuite "
        "les pages utiles avec lire_page_web.",
        "input_schema": {
            "type": "object",
            "properties": {"requete": {"type": "string"}},
            "required": ["requete"],
        },
    },
    {
        "name": "lire_page_web",
        "description": "Lit le contenu textuel d'une page web publique (ou d'un PDF en ligne) à partir de son adresse.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "date_heure",
        "description": "Donne la date et l'heure locales actuelles.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "calculer",
        "description": "Évalue une expression arithmétique (ex. '(12.5*3)/7').",
        "input_schema": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
    },
]

SHELL_DEF = {
    "name": "executer_commande",
    "description": "Exécute une commande shell dans l'espace de travail (soumis à confirmation) : lancer "
    "des tests, installer des dépendances, exécuter un programme, utiliser git… Retourne le code retour et "
    "les sorties.",
    "input_schema": {
        "type": "object",
        "properties": {"commande": {"type": "string"}},
        "required": ["commande"],
    },
}

MAX_OUTPUT = 20_000
JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate(schema: dict, args: dict) -> str:
    """Contrôle minimal des arguments (requis, types). Retourne un message d'erreur ou ''."""
    props = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if k not in args]
    if missing:
        return f"argument(s) manquant(s) : {', '.join(missing)}"
    for k, v in args.items():
        t = props.get(k, {}).get("type")
        py = JSON_TYPES.get(t) if isinstance(t, str) else None
        if py and (not isinstance(v, py) or (t in ("integer", "number") and isinstance(v, bool))):
            return f"argument « {k} » : type {t} attendu"
    return ""


class ToolBox:
    def __init__(self, cfg: dict, memory, knowledge, confirm: Callable[[str], bool] | None = None,
                 connectors=None):
        self.workspace = Path(cfg["general"]["workspace_dir"]).resolve()
        self.memory = memory
        self.knowledge = knowledge
        self.allow_shell = cfg["securite"]["allow_shell"]
        self.confirm_shell = cfg["securite"]["confirm_shell"]
        self.confirm = confirm  # None => pas d'interaction possible (ex. interface web)
        self.sources: list[dict] = []  # traçabilité : ce qui a été réellement consulté pendant le tour
        self.side_effects: list[str] = []
        self.connectors = connectors   # applications connectées (MCP)
        self.learning = None           # renseigné par l'agent (signalement de documents)
        self.browser_path = cfg["outils"]["navigateur"] or None
        self.shell_timeout = cfg["securite"]["delai_commande_s"]
        net = cfg["internet"]
        self.search_url = net["recherche_url"]
        self.read_pages = net["lecture_pages"]
        self.internal_hosts = set(net["hotes_internes_autorises"])
        self.apis = {a["nom"]: a for a in cfg["api_externes"]}  # API d'autres applications (déclarées)

    def reset_sources(self) -> None:
        self.sources = []
        self.side_effects: list[str] = []  # actions déjà effectuées pendant le tour (à ne pas refaire)

    def definitions(self) -> list[dict]:
        """Liste triée et stable des outils disponibles."""
        defs = [d for d in TOOL_DEFS if (d["name"] != "rechercher_web" or self.search_url)
                and (d["name"] != "lire_page_web" or self.read_pages)]
        defs += [SHELL_DEF] if self.allow_shell else []
        if self.apis:
            defs.append(api_tool_def(self.apis))
        if self.connectors:
            defs = defs + self.connectors.tool_defs()
        return sorted(defs, key=lambda d: d["name"])

    def _schema(self, name: str) -> dict | None:
        return next((d["input_schema"] for d in self.definitions() if d["name"] == name), None)

    def to_ollama(self) -> list[dict]:
        return [
            {"type": "function", "function": {"name": t["name"], "description": t["description"],
                                               "parameters": t["input_schema"]}}
            for t in self.definitions()
        ]

    # ------------------------------------------------------------------
    def run(self, name: str, args: dict | None) -> tuple[str, bool]:
        """Exécute un outil. Retourne (résultat texte, est_une_erreur)."""
        out, err, _ = self.run_full(name, args)
        return out, err

    def run_full(self, name: str, args: dict | None) -> tuple[str, bool, list[tuple[str, str]]]:
        """Exécute un outil. Retourne (texte, est_une_erreur, images [(type MIME, base64)])."""
        args = args or {}
        if not isinstance(args, dict):
            return "Arguments invalides (objet JSON attendu).", True, []
        schema = self._schema(name)
        if schema is None:
            return f"Outil inconnu : {name}", True, []
        problem = validate(schema, args)
        if problem:
            return f"Arguments invalides pour {name} : {problem}", True, []
        if self.connectors and self.connectors.owns(name):
            return self._run_connector(name, args)
        try:
            out = getattr(self, f"_t_{name}")(**args)
        except TypeError as e:
            return f"Arguments invalides pour {name} : {e}", True, []
        except Exception as e:  # l'agent doit voir l'erreur pour se corriger
            return f"Erreur : {e}", True, []
        out, images = out if isinstance(out, tuple) else (out, [])
        return _clip(out), False, images

    def _run_connector(self, name: str, args: dict):
        writes = self.connectors.needs_confirmation(name)
        if writes:
            summary = f"utiliser l'application : {name}({json.dumps(args, ensure_ascii=False)[:300]})"
            if self.confirm is None or not self.confirm(summary):
                return ("Action refusée : elle nécessite une confirmation de l'utilisateur (possible en ligne de "
                        "commande, ou réglez « confirmer » dans config.toml)."), True, []
        out, err, images = self.connectors.call(name, args)
        if writes:
            self.side_effects.append(f"action dans l'application : {name}({json.dumps(args, ensure_ascii=False)[:200]})")
        self.sources.append({"type": "application", "ref": name.replace("__", " · ", 1), "extrait": out[:800]})
        return _clip(out), err, images

    def _safe_path(self, rel: str) -> Path:
        p = (self.workspace / rel).resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise PermissionError("Accès refusé : chemin hors de l'espace de travail")
        return p

    # --- implémentations --------------------------------------------------
    def _t_rechercher_documents(self, requete: str) -> str:
        hits = self.knowledge.search(requete)
        self.sources += [{"type": "document", "ref": h["source"], "extrait": h["extrait"]} for h in hits]
        return json.dumps(hits, ensure_ascii=False) if hits else "Aucun document trouvé."

    def _t_memoriser(self, contenu: str, tags: str = "") -> str:
        self.memory.add_note(contenu, tags)
        return "Mémorisé."

    def _t_rappeler(self, requete: str) -> str:
        notes = self.memory.search_notes_full(requete)
        self.sources += [{"type": "memoire", "ref": f"note N{n['id']} du {n['date']}", "extrait": n["contenu"]}
                         for n in notes]
        return "\n".join(f"- [N{n['id']}, {n['date']}] {n['contenu']}" for n in notes) if notes \
            else "Rien trouvé en mémoire."

    def _t_corriger_note(self, numero: int, contenu: str, raison: str) -> str:
        if not self.memory.correct_note(numero, contenu, raison):
            raise ValueError(f"note N{numero} introuvable")
        self.side_effects.append(f"note N{numero} corrigée")
        return f"Note N{numero} corrigée (ancienne version conservée dans l'historique)."

    def _t_oublier_note(self, numero: int, raison: str) -> str:
        if not self.memory.forget_note(numero, raison):
            raise ValueError(f"note N{numero} introuvable")
        self.side_effects.append(f"note N{numero} retirée")
        return f"Note N{numero} retirée de la mémoire (conservée dans l'historique)."

    def _t_signaler_document(self, document: str, probleme: str) -> str:
        if self.learning is None:
            raise RuntimeError("signalement indisponible")
        lid = self.learning.add_lesson(f"Le document « {document} » est inexact ou périmé : {probleme}", "erreur",
                                       "signalement", "agent", document)
        return f"Signalement enregistré (leçon L{lid}). Un responsable peut archiver ou corriger le document."

    def _t_lister_fichiers(self, chemin: str = ".") -> str:
        p = self._safe_path(chemin)
        items = sorted(p.iterdir())
        return "\n".join(f"{'[dossier] ' if i.is_dir() else ''}{i.relative_to(self.workspace)}" for i in items) or "(vide)"

    def _t_lire_fichier(self, chemin: str) -> str:
        p = self._safe_path(chemin)
        text = p.read_text(encoding="utf-8", errors="replace")
        self.sources.append({"type": "fichier", "ref": str(p.relative_to(self.workspace)), "extrait": text[:800]})
        return text

    def _t_modifier_fichier(self, chemin: str, ancien: str, nouveau: str) -> str:
        p = self._safe_path(chemin)
        text = p.read_text(encoding="utf-8")
        n = text.count(ancien)
        if n != 1:
            raise ValueError(f"le passage à remplacer apparaît {n} fois (il doit apparaître exactement une fois)")
        p.write_text(text.replace(ancien, nouveau, 1), encoding="utf-8")
        rel = str(p.relative_to(self.workspace))
        self.sources.append({"type": "modification", "ref": rel, "extrait": "modifié"})
        self.side_effects.append(f"fichier modifié : {rel}")
        return f"Fichier modifié : {rel}"

    def _t_rechercher_fichiers(self, motif: str, dossier: str = ".") -> str:
        rx = re.compile(motif)
        root, hits = self._safe_path(dossier), []
        for f in sorted(root.rglob("*")):
            if not f.is_file() or any(part in SKIP_DIRS for part in f.parts) or f.stat().st_size > 2_000_000:
                continue
            try:
                lines = f.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(self.workspace)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n[… limité à 200 résultats]"
        return "\n".join(hits) or "Aucun résultat."

    def _t_zoomer_image(self, chemin: str, gauche: float, haut: float, droite: float, bas: float):
        from PIL import Image

        p = self._safe_path(chemin)
        if p.suffix.lower() == ".pdf":
            raise ValueError("pour un PDF, utilisez d'abord le rendu des pages (pièce jointe) ou une capture")
        img = Image.open(p)
        w, h = img.size
        box = [max(0.0, min(1.0, v)) for v in (gauche, haut, droite, bas)]
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError("zone vide : il faut gauche < droite et haut < bas")
        crop = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
        scale = min(4.0, 1568 / max(crop.size))
        if scale > 1:
            crop = crop.resize((int(crop.size[0] * scale), int(crop.size[1] * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        crop.convert("RGB").save(buf, "PNG")
        return (f"Zone agrandie de {p.name} ({crop.size[0]}×{crop.size[1]} px).",
                [("image/png", base64.standard_b64encode(buf.getvalue()).decode())])

    def _t_apercu_page(self, cible: str, largeur: int = 1280, hauteur: int = 800, pleine_page: bool = False):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError("aperçu indisponible : installez Playwright (pip install playwright, puis "
                               "playwright install chromium)")
        if re.match(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?(/|$)", cible):
            url = cible
        elif "://" in cible:
            raise PermissionError("seules les pages de l'espace de travail et http://localhost sont autorisées")
        else:
            url = self._safe_path(cible).as_uri()
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=self.browser_path)
            try:
                page = browser.new_page(viewport={"width": max(320, min(largeur, 2560)),
                                                  "height": max(320, min(hauteur, 2000))})
                page.on("console", lambda m: m.type == "error" and errors.append(m.text))
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url, wait_until="networkidle", timeout=20_000)
                png = page.screenshot(full_page=pleine_page)
            finally:
                browser.close()
        shots = self.workspace / "apercus"
        shots.mkdir(exist_ok=True)
        out = shots / f"{Path(cible).stem or 'page'}-{largeur}.png"
        out.write_bytes(png)
        report = (f"Capture de {cible} en {largeur}×{hauteur}"
                  f"{' (page entière)' if pleine_page else ''}, enregistrée dans {out.relative_to(self.workspace)}.\n"
                  + ("Erreurs de la console :\n- " + "\n- ".join(errors[:20]) if errors
                     else "Aucune erreur dans la console."))
        return report, [("image/png", base64.standard_b64encode(png).decode())]

    def _t_ecrire_fichier(self, chemin: str, contenu: str) -> str:
        p = self._safe_path(chemin)
        p.parent.mkdir(parents=True, exist_ok=True)
        existed = p.exists()
        p.write_text(contenu, encoding="utf-8")
        rel = str(p.relative_to(self.workspace))
        self.sources.append({"type": "modification", "ref": rel, "extrait": "remplacé" if existed else "créé"})
        self.side_effects.append(f"fichier {'remplacé' if existed else 'créé'} : {rel}")
        return f"Fichier écrit : {rel} ({len(contenu)} caractères)"

    def _t_rechercher_web(self, requete: str) -> str:
        try:
            r = requests.get(self.search_url, params={"q": requete, "format": "json", "language": "fr"}, timeout=20)
            r.raise_for_status()
            results = r.json().get("results", [])[:8]
        except (requests.RequestException, ValueError) as e:
            raise RuntimeError(f"recherche web impossible (Internet ou moteur de recherche indisponible) : {e}")
        self.sources += [{"type": "web", "ref": x.get("url", ""), "titre": x.get("title", ""),
                          "extrait": x.get("content", "")[:300], "cite": False} for x in results if x.get("url")]
        return "\n\n".join(f"{i}. {x.get('title', '')}\n   {x.get('url', '')}\n   {x.get('content', '')[:300]}"
                            for i, x in enumerate(results, 1)) or "Aucun résultat."

    def _t_lire_page_web(self, url: str) -> str:
        from .attachments import extract_text
        resp = safe_get(url, self.internal_hosts)
        ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        name = "page.pdf" if ctype == "application/pdf" else ("page.html" if "html" in ctype else "page.txt")
        if not (ctype.startswith("text/") or ctype in ("application/pdf", "application/json", "application/xhtml+xml")):
            raise ValueError(f"type de contenu non pris en charge : {ctype or 'inconnu'}")
        text = re.sub(r"\n\s*\n+", "\n\n", extract_text(name, resp.content) or "").strip()
        title = re.search(r"<title[^>]*>(.*?)</title>", resp.text[:20000], re.S | re.I) if "html" in ctype else None
        titre = re.sub(r"\s+", " ", title.group(1)).strip()[:150] if title else ""
        self.sources.append({"type": "web", "ref": resp.url, "titre": titre, "extrait": text[:1500], "cite": True})
        return f"{titre}\n{resp.url}\n\n{text}" if text else "(page sans texte lisible)"

    def _t_appeler_api(self, api: str, methode: str, chemin: str, parametres: dict | None = None,
                       corps: dict | list | None = None) -> str:
        conf = self.apis.get(api)
        if conf is None:
            raise ValueError(f"API inconnue : {api}")
        methode = methode.upper()
        allowed = [m.upper() for m in conf.get("methodes", ["GET"])]
        if methode not in allowed:
            raise PermissionError(f"méthode {methode} non autorisée pour « {api} » (autorisées : {', '.join(allowed)})")
        if "://" in chemin or chemin.startswith("//") or ".." in chemin.split("/"):
            raise PermissionError("chemin invalide : seul un chemin relatif à l'API déclarée est accepté")
        base = conf["url_base"].rstrip("/")
        url = f"{base}/{chemin.lstrip('/')}"
        write = methode not in ("GET", "HEAD")
        if write and conf.get("confirmer_ecriture", True):
            summary = f"appeler l'API « {api} » : {methode} {chemin} {json.dumps(corps, ensure_ascii=False)[:300] if corps else ''}"
            if self.confirm is None or not self.confirm(summary):
                return "Action refusée : une écriture dans une autre application nécessite une confirmation."
        headers = {k: os.path.expandvars(v) for k, v in conf.get("en_tetes", {}).items()}
        if write:
            self.side_effects.append(f"API « {api} » : {methode} {chemin}")
        try:
            r = requests.request(methode, url, params=parametres or None, json=corps, headers=headers,
                                 timeout=float(conf.get("delai_s", 30)), allow_redirects=False)
        except requests.RequestException as e:
            raise RuntimeError(f"API « {api} » injoignable : {e}")
        try:
            body = json.dumps(r.json(), ensure_ascii=False, indent=1)
        except ValueError:
            body = r.text
        self.sources.append({"type": "application", "ref": f"API {api} · {methode} {chemin}",
                             "extrait": f"HTTP {r.status_code} — {body[:600]}"})
        return f"HTTP {r.status_code}\n{body}"

    def _t_date_heure(self) -> str:
        return dt.datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M:%S %Z")

    def _t_calculer(self, expression: str) -> str:
        import ast
        import operator as op

        ops = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
               ast.Pow: op.pow, ast.Mod: op.mod, ast.FloorDiv: op.floordiv, ast.USub: op.neg, ast.UAdd: op.pos}

        def ev(n):
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
                return n.value
            if isinstance(n, ast.BinOp) and type(n.op) in ops:
                if isinstance(n.op, ast.Pow) and abs(ev(n.right)) > 1000:
                    raise ValueError("exposant trop grand")
                return ops[type(n.op)](ev(n.left), ev(n.right))
            if isinstance(n, ast.UnaryOp) and type(n.op) in ops:
                return ops[type(n.op)](ev(n.operand))
            raise ValueError("expression non autorisée")

        return str(ev(ast.parse(expression, mode="eval").body))

    def _t_executer_commande(self, commande: str) -> str:
        if self.confirm_shell:
            if self.confirm is None or not self.confirm(f"exécuter la commande : {commande}"):
                return "Commande refusée par l'utilisateur."
        self.side_effects.append(f"commande exécutée : {commande[:200]}")
        try:
            r = subprocess.run(commande, shell=True, cwd=self.workspace, capture_output=True, text=True,
                               timeout=self.shell_timeout)
        except subprocess.TimeoutExpired:
            self.sources.append({"type": "commande", "ref": commande[:200], "code": None, "extrait": "délai dépassé"})
            raise
        out = f"code retour {r.returncode}\n--- stdout ---\n{r.stdout}\n--- stderr ---\n{r.stderr}"
        # traçabilité : le relecteur pourra vérifier ce qui a réellement été exécuté et son résultat
        self.sources.append({"type": "commande", "ref": commande[:200], "code": r.returncode,
                             "extrait": _clip(out, 1500, tail=True)})
        return out


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "apercus"}


def _clip(text: str, limit: int = MAX_OUTPUT, tail: bool = False) -> str:
    """Tronque un résultat trop long ; pour une sortie de commande, garder la fin (là où sont les erreurs)."""
    if len(text) <= limit:
        return text
    if tail:
        return "[… début tronqué …]\n" + text[-limit:]
    return text[:limit] + "\n[… tronqué …]"


MAX_PAGE_BYTES = 3 * 1024 * 1024


def _check_public(url: str, allowed_hosts: set[str]) -> None:
    """Refuse les adresses internes (protection SSRF), sauf hôtes explicitement autorisés."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PermissionError("seules les adresses http(s) publiques sont autorisées")
    if parts.hostname in allowed_hosts:
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as e:
        raise RuntimeError(f"adresse introuvable ({parts.hostname}) : pas d'Internet ?") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise PermissionError(f"adresse interne refusée ({parts.hostname})")


def safe_get(url: str, allowed_hosts: set[str], max_redirects: int = 5) -> requests.Response:
    """GET avec contrôle de chaque redirection et taille maximale."""
    for _ in range(max_redirects + 1):
        _check_public(url, allowed_hosts)
        resp = requests.get(url, timeout=20, allow_redirects=False, stream=True,
                            headers={"User-Agent": "MIL/1.0 (assistant documentaire)"})
        if resp.is_redirect or resp.is_permanent_redirect:
            url = urljoin(url, resp.headers.get("Location", ""))
            resp.close()
            continue
        resp.raise_for_status()
        data = bytearray()
        for chunk in resp.iter_content(65536):
            data += chunk
            if len(data) > MAX_PAGE_BYTES:
                break
        resp._content = bytes(data[:MAX_PAGE_BYTES])
        return resp
    raise RuntimeError("trop de redirections")


class RestrictedTools:
    """Vue limitée de la boîte à outils (ex. recherche documentaire : outils web uniquement)."""

    def __init__(self, toolbox: ToolBox, names: set[str]):
        self.tb, self.names = toolbox, names

    def definitions(self) -> list[dict]:
        return [d for d in self.tb.definitions() if d["name"] in self.names]

    def to_ollama(self) -> list[dict]:
        return [t for t in self.tb.to_ollama() if t["function"]["name"] in self.names]

    def run_full(self, name: str, args):
        if name not in self.names:
            return f"Outil non disponible ici : {name}", True, []
        return self.tb.run_full(name, args)


def api_tool_def(apis: dict) -> dict:
    listing = "\n".join(f"- {n} : {a.get('description', '')} (méthodes : {', '.join(a.get('methodes', ['GET']))})"
                        for n, a in sorted(apis.items()))
    return {
        "name": "appeler_api",
        "description": "Appelle l'API d'une autre application de l'entreprise. API disponibles :\n" + listing,
        "input_schema": {
            "type": "object",
            "properties": {
                "api": {"type": "string", "enum": sorted(apis)},
                "methode": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
                "chemin": {"type": "string", "description": "Chemin relatif, ex. clients/42/factures"},
                "parametres": {"type": "object", "description": "Paramètres de requête (facultatif)"},
                "corps": {"type": "object", "description": "Corps JSON pour POST/PUT/PATCH (facultatif)"},
            },
            "required": ["api", "methode", "chemin"],
        },
    }
