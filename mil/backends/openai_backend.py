"""Moteur pour tout serveur au format « Chat Completions » compatible OpenAI, hébergé par vous :
vLLM, llama.cpp (llama-server), LM Studio, LocalAI, Ollama (/v1)… C'est le format standard des
serveurs de modèles open-weight sur GPU."""
from __future__ import annotations

import json
import os

import requests

from .base import EngineUnavailable, clean, complete_json, extract_json, is_local_url
from .ollama_backend import TOOL_IMAGE_PROMPT


def _image_part(b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}


class OpenAICompatBackend:
    def __init__(self, conf: dict, name: str, session: requests.Session | None = None):
        self.name = name
        self.base = conf["url"].rstrip("/")  # ex. http://serveur-ia:8000/v1
        self.model = conf["modele"]
        self.vision_model = conf.get("modele_vision", "")
        self.native_vision = bool(conf.get("vision", False))
        self.num_ctx = int(conf.get("num_ctx", 32768))
        self.timeout = float(conf.get("delai_s", 600))
        self.http = session or requests.Session()
        self.http.trust_env = not is_local_url(self.base)
        key = os.environ.get(conf.get("cle_api_env", "") or "", "")
        if key:
            self.http.headers["Authorization"] = f"Bearer {key}"

    @property
    def health_url(self) -> str:
        return f"{self.base}/models"

    def status(self) -> tuple[bool, str]:
        try:
            r = self.http.get(self.health_url, timeout=5)
            r.raise_for_status()
        except requests.RequestException:
            return False, f"serveur injoignable ({self.base})"
        ids = {m.get("id") for m in r.json().get("data", [])}
        if ids and self.model not in ids:
            return False, f"modèle « {self.model} » non servi (disponibles : {', '.join(sorted(ids))[:200]})"
        return True, f"{self.model} prêt"

    def _complete(self, payload: dict) -> dict:
        try:
            r = self.http.post(f"{self.base}/chat/completions", json=payload, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as e:
            raise EngineUnavailable(f"serveur d'IA « {self.name} » injoignable ({self.base})") from e
        if r.status_code >= 400:
            raise EngineUnavailable(f"serveur d'IA « {self.name} » : erreur {r.status_code} {r.text[:200]}",
                                    network=r.status_code >= 500)
        return r.json()["choices"][0]["message"]

    def run_turn(self, history: list[dict], user_text: str, system: str, toolbox, max_iter: int,
                 images: list[str] | None = None) -> str:
        content = user_text
        if images and self.native_vision:
            content = [{"type": "text", "text": user_text}] + [_image_part(b) for b in images]
        msgs = [{"role": "system", "content": system}, *history, {"role": "user", "content": content}]
        tools = toolbox.to_ollama()  # même format « function » que l'API OpenAI
        for i in range(max_iter + 1):
            payload = {"model": self.model, "messages": msgs}
            if i < max_iter and tools:
                payload["tools"] = tools
            msg = self._complete(payload)
            calls = msg.get("tool_calls") or []
            msgs.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": calls} if calls else {})})
            if not calls:
                return clean(msg.get("content")) or "(pas de réponse)"
            pending_images = []
            for call in calls:
                fn = call.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = None
                out, _, imgs = toolbox.run_full(fn.get("name", ""), args)
                if imgs and self.native_vision:
                    pending_images += [d for _, d in imgs]
                elif imgs:
                    out += "\n\n[Description de l'image]\n" + self.describe_images([d for _, d in imgs], TOOL_IMAGE_PROMPT)
                msgs.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": out})
            if pending_images:  # le format « tool » n'accepte que du texte : images jointes à la suite
                msgs.append({"role": "user", "content": [{"type": "text", "text": "Images renvoyées par les outils :"}]
                             + [_image_part(b) for b in pending_images]})
        return "(limite d'itérations atteinte)"

    def describe_images(self, images_b64: list[str], instruction: str) -> str:
        model = self.vision_model or (self.model if self.native_vision else "")
        if not model:
            return "(image non analysable : aucun modèle de vision configuré pour ce moteur)"
        out = []
        for i, img in enumerate(images_b64, 1):
            try:
                text = clean(self._complete({"model": model, "messages": [{"role": "user", "content": [
                    {"type": "text", "text": instruction}, _image_part(img)]}]}).get("content"))
            except EngineUnavailable as e:
                text = f"(échec de l'analyse d'image : {e})"
            out.append(f"[Image {i}] {text}" if len(images_b64) > 1 else text)
        return "\n\n".join(out)

    def structured(self, system: str, content: str, schema: dict, images: list[str] | None = None) -> dict:
        user = content if not (images and self.native_vision) else \
            [{"type": "text", "text": content}] + [_image_part(b) for b in images]
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:  # sortie JSON contrainte (vLLM, llama.cpp, LM Studio la prennent en charge)
            msg = self._complete({"model": self.model, "messages": msgs, "response_format": {
                "type": "json_schema", "json_schema": {"name": "reponse", "schema": schema}}})
            return complete_json(json.loads(clean(msg.get("content"))), schema)
        except EngineUnavailable as e:
            if e.network:
                raise
        # serveur sans sortie contrainte : consigne explicite puis extraction du JSON
        msgs[0]["content"] += ("\n\nRéponds uniquement avec un objet JSON valide conforme à ce schéma :\n"
                               + json.dumps(schema, ensure_ascii=False))
        return complete_json(extract_json(self._complete({"model": self.model, "messages": msgs}).get("content")),
                             schema)


def make_engine(conf: dict, name: str):
    """Fabrique le moteur décrit dans [moteurs.<nom>] de config.toml."""
    kind = conf.get("type", "ollama")
    if kind == "ollama":
        from .ollama_backend import OllamaBackend
        return OllamaBackend(conf, name)
    if kind == "openai":
        return OpenAICompatBackend(conf, name)
    raise ValueError(f"[moteurs.{name}] type inconnu : {kind} (ollama ou openai)")
