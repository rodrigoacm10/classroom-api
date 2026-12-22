import base64
import hashlib
import secrets
import time
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.testclient import TestClient

from mcp_server.http_app import build_mcp_http_app
from mcp_server.oauth_provider import MemoryOAuthStore, StaffLogin, StaffTenant
from security.jwt import create_access_token, decode_access_token

_BASE = "http://127.0.0.1:8000"
_RESOURCE = f"{_BASE}/mcp"
_REDIRECT = "http://127.0.0.1:9999/callback"
_USER = uuid4()
_TENANT = uuid4()
_OTHER = uuid4()


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _quiet_limiter() -> Limiter:
    """Os testes de fluxo não dependem do Redis do slowapi de produção."""
    limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")
    limiter.enabled = False
    return limiter


def _app(
    login: StaffLogin | None,
    *,
    revoked: set[str] | None = None,
    lookup=None,
    store: MemoryOAuthStore | None = None,
    client_cap: int | None = None,
    client_ttl_seconds: int | None = None,
    rate_limiter: Limiter | None = None,
    login_rate_limit: str | None = None,
    register_rate_limit: str | None = None,
):
    blocked = revoked if revoked is not None else set()
    memory = store or MemoryOAuthStore()

    async def authenticate(email: str, password: str) -> StaffLogin | None:
        if email == "ana@escola.dev" and password == "certa":
            return login
        return None

    async def check(jti, user_id, iat):
        return jti in blocked, False

    async def blacklist(jti: str, seconds: int) -> None:
        blocked.add(jti)

    if lookup is None:

        async def lookup(user_id, tenant_id):
            if login is None:
                return None
            match = next((item for item in login.tenants if item.tenant_id == tenant_id), None)
            if match is None or match.role not in {"admin", "professor", "coordenador"}:
                return None
            return match

    return build_mcp_http_app(
        public_base_url=_BASE,
        authenticate=authenticate,
        store=memory,
        check_revocation=check,
        blacklist=blacklist,
        lookup_membership=lookup,
        client_cap=client_cap,
        client_ttl_seconds=client_ttl_seconds,
        rate_limiter=rate_limiter or _quiet_limiter(),
        login_rate_limit=login_rate_limit,
        register_rate_limit=register_rate_limit,
    )


def _register(client: TestClient) -> str:
    response = client.post(
        "/register",
        json={
            "redirect_uris": [_REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "client_name": "teste",
        },
    )
    assert response.status_code == 201
    return response.json()["client_id"]


def _login(client: TestClient, client_id: str, verifier: str) -> str:
    started = client.get(
        "/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": _REDIRECT,
            "response_type": "code",
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
            "resource": _RESOURCE,
            "state": "abc",
        },
        follow_redirects=False,
    )
    assert started.status_code == 302
    txn = parse_qs(urlparse(started.headers["location"]).query)["txn"][0]
    finished = client.post(
        "/oauth/login",
        data={"txn": txn, "email": "ana@escola.dev", "password": "certa"},
        follow_redirects=False,
    )
    assert finished.status_code == 200
    assert "teste" in finished.text
    assert "locus" in finished.text
    approved = client.post(
        "/oauth/consent",
        data={"txn": txn, "decision": "approve"},
        follow_redirects=False,
    )
    assert approved.status_code == 302
    query = parse_qs(urlparse(approved.headers["location"]).query)
    assert query["state"] == ["abc"]
    assert query["iss"] == [f"{_BASE}/"]
    return query["code"][0]


