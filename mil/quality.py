"""Contrôle qualité : traçabilité des sources, vérification des citations, relecture critique."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .prompts import REVIEW_SCHEMA, REVIEW_SYSTEM

URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+")
FILE_RE = re.compile(r"[\w\-./]+\.(?:md|txt|pdf|csv|json|py|html?|xml|ya?ml|toml|rst|docx?|xlsx?)\b", re.I)
TEST_CLAIM_RE = re.compile(
    r"\btests?\b[^.\n]{0,40}\b(passent|réussi|réussissent|sont (tous )?(verts|ok|passés|réussis)|fonctionnent)"
    r"|\ball tests pass|\b\d+ passed\b|\btous les tests\b[^.\n]{0,20}\b(passent|réussi)", re.I)
CONFIANCE = {"elevee": "élevée", "moyenne": "moyenne", "faible": "faible"}


def dedupe(sources: list[dict]) -> list[dict]:
    seen, out = set(), []
    for s in sources:
        key = (s["type"], s["ref"])
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def describe_source(s: dict) -> str:
    if s["type"] == "web":
        return f"Web — {s.get('titre') or 'page'} : {s['ref']}" + ("" if s.get("cite", True) else " (consultée)")
    if s["type"] == "piece_jointe":
        return f"Pièce jointe — {s['ref']}"
    if s["type"] == "commande":
        first = (s.get("extrait") or "").split("\n", 1)[0]
        return f"Commande exécutée — `{s['ref'][:80]}` ({first})"
    if s["type"] == "modification":
        return f"Fichier {s.get('extrait', 'modifié')} — {s['ref']}"
    if s["type"] == "application":
        return f"Application connectée — {s['ref']}"
    if s["type"] == "experience":
        return f"Expérience passée — {s['ref']} : « {s['extrait'][:80]} »"
    label = {"document": "Document interne", "fichier": "Fichier de travail", "memoire": "Mémoire de l'équipe"}
    if s["type"] == "memoire":
        return f"{label['memoire']} — {s['ref']} : « {s['extrait'][:80]} »"
    return f"{label.get(s['type'], s['type'])} — {s['ref']}"


def _norm_url(u: str) -> str:
    return u.rstrip(".,;:/").lower()


def unverified_citations(answer: str, sources: list[dict]) -> list[str]:
    """Références (fichiers, URL) citées dans la réponse mais jamais consultées pendant le tour."""
    urls = {_norm_url(s["ref"]) for s in sources if s["type"] == "web"}
    files = {PurePosixPath(s["ref"]).name.lower() for s in sources
             if s["type"] in ("document", "fichier", "piece_jointe", "modification")}
    bad = []
    for u in URL_RE.findall(answer):
        nu = _norm_url(u)
        if not any(nu == k or nu.startswith(k) or k.startswith(nu) for k in urls):
            bad.append(u)
    for f in FILE_RE.findall(answer):
        if f.lower().startswith(("http", "www.")) or "://" in f:
            continue
        if PurePosixPath(f).name.lower() not in files:
            bad.append(f)
    return sorted(set(bad))


def unsupported_claims(answer: str, sources: list[dict]) -> list[str]:
    """Contrôle déterministe : une réussite de tests annoncée doit correspondre à une commande réussie tracée."""
    alerts = []
    if TEST_CLAIM_RE.search(answer):
        ran = [s for s in sources if s["type"] == "commande"]
        if not any(s.get("code") == 0 for s in ran):
            alerts.append("la réponse annonce des tests réussis, mais aucune exécution réussie n'a été tracée "
                          "pendant l'échange" + (" (les commandes lancées ont échoué)" if ran else ""))
    return alerts


@dataclass
class QualityReport:
    effectuee: bool
    verdict: str = "valide"
    confiance: str = ""
    problemes: list[str] = field(default_factory=list)
    non_verifiees: list[str] = field(default_factory=list)
    note: str = ""
    lecons: list[str] = field(default_factory=list)  # leçons tirées de l'autocritique
    alertes: list[str] = field(default_factory=list)  # contrôles automatiques non satisfaits

    def as_markdown(self, sources: list[dict], number: int = 5) -> str:
        lines = ["", "---", f"## {number}. Contrôle qualité"]
        if self.effectuee:
            etat = {"valide": "validée sans modification", "corrige": "corrigée après relecture",
                    "signale": "non corrigée, points à vérifier ci-dessous"}[self.verdict]
            lines.append(f"- **Relecture critique** : réponse {etat}.")
            if self.confiance:
                lines.append(f"- **Niveau de confiance** : {CONFIANCE.get(self.confiance, self.confiance)}.")
            for p in self.problemes:
                lines.append(f"- Point relevé : {p}")
        else:
            lines.append(f"- **Relecture critique** : non effectuée{(' (' + self.note + ')') if self.note else ''}.")
        n = len(sources)
        lines.append(f"- **Sources consultées et tracées** : {n}" + (" — réponse fondée sur les connaissances "
                                                                    "générales du modèle." if n == 0 else " :"))
        for s in sources[:10]:
            lines.append("  - " + describe_source(s))
        if n > 10:
            lines.append(f"  - … et {n - 10} autre(s)")
        for a in self.alertes:
            lines.append(f"- ⚠ **Contrôle automatique** : {a}.")
        if self.non_verifiees:
            lines.append("- ⚠ **Références citées mais non consultées pendant l'échange** (à vérifier) : "
                         + ", ".join(self.non_verifiees))
        return "\n".join(lines)


def build_review_request(question: str, draft: str, sources: list[dict], unverified: list[str],
                         tone: str) -> str:
    ev = [{k: (v[:800] if isinstance(v, str) else v) for k, v in s.items()} for s in sources[:15]]
    return (
        f"## Question de l'utilisateur\n{question}\n\n"
        f"## Ton demandé\n{tone}\n\n"
        f"## Éléments réellement consultés pendant l'échange ({len(sources)})\n"
        f"{json.dumps(ev, ensure_ascii=False, indent=1) if ev else 'Aucun.'}\n\n"
        f"## Contrôles automatiques\n"
        f"- Références citées mais absentes des éléments consultés : {', '.join(unverified) if unverified else 'aucune'}\n"
        f"- Alertes : {'; '.join(unsupported_claims(draft, sources)) or 'aucune'}\n\n"
        f"## Brouillon à vérifier\n{draft}"
    )


def review(backend, question: str, draft: str, sources: list[dict], tone: str,
           extra: str = "", images: list[str] | None = None) -> tuple[str, QualityReport]:
    """Relit le brouillon avec le même moteur. Retourne (réponse finale, rapport).

    `extra` et `images` : les pièces jointes, pour que le relecteur voie ce que l'agent a vu."""
    unverified = unverified_citations(draft, sources)
    content = build_review_request(question, draft, sources, unverified, tone)
    if extra:
        content = extra + "\n\n" + content
    try:
        data = backend.structured(REVIEW_SYSTEM, content, REVIEW_SCHEMA, images=images or None)
        verdict = data["verdict"]
        if verdict not in ("valide", "corrige"):
            raise ValueError("verdict de relecture invalide")
        final = data.get("reponse_finale", "").strip() if verdict == "corrige" else ""
    except Exception as e:  # la relecture ne doit jamais bloquer la réponse
        return draft, QualityReport(False, non_verifiees=unverified, note=f"relecteur indisponible : {e}",
                                    alertes=unsupported_claims(draft, sources))
    final = final or draft
    report_alerts = unsupported_claims(final or draft, sources)
    if final != draft:
        verdict = "corrige"
    elif verdict == "corrige":  # problèmes relevés mais pas de version corrigée fournie
        verdict = "signale"
    report = QualityReport(True, verdict, data.get("confiance", ""),
                           list(data.get("problemes", []))[:8], unverified_citations(final, sources),
                           lecons=[str(x) for x in data.get("lecons", [])][:2] if verdict != "valide" else [],
                           alertes=report_alerts)
    return final, report
