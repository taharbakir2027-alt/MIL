"""Connecteurs d'applications via MCP (Model Context Protocol), le standard ouvert des connecteurs d'IA.

L'agent est lui-même un « hôte MCP » : il se connecte aux serveurs MCP déclarés dans config.toml et
expose leurs outils aux deux moteurs de MIL (principal et secours).
  - serveur local (commande lancée sur le poste) : fonctionne aussi sans Internet ;
  - serveur distant (URL https) : nécessite Internet ; jeton lu dans une variable d'environnement.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import urllib.parse
import webbrowser
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path

NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


@dataclass
class _Server:
    cfg: dict
    session: object = None
    tools: list = field(default_factory=list)
    error: str = ""
    ready: threading.Event = field(default_factory=threading.Event)
    stop: asyncio.Event | None = None


class MCPManager:
    def __init__(self, servers: list[dict], log_dir: str, timeout_s: float = 30):
        self.log_dir = Path(log_dir)
        self.timeout = timeout_s
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="mcp").start()
        self.servers: dict[str, _Server] = {}
        self._index: dict[str, tuple[str, object]] = {}  # nom exposé -> (serveur, outil MCP)
        self.connect(servers)

    # ------------------------------------------------------------------ connexion
    def connect(self, servers: list[dict]) -> None:
        for cfg in servers:
            if not cfg.get("actif", True):
                continue
            name = NAME_RE.sub("_", cfg["nom"])[:20]
            st = self.servers[name] = _Server(cfg)
            asyncio.run_coroutine_threadsafe(self._serve(st), self.loop)
        for st in self.servers.values():  # connexions en parallèle, attente bornée
            # première connexion OAuth : laisser le temps à l'utilisateur de se connecter dans le navigateur
            wait = 300 if st.cfg.get("oauth") and not self._token_path(st).exists() else self.timeout
            if not st.ready.wait(wait):
                st.error = st.error or f"pas de réponse après {wait:.0f} s"
        self._build_index()

    async def _serve(self, st: _Server) -> None:
        """Tâche de vie d'un serveur : ouvre la connexion, puis attend l'arrêt (même tâche pour fermer)."""
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        st.stop = asyncio.Event()
        exp = os.path.expandvars
        try:
            async with AsyncExitStack() as stack:
                if st.cfg.get("url"):
                    headers = {k: exp(v) for k, v in st.cfg.get("en_tetes", {}).items()}
                    auth = self._oauth(st) if st.cfg.get("oauth") else None
                    http = await stack.enter_async_context(create_mcp_http_client(headers=headers, auth=auth))
                    streams = await stack.enter_async_context(streamable_http_client(st.cfg["url"], http_client=http))
                else:
                    log = stack.enter_context(open(self.log_dir / f"mcp-{st.cfg['nom']}.log", "a", encoding="utf-8"))
                    params = StdioServerParameters(
                        command=exp(st.cfg["commande"]), args=[exp(a) for a in st.cfg.get("args", [])],
                        env={**os.environ, **{k: exp(v) for k, v in st.cfg.get("env", {}).items()}})
                    streams = await stack.enter_async_context(stdio_client(params, errlog=log))
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
                await session.initialize()
                st.tools = list((await session.list_tools()).tools)
                st.session = session
                st.ready.set()
                await st.stop.wait()
        except BaseException as e:  # noqa: BLE001 — on garde le message pour /connecteurs
            st.error = _describe_error(e)
        finally:
            st.session = None
            st.ready.set()

    def _token_path(self, st: _Server) -> Path:
        return self.log_dir / "oauth" / f"{NAME_RE.sub('_', st.cfg['nom'])}.json"

    def _oauth(self, st: _Server):
        """Connexion OAuth (navigateur) pour les services en ligne qui l'exigent ; jetons conservés sur disque."""
        from mcp.client.auth import OAuthClientProvider
        from mcp.shared.auth import OAuthClientMetadata

        port = int(st.cfg.get("oauth_port", 33418))
        name = st.cfg["nom"]

        async def redirect(url: str) -> None:
            print(f"\n🔐 Autorisez l'accès à « {name} » dans votre navigateur :\n   {url}\n", file=sys.stderr)
            webbrowser.open(url)

        return OAuthClientProvider(
            server_url=st.cfg["url"],
            client_metadata=OAuthClientMetadata(
                client_name="Agent IA hybride", redirect_uris=[f"http://127.0.0.1:{port}/callback"],
                token_endpoint_auth_method="none", scope=st.cfg.get("oauth_scope")),
            storage=FileTokenStorage(self._token_path(st)),
            redirect_handler=redirect,
            callback_handler=lambda: wait_for_oauth_callback(port),
        )

    def close(self) -> None:
        for st in self.servers.values():
            if st.stop is not None:
                self.loop.call_soon_threadsafe(st.stop.set)
        self.servers.clear()
        self._index.clear()

    def reconnect(self, servers: list[dict]) -> None:
        self.close()
        self.connect(servers)

    # ------------------------------------------------------------------ outils
    def _build_index(self) -> None:
        self._index.clear()
        for sname, st in self.servers.items():
            allow, deny = set(st.cfg.get("outils", [])), set(st.cfg.get("outils_exclus", []))
            for t in st.tools:
                if (allow and t.name not in allow) or t.name in deny:
                    continue
                exposed = NAME_RE.sub("_", f"{sname}__{t.name}")[:64]
                self._index[exposed] = (sname, t)

    def tool_defs(self) -> list[dict]:
        defs = []
        for exposed, (sname, t) in sorted(self._index.items()):
            schema = dict(t.input_schema or {})
            schema.setdefault("type", "object")
            schema.setdefault("properties", {})
            defs.append({"name": exposed, "input_schema": schema,
                         "description": f"[Application « {sname} »] {t.description or t.name}"[:1024]})
        return defs

    def owns(self, name: str) -> bool:
        return name in self._index

    def needs_confirmation(self, name: str) -> bool:
        sname, t = self._index[name]
        policy = self.servers[sname].cfg.get("confirmer", "ecriture")
        if policy == "jamais":
            return False
        if policy == "toujours":
            return True
        ann = getattr(t, "annotations", None)  # "ecriture" : on ne confirme que ce qui peut modifier
        return not (ann is not None and ann.read_only_hint)

    def call(self, name: str, args: dict) -> tuple[str, bool, list[tuple[str, str]]]:
        """Appelle l'outil. Retourne (texte, est_une_erreur, images [(type MIME, base64)])."""
        sname, t = self._index[name]
        st = self.servers.get(sname)
        if st is None or st.session is None:
            return f"Application « {sname} » déconnectée ({st.error if st else 'inconnue'}).", True, []
        fut = asyncio.run_coroutine_threadsafe(st.session.call_tool(t.name, args), self.loop)
        try:
            res = fut.result(timeout=float(st.cfg.get("delai_s", 120)))
        except Exception as e:  # noqa: BLE001
            fut.cancel()
            return f"Échec de l'appel à « {sname} » : {_describe_error(e)}", True, []
        if not hasattr(res, "content"):
            return "L'application demande une saisie interactive, non prise en charge.", True, []
        texts, images = [], []
        for c in res.content:
            if c.type == "text":
                texts.append(c.text)
            elif c.type == "image":
                images.append((c.mime_type, c.data))
            elif c.type == "resource" and getattr(c.resource, "text", None):
                texts.append(c.resource.text)
            else:
                texts.append(f"[contenu de type {c.type}]")
        return "\n".join(texts) or "(résultat vide)", bool(res.is_error), images

    def status(self) -> list[dict]:
        out = []
        for sname, st in self.servers.items():
            n = sum(1 for s, _ in self._index.values() if s == sname)
            out.append({"nom": sname, "connecte": st.session is not None, "outils": n, "erreur": st.error,
                        "type": "distant" if st.cfg.get("url") else "local"})
        return out


