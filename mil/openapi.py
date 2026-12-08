"""Description OpenAPI 3.1 de l'API publique de MIL (servie sur /api/v1/openapi.json)."""
from __future__ import annotations

VERSION = "1.0.0"


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, **({"required": required} if required else {})}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
CONV = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$",
        "description": "Identifiant de conversation choisi par l'application appelante (l'historique en dépend)."}
PIECE = _obj({"nom": {"type": "string", "example": "facture.pdf"},
              "donnees": {"type": "string", "contentEncoding": "base64", "description": "Contenu du fichier en base64"}},
             ["nom", "donnees"])
SOURCE = _obj({"type": {"type": "string", "enum": ["document", "fichier", "memoire", "web", "piece_jointe",
                                                     "commande", "modification", "application", "experience"]},
               "ref": S, "titre": S})
REPLY = _obj({
    "reponse": {"type": "string", "description": "Réponse en Markdown (titres numérotés, section Contrôle qualité)"},
    "moteur": {"type": "string", "enum": ["principal", "secours", "aucun"]},
    "info": {"type": "string", "description": "Information de fonctionnement (bascule, pièce jointe réduite…)"},
    "experience_id": {"type": "integer", "description": "À renvoyer dans /avis pour noter la réponse"},
    "appris": {"type": "array", "items": S},
    "sources": {"type": "array", "items": SOURCE},
    "qualite": _obj({"relecture": B, "verdict": {"type": "string", "enum": ["valide", "corrige", "signale"]},
                     "confiance": S, "alertes": {"type": "array", "items": S},
                     "non_verifiees": {"type": "array", "items": S}}),
})
ERROR = _obj({"erreur": S}, ["erreur"])


def _op(summary: str, desc: str, body: dict | None = None, resp: dict | None = None, tag: str = "Assistant",
        admin: bool = False, example: dict | None = None) -> dict:
    op = {"summary": summary, "description": desc + ("\n\nRéservé à l'**admin**istrateur, depuis une session ouverte "
                                                     "dans l'interface (jamais avec une clé d'API)." if admin else ""),
          "tags": [tag], "responses": {
              "200": {"description": "Succès", "content": {"application/json": {"schema": resp or _obj({"ok": B})}}},
              "400": {"description": "Requête invalide", "content": {"application/json": {"schema": ERROR}}},
              "401": {"description": "Clé d'API absente ou invalide"},
              "429": {"description": "Trop de requêtes (voir l'en-tête Retry-After)"}}}
    if admin:
        op["responses"]["403"] = {"description": "Rôle admin requis"}
    if body:
        media = {"schema": body}
        if example:
            media["example"] = example
        op["requestBody"] = {"required": True, "content": {"application/json": media}}
    return op


