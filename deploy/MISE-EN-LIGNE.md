# Mettre MIL en ligne sur https://mil.cabinet-tb.tn

Durée : environ 2 heures. Les intitulés des menus OVH, Supabase et GitHub peuvent varier légèrement selon
leurs mises à jour. Les commandes se copient telles quelles ; seule l'adresse IP du serveur est à remplacer.
Dépôt du code : **github.com/taharbakir2027-alt/MIL** (privé).

## Avant de commencer

- Vos comptes **GitHub**, **Supabase** et **OVH** ouverts dans le navigateur.
- La boîte e-mail **t.bakir@tb.tn** opérationnelle : c'est elle qui recevra les codes de connexion.
- L'accès à la **zone DNS de cabinet-tb.tn** (là où vous avez créé `audit.cabinet-tb.tn`).
- Un terminal sur votre ordinateur (Windows : PowerShell ; Mac : Terminal).
- Le mot de passe initial de l'administrateur, que vous avez choisi (il n'est écrit dans aucun fichier) : il ne sera saisi qu'une fois (étape 7) puis
  remplacé obligatoirement à la première connexion.

## Étape 1 — GitHub : dépôt privé

1. Sur github.com : **New repository** → nom `mil` → **Private** → ne cochez **rien** (pas de README, pas de
   .gitignore, pas de licence). Le dépôt doit être vide.
2. Votre compte : **Settings → Password and authentication** → vérifiez que l'authentification à deux
   facteurs est activée.
3. Le code y a été déposé (branche `main`). Onglet **Actions** du dépôt : le contrôle « Contrôles MIL » doit
   être vert (tests et audit des dépendances).
4. Une fois le code déposé, dans le dépôt : **Settings → Code security** → activez *Dependabot alerts*,
   *Secret scanning* et *Push protection*. Puis **Settings → Branches → Add rule** sur `main` →
   *Require status checks to pass* → cochez « Contrôles MIL / tests ».

## Étape 2 — Supabase : projet dédié aux codes de connexion

Un projet séparé de celui du portail d'audit évite de modifier ses e-mails et isole les deux applications.

1. **New project** → nom `mil-auth` → région Europe (Paris ou Francfort) → mot de passe de base de données
   long et aléatoire (à garder dans votre gestionnaire de mots de passe ; MIL ne l'utilise pas).
2. **Authentication → Sign In / Providers → Email** :
    - fournisseur Email **activé** ;
    - **Allow new users to sign up : désactivé** (MIL n'inscrit personne : c'est vous qui ajoutez les comptes) ;
    - **Email OTP Expiration** : `600` secondes (10 minutes).
3. **Authentication → Emails → SMTP Settings** : activez un **SMTP personnalisé**. C'est indispensable : le
   service d'envoi par défaut de Supabase est limité et ne livre pas aux adresses extérieures à votre équipe
   Supabase. Avec une adresse e-mail OVH (ex. `no-reply@cabinet-tb.tn`) :
    - hôte `ssl0.ovh.net`, port `465`, identifiant = l'adresse complète, mot de passe de cette boîte ;
    - expéditeur : `MIL <no-reply@cabinet-tb.tn>`.
   Dans la zone DNS de cabinet-tb.tn, l'enregistrement SPF doit inclure `include:mx.ovh.com` (souvent déjà
   présent) ; activez DKIM dans l'espace e-mail OVH. Sans cela, les codes risquent d'arriver en indésirables.
4. **Authentication → Emails → Templates → Magic Link** :
    - Sujet : `Votre code de connexion à MIL`
    - Contenu (remplacez tout) :
     ```html
     <h2>Connexion à MIL</h2>
     <p>Votre code de vérification :</p>
     <p style="font-size:28px;font-weight:bold;letter-spacing:6px">{{ .Token }}</p>
     <p>Il expire dans 10 minutes. Si vous n'êtes pas à l'origine de cette demande, ignorez ce message
     et prévenez l'administrateur de MIL.</p>
     ```
   `{{ .Token }}` est le code : sans lui, l'e-mail contiendrait un lien inutilisable par MIL.
