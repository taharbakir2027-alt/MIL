"""Détection de la connexion Internet (avec cache pour ne pas ralentir chaque requête)."""
from __future__ import annotations

import threading
import time

import requests


class Connectivity:
    def __init__(self, url: str, ttl_s: float = 30, timeout_s: float = 3):
        self.url = url
        self.ttl_s = ttl_s
        self.timeout_s = timeout_s
        self._state: bool | None = None
        self._checked_at = 0.0
        self._lock = threading.Lock()

    def is_online(self, force: bool = False) -> bool:
        with self._lock:
            if not force and self._state is not None and time.monotonic() - self._checked_at < self.ttl_s:
                return self._state
            try:
                # N'importe quelle réponse HTTP (même 404) prouve que le service est joignable.
                requests.head(self.url, timeout=self.timeout_s, allow_redirects=False)
                self._state = True
            except requests.RequestException:
                self._state = False
            self._checked_at = time.monotonic()
            return self._state

    def mark_offline(self) -> None:
        """Appelé quand un appel cloud échoue pour cause réseau."""
        with self._lock:
            self._state = False
            self._checked_at = time.monotonic()
