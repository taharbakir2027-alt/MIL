"""Deuxième identification : code à usage unique envoyé par e-mail via Supabase Auth.

Même principe que le portail d'audit : après le mot de passe, Supabase envoie un code à l'adresse du compte ;
MIL le vérifie côté serveur. Le navigateur ne contacte jamais Supabase (politique de sécurité stricte), et la
session Supabase obtenue lors de la vérification est immédiatement fermée : seule la session MIL compte.

API utilisée (client officiel @supabase/auth-js) : POST {url}/auth/v1/otp {email, create_user} ;
POST {url}/auth/v1/verify {email, token, type: "email"} ; POST {url}/auth/v1/logout?scope=local.
"""
from __future__ import annotations

import os
import re

import requests

CODE_RE = re.compile(r"^\d{6,10}$")


class MFAError(Exception):
    """Le service de double authentification n'a pas pu traiter la demande (message destiné à l'utilisateur)."""


class SupabaseOTP:
    name = "supabase"

    def __init__(self, url: str, key: str, create_user: bool = False, timeout: float = 15):
        if not url.startswith("https://") or not key:
            raise ValueError("Supabase : adresse https:// du projet et clé publique requises")
        self.base = url.rstrip("/") + "/auth/v1"
        self.create_user, self.timeout = create_user, timeout
        self.http = requests.Session()
        self.http.headers["apikey"] = key
        if not key.startswith(("sb_publishable_", "sb_secret_")):  # anciennes clés (JWT) : aussi en Bearer
            self.http.headers["Authorization"] = f"Bearer {key}"

    @classmethod
    def from_config(cls, conf: dict) -> "SupabaseOTP":
        return cls(os.environ.get(conf["supabase_url_env"], ""), os.environ.get(conf["supabase_cle_env"], ""),
                   bool(conf.get("creer_utilisateur", False)))

    def _post(self, path: str, body: dict, headers: dict | None = None) -> requests.Response:
        try:
            return self.http.post(self.base + path, json=body, headers=headers, timeout=self.timeout)
        except requests.RequestException as e:
            raise MFAError("Service de double authentification injoignable. Réessayez dans un instant.") from e

    def send(self, email: str) -> None:
        r = self._post("/otp", {"email": email, "create_user": self.create_user, "data": {}})
        if r.status_code == 429:
            raise MFAError("Trop de demandes de code : patientez une minute avant de réessayer.")
        if r.status_code >= 400:
            text = r.text.lower()
            if "signup" in text or "not found" in text or "not allowed" in text:
                raise MFAError("Cette adresse n'est pas enregistrée pour la double authentification : "
                               "l'administrateur doit l'ajouter dans Supabase.")
            raise MFAError(f"Le code n'a pas pu être envoyé (erreur {r.status_code}).")

    def verify(self, email: str, code: str) -> bool:
        code = code.strip().replace(" ", "")
        if not CODE_RE.match(code):
            return False
        r = self._post("/verify", {"email": email, "token": code, "type": "email"})
        if r.status_code >= 500:
            raise MFAError("Service de double authentification indisponible. Réessayez dans un instant.")
        if r.status_code != 200:
            return False
        token = (r.json() or {}).get("access_token")
        if not token:
            return False
        try:  # la session Supabase ne sert qu'à prouver le code : on la ferme aussitôt
            self.http.post(self.base + "/logout?scope=local", headers={"Authorization": f"Bearer {token}"},
                           timeout=self.timeout)
        except requests.RequestException:
            pass
        return True


class NoMFA:
    """Sans deuxième identification : uniquement pour le développement sur le poste (127.0.0.1)."""
    name = "aucune"

    def send(self, email: str) -> None:
        pass

    def verify(self, email: str, code: str) -> bool:
        return True
