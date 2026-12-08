"""Moteurs de MIL : formats réseau réels d'Ollama et des serveurs compatibles OpenAI (vLLM, llama.cpp…)."""
import json

import pytest

from conftest import OllamaStub, OpenAIStub
from mil.backends.base import EngineUnavailable
from mil.backends.ollama_backend import OllamaBackend
from mil.backends.openai_backend import OpenAICompatBackend, make_engine


class Tools:
    """Boîte à outils minimale : un outil « calculer », un outil qui renvoie une image."""
    def __init__(self):
        self.calls = []

    def definitions(self):
        return [{"name": "calculer", "description": "calcul", "input_schema": {"type": "object", "properties": {
            "expression": {"type": "string"}}, "required": ["expression"]}}]

    def to_ollama(self):
        return [{"type": "function", "function": {"name": d["name"], "description": d["description"],
                                                  "parameters": d["input_schema"]}} for d in self.definitions()]

    def run_full(self, name, args):
        self.calls.append((name, args))
        if name == "capture":
            return "Capture prise.", False, [("image/png", "QUJD")]
        return str(eval(args["expression"], {})), False, []


def conf(url, **kw):
    return {"url": url, "modele": kw.pop("modele", "qwen3:8b"), "modele_vision": "qwen2.5vl:7b", **kw}


# --- Ollama -------------------------------------------------------------------------------------

def test_ollama_tool_loop_and_thinking_removed(ollama):
    e = OllamaBackend(conf(ollama), "secours")
    OllamaStub.replies = [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "calculer", "arguments": {"expression": "6*7"}}}]},
        {"role": "assistant", "content": "<think>raisonnement</think>Le résultat est 42."}]
    t = Tools()
    assert e.run_turn([], "6*7 ?", "Tu es MIL.", t, 5) == "Le résultat est 42."
    last = OllamaStub.requests[1]
    assert last["messages"][-1] == {"role": "tool", "content": "42", "tool_name": "calculer"}
    assert last["options"]["num_ctx"] == 16384 and last["tools"][0]["function"]["name"] == "calculer"


def test_ollama_vision_native_and_described(ollama):
    native = OllamaBackend(conf(ollama, vision=True), "principal")
    OllamaStub.replies = [{"role": "assistant", "content": "Une facture."}]
    native.run_turn([], "Décris", "s", Tools(), 3, images=["QUJD"])
    assert OllamaStub.requests[-1]["messages"][-1]["images"] == ["QUJD"]
    described = OllamaBackend(conf(ollama), "secours")
    OllamaStub.replies = [{"role": "assistant", "content": "Total 1 250 €"}]
    assert described.describe_images(["QUJD"], "Décris") == "Total 1 250 €"
    assert OllamaStub.requests[-1]["model"] == "qwen2.5vl:7b"


def test_ollama_structured_and_status(ollama):
    e = OllamaBackend(conf(ollama), "secours")
    schema = {"type": "object", "properties": {"verdict": {"type": "string"}, "lecons": {"type": "array"}},
              "required": ["verdict", "lecons"]}
    OllamaStub.replies = [{"role": "assistant", "content": json.dumps({"verdict": "valide"})}]
    assert e.structured("s", "c", schema) == {"verdict": "valide", "lecons": []}  # liste omise tolérée
    assert OllamaStub.requests[-1]["format"] == schema
    assert e.status() == (True, "qwen3:8b prêt")
    assert "absent" in OllamaBackend(conf(ollama, modele="inconnu:1b"), "x").status()[1]


def test_ollama_unreachable_is_network_failure():
    e = OllamaBackend(conf("http://127.0.0.1:9"), "principal")
    with pytest.raises(EngineUnavailable) as ex:
        e.run_turn([], "x", "s", Tools(), 2)
    assert ex.value.network and "injoignable" in str(ex.value)
    assert e.status()[0] is False


# --- serveurs compatibles OpenAI (vLLM, llama.cpp, LM Studio…) ------------------------------------

