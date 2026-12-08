"""Doublures de test de MIL : moteur simulé, faux serveurs (Ollama, compatible OpenAI, SearXNG), configuration."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest

from mil.backends.base import EngineUnavailable
from mil.config import load_config


class FakeEngine:
    """Moteur simulé qui rejoue un scénario.

    Chaque étape de `steps` est : une liste d'appels d'outils [(nom, arguments)], exécutés pour de vrai par
    la boîte à outils ; une exception (ex. panne), levée à ce moment ; ou un texte, réponse finale du tour."""

    def __init__(self, name, steps=None, structured=None, native_vision=False, vision=True):
        self.name, self.model = name, f"modele-{name}"
        self.vision_model = "vision" if vision else ""
        self.native_vision, self.num_ctx = native_vision, 16384
        self.health_url = f"http://moteur-{name}.test/"
        self.steps, self.structured_replies = list(steps or []), list(structured or [])
        self.calls, self.structured_calls, self.tool_results, self.described = [], [], [], []

    def status(self):
        return True, "prêt"

    def run_turn(self, history, user_text, system, toolbox, max_iter, images=None):
        self.calls.append({"history": history, "user": user_text, "system": system, "images": images or [],
                           "tools": [d["name"] for d in toolbox.definitions()]})
        while self.steps:
            step = self.steps.pop(0)
            if isinstance(step, BaseException):
                raise step
            if isinstance(step, list):
                for name, args in step:
                    self.tool_results.append((name, *toolbox.run_full(name, args)))
                continue
            return step
        return "(fin du scénario)"

    def structured(self, system, content, schema, images=None):
        self.structured_calls.append({"system": system, "content": content, "schema": schema, "images": images})
        r = self.structured_replies.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r

    def describe_images(self, images, instruction):
        self.described.append(len(images))
        return "Facture n° 2026-118, total 1 250,00 € TTC."


def down(msg="serveur injoignable"):
    return EngineUnavailable(msg, network=True)


def review(verdict="valide", final="", problems=(), confiance="elevee", lecons=()):
    return {"verdict": verdict, "problemes": list(problems), "confiance": confiance, "reponse_finale": final,
            "lecons": list(lecons)}


class FakeNet:
    def __init__(self, online):
        self.online = online

    def is_online(self, force=False):
        return self.online

    def mark_offline(self):
        self.online = False


def make_agent(cfg, principal=None, secours=None, online=True, **kw):
    from mil.agent import MILAgent
    p = principal or FakeEngine("principal")
    s = secours or FakeEngine("secours")
    return MILAgent(cfg, principal=p, secours=s, connectivity=FakeNet(online), **kw), p, s


# ---------------------------------------------------------------- faux serveurs HTTP
class _Stub(BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _read(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")

    def log_message(self, *a):
        pass


class OllamaStub(_Stub):
    replies, requests = [], []

    def do_GET(self):
        self._send({"models": [{"name": "qwen3:8b"}, {"name": "qwen3:32b"}]})

    def do_POST(self):
        body = self._read()
        OllamaStub.requests.append(body)
        self._send({"message": OllamaStub.replies.pop(0)})


class OpenAIStub(_Stub):
    replies, requests, headers = [], [], []

    def do_GET(self):
        OpenAIStub.headers.append(dict(self.headers))
        self._send({"data": [{"id": "qwen3-32b"}]})

    def do_POST(self):
        OpenAIStub.requests.append(self._read())
        OpenAIStub.headers.append(dict(self.headers))
        r = OpenAIStub.replies.pop(0)
        if isinstance(r, int):  # code d'erreur HTTP simulé
            return self._send({"error": "non pris en charge"}, r)
        self._send({"choices": [{"message": r}]})


class SearxStub(_Stub):
    def do_GET(self):
        self._send({"results": [
            {"title": "ISO/IEC 27001", "url": "https://www.iso.org/fr/standard/27001", "content": "Norme de management "
             "de la sécurité de l'information."},
            {"title": "ANSI Tunisie", "url": "https://www.ansi.tn/", "content": "Agence nationale de la sécurité informatique."}]})


def serve(handler):
    srv = (ThreadingHTTPServer if handler is not OllamaStub else HTTPServer)(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def ollama():
    srv = serve(OllamaStub)
    OllamaStub.replies, OllamaStub.requests = [], []
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def openai_srv():
    srv = serve(OpenAIStub)
    OpenAIStub.replies, OpenAIStub.requests, OpenAIStub.headers = [], [], []
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text('[general]\nmode="auto"\n[qualite]\nrelecture="jamais"\n')
    return load_config(tmp_path / "config.toml")
