# MIL — assistant IA de MIL Solutions

MIL est un assistant IA **entièrement hébergé sur vos serveurs** : aucun service d'IA externe, aucun
abonnement, aucune donnée envoyée à un tiers. Il répond aux questions en citant ses sources, lit les
documents et les photos, développe des applications, conçoit des interfaces, se connecte à vos
applications et expose sa **propre API**.

## 1. Principe

| Moteur | Où | Rôle |
|---|---|---|
| **Principal** | serveur d'IA de l'entreprise (GPU) | modèle open-weight puissant ; répond en temps normal |
| **Secours** | le poste ou le serveur web | modèle plus léger ; prend le relais automatiquement si le serveur principal est injoignable |

Les deux moteurs utilisent les mêmes outils, documents, mémoire et applications, et la même conversation
continue d'un moteur à l'autre. Chacun peut être servi par **Ollama** ou par tout serveur au format
compatible OpenAI hébergé par vous (**vLLM**, llama.cpp, LM Studio, LocalAI…).

```
  Navigateurs de l'équipe ──┐                         ┌── Moteur principal (serveur GPU)
  Autres applications (API) ─┼──▶ MIL (serveur web) ──┤
                             │   comptes · clés d'API └── Moteur de secours (poste)
                             │   outils · mémoire · documents · applications (MCP, API)
                             └── SQLite local : historique, apprentissage, index
```

### Niveau d'intelligence — à lire avant de choisir le matériel
L'intelligence de MIL est celle des modèles que vous hébergez : un serveur plus puissant donne un MIL plus
capable. Les garde-fous de MIL (sources, relecture critique, contrôles automatiques, apprentissage)
améliorent la fiabilité de n'importe quel modèle, mais ne transforment pas un petit modèle en grand.

| Matériel du serveur principal | Modèles conseillés (Ollama ou vLLM) | Usage |
|---|---|---|
| GPU 24 Go | `qwen3:32b` (quantifié), `mistral-small3.2` | bon assistant d'équipe, code courant |
| 2 × 48 Go ou 80 Go | `llama3.3:70b`, `qwen3:32b` non quantifié | analyses longues, code plus complexe |
| Serveur multi-GPU | `qwen3:235b` (MoE) et équivalents | le plus haut niveau open-weight |
| Poste de secours, 16 Go | `qwen3:8b` / vision `qwen2.5vl:7b` | continuité de service |

Vision : un modèle multimodal (`vision = true`) lit lui-même les images ; sinon `modele_vision` les décrit.
Pour le code, les modèles spécialisés (famille « coder ») donnent de meilleurs résultats.

## 2. Capacités

- **Questions et analyses** : réponses structurées (1. Constat · 2. Analyse · 3. Recommandation · 4. Sources),
  sources décrites et tracées, ton professionnel par défaut et modifiable.
- **Documents et photos** : PDF (y compris scannés), Word, Excel, PowerPoint, images, HTML, CSV, code ;
  outil de zoom pour les détails (petit texte, valeur d'un graphique, cote d'un plan).
- **Développement d'applications et d'agents** : lecture et recherche dans le code, modifications ciblées,
  exécution des tests (à activer), aperçu réel des interfaces ; fiche de référence vérifiée pour créer des
  agents (`connaissances/reference/creer-un-agent-ia.md`, exemples exécutés par les tests).
- **Design** : propose plusieurs directions visuelles, évite les automatismes génériques, vérifie
  l'accessibilité et **regarde son propre rendu** (ordinateur et mobile) avant de livrer.
- **Internet** : recherche via un moteur SearXNG (open source, auto-hébergeable) et lecture de pages, avec
  protection contre l'accès aux adresses internes ; les pages lues sont conservées pour l'usage hors ligne.
- **Applications de l'entreprise** :
  - par **API** (`[[api_externes]]`) : MIL appelle les API déclarées (CRM, facturation, ERP…), sans
    pouvoir en sortir ; toute écriture demande une confirmation ;
  - par **MCP** (`[[connecteurs]]`, standard ouvert) : fichiers, Git, bases de données, GitHub, et tout
    service exposant un serveur MCP, y compris avec connexion OAuth.
- **API propre de MIL** (`/api/v1`, documentation sur `/api/docs`, description OpenAPI) : vos autres
  applications utilisent MIL avec une clé d'API.

## 3. Fiabilité et contrôle qualité

1. **Consignes** : consulter les documents internes et la mémoire avant de répondre ; ne jamais inventer un
   chiffre, une date, un nom ou une référence ; « Réfléchis étape par étape avant de conclure. Analyse
   d'abord, conclus ensuite. » ; règle de priorité en cas de contradiction entre sources.
2. **Traçabilité** : tout ce que MIL consulte est enregistré par le programme (documents, pages, mémoire,
   commandes, applications) et listé dans la section « Contrôle qualité ».
3. **Contrôles automatiques** (indépendants du modèle) : références citées mais non consultées ; « les tests
   passent » sans exécution réussie tracée ; pas de relance automatique après une action déjà effectuée.
4. **Relecture critique** avant affichage (`[qualite] relecture`) : exactitude, sources, logique, actions,
   forme ; le brouillon est validé ou corrigé, avec un niveau de confiance.

## 4. Auto-apprentissage et correction

