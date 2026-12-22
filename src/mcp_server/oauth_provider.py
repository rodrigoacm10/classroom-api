import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlparse
from uuid import UUID

import jwt
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl

from config.settings import settings
from infra.cache.redis_client import redis_client
from security.blacklist import add_token_to_blacklist, check_token_and_session_revocation
from security.jwt import create_access_token, create_refresh_token, decode_access_token
from shared.enums.user_role import UserRole

_STAFF_ROLES = frozenset({UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR})

_SCOPE = "locus"
_CODE_TTL_SECONDS = 60
_TXN_TTL_SECONDS = 600
_CLIENT_PREFIX = "mcp:oauth:client:"
_CODE_PREFIX = "mcp:oauth:code:"
_TXN_PREFIX = "mcp:oauth:txn:"

RevocationCheck = Callable[
    [str | None, UUID | str, int | float | None],
    Awaitable[tuple[bool, bool]],
]
Blacklist = Callable[[str, int], Awaitable[None]]


@dataclass(frozen=True)
class StaffTenant:
    tenant_id: UUID
    name: str
    role: str


@dataclass(frozen=True)
class StaffLogin:
    user_id: UUID
    tenants: list[StaffTenant]


AuthenticateStaff = Callable[[str, str], Awaitable[StaffLogin | None]]
LookupMembership = Callable[[UUID, UUID], Awaitable[StaffTenant | None]]


@dataclass(frozen=True)
class ConsentPrompt:
    """O que a tela mostra antes de emitir o código: quem pede e para onde volta."""

    client_name: str
    redirect_uri: str
    tenant_name: str


async def _deny_membership(_user_id: UUID, _tenant_id: UUID) -> StaffTenant | None:
    """Sem consulta de vínculo, o refresh não renova. O app HTTP injeta a consulta real."""
    return None


class MemoryOAuthStore:
    """Clientes, códigos e transações na memória. Os testes usam esta classe."""

    def __init__(self) -> None:
        self.clients: dict[str, tuple[str, float]] = {}
        self.codes: dict[str, tuple[str, float]] = {}
        self.txns: dict[str, tuple[str, float]] = {}

    async def put(self, key: str, value: str, ttl: int | None) -> None:
        bucket, item = self._bucket(key)
        expires = time.time() + ttl if ttl else 0
        bucket[item] = (value, expires)

    async def get(self, key: str) -> str | None:
        bucket, item = self._bucket(key)
        found = bucket.get(item)
        if found is None:
            return None
        value, expires = found
        if expires and expires < time.time():
            del bucket[item]
            return None
        return value

    async def pop(self, key: str) -> str | None:
        value = await self.get(key)
        bucket, item = self._bucket(key)
        bucket.pop(item, None)
        return value

    async def count(self, prefix: str) -> int:
        bucket = self._named(prefix)
        now = time.time()
        expired = [item for item, (_, expires) in bucket.items() if expires and expires < now]
        for item in expired:
            del bucket[item]
        return len(bucket)

    def _named(self, prefix: str) -> dict[str, tuple[str, float]]:
        if prefix == _CLIENT_PREFIX:
            return self.clients
        if prefix == _CODE_PREFIX:
            return self.codes
        return self.txns

    def _bucket(self, key: str) -> tuple[dict[str, tuple[str, float]], str]:
        if key.startswith(_CLIENT_PREFIX):
            return self.clients, key.removeprefix(_CLIENT_PREFIX)
        if key.startswith(_CODE_PREFIX):
            return self.codes, key.removeprefix(_CODE_PREFIX)
        return self.txns, key.removeprefix(_TXN_PREFIX)


class RedisOAuthStore:
    """O mesmo estado no Redis, para o reload do uvicorn não apagar o cliente."""

    async def put(self, key: str, value: str, ttl: int | None) -> None:
        if ttl:
            await redis_client.set(key, value, ex=ttl)
        else:
            await redis_client.set(key, value)

    async def get(self, key: str) -> str | None:
        return _text(await redis_client.get(key))

    async def pop(self, key: str) -> str | None:
        value = await self.get(key)
        if value is not None:
            await redis_client.delete(key)
        return value

    async def count(self, prefix: str) -> int:
        total = 0
        async for _key in redis_client.scan_iter(match=f"{prefix}*", count=200):
            total += 1
        return total


