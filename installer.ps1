# Installation de MIL sous Windows (PowerShell), avec Internet, une seule fois.
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
if (-not (Test-Path config.toml)) { Copy-Item config.example.toml config.toml }
if (Get-Command ollama -ErrorAction SilentlyContinue) {
  $models = python -c "import tomllib;c=tomllib.load(open('config.toml','rb'));print('\n'.join(x for m in c.get('moteurs',{}).values() if m.get('type','ollama')=='ollama' and ('localhost' in m.get('url','') or '127.0.0.1' in m.get('url','')) for x in (m.get('modele',''),m.get('modele_vision','')) if x))"
  foreach ($m in $models -split "`n") { if ($m.Trim()) { ollama pull $m.Trim() } }
} else { Write-Host "Ollama n'est pas installe : https://ollama.com/download (ou utilisez un serveur d'IA distant)." }
$r = Read-Host "Installer l'apercu visuel des pages (design) avec Playwright ? [o/N]"
if ($r -eq "o") { pip install playwright; python -m playwright install chromium }
Write-Host "Creation du compte administrateur (config.toml, [securite] administrateur) :"
python -m mil initialiser
Write-Host "Termine. Interface : python -m mil web   -   Console : python -m mil"
