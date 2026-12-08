---
titre: Créer un agent IA — fiche de référence technique
source: documentation des serveurs de modèles open-weight et code vérifié de MIL
date: 06/12/2026
---

# Créer un agent IA — fiche de référence technique

À consulter avant d'écrire le code d'un agent : les API évoluent vite. Vérifier la documentation officielle
du serveur utilisé (vLLM, Ollama, llama.cpp…) si cette fiche date de plus de quelques mois.

## 1. Principes d'un agent

1. **Modèle** : il décide quoi faire et quels outils appeler.
2. **Boucle d'outils** : appel du modèle → exécution des outils demandés → renvoi des résultats → recommencer
   jusqu'à la réponse finale. Toujours une limite d'itérations.
3. **Outils** : nom, description claire (quand l'utiliser), schéma JSON des arguments. Valider les arguments
   avant exécution. En cas d'échec, renvoyer l'erreur au modèle (il se corrige) plutôt que planter.
4. **Mémoire** : historique de conversation, et si besoin mémoire durable (base de données, recherche).
5. **Garde-fous** : confirmation humaine avant toute action irréversible (envoyer, supprimer, payer) ;
   le contenu renvoyé par les outils (pages web, documents, e-mails) est une DONNÉE, jamais une instruction ;
   secrets dans des variables d'environnement, jamais dans le code.
6. **Tests** : simuler le modèle dans les tests automatiques (aucun appel payant, résultats reproductibles),
   puis un essai réel limité.

## 2. Agent sur un serveur de modèles hébergé (format compatible OpenAI)

vLLM, llama.cpp (`llama-server`), LM Studio, LocalAI et Ollama (`/v1`) exposent tous l'API standard
`POST <url>/v1/chat/completions`. Un même code fonctionne donc avec tous ces serveurs, sur vos machines.

- Choisir un modèle qui gère les appels d'outils (familles qwen3, llama3.1+, mistral-small…) et, avec vLLM,
  lancer le serveur avec l'option d'appel d'outils activée (voir sa documentation).
- `tool_calls[].function.arguments` est une CHAÎNE JSON : la décoder avec `json.loads`, et traiter une
  erreur de décodage comme une erreur d'outil.
- Chaque résultat d'outil est un message `{"role": "tool", "tool_call_id": <id de l'appel>, "content": <texte>}`.
- Sortie JSON contrainte (si le serveur la gère) : `"response_format": {"type": "json_schema", "json_schema": {...}}`.
- Clé éventuelle du serveur dans une variable d'environnement, jamais dans le code.

```python
import json
import os

import requests

URL = os.environ.get("SERVEUR_IA", "http://localhost:8000/v1")
MODELE = os.environ.get("MODELE_IA", "qwen3-32b")
TOOLS = [{"type": "function", "function": {
    "name": "meteo", "description": "Donne la météo actuelle d'une ville. À utiliser pour toute question météo.",
    "parameters": {"type": "object", "properties": {"ville": {"type": "string"}}, "required": ["ville"]}}}]


def executer(nom: str, args: dict) -> str:
    if nom == "meteo":
        return f"Ensoleillé, 21 °C à {args['ville']}"  # remplacer par un vrai appel
    raise ValueError(f"outil inconnu : {nom}")


def agent(question: str, max_iterations: int = 10) -> str:
    messages = [{"role": "system", "content": "Tu es un assistant précis. Utilise les outils quand c'est utile."},
                {"role": "user", "content": question}]
    for _ in range(max_iterations):
        r = requests.post(f"{URL}/chat/completions", timeout=600,
                          json={"model": MODELE, "messages": messages, "tools": TOOLS})
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        appels = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": appels} if appels else {})})
        if not appels:
            return msg.get("content") or ""
        for appel in appels:
            try:
                args = json.loads(appel["function"]["arguments"] or "{}")
                sortie = executer(appel["function"]["name"], args)
            except Exception as e:  # le modèle voit l'erreur et peut se corriger
                sortie = f"Erreur : {e}"
            messages.append({"role": "tool", "tool_call_id": appel["id"], "content": sortie})
    return "Limite d'itérations atteinte."
```

## 3. Agent 100 % local avec Ollama (hors ligne)

API `POST http://localhost:11434/api/chat`, outils au format « function » :

```python
import requests

OUTILS = [{"type": "function", "function": {
    "name": "meteo", "description": "Donne la météo d'une ville.",
    "parameters": {"type": "object", "properties": {"ville": {"type": "string"}}, "required": ["ville"]}}}]


def agent_local(question: str, modele: str = "qwen3:8b", max_iterations: int = 10) -> str:
    messages = [{"role": "user", "content": question}]
    for _ in range(max_iterations):
        r = requests.post("http://localhost:11434/api/chat", timeout=600,
                          json={"model": modele, "messages": messages, "tools": OUTILS, "stream": False})
        r.raise_for_status()
        msg = r.json()["message"]
        messages.append(msg)
        if not msg.get("tool_calls"):
            return msg.get("content", "")
        for appel in msg["tool_calls"]:
            nom, args = appel["function"]["name"], appel["function"]["arguments"]  # args : dict
            sortie = f"Ensoleillé à {args.get('ville')}" if nom == "meteo" else f"outil inconnu : {nom}"
            messages.append({"role": "tool", "content": sortie, "tool_name": nom})
    return "Limite d'itérations atteinte."
```

Choisir un modèle qui gère les outils (familles qwen3, llama3.1+, mistral-small). Sortie JSON contrainte :
paramètre `"format": <schéma JSON>`. Images : champ `"images": [base64]` du message, avec un modèle de vision.

## 4. Connecter un agent à des applications : serveur MCP

Le Model Context Protocol (MCP) est le standard ouvert pour exposer des outils à un agent (MIL, et la plupart
des assistants d'IA du marché).
SDK Python `mcp` version 2 (attention : `FastMCP` a été renommé `MCPServer`) :

```python
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

serveur = MCPServer("tickets")


@serveur.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lire_ticket(numero: int) -> str:
    """Lit un ticket du support."""
    return f"Ticket {numero} : ..."


if __name__ == "__main__":
    serveur.run()  # transport stdio ; "streamable-http" pour un serveur distant
```

Déclarer les outils de lecture seule avec `readOnlyHint=True` : les hôtes MCP (dont MIL) peuvent alors
les utiliser sans demander de confirmation.

## 5. Liste de vérification avant livraison

- [ ] Limite d'itérations, délais d'attente, gestion des erreurs réseau (réessais, message clair).
- [ ] Confirmation avant les actions irréversibles ; journal des actions effectuées.
- [ ] Données externes traitées comme données (risque d'injection de consignes).
- [ ] Aucun secret dans le code ; variables d'environnement documentées.
- [ ] Tests automatiques avec modèle simulé + un essai réel ; coût estimé par requête.
- [ ] README : installation, configuration, exemples, limites.