def test_metadata_and_rejected_redirect() -> None:
    app = _app(StaffLogin(user_id=_USER, tenants=[]))
    with TestClient(app) as client:
        metadata = client.get("/.well-known/oauth-authorization-server")
        assert metadata.status_code == 200
        body = metadata.json()
        assert body["issuer"].rstrip("/") == _BASE
        assert body["code_challenge_methods_supported"] == ["S256"]
        protected = client.get("/.well-known/oauth-protected-resource/mcp")
        assert protected.status_code == 200
        assert protected.json()["resource"].rstrip("/") == _RESOURCE
        rejected = client.post(
            "/register",
            json={
                "redirect_uris": ["http://evil.example/steal"],
                "grant_types": ["authorization_code"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert rejected.status_code == 400


def test_browser_login_issues_resource_bound_token_and_rotates_refresh() -> None:
    login = StaffLogin(
        user_id=_USER,
        tenants=[StaffTenant(tenant_id=_TENANT, name="Escola Demo", role="professor")],
    )
    revoked: set[str] = set()
    app = _app(login, revoked=revoked)
    verifier = secrets.token_urlsafe(32)
    with TestClient(app) as client:
        client_id = _register(client)
        code = _login(client, client_id, verifier)
        token = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": _RESOURCE,
            },
        )
        assert token.status_code == 200
        payload = token.json()
        assert payload["token_type"] == "Bearer"
        access = payload["access_token"]
        refresh = payload["refresh_token"]

        missing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert missing.status_code == 401
        assert "oauth-protected-resource" in missing.headers["www-authenticate"]

        accepted = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {access}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert accepted.status_code != 401

        panel = create_access_token(user_id=_USER, tenant_id=_TENANT, role="professor")
        foreign = client.post("/mcp", headers={"Authorization": f"Bearer {panel}"})
        assert foreign.status_code == 401

        reused = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        assert reused.status_code == 400

        rotated = client.post(
            "/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id},
        )
        assert rotated.status_code == 200
        assert rotated.json()["access_token"] != access
        again = client.post(
            "/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id},
        )
        assert again.status_code == 400


def test_several_institutions_require_a_choice() -> None:
    login = StaffLogin(
        user_id=_USER,
        tenants=[
            StaffTenant(tenant_id=_TENANT, name="Escola A", role="professor"),
            StaffTenant(tenant_id=_OTHER, name="Escola B", role="admin"),
        ],
    )
    app = _app(login)
    verifier = secrets.token_urlsafe(32)
    with TestClient(app) as client:
        client_id = _register(client)
        started = client.get(
            "/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": _REDIRECT,
                "response_type": "code",
                "code_challenge": _challenge(verifier),
                "code_challenge_method": "S256",
                "resource": _RESOURCE,
            },
            follow_redirects=False,
        )
        txn = parse_qs(urlparse(started.headers["location"]).query)["txn"][0]
        chooser = client.post(
            "/oauth/login",
            data={"txn": txn, "email": "ana@escola.dev", "password": "certa"},
        )
        assert chooser.status_code == 200
        assert "Escola B" in chooser.text
        consent = client.post(
            "/oauth/login/tenant",
            data={"txn": txn, "tenant_id": str(_OTHER)},
        )
        assert consent.status_code == 200
        assert "Escola B" in consent.text
        assert "teste" in consent.text
        finished = client.post(
            "/oauth/consent",
            data={"txn": txn, "decision": "approve"},
            follow_redirects=False,
        )
        assert finished.status_code == 302
        assert urlparse(finished.headers["location"]).hostname == "127.0.0.1"


def test_wrong_password_stays_on_the_form() -> None:
    app = _app(StaffLogin(user_id=_USER, tenants=[]))
    with TestClient(app) as client:
        client_id = _register(client)
        started = client.get(
            "/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": _REDIRECT,
                "response_type": "code",
                "code_challenge": _challenge("x"),
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        txn = parse_qs(urlparse(started.headers["location"]).query)["txn"][0]
        failed = client.post(
            "/oauth/login",
            data={"txn": txn, "email": "ana@escola.dev", "password": "errada"},
        )
        assert failed.status_code == 401
        assert "inválidos" in failed.text


def test_consent_names_the_client_and_refusal_does_not_issue_a_code() -> None:
    login = StaffLogin(
        user_id=_USER,
        tenants=[StaffTenant(tenant_id=_TENANT, name="Escola Demo", role="professor")],
    )
    app = _app(login)
    with TestClient(app) as client:
        client_id = _register(client)
        started = client.get(
            "/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": _REDIRECT,
                "response_type": "code",
                "code_challenge": _challenge("x"),
                "code_challenge_method": "S256",
                "state": "abc",
            },
            follow_redirects=False,
        )
        txn = parse_qs(urlparse(started.headers["location"]).query)["txn"][0]
        consent = client.post(
            "/oauth/login",
            data={"txn": txn, "email": "ana@escola.dev", "password": "certa"},
        )
        assert consent.status_code == 200
        assert "teste" in consent.text
        assert _REDIRECT in consent.text
        assert "locus" in consent.text
        refused = client.post(
            "/oauth/consent",
            data={"txn": txn, "decision": "deny"},
            follow_redirects=False,
        )
        assert refused.status_code == 302
        query = parse_qs(urlparse(refused.headers["location"]).query)
        assert query["error"] == ["access_denied"]
        assert query["state"] == ["abc"]
        assert "code" not in query