def _describe_error(e: BaseException) -> str:
    while isinstance(e, BaseExceptionGroup) and e.exceptions:  # erreurs groupées d'anyio
        e = e.exceptions[0]
    return f"{type(e).__name__}: {e}"[:300]


class FileTokenStorage:
    """Jetons OAuth d'un service, enregistrés dans un fichier lisible par le seul utilisateur."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, key: str, model) -> None:
        data = self._load()
        data[key] = model.model_dump(mode="json", exclude_none=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken
        d = self._load().get("tokens")
        return OAuthToken.model_validate(d) if d else None

    async def set_tokens(self, tokens) -> None:
        self._save("tokens", tokens)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull
        d = self._load().get("client")
        return OAuthClientInformationFull.model_validate(d) if d else None

    async def set_client_info(self, client_info) -> None:
        self._save("client", client_info)


async def wait_for_oauth_callback(port: int, timeout_s: float = 300):
    """Attend le retour du navigateur sur http://127.0.0.1:<port>/callback?code=…&state=…"""
    from mcp.shared.auth import AuthorizationCodeResult

    result: asyncio.Future = asyncio.get_running_loop().create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            line = (await reader.readline()).decode("latin-1")
            target = line.split(" ")[1] if line.count(" ") >= 2 else "/"
            parsed = urllib.parse.urlsplit(target)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            ok = parsed.path == "/callback" and "code" in q
            body = ("<h1>Connexion réussie</h1><p>Vous pouvez fermer cet onglet.</p>" if ok else
                    f"<h1>Connexion refusée</h1><p>{q.get('error', 'réponse invalide')}</p>").encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
            if not result.done():
                if ok:
                    result.set_result(AuthorizationCodeResult(code=q["code"], state=q.get("state"), iss=q.get("iss")))
                elif "error" in q:
                    result.set_exception(RuntimeError(f"autorisation refusée : {q['error']}"))
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", port)
    try:
        return await asyncio.wait_for(result, timeout_s)
    finally:
        server.close()