def redirect_uri_is_local(uri: str) -> bool:
    """Aceita loopback, HTTPS e esquema privado de app nativo. Recusa HTTP público."""
    parsed = urlparse(uri)
    if parsed.username or parsed.password:
        return False
    if parsed.scheme == "https" and parsed.hostname:
        return True
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return True
    return parsed.scheme not in {"http", "https", "javascript", "data", "file", ""}


class LocusOAuthProvider:
    """Authorization server do MCP. O access token emitido é o JWT do Locus, com resource."""

    def __init__(
        self,
        *,
        resource_url: str,
        issuer_url: str,
        authenticate: AuthenticateStaff,
        store: MemoryOAuthStore | RedisOAuthStore | None = None,
        check_revocation: RevocationCheck = check_token_and_session_revocation,
        blacklist: Blacklist = add_token_to_blacklist,
        lookup_membership: LookupMembership = _deny_membership,
        client_ttl_seconds: int | None = None,
        client_cap: int | None = None,
    ) -> None:
        self.resource_url = resource_url.rstrip("/")
        self.issuer_identifier = str(AnyHttpUrl(issuer_url))
        self.issuer_url = self.issuer_identifier.rstrip("/")
        self._authenticate = authenticate
        self._store = store or RedisOAuthStore()
        self._check_revocation = check_revocation
        self._blacklist = blacklist
        self._lookup_membership = lookup_membership
        configured_ttl = settings.mcp_oauth_client_ttl_seconds
        ttl = configured_ttl if client_ttl_seconds is None else client_ttl_seconds
        # ttl ausente ou zero gravaria o cliente para sempre. O registro aberto não pode fazer isso.
        self._client_ttl = ttl if ttl > 0 else settings.mcp_oauth_client_ttl_seconds
        self._client_cap = settings.mcp_oauth_client_cap if client_cap is None else client_cap

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        raw = await self._store.get(_CLIENT_PREFIX + client_id)
        if raw is None:
            return None
        return OAuthClientInformationFull.model_validate_json(raw)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if not redirect_uri_is_local(str(uri)):
                raise RegistrationError(
                    error="invalid_redirect_uri",
                    error_description="O redirect do cliente precisa ser loopback, HTTPS ou esquema de app.",
                )
        if await self._store.count(_CLIENT_PREFIX) >= self._client_cap:
            raise RegistrationError(
                error="invalid_client_metadata",
                error_description="O servidor atingiu o limite de aplicativos registrados. Tente mais tarde.",
            )
        await self._store.put(
            _CLIENT_PREFIX + client_info.client_id,
            client_info.model_dump_json(),
            self._client_ttl,
        )

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and _canonical(params.resource) != self.resource_url:
            raise AuthorizeError(
                error="invalid_target",
                error_description="O resource pedido não é este servidor MCP.",
            )
        txn = secrets.token_urlsafe(32)
        await self._store.put(
            _TXN_PREFIX + txn,
            json.dumps(
                {
                    "client_id": client.client_id,
                    "params": params.model_dump(mode="json"),
                    "user_id": None,
                    "tenants": [],
                }
            ),
            _TXN_TTL_SECONDS,
        )
        return f"{self.issuer_url}/oauth/login?txn={txn}"

    async def load_login(self, txn: str) -> dict | None:
        raw = await self._store.get(_TXN_PREFIX + txn)
        if raw is None:
            return None
        return json.loads(raw)

    async def submit_password(
        self, txn: str, email: str, password: str
    ) -> list[StaffTenant] | ConsentPrompt:
        """Uma instituição segue para o consentimento. Várias devolvem a lista para a tela."""
        pending = await self.load_login(txn)
        if pending is None:
            raise AuthorizeError(error="invalid_request", error_description="Login expirado. Tente de novo.")
        staff = await self._authenticate(email, password)
        if staff is None:
            raise AuthorizeError(error="access_denied", error_description="E-mail ou senha inválidos.")
        allowed = [item for item in staff.tenants if _is_staff(item.role)]
        if not allowed:
            raise AuthorizeError(
                error="access_denied",
                error_description="Nenhuma instituição com papel de professor, coordenador ou administrador.",
            )
        if len(allowed) == 1:
            return await self._stage(txn, pending, staff.user_id, allowed[0])
        pending["user_id"] = str(staff.user_id)
        pending["tenants"] = [
            {"tenant_id": str(item.tenant_id), "name": item.name, "role": item.role} for item in allowed
        ]
        await self._store.put(_TXN_PREFIX + txn, json.dumps(pending), _TXN_TTL_SECONDS)
        return allowed

    async def submit_tenant(self, txn: str, tenant_id: str) -> ConsentPrompt:
        pending = await self.load_login(txn)
        if pending is None or not pending.get("user_id"):
            raise AuthorizeError(error="invalid_request", error_description="Login expirado. Tente de novo.")
        chosen = next((item for item in pending["tenants"] if item["tenant_id"] == tenant_id), None)
        if chosen is None:
            raise AuthorizeError(error="access_denied", error_description="Instituição indisponível.")
        return await self._stage(
            txn,
            pending,
            UUID(pending["user_id"]),
            StaffTenant(tenant_id=UUID(chosen["tenant_id"]), name=chosen["name"], role=chosen["role"]),
        )

    async def submit_consent(self, txn: str, approved: bool) -> str:
        """Só emite o código depois que a pessoa autoriza este cliente."""
        pending = await self.load_login(txn)
        chosen = None if pending is None else pending.get("chosen")
        if pending is None or not chosen or not pending.get("user_id"):
            raise AuthorizeError(error="invalid_request", error_description="Login expirado. Tente de novo.")
        if not approved:
            params = AuthorizationParams.model_validate(pending["params"])
            await self._store.pop(_TXN_PREFIX + txn)
            return construct_redirect_uri(
                str(params.redirect_uri),
                error="access_denied",
                error_description="Acesso recusado.",
                state=params.state,
                iss=self.issuer_identifier,
            )
        return await self._finish(
            txn,
            pending,
            UUID(pending["user_id"]),
            StaffTenant(tenant_id=UUID(chosen["tenant_id"]), name=chosen["name"], role=chosen["role"]),
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        raw = await self._store.get(_CODE_PREFIX + authorization_code)
        if raw is None:
            return None
        payload = json.loads(raw)
        code = AuthorizationCode.model_validate(payload["code"])
        if code.client_id != client.client_id:
            return None
        return code

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        raw = await self._store.pop(_CODE_PREFIX + authorization_code.code)
        if raw is None:
            raise TokenError(error="invalid_grant", error_description="Código já utilizado.")
        payload = json.loads(raw)
        return self._issue(
            client_id=client.client_id,
            user_id=UUID(payload["user_id"]),
            tenant_id=UUID(payload["tenant_id"]),
            role=payload["role"],
            scopes=authorization_code.scopes or [_SCOPE],
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        payload = self._decode(refresh_token)
        if payload is None or payload.get("type") != "refresh":
            return None
        if payload.get("client_id") != client.client_id:
            return None
        if _canonical(str(payload.get("resource") or "")) != self.resource_url:
            return None
        if await self._revoked(payload):
            return None
        exp = payload.get("exp")
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=[_SCOPE],
            expires_at=int(exp) if isinstance(exp, int) else None,
            resource=self.resource_url,
            subject=str(payload.get("sub")),
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        payload = self._decode(refresh_token.token)
        if payload is None:
            raise TokenError(error="invalid_grant", error_description="Refresh token inválido.")
        if any(scope != _SCOPE for scope in scopes):
            raise TokenError(error="invalid_scope", error_description="Escopo não concedido.")
        try:
            user_id = UUID(str(payload["sub"]))
            tenant_id = UUID(str(payload["tenant_id"]))
        except (KeyError, ValueError) as exc:
            raise TokenError(error="invalid_grant", error_description="Refresh token inválido.") from exc
        membership = await self._lookup_membership(user_id, tenant_id)
        if membership is None or membership.tenant_id != tenant_id or not _is_staff(membership.role):
            raise TokenError(
                error="invalid_grant",
                error_description="O acesso a esta instituição não está mais ativo.",
            )
        await self._blacklist_payload(payload)
        return self._issue(
            client_id=client.client_id,
            user_id=user_id,
            tenant_id=membership.tenant_id,
            role=membership.role,
            scopes=scopes or [_SCOPE],
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        payload = self._decode(token)
        if payload is None or payload.get("type") != "access":
            return None
        if _canonical(str(payload.get("resource") or "")) != self.resource_url:
            return None
        if await self._revoked(payload):
            return None
        role = _role(payload.get("role"))
        if not payload.get("tenant_id") or role not in _STAFF_ROLES:
            return None
        exp = payload.get("exp")
        return AccessToken(
            token=token,
            client_id=str(payload.get("client_id") or "locus"),
            scopes=[_SCOPE],
            expires_at=int(exp) if isinstance(exp, int) else None,
            resource=self.resource_url,
            subject=str(payload.get("sub")),
            claims={"iss": self.issuer_identifier},
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        payload = self._decode(token.token)
        if payload is not None:
            await self._blacklist_payload(payload)

    async def _stage(self, txn: str, pending: dict, user_id: UUID, tenant: StaffTenant) -> ConsentPrompt:
        pending["user_id"] = str(user_id)
        pending["chosen"] = {
            "tenant_id": str(tenant.tenant_id),
            "name": tenant.name,
            "role": tenant.role,
        }
        await self._store.put(_TXN_PREFIX + txn, json.dumps(pending), _TXN_TTL_SECONDS)
        client = await self.get_client(str(pending["client_id"]))
        if client is None:
            raise AuthorizeError(error="invalid_request", error_description="Aplicativo não encontrado.")
        params = AuthorizationParams.model_validate(pending["params"])
        name = (client.client_name or "").strip() or "Aplicativo sem nome"
        return ConsentPrompt(client_name=name, redirect_uri=str(params.redirect_uri), tenant_name=tenant.name)

    async def _finish(self, txn: str, pending: dict, user_id: UUID, tenant: StaffTenant) -> str:
        params = AuthorizationParams.model_validate(pending["params"])
        code = secrets.token_urlsafe(32)
        authorization = AuthorizationCode(
            code=code,
            scopes=params.scopes or [_SCOPE],
            expires_at=time.time() + _CODE_TTL_SECONDS,
            client_id=str(pending["client_id"]),
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=self.resource_url,
            subject=str(user_id),
        )
        await self._store.put(
            _CODE_PREFIX + code,
            json.dumps(
                {
                    "code": authorization.model_dump(mode="json"),
                    "user_id": str(user_id),
                    "tenant_id": str(tenant.tenant_id),
                    "role": tenant.role,
                }
            ),
            _CODE_TTL_SECONDS,
        )
        await self._store.pop(_TXN_PREFIX + txn)
        return construct_redirect_uri(
            str(params.redirect_uri),
            code=code,
            state=params.state,
            iss=self.issuer_identifier,
        )

    def _issue(
        self,
        *,
        client_id: str,
        user_id: UUID,
        tenant_id: UUID,
        role: str,
        scopes: list[str],
    ) -> OAuthToken:
        access = create_access_token(
            user_id=user_id,
            tenant_id=tenant_id,
            role=role,
            resource=self.resource_url,
            client_id=client_id,
        )
        refresh = create_refresh_token(
            user_id=user_id,
            tenant_id=tenant_id,
            role=role,
            resource=self.resource_url,
            client_id=client_id,
        )
        return OAuthToken(
            access_token=access,
            token_type="Bearer",
            expires_in=settings.access_token_expire_minutes * 60,
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    def _decode(self, token: str) -> dict | None:
        try:
            return decode_access_token(token)
        except jwt.InvalidTokenError:
            return None

    async def _revoked(self, payload: dict) -> bool:
        try:
            user_id = UUID(str(payload["sub"]))
        except (KeyError, ValueError):
            return True
        try:
            blacklisted, session_revoked = await self._check_revocation(
                payload.get("jti"),
                user_id,
                payload.get("iat"),
            )
        except Exception:
            return True
        return blacklisted or session_revoked

    async def _blacklist_payload(self, payload: dict) -> None:
        jti = payload.get("jti")
        exp = payload.get("exp")
        if not jti or not isinstance(exp, int):
            return
        remaining = exp - int(time.time())
        if remaining > 0:
            await self._blacklist(str(jti), remaining)


def _text(value: str | bytes | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode()
    return value


def _canonical(url: str) -> str:
    try:
        return str(AnyHttpUrl(url)).rstrip("/")
    except ValueError:
        return ""


def _is_staff(role: str) -> bool:
    return _role(role) in _STAFF_ROLES


def _role(value: object) -> UserRole | None:
    try:
        return UserRole(str(value))
    except ValueError:
        return None
