"""La fiche « créer un agent IA » est exécutée : ses exemples de code doivent fonctionner."""
import re
import sys
from pathlib import Path

from conftest import OllamaStub, OpenAIStub
from mil.connectors import MCPManager

DOC = Path(__file__).parent.parent / "connaissances" / "reference" / "creer-un-agent-ia.md"
BLOCKS = re.findall(r"```python\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)


def test_reference_has_three_examples_and_no_vendor_lock():
    assert len(BLOCKS) == 3
    assert not re.search(r"claude|anthropic", DOC.read_text(encoding="utf-8"), re.I)


def test_openai_compatible_agent_example_runs(openai_srv, monkeypatch):
    monkeypatch.setenv("SERVEUR_IA", openai_srv)
    ns = {}
    exec(BLOCKS[0], ns)
    OpenAIStub.replies = [
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "meteo", "arguments": "{\"ville\": \"Sfax\"}"}}]},
        {"role": "assistant", "content": "Il fait 21 °C à Sfax."}]
    assert ns["agent"]("Quel temps à Sfax ?") == "Il fait 21 °C à Sfax."
    assert OpenAIStub.requests[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1",
                                                      "content": "Ensoleillé, 21 °C à Sfax"}


def test_ollama_agent_example_runs(ollama):
    ns = {}
    exec(BLOCKS[1].replace("http://localhost:11434", ollama), ns)
    OllamaStub.replies = [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "meteo", "arguments": {"ville": "Oran"}}}]},
        {"role": "assistant", "content": "Ensoleillé à Oran."}]
    assert ns["agent_local"]("Météo à Oran ?") == "Ensoleillé à Oran."


def test_mcp_server_example_runs(tmp_path):
    server = tmp_path / "serveur.py"
    server.write_text(BLOCKS[2], encoding="utf-8")
    m = MCPManager([{"nom": "exemple", "commande": sys.executable, "args": [str(server)]}], str(tmp_path))
    try:
        assert m.call("exemple__lire_ticket", {"numero": 3})[0] == "Ticket 3 : ..."
        assert m.needs_confirmation("exemple__lire_ticket") is False
    finally:
        m.close()
