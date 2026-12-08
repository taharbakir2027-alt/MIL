"""Chargement de la configuration (config.toml, avec valeurs par défaut)."""
from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "general": {
        "mode": "auto",  # auto | principal | secours
        "langue": "fr",
        "data_dir": "donnees",
        "workspace_dir": "espace_travail",
        "knowledge_dir": "connaissances",
        "max_tool_iterations": 30,
        "historique_tours": 12,
        "verification_ttl_s": 30,
    },
    "moteurs": {
        # Moteur principal : modèle puissant sur le serveur d'IA de MIL.
        "principal": {"type": "ollama", "url": "http://localhost:11434", "modele": "qwen3:32b",
                      "modele_vision": "qwen2.5vl:32b", "vision": False, "num_ctx": 32768, "delai_s": 900,
                      "cle_api_env": ""},
        # Moteur de secours : modèle plus léger sur le poste, utilisé si le serveur principal est injoignable.
        "secours": {"type": "ollama", "url": "http://localhost:11434", "modele": "qwen3:8b",
                    "modele_vision": "qwen2.5vl:7b", "vision": False, "num_ctx": 16384, "delai_s": 600,
                    "cle_api_env": ""},
    },
    "internet": {"recherche_url": "", "lecture_pages": True, "hotes_internes_autorises": []},
    "style": {"ton": "professionnel", "structure": True},
    "qualite": {"relecture": "toujours"},
    "apprentissage": {"validation_humaine": False, "lecons_autocritique": True, "capture_web": True,
                      "reverifier_hors_ligne": "incertaines", "sujets_veille": []},
    "securite": {"allow_shell": False, "confirm_shell": True, "delai_commande_s": 300,
                 "administrateur": "t.bakir@tb.tn", "session_inactivite_min": 30, "session_max_h": 8},
    "double_authentification": {"mode": "supabase", "supabase_url_env": "SUPABASE_URL",
                                "supabase_cle_env": "SUPABASE_CLE", "creer_utilisateur": False},
    "outils": {"navigateur": ""},
    "connecteurs": [],
    "api_externes": [],
    "web": {"host": "127.0.0.1", "port": 8765, "cookie_securise": False, "proxy_de_confiance": False,
            "origines_autorisees": [], "limite_requetes_minute": 60},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | os.PathLike | None = None) -> dict:
    path = Path(path or os.environ.get("AGENT_CONFIG", "config.toml"))
    cfg = DEFAULTS
    if path.exists():
        with open(path, "rb") as f:
            cfg = _merge(DEFAULTS, tomllib.load(f))
    base = path.resolve().parent
    for key in ("data_dir", "workspace_dir", "knowledge_dir"):
        p = Path(cfg["general"][key])
        if not p.is_absolute():
            p = base / p
        p.mkdir(parents=True, exist_ok=True)
        cfg["general"][key] = str(p)
    return cfg
