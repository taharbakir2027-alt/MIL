# Sécurité de MIL

Ce document décrit les protections de MIL et la procédure de mise en ligne sur **OVH**, avec le code sur
**GitHub** et la deuxième identification par **Supabase**.

Aucun système n'est « sans faille » : la sécurité repose sur plusieurs couches indépendantes, sur une
configuration correcte du serveur, et sur une maintenance régulière (mises à jour, revue du journal).

## 1. Qui peut accéder à MIL

| Couche | Protection |
|---|---|
| Comptes | Créés uniquement par l'administrateur **t.bakir@tb.tn**. Pas d'inscription libre. |
| 1re étape | Mot de passe (haché avec scrypt N=2¹⁷, sel unique). 5 échecs → compte verrouillé 15 min. 10 tentatives/min max par adresse IP. Message identique que le compte existe ou non. |
| 2e étape | **Code à usage unique envoyé par e-mail via Supabase**, à chaque connexion. 5 codes faux → la connexion recommence. Renvoi limité à 1 par minute. |
| Mot de passe temporaire | Tout mot de passe attribué par l'administrateur (y compris le mot de passe initial) doit être remplacé à la 1re connexion, **après** le code. Tant qu'il ne l'est pas, aucun accès. |
| Politique | 12 caractères minimum, 3 types de caractères, sans l'identifiant, sans mot de passe courant. |
| Sessions | Cookie `HttpOnly`, `Secure`, `SameSite=Strict`, jeton aléatoire stocké sous forme d'empreinte. Fin après 30 min d'inactivité ou 8 h. Fermées à chaque changement de mot de passe, réinitialisation ou désactivation. |
| Pages et code | Avant connexion, seuls la page de connexion, la feuille de style et les polices sont servies. Le code de l'application, la documentation de l'API et toutes les données exigent une session complète. |
| Applications | Clés d'API (`Bearer mil_…`) créées par l'administrateur, stockées sous forme d'empreinte, révocables, limitées en débit, **sans aucun droit d'administration**. |
| Administration | Uniquement depuis une session de l'administrateur dans l'interface (jamais avec une clé d'API). Chaque action est journalisée. |

## 2. Autres protections

- **Navigateur** : politique de sécurité du contenu stricte (aucun script externe, aucune intégration dans
  une autre page), protection CSRF (en-tête dédié + contrôle de l'origine), HSTS, `Permissions-Policy`.
- **Serveur** : refuse de démarrer si MIL est exposé sans HTTPS ou sans deuxième identification ; délai
  maximal par requête (30 s) ; taille d'envoi limitée ; erreurs internes jamais détaillées au client.
- **Outils de l'IA** : fichiers limités à `espace_travail/` ; exécution de commandes désactivée par défaut ;
  lecture de pages web protégée contre l'accès aux adresses internes (SSRF) ; écritures dans les autres
  applications soumises à confirmation (refusées depuis le web).
- **Secrets** : jamais dans le code ni dans GitHub ; dans `/etc/mil/mil.env` (lisible par root seulement).
- **Journal de sécurité** : connexions, codes, refus d'accès, créations de comptes et de clés
  (interface : Apprentissage → Journal de sécurité ; serveur : `python -m mil journal`).

## 3. Mise en ligne sur OVH (Ubuntu 24.04)

> La procédure détaillée et à jour, pas à pas, pour **mil.cabinet-tb.tn** est dans
> [deploy/MISE-EN-LIGNE.md](deploy/MISE-EN-LIGNE.md). Cette section en résume les principes.

### 3.1 Serveur
```bash
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y python3-venv ufw fail2ban unattended-upgrades caddy git
```
```bash
sudo ufw default deny incoming && sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
```
- Connexion SSH **par clé uniquement** : dans `/etc/ssh/sshd_config`, `PasswordAuthentication no` et
  `PermitRootLogin no`, puis `sudo systemctl restart ssh`.
- Mises à jour de sécurité automatiques : `sudo dpkg-reconfigure -plow unattended-upgrades`.
- Le serveur d'IA (Ollama ou vLLM) ne doit être joignable que par MIL : réseau privé OVH (vRack) ou
  pare-feu limitant son port à l'adresse du serveur MIL. Jamais ouvert sur Internet.

### 3.2 Installation de MIL
```bash
sudo useradd --system --home /opt/mil --shell /usr/sbin/nologin mil
```
```bash
sudo git clone https://github.com/VOTRE-ORGANISATION/mil.git /opt/mil && cd /opt/mil && sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
```
```bash
sudo cp config.example.toml config.toml && sudo mkdir -p donnees /etc/mil && sudo cp deploy/mil.env.exemple /etc/mil/mil.env && sudo chmod 600 /etc/mil/mil.env
```
Dans `config.toml` : `[web] cookie_securise = true`, `proxy_de_confiance = true` ; adresse du serveur d'IA.
Dans `/etc/mil/mil.env` : URL et clé **publique** Supabase.

Compte administrateur (le mot de passe initial est **saisi**, jamais écrit dans un fichier) :
```bash
cd /opt/mil && sudo .venv/bin/python -m mil initialiser
```
```bash
sudo chown -R mil:mil /opt/mil && sudo chmod -R go-rwx /opt/mil/donnees
```

### 3.3 Service et HTTPS
```bash
sudo cp deploy/mil.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now mil
```
```bash
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo systemctl reload caddy
```
(Le Caddyfile est prêt pour mil.cabinet-tb.tn ; le certificat HTTPS est obtenu automatiquement une fois le sous-domaine créé.)

### 3.4 Sauvegardes
Sauvegarder chaque nuit `donnees/` et `connaissances/`, chiffrées, hors du serveur (ex. OVH Object Storage
avec `restic`). Tester une restauration chaque trimestre.

## 4. Supabase (deuxième identification)

1. Projet Supabase (le même que le portail d'audit peut servir) → **Project Settings → API** : copier l'URL et
   la clé **publique** dans `/etc/mil/mil.env`. Ne jamais utiliser la clé secrète / service_role.
2. **Authentication → Email Templates → Magic Link** : le modèle doit afficher le code avec `{{ .Token }}`
   (sinon l'e-mail contient un lien au lieu du code). À vérifier dans votre tableau de bord.
3. **Authentication → Users** : ajouter l'adresse de chaque utilisateur de MIL (avec
   `creer_utilisateur = false`, une adresse absente de Supabase ne reçoit pas de code : double contrôle).
4. **Authentication → SMTP** : utiliser votre propre serveur d'envoi (l'envoi par défaut de Supabase est très
   limité en volume) ; vérifier la durée de validité du code (quelques minutes).
5. Laisser le CAPTCHA de Supabase désactivé pour ce projet : MIL appelle Supabase depuis le serveur, après
   avoir vérifié le mot de passe et appliqué ses propres limites de tentatives.

Si Supabase est injoignable, **personne ne peut se connecter** (choix de sécurité : pas de contournement).
Les sessions déjà ouvertes continuent jusqu'à leur expiration.

## 5. GitHub

- Dépôt **privé** ; protection de la branche principale (revue obligatoire, contrôles verts obligatoires).
- Authentification à deux facteurs obligatoire pour tous les membres de l'organisation.
- Contrôles automatiques à chaque modification (`.github/workflows/ci.yml`) : analyse du code, tests de
  sécurité, **audit des vulnérabilités connues des dépendances** (`pip-audit`).
- Mises à jour des dépendances proposées chaque semaine (`.github/dependabot.yml`).
- Activer *Secret scanning* et *Push protection* (Settings → Code security).
- `config.toml`, `donnees/` et les fichiers `.env` sont exclus du dépôt (`.gitignore`).

## 6. En cas d'incident

| Situation | Action immédiate |
|---|---|
| Mot de passe d'un utilisateur compromis | Interface → Utilisateurs → réinitialiser (sessions fermées) ; vérifier le journal. |
| Clé d'API exposée | `python -m mil cle revoquer <n°>` ; en créer une nouvelle. |
| Accès suspect | `python -m mil journal 200` ; désactiver le compte ; changer le mot de passe administrateur. |
| Clé Supabase exposée | Supabase → API → régénérer la clé ; mettre à jour `/etc/mil/mil.env` ; `systemctl restart mil`. |
| Serveur compromis | Isoler le serveur (OVH : mode rescue), réinstaller, restaurer les sauvegardes, réinitialiser tous les mots de passe et toutes les clés. |

## 7. Vérifié par les tests automatiques

Chaque point des sections 1 et 2 est couvert par un test (`tests/test_web_api.py`, `tests/test_mfa.py`) :
accès refusé sans connexion complète, impossibilité de sauter l'étape du code ou du changement de mot de passe,
limites d'essais, verrouillage, absence d'énumération des comptes, sessions fermées, rôles, clés sans droits
d'administration, CSRF et origine, en-têtes de sécurité, adresse réelle derrière le proxy, refus des
configurations dangereuses, secrets jamais stockés en clair, format exact des requêtes Supabase.

## 8. Ce qui reste de votre ressort

- Un **audit de sécurité indépendant** (test d'intrusion) avant d'y confier des données sensibles.
- La sécurité des boîtes e-mail des utilisateurs (elles reçoivent les codes) : activer leur propre 2FA.
- La surveillance du journal et l'application des mises à jour (système, dépendances, modèles).