def test_openai_tool_loop(openai_srv):
    e = OpenAICompatBackend(conf(openai_srv, modele="qwen3-32b"), "principal")
    OpenAIStub.replies = [
        {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function",
                                                               "function": {"name": "calculer", "arguments": "{\"expression\": \"2+3\"}"}}]},
        {"role": "assistant", "content": "Cinq."}]
    assert e.run_turn([{"role": "user", "content": "avant"}, {"role": "assistant", "content": "ok"}],
                      "2+3 ?", "Tu es MIL.", Tools(), 5) == "Cinq."
    msgs = OpenAIStub.requests[1]["messages"]
    assert msgs[0] == {"role": "system", "content": "Tu es MIL."} and msgs[1]["content"] == "avant"
    assert msgs[-2]["tool_calls"][0]["id"] == "call_1"
    assert msgs[-1] == {"role": "tool", "tool_call_id": "call_1", "content": "5"}


def test_openai_images_and_tool_images(openai_srv):
    e = OpenAICompatBackend(conf(openai_srv, modele="qwen3-32b", vision=True), "principal")
    OpenAIStub.replies = [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c", "type": "function",
                                                             "function": {"name": "capture", "arguments": "{}"}}]},
        {"role": "assistant", "content": "Vu."}]
    e.run_turn([], "Regarde", "s", Tools(), 3, images=["QUJD"])
    first_user = OpenAIStub.requests[0]["messages"][1]["content"]
    assert first_user[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    tail = OpenAIStub.requests[1]["messages"]
    assert tail[-2]["role"] == "tool" and tail[-1]["role"] == "user" and tail[-1]["content"][1]["type"] == "image_url"


def test_openai_structured_with_fallback_when_unsupported(openai_srv):
    e = OpenAICompatBackend(conf(openai_srv, modele="qwen3-32b"), "principal")
    schema = {"type": "object", "properties": {"lecon": {"type": "string"}}, "required": ["lecon"]}
    OpenAIStub.replies = [{"role": "assistant", "content": "{\"lecon\": \"A\"}"}]
    assert e.structured("s", "c", schema) == {"lecon": "A"}
    assert OpenAIStub.requests[-1]["response_format"]["type"] == "json_schema"
    OpenAIStub.replies = [400, {"role": "assistant", "content": "Voici : {\"lecon\": \"B\"} fin"}]
    assert e.structured("s", "c", schema) == {"lecon": "B"}  # serveur sans sortie contrainte
    assert "response_format" not in OpenAIStub.requests[-1]


def test_openai_server_key_from_environment(openai_srv, monkeypatch):
    monkeypatch.setenv("CLE_SERVEUR_IA", "cle-secrete")
    e = OpenAICompatBackend(conf(openai_srv, modele="qwen3-32b", cle_api_env="CLE_SERVEUR_IA"), "principal")
    assert e.status() == (True, "qwen3-32b prêt")
    assert OpenAIStub.headers[-1]["Authorization"] == "Bearer cle-secrete"
    assert "non servi" in OpenAICompatBackend(conf(openai_srv, modele="autre"), "p").status()[1]


def test_engine_factory():
    assert isinstance(make_engine({"type": "ollama", **conf("http://x")}, "p"), OllamaBackend)
    assert isinstance(make_engine({"type": "openai", **conf("http://x/v1")}, "p"), OpenAICompatBackend)
    with pytest.raises(ValueError):
        make_engine({"type": "autre", **conf("http://x")}, "p")


def test_full_agent_on_real_ollama_protocol(cfg, ollama, tmp_path):
    """MIL de bout en bout avec le vrai moteur Ollama (serveur simulé) et ses vrais outils."""
    from conftest import FakeNet
    from mil.agent import MILAgent
    for name in ("principal", "secours"):
        cfg["moteurs"][name]["url"] = ollama
    (tmp_path / "connaissances" / "rh.md").write_text("Les congés se posent avant le 15 du mois.")
    agent = MILAgent(cfg, connectivity=FakeNet(True))
    agent.knowledge.index()
    OllamaStub.replies = [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "rechercher_documents",
                                                                          "arguments": {"requete": "congés"}}}]},
        {"role": "assistant", "content": "## 1. Constat\nAvant le 15 du mois (rh.md)."}]
    r = agent.ask("e2e", "Quand poser ses congés ?")
    assert r.backend == "principal" and "15 du mois" in r.text and "Document interne — rh.md" in r.text
    assert "Avant le 15" not in OllamaStub.requests[0]["messages"][0]["content"]
    assert "Les congés se posent" in OllamaStub.requests[1]["messages"][-1]["content"]
