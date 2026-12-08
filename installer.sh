#!/usr/bin/env bash
# Installation de MIL sur Linux / macOS (avec Internet, une seule fois).
set -e
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
[ -f config.toml ] || cp config.example.toml config.toml
if command -v ollama >/dev/null; then
  # Télécharge les modèles des moteurs servis par Ollama sur ce poste
  python3 - <<'PY' | while read -r M; do [ -n "$M" ] && ollama pull "$M"; done
import tomllib
c = tomllib.load(open("config.toml", "rb"))
for m in c.get("moteurs", {}).values():
    if m.get("type", "ollama") == "ollama" and ("localhost" in m.get("url", "") or "127.0.0.1" in m.get("url", "")):
        print(m.get("modele", "")); print(m.get("modele_vision", ""))
PY
else
  echo "Ollama n'est pas installé sur ce poste : https://ollama.com/download (ou utilisez un serveur d'IA distant)."
fi
read -r -p "Installer l'aperçu visuel des pages (design) avec Playwright ? [o/N] " R
if [ "$R" = "o" ] || [ "$R" = "O" ]; then pip install playwright && python -m playwright install chromium; fi
echo "Création du compte administrateur (défini dans config.toml, [securite] administrateur) :"
python -m mil initialiser
echo "Terminé. Interface : . .venv/bin/activate && python -m mil web   ·   Console : python -m mil"