def spec(server_url: str = "/") -> dict:
    paths = {
        "/api/v1/chat": {"post": _op(
            "Poser une question à MIL",
            "MIL analyse la demande (documents, pièces jointes, outils, applications connectées), fait relire "
            "sa réponse par son contrôle qualité, puis répond en citant ses sources.",
            _obj({"conversation": CONV, "message": {"type": "string", "maxLength": 100000},
                  "pieces": {"type": "array", "maxItems": 10, "items": PIECE}}, ["conversation", "message"]),
            REPLY, example={"conversation": "crm-client-42", "message": "Résume les impayés de ce client."})},
        "/api/v1/avis": {"post": _op(
            "Noter une réponse (apprentissage)",
            "👍 : la réponse devient un exemple validé. 👎 avec correction : MIL en tire une leçon durable.",
            _obj({"conversation": CONV, "experience_id": I, "positif": B, "correction": S},
                 ["conversation", "experience_id", "positif"]),
            _obj({"ok": B, "message": S, "lecon": S}), tag="Apprentissage")},
        "/api/v1/ton": {"post": _op("Changer le ton d'une conversation", "Préréglage ou description libre.",
                                    _obj({"conversation": CONV, "ton": S}, ["conversation", "ton"]), _obj({"ton": S}))},
        "/api/v1/plustard": {"post": _op("Mettre une question en attente",
                                         "Traitée par le moteur principal à son retour (/sync).",
                                         _obj({"message": S}, ["message"]), _obj({"id": I}))},
        "/api/v1/sync": {"post": _op("Traiter la file d'attente", "Questions, recherches et vérifications en attente.",
                                     None, _obj({"traitees": {"type": "array", "items": _obj({"question": S,
                                                                                               "reponse": S})}}))},
        "/api/v1/apprendre": {"post": _op("Enseigner un texte", "Ajouté à la base de connaissances avec sa provenance.",
                                          _obj({"texte": S, "titre": S}, ["texte"]), _obj({"ok": B, "message": S}),
                                          tag="Apprentissage")},
        "/api/v1/apprendre-web": {"post": _op("Apprendre depuis Internet",
                                              "Recherche, lecture, synthèse sourcée conservée pour l'usage hors ligne.",
                                              _obj({"sujet": S}, ["sujet"]), _obj({"ok": B, "message": S}),
                                              tag="Apprentissage")},
        "/api/v1/documents": {"post": _op("Ajouter un document à la base de connaissances",
                                          "PDF, Word, Excel, PowerPoint, texte… indexé immédiatement.",
                                          PIECE, _obj({"ok": B, "message": S}), tag="Apprentissage")},
        "/api/v1/apprentissage": {"get": _op("Ce que MIL a appris", "Statistiques, règles, leçons.",
                                             resp=_obj({"stats": {"type": "object"}, "regles": {"type": "array"},
                                                        "lecons": {"type": "array"}}), tag="Apprentissage")},
        "/api/v1/statut": {"get": _op("État de MIL", "Moteurs d'IA, file d'attente, applications connectées.",
                                      resp={"type": "object"}, tag="Administration")},
        "/api/v1/moi": {"get": _op("Identité de l'appelant", "Nom et rôle de la clé ou de l'utilisateur.",
                                   resp=_obj({"nom": S, "role": S, "type": S}), tag="Administration")},
        "/api/v1/admin/regle": {"post": _op("Ajouter une règle permanente", "Consigne appliquée à toutes les réponses.",
                                            _obj({"texte": S}, ["texte"]), _obj({"id": I}), "Administration", True)},
        "/api/v1/mot-de-passe": {"post": _op("Changer son mot de passe",
                                             "Session de l'interface uniquement. Toutes les sessions sont ensuite fermées.",
                                             _obj({"actuel": S, "nouveau": S}, ["actuel", "nouveau"]), tag="Administration")},
        "/api/v1/admin/utilisateurs": {
            "get": _op("Lister les comptes", "État : actif, verrouillé, mot de passe à changer.", resp={"type": "object"},
                       tag="Administration", admin=True),
            "post": _op("Créer un compte", "Renvoie un mot de passe temporaire, affiché une seule fois, à changer à la "
                        "première connexion.", _obj({"identifiant": {"type": "string", "format": "email"}, "nom": S},
                                                    ["identifiant"]), _obj({"id": I, "mot_de_passe_temporaire": S}),
                        "Administration", True)},
        "/api/v1/admin/utilisateurs/reinitialiser": {"post": _op(
            "Réinitialiser un mot de passe", "Nouveau mot de passe temporaire ; sessions du compte fermées.",
            _obj({"identifiant": S}, ["identifiant"]), _obj({"mot_de_passe_temporaire": S}), "Administration", True)},
        "/api/v1/admin/utilisateurs/activer": {"post": _op("Activer ou désactiver un compte", "Effet immédiat.",
                                                           _obj({"identifiant": S, "actif": B}, ["identifiant", "actif"]),
                                                           tag="Administration", admin=True)},
        "/api/v1/admin/journal": {"get": _op("Journal de sécurité", "Connexions, codes, actions d'administration.",
                                             resp={"type": "object"}, tag="Administration", admin=True)},
        "/api/v1/admin/cles": {
            "get": _op("Lister les clés d'API", "Préfixe, dernière utilisation.", resp={"type": "object"},
                       tag="Administration", admin=True),
            "post": _op("Créer une clé d'API", "La clé n'est renvoyée qu'une seule fois : conservez-la. Une clé n'a "
                        "jamais les droits d'administration.", _obj({"nom": S}, ["nom"]), _obj({"id": I, "cle": S}),
                        "Administration", True)},
        "/api/v1/admin/cles/revoquer": {"post": _op("Révoquer une clé d'API", "Effet immédiat.",
                                                    _obj({"id": I}, ["id"]), tag="Administration", admin=True)},
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "API MIL", "version": VERSION,
                 "description": "API de l'assistant IA MIL (MIL Solutions). Authentification par clé d'API, dans "
                                "l'en-tête Authorization (Bearer) ; les clés sont créées par un administrateur."},
        "servers": [{"url": server_url}],
        "security": [{"cleApi": []}],
        "components": {"securitySchemes": {"cleApi": {"type": "http", "scheme": "bearer",
                                                      "description": "Clé d'API MIL (mil_…)"}}},
        "paths": paths,
    }
