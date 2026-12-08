"""Moteur Ollama (https://ollama.com) : modèles open-weight sur votre serveur ou votre poste."""
from __future__ import annotations

import json

import requests

from .base import EngineUnavailable, clean, complete_json, is_local_url


class OllamaBackend:
    def __init__(self, conf: dict, name: str, session: requests.Session | None = None):
        self.name = name
        self.host = conf["url"].rstrip("/")
        self.model = conf["modele"]
        self.vision_model = conf.get("modele_vision", "")
        self.native_vision = bool(conf.get("vision", False))
        self.num_ctx = int(conf.get("num_ctx", 16384))
        self.timeout = float(conf.get("delai_s", 600))
        self.http = session or requests.Session()
        self.http.trust_env = not is_local_url(self.host)  # serveur local : jamais via un proxy Internet

    @property
    def health_url(self) -> str:
        return f"{self.host}/api/tags"

    def status(self) -> tuple[bool, str]:
        try:
            r = self.http.get(self.health_url, timeout=5)
            r.raise_for_status()
        except requests.RequestException:
            return False, f"serveur injoignable ({self.host})"
        names = {m.get("name", "") for m in r.json().get("models", [])}
        base = self.model if ":" in self.model else f"{self.model}:latest"
        if self.model not in names and base not in names:
            return False, f"modèle « {self.model} » absent — sur le serveur : ollama pull {self.model}"
        return True, f"{self.model} prêt"

    def _chat(self, payload: dict) -> dict:
        payload.setdefault("options", {})["num_ctx"] = self.num_ctx
        try:
            r = self.http.post(f"{self.host}/api/chat", json={"stream": False, **payload}, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as e:
            raise EngineUnavailable(f"serveur d'IA « {self.name} » injoignable ({self.host})") from e
        if r.status_code >= 400:
            raise EngineUnavailable(f"serveur d'IA « {self.name} » : erreur {r.status_code} {r.text[:200]}",
                                    network=r.status_code >= 500)
        return r.json()["message"]

    def run_turn(self, history: list[dict], user_text: str, system: str, toolbox, max_iter: int,
                 images: list[str] | None = None) -> str:
        user = {"role": "user", "content": user_text}
        if images and self.native_vision:
            user["images"] = images
        msgs = [{"role": "system", "content": system}, *history, user]
        tools = toolbox.to_ollama()
        for i in range(max_iter + 1):
            payload = {"model": self.model, "messages": msgs}
            if i < max_iter:
                payload["tools"] = tools
            msg = self._chat(payload)
            msgs.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                return clean(msg.get("content")) or "(pas de réponse)"
            for call in calls:
                fn = call.get("function", {})
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = None
                out, _, imgs = toolbox.run_full(fn.get("name", ""), args)
                tool_msg = {"role": "tool", "content": out, "tool_name": fn.get("name", "")}
                if imgs and self.native_vision:
                    tool_msg["images"] = [d for _, d in imgs]
                elif imgs:
                    out += "\n\n[Description de l'image]\n" + self.describe_images([d for _, d in imgs], TOOL_IMAGE_PROMPT)
                    tool_msg["content"] = out
                msgs.append(tool_msg)
        return "(limite d'itérations atteinte)"

    def describe_images(self, images_b64: list[str], instruction: str) -> str:
        model = self.vision_model or (self.model if self.native_vision else "")
        if not model:
            return "(image non analysable : aucun modèle de vision configuré pour ce moteur)"
        out = []
        for i, img in enumerate(images_b64, 1):  # une image à la fois : plus fiable
            try:
                text = clean(self._chat({"model": model, "messages": [
                    {"role": "user", "content": instruction, "images": [img]}]}).get("content"))
            except EngineUnavailable as e:
                text = f"(échec de l'analyse d'image : {e})"
            out.append(f"[Image {i}] {text}" if len(images_b64) > 1 else text)
        return "\n\n".join(out)

    def structured(self, system: str, content: str, schema: dict, images: list[str] | None = None) -> dict:
        user = {"role": "user", "content": content}
        if images and self.native_vision:
            user["images"] = images
        msg = self._chat({"model": self.model, "format": schema,
                          "messages": [{"role": "system", "content": system}, user]})
        return complete_json(json.loads(clean(msg.get("content"))), schema)


TOOL_IMAGE_PROMPT = ("Décris précisément ce que montre cette image : textes lisibles (recopiés mot pour mot), "
                     "chiffres, mise en page, couleurs, éléments d'interface, défauts visibles. N'invente rien ; "
                     "signale ce qui est illisible.")