def test_refresh_reads_the_current_membership() -> None:
    current = {"role": "professor"}

    async def lookup(user_id, tenant_id):
        assert user_id == _USER
        assert tenant_id == _TENANT
        role = current["role"]
        if role is None:
            return None
        return StaffTenant(tenant_id=tenant_id, name="Escola Demo", role=role)

    login = StaffLogin(
        user_id=_USER,
        tenants=[StaffTenant(tenant_id=_TENANT, name="Escola Demo", role="professor")],
    )
    app = _app(login, lookup=lookup)
    verifier = secrets.token_urlsafe(32)
    with TestClient(app) as client:
        client_id = _register(client)
        code = _login(client, client_id, verifier)
        token = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": _RESOURCE,
            },
        )
        refresh = token.json()["refresh_token"]
        current["role"] = "coordenador"
        rotated = client.post(
            "/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id},
        )
        assert rotated.status_code == 200
        assert decode_access_token(rotated.json()["access_token"])["role"] == "coordenador"
        current["role"] = "aluno"
        denied = client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rotated.json()["refresh_token"],
                "client_id": client_id,
            },
        )
        assert denied.status_code == 400
        assert denied.json()["error"] == "invalid_grant"
        current["role"] = None
        removed = client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rotated.json()["refresh_token"],
                "client_id": client_id,
            },
        )
        assert removed.status_code == 400
        assert removed.json()["error"] == "invalid_grant"


def test_client_registration_expires_and_stops_at_the_cap() -> None:
    store = MemoryOAuthStore()
    store.clients["antigo"] = ("{}", 1.0)
    app = _app(
        StaffLogin(user_id=_USER, tenants=[]),
        store=store,
        client_cap=1,
        client_ttl_seconds=3600,
    )
    with TestClient(app) as client:
        first = client.post(
            "/register",
            json={
                "redirect_uris": [_REDIRECT],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "client_name": "teste",
            },
        )
        assert first.status_code == 201
        client_id = first.json()["client_id"]
        expires = store.clients[client_id][1]
        assert time.time() + 3500 < expires < time.time() + 3700
        assert "antigo" not in store.clients
        second = client.post(
            "/register",
            json={
                "redirect_uris": [_REDIRECT],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert second.status_code == 400


def test_password_attempts_and_registration_are_rate_limited() -> None:
    limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")
    limiter.enabled = True
    app = _app(
        StaffLogin(user_id=_USER, tenants=[]),
        rate_limiter=limiter,
        login_rate_limit="2/minute",
        register_rate_limit="2/minute",
    )
    body = {
        "redirect_uris": [_REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    with TestClient(app) as client:
        first = client.post("/register", json=body)
        assert first.status_code == 201
        client_id = first.json()["client_id"]
        assert client.post("/register", json=body).status_code == 201
        blocked_register = client.post("/register", json=body)
        assert blocked_register.status_code == 429

        started = client.get(
            "/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": _REDIRECT,
                "response_type": "code",
                "code_challenge": _challenge("x"),
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        txn = parse_qs(urlparse(started.headers["location"]).query)["txn"][0]
        for _attempt in range(2):
            failed = client.post(
                "/oauth/login",
                data={"txn": txn, "email": "ana@escola.dev", "password": "errada"},
            )
            assert failed.status_code == 401
        blocked_login = client.post(
            "/oauth/login",
            data={"txn": txn, "email": "ana@escola.dev", "password": "errada"},
        )
        assert blocked_login.status_code == 429
        assert "Muitas tentativas" in blocked_login.text
