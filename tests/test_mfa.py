"""Deuxième identification Supabase : requêtes HTTP réelles vers un serveur Supabase simulé."""
import pytest

from conftest import _Stub, serve
from mil.mfa import MFAError, SupabaseOTP


class SupabaseStub(_Stub):
    requests, mode = [], "ok"

    def do_POST(self):
        body = self._read()
        SupabaseStub.requests.append((self.path, dict(self.headers), body))
        if self.path == "/auth/v1/otp":
            if SupabaseStub.mode == "rate":
                return self._send({"code": 429, "msg": "email rate limit exceeded"}, 429)
            if SupabaseStub.mode == "signup":
                return self._send({"code": 422, "msg": "Signups not allowed for otp"}, 422)
            return self._send({})
        if self.path == "/auth/v1/verify":
            if body.get("token") == "482913" and body.get("type") == "email":
                return self._send({"access_token": "jeton-supabase", "token_type": "bearer", "user": {"id": "u1"}})
            return self._send({"code": 403, "msg": "Token has expired or is invalid"}, 403)
        if self.path.startswith("/auth/v1/logout"):
            return self._send({}, 204)
        self._send({}, 404)


@pytest.fixture
def supa(monkeypatch):
    srv = serve(SupabaseStub)
    SupabaseStub.requests, SupabaseStub.mode = [], "ok"
    otp = SupabaseOTP("https://projet.supabase.co", "sb_publishable_cle")
    otp.base = f"http://127.0.0.1:{srv.server_port}/auth/v1"  # même client, serveur simulé local
    otp.http.trust_env = False
    yield otp
    srv.shutdown()


def test_send_code_uses_official_contract(supa):
    supa.send("t.bakir@tb.tn")
    path, headers, body = SupabaseStub.requests[0]
    assert path == "/auth/v1/otp" and body == {"email": "t.bakir@tb.tn", "create_user": False, "data": {}}
    assert headers["apikey"] == "sb_publishable_cle" and "Authorization" not in headers  # nouvelle clé : jamais en Bearer


def test_verify_code_then_supabase_session_closed(supa):
    assert supa.verify("t.bakir@tb.tn", " 482 913 ") is True
    (p1, _, b1), (p2, h2, _) = SupabaseStub.requests
    assert p1 == "/auth/v1/verify" and b1 == {"email": "t.bakir@tb.tn", "token": "482913", "type": "email"}
    assert p2 == "/auth/v1/logout?scope=local" and h2["Authorization"] == "Bearer jeton-supabase"


def test_wrong_or_malformed_code(supa):
    assert supa.verify("t.bakir@tb.tn", "000000") is False
    n = len(SupabaseStub.requests)
    assert supa.verify("t.bakir@tb.tn", "abc'; drop") is False and len(SupabaseStub.requests) == n  # jamais transmis


@pytest.mark.parametrize("mode, message", [("rate", "patientez"), ("signup", "ajouter dans Supabase")])
def test_send_errors_are_explained(supa, mode, message):
    SupabaseStub.mode = mode
    with pytest.raises(MFAError) as e:
        supa.send("t.bakir@tb.tn")
    assert message in str(e.value)


def test_unreachable_supabase():
    otp = SupabaseOTP("https://projet.supabase.co", "cle-jwt-ancienne")
    otp.base, otp.http.trust_env = "http://127.0.0.1:9/auth/v1", False
    assert otp.http.headers["Authorization"] == "Bearer cle-jwt-ancienne"  # ancienne clé JWT : aussi en Bearer
    with pytest.raises(MFAError) as e:
        otp.send("t.bakir@tb.tn")
    assert "injoignable" in str(e.value)


def test_requires_https_project_and_key():
    for url, key in (("http://projet.supabase.co", "k"), ("https://projet.supabase.co", "")):
        with pytest.raises(ValueError):
            SupabaseOTP(url, key)