| MIL apprend… | Comment |
|---|---|
| des utilisateurs | « Oui, juste » : la réponse devient un exemple · « Non, corriger » : MIL en tire une leçon |
| de lui-même | erreurs trouvées à la relecture → leçons ; `/consolider` fusionne et signale les contradictions |
| des textes et documents | panneau Apprentissage, `/apprendre`, API `/documents` |
| d'Internet | `/apprendre-web <sujet ou adresse>`, `/veille` ; fiches sourcées conservées |
| des commandes | règles permanentes de l'équipe (`/regle`, administrateur) |

Il **corrige ses informations** : notes de mémoire corrigées ou retirées (historique conservé), documents
périmés signalés puis archivés (`/archiver-doc`). Les réponses du moteur de secours jugées incertaines sont
revérifiées par le moteur principal à son retour. Règles ≠ connaissances : seuls des humains créent des
règles ; ce qui vient d'Internet ou des documents reste une donnée à citer. `validation_humaine = true` fait
valider les leçons automatiques par un administrateur.

## 5. Sécurité

Résumé — détail, mise en ligne OVH, réglages Supabase et GitHub, procédure d'incident : **[SECURITE.md](SECURITE.md)**.

- **Seules les personnes ayant un compte accèdent à MIL** : aucune page, donnée ni documentation n'est
  servie avant une connexion complète.
- **Un seul administrateur** (`t.bakir@tb.tn`, réglable) : lui seul crée les comptes et les clés d'API.
- **Connexion en 3 étapes** : mot de passe → **code à usage unique envoyé par e-mail via Supabase** (à chaque
  connexion) → changement obligatoire du mot de passe temporaire à la première connexion.
- Mots de passe : scrypt (niveau OWASP), 12 caractères et 3 types minimum ; verrouillage après 5 échecs ;
  sessions limitées (30 min d'inactivité, 8 h maximum) ; journal de sécurité.
- Clés d'API sans droits d'administration, révocables, limitées en débit.
- Protections navigateur (CSP stricte, CSRF, HSTS, cookies `__Host-` sécurisés), refus de démarrer avec une
  configuration dangereuse, dépendances auditées à chaque modification sur GitHub.

## 6. Installation

```bash
./installer.sh
```
Sous Windows : `.\installer.ps1`. Le script installe les dépendances, crée `config.toml`, télécharge les
modèles servis par Ollama sur ce poste, propose Playwright (aperçu des pages) et crée le compte de
l'administrateur avec `python -m mil initialiser` : le **mot de passe initial est saisi à ce moment-là**
(jamais écrit dans un fichier) et devra être changé à la première connexion.

Comptes (interface : Apprentissage → Utilisateurs, ou sur le serveur) :
```bash
python -m mil utilisateur ajouter lea@tb.tn "Léa B."
```
```bash
python -m mil cle creer "Logiciel CRM"
```

## 7. Mise en ligne (OVH, GitHub, Supabase)

Guide pas à pas pour **https://mil.cabinet-tb.tn** : **[deploy/MISE-EN-LIGNE.md](deploy/MISE-EN-LIGNE.md)**.
Principes de sécurité et procédure d'incident : **[SECURITE.md](SECURITE.md)** : serveur OVH durci (pare-feu, SSH par clé,
mises à jour automatiques), service système cloisonné (`deploy/mil.service`), HTTPS automatique
(`deploy/Caddyfile`), secrets hors du code (`deploy/mil.env.exemple`), réglages Supabase (modèle d'e-mail avec
le code), dépôt GitHub privé avec contrôles automatiques (`.github/`).

## 8. Utilisation

- **Interface web** : `python -m mil web`, puis connexion avec votre compte. Joindre des fichiers (trombone),
  noter les réponses, panneau Apprentissage (textes, documents, Internet, règles, clés d'API).
- **Console** : `python -m mil` ; `/aide` liste les commandes (`/joindre`, `/ton`, `/mode`, `/bien`, `/mal`,
  `/apprendre`, `/regle`, `/connecteurs`, `/sync`…).
- **API** : documentation interactive sur `/api/docs`. Exemple :
  ```bash
  curl -X POST https://mil.votre-domaine.tn/api/v1/chat -H "Authorization: Bearer mil_..." -H "Content-Type: application/json" -d '{"conversation": "crm-42", "message": "Résume les impayés du client 42"}'
  ```

## 9. Vérifier

Tests automatiques (moteurs simulés, serveurs HTTP réels, vrai navigateur et vrai serveur MCP si disponibles) :
```bash
python -m pytest tests -q
```
Vérification avec **vos** modèles (8 épreuves contrôlées automatiquement : réponse sourcée, refus d'inventer,
calcul, lecture d'une photo de facture, code avec tests relancés indépendamment, correction retenue) :
```bash
python verification_reelle.py --moteur principal
```

## 10. Limites connues

- La qualité des réponses dépend des modèles hébergés (voir le tableau du §1).
- Recherche dans les documents et les leçons par mots-clés (BM25) : une formulation très différente peut
  ne pas retrouver une information. Piste : recherche sémantique avec un modèle d'embeddings local.
- Un tour de conversation à la fois sur le serveur web (les modèles locaux gèrent mal le parallélisme) :
  pour une grande équipe, il faudra servir le moteur principal avec vLLM et lever ce verrou (évolution à prévoir).
- `/veille` se lance à la main ou par une tâche planifiée.