5. **Authentication → Users → Add user → Create new user** : `t.bakir@tb.tn`, un mot de passe long et
   aléatoire (MIL ne s'en sert pas), **Auto Confirm User coché**. À refaire pour chaque futur utilisateur de MIL.
6. **Project Settings → API Keys** : notez l'**URL du projet** (`https://xxxx.supabase.co`) et la clé
   **publishable** (`sb_publishable_…`). N'utilisez jamais la clé *secret* / *service_role*.

## Étape 3 — OVH : le serveur

1. Sur votre ordinateur, créez une clé SSH (si vous n'en avez pas) :
   ```bash
   ssh-keygen -t ed25519 -C "mil-ovh"
   ```
   La clé publique est le fichier `.ssh/id_ed25519.pub` de votre dossier personnel.
2. **OVHcloud Manager → Bare Metal Cloud → VPS → Commander** :
    - système **Ubuntu 24.04** ; localisation en **France** ;
    - au moins **8 vCPU et 24 Go de RAM** (phase 1 : modèles d'IA sans carte graphique) ;
    - ajoutez votre clé SSH publique lors de la commande ;
    - option *sauvegarde automatisée* recommandée.
   Utilisez un serveur **distinct** de celui du portail d'audit (54.36.31.145) : une faille sur l'un
   n'atteint pas l'autre.
3. Notez l'**adresse IPv4** (et IPv6) du VPS, reçue par e-mail et visible dans le Manager.

## Étape 4 — Créer le sous-domaine mil.cabinet-tb.tn

1. Ouvrez la zone DNS de **cabinet-tb.tn** :
    - si elle est chez OVH : **Web Cloud → Noms de domaine → cabinet-tb.tn → Zone DNS → Ajouter une entrée** ;
    - sinon : chez le registraire .tn où vous avez créé `audit.cabinet-tb.tn`.
2. Ajoutez une entrée de type **A** : sous-domaine `mil`, cible = **IPv4 du VPS**, TTL par défaut.
3. Si le VPS a une IPv6 : ajoutez une entrée **AAAA** : sous-domaine `mil`, cible = IPv6 du VPS.
4. Vérifiez (quelques minutes à quelques heures) depuis votre ordinateur :
   ```bash
   nslookup mil.cabinet-tb.tn
   ```
   L'adresse du VPS doit apparaître. Ne passez à l'étape 8 qu'une fois ce point vérifié.

## Étape 5 — Sécuriser le serveur

Connectez-vous (remplacez l'adresse) :
```bash
ssh ubuntu@ADRESSE-IP-DU-VPS
```
Puis, sur le serveur :
```bash
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y python3-venv git ufw fail2ban unattended-upgrades caddy
```
```bash
sudo ufw default deny incoming && sudo ufw default allow outgoing && sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw --force enable
```
```bash
sudo dpkg-reconfigure -plow unattended-upgrades
```
Connexion SSH par clé uniquement :
```bash
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/90-mil.conf && sudo systemctl restart ssh
```
**Gardez cette session ouverte** et vérifiez dans un second terminal que `ssh ubuntu@ADRESSE-IP-DU-VPS`
fonctionne toujours. Redémarrez ensuite si le système le demande : `sudo reboot`.

## Étape 6 — Modèles d'IA (Ollama)

```bash
curl -fsSL https://ollama.com/install.sh | sh
```
```bash
ollama pull qwen3:8b && ollama pull qwen3:4b && ollama pull qwen2.5vl:7b
```
Vérification : `ollama list` affiche les trois modèles. Ollama n'écoute que sur la machine elle-même
(127.0.0.1) : n'ouvrez **jamais** son port 11434 sur Internet.

## Étape 7 — Installer MIL

1. Clé de déploiement (lecture seule) pour que le serveur lise le dépôt privé :
   ```bash
   sudo ssh-keygen -t ed25519 -N "" -C "mil-deploy" -f /root/.ssh/mil_deploy && sudo cat /root/.ssh/mil_deploy.pub
   ```
   Dans GitHub : dépôt `mil` → **Settings → Deploy keys → Add deploy key** → titre `Serveur OVH` → collez la
   ligne affichée → **ne cochez pas** *Allow write access*.
2. Récupérer le code :
   ```bash
   printf 'Host github-mil\n  HostName github.com\n  User git\n  IdentityFile /root/.ssh/mil_deploy\n  IdentitiesOnly yes\n' | sudo tee -a /root/.ssh/config
   ```
   ```bash
   sudo git clone github-mil:taharbakir2027-alt/MIL.git /opt/mil
   ```
   À la question sur l'authenticité de github.com, comparez l'empreinte affichée (`SHA256:…`) à celle publiée
   par GitHub pour la même famille de clé (ED25519, ECDSA ou RSA), sur la page officielle ouverte dans votre
   navigateur : <https://docs.github.com/fr/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints>
   — elles doivent être identiques au caractère près. Répondez `yes` seulement dans ce cas.
3. Installation (le code appartient à root, en lecture seule pour MIL ; MIL n'écrit que dans ses dossiers de données) :
   ```bash
   cd /opt/mil && sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
   ```
   ```bash
   sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin mil
   ```
   ```bash
   cd /opt/mil && sudo mkdir -p donnees espace_travail && sudo chown -R mil:mil donnees espace_travail connaissances && sudo chmod 700 donnees
   ```
   ```bash
   cd /opt/mil && sudo cp deploy/config.production.toml config.toml && sudo chown root:mil config.toml && sudo chmod 640 config.toml
   ```
4. Secrets Supabase (valeurs de l'étape 2.6) :
   ```bash
   sudo mkdir -p /etc/mil && sudo install -m 600 /opt/mil/deploy/mil.env.exemple /etc/mil/mil.env && sudo nano /etc/mil/mil.env
   ```
   Remplacez les deux lignes `SUPABASE_URL=` et `SUPABASE_CLE=`, puis enregistrez (Ctrl+O, Entrée, Ctrl+X).
5. Vérification de l'installation (1 à 2 minutes ; tous les tests doivent passer) :
   ```bash
   cd /opt/mil && sudo .venv/bin/pip install pytest && sudo .venv/bin/python -m pytest tests -q
   ```
6. Compte administrateur — saisissez deux fois le mot de passe initial quand c'est demandé :
   ```bash
   cd /opt/mil && sudo -u mil .venv/bin/python -m mil initialiser
   ```

## Étape 8 — Service MIL et HTTPS

```bash
cd /opt/mil && sudo cp deploy/mil.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now mil && sudo systemctl status mil --no-pager
```
L'état doit être `active (running)`. Puis le HTTPS (le sous-domaine doit déjà répondre, étape 4) :
```bash
cd /opt/mil && sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy
```
Vérification (doit afficher `HTTP/2 200` et `strict-transport-security`) :
```bash
curl -sI https://mil.cabinet-tb.tn/connexion
```

## Étape 9 — Première connexion

1. Ouvrez **https://mil.cabinet-tb.tn** → `t.bakir@tb.tn` + le mot de passe initial.
2. Saisissez le **code reçu par e-mail**.
3. Choisissez votre **mot de passe personnel** (12 caractères minimum, 3 types, sans « bakir »). Le mot de
   passe initial cesse alors de fonctionner.
4. **Apprentissage → Tester le fonctionnement réel de MIL → banc d'essai** → *Lancer les tests*. Sans carte
   graphique, comptez plusieurs minutes.
5. Pour chaque collaborateur :
    - MIL : **Apprentissage → Utilisateurs** → adresse e-mail → *Créer le compte* → transmettez le mot de
     passe temporaire par un canal sûr (en personne, par téléphone) ;
    - Supabase : ajoutez la même adresse (étape 2.5), sinon elle ne recevra pas de code.

## Étape 10 — Exploitation

- **Mises à jour de MIL** (après chaque modification poussée sur GitHub et validée par les contrôles) :
  ```bash
  cd /opt/mil && sudo git pull && sudo .venv/bin/pip install -r requirements.txt && sudo systemctl restart mil
  ```
- **Journal de sécurité** :
  ```bash
  cd /opt/mil && sudo -u mil .venv/bin/python -m mil journal 50
  ```
- **Journaux techniques** : `sudo journalctl -u mil -n 100` et `sudo journalctl -u caddy -n 100`.
- **Sauvegardes** : option de sauvegarde automatisée du VPS (OVH) ; idéalement en plus une copie chiffrée
  quotidienne de `/opt/mil/donnees` et `/opt/mil/connaissances` vers OVH Object Storage (outil `restic`).
  Testez une restauration chaque trimestre.
- **Système** : les mises à jour de sécurité s'installent seules ; redémarrez quand
  `/var/run/reboot-required` existe.

## Étape 11 (plus tard) — Serveur avec carte graphique

Pour des réponses rapides et un modèle plus capable :
1. OVHcloud **Public Cloud → Instances → GPU** (ex. carte L4 ou L40S), Ubuntu 24.04, même région.
2. Relier les deux machines par le **réseau privé OVH (vRack)** ; installer Ollama sur l'instance GPU
   (`OLLAMA_HOST` sur l'adresse privée uniquement), télécharger par exemple `qwen3:32b` et `qwen2.5vl:32b`.
3. Dans `/opt/mil/config.toml`, `[moteurs.principal]` : `url = "http://ADRESSE-PRIVÉE:11434"`, `modele = "qwen3:32b"`,
   `modele_vision = "qwen2.5vl:32b"` ; puis `sudo systemctl restart mil`. Le VPS reste le moteur de secours.
Le port d'Ollama ne doit être accessible que par le réseau privé, jamais depuis Internet.

## En cas de problème

| Symptôme | Cause probable et solution |
|---|---|
| Le site ne s'ouvre pas | DNS pas encore propagé (`nslookup`), ou Caddy : `sudo journalctl -u caddy -n 50`. |
| « Service de double authentification injoignable » | `/etc/mil/mil.env` incorrect ; puis `sudo systemctl restart mil`. |
| « Cette adresse n'est pas enregistrée… » | Ajouter l'adresse dans Supabase → Authentication → Users (étape 2.5). |
| Aucun code reçu | Dossier indésirables ; SMTP Supabase (étape 2.3) ; SPF/DKIM du domaine. |
| L'e-mail contient un lien au lieu d'un code | Modèle *Magic Link* sans `{{ .Token }}` (étape 2.4). |
| Compte verrouillé | `cd /opt/mil && sudo -u mil .venv/bin/python -m mil utilisateur deverrouiller t.bakir@tb.tn` |
| MIL ne démarre pas | `sudo journalctl -u mil -n 50` : le message indique la cause (HTTPS, Supabase, administrateur absent). |
| Réponses très lentes | Normal sans carte graphique ; voir l'étape 11. |

## Annexe A — Déposer le code sur GitHub depuis votre ordinateur

Si vous préférez le faire vous-même à partir de l'archive `mil.zip` (Git installé sur votre ordinateur) :
```bash
cd mil && git init -b main && git add . && git commit -m "MIL : première version" && git remote add origin https://github.com/taharbakir2027-alt/MIL.git && git push -u origin main
```
