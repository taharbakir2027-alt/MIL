"""Éléments communs aux moteurs d'IA de MIL (serveurs hébergés par vous : aucun service externe imposé)."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

THINK_RE = re.compile(r"<think>.*?</think>", re.S)


class EngineUnavailable(Exception):
    """Le moteur n'a pas pu répondre."""

    def __init__(self, message: str, network: bool = True):
        super().__init__(message)
        self.network = network  # True : serveur injoignable (coupure réseau, serveur arrêté)


def is_local_url(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host in ("localhost", ""):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return host.endswith(".local")


def clean(text: str | None) -> str:
    return THINK_RE.sub("", text or "").strip()


def complete_json(data: dict, schema: dict) -> dict:
    """Tolérance : une liste omise par un modèle = liste vide ; un champ requis manquant = erreur."""
    props = schema.get("properties", {})
    for k in schema.get("required", []):
        if k not in data and props.get(k, {}).get("type") == "array":
            data[k] = []
    missing = [k for k in schema.get("required", []) if k not in data]
    if missing:
        raise ValueError(f"réponse JSON incomplète ({', '.join(missing)})")
    return data


def extract_json(text: str) -> dict:
    """Premier objet JSON d'un texte (pour les serveurs sans sortie JSON contrainte)."""
    import json
    text = clean(text)
    start = text.find("{")
    if start < 0:
        raise ValueError("aucun JSON dans la réponse")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj
