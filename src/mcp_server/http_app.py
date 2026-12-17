from uuid import UUID

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from pydantic import AnyHttpUrl
from slowapi import Limiter
from starlette.applications import Starlette

from config.settings import settings
from infra.database.session import session_scope
from mcp_server.composition import open_tool_executor, retrieve_locus_docs
from mcp_server.oauth_limits import OAuthRateLimitMiddleware
from mcp_server.oauth_pages import register_oauth_pages
from mcp_server.oauth_provider import (
    LocusOAuthProvider,
    MemoryOAuthStore,
    RedisOAuthStore,
    StaffLogin,
    StaffTenant,
)
from mcp_server.server import LocusServer
from mcp_server.tools_docs import register_docs_tool
from mcp_server.tools_live import register_live_tools
from modules.tenant.application.use_cases.list_my_tenants import ListMyTenantsUseCase
from modules.tenant.infra.repositories.tenant_member_sqlalchemy_repository import (
    TenantMemberSQLAlchemyRepository,
)
from modules.tenant.infra.repositories.tenant_sqlalchemy_repository import (
    TenantSQLAlchemyRepository,
)
from modules.user.infra.repositories.user_sqlalchemy_repository import UserSQLAlchemyRepository
from security.password import verify_password_async
from shared.enums.user_role import UserRole

_STAFF = frozenset({UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR})


async def authenticate_staff(email: str, password: str) -> StaffLogin | None:
    """Confere a senha do painel e devolve só instituições em que a pessoa é staff."""
    async with session_scope() as db:
        user = await UserSQLAlchemyRepository(db).find_by_email(email)
        if user is None or not await verify_password_async(password, user.password_hash):
            return None
        items = await ListMyTenantsUseCase(
            tenant_repo=TenantSQLAlchemyRepository(session=db),
            member_repo=TenantMemberSQLAlchemyRepository(session=db),
        ).execute(user.id)
    tenants = [
        StaffTenant(tenant_id=item.tenant.id, name=item.tenant.name, role=item.role.value)
        for item in items
        if item.role in _STAFF and item.tenant.active
    ]
    return StaffLogin(user_id=user.id, tenants=tenants)


async def lookup_staff_membership(user_id: UUID, tenant_id: UUID) -> StaffTenant | None:
    """Relê a conta e o vínculo no refresh. O papel gravado no token antigo não vale.

    A tabela users não tem coluna active: conta removida é a linha que não existe.
    Vínculo apagado, papel rebaixado ou instituição inativa também encerram o acesso.
    """
    async with session_scope() as db:
        user = await UserSQLAlchemyRepository(db).find_by_id(user_id)
        if user is None:
            return None
        member = await TenantMemberSQLAlchemyRepository(db).find_by_tenant_and_user(
            tenant_id, user_id
        )
        if member is None or member.deleted or member.role not in _STAFF:
            return None
        tenant = await TenantSQLAlchemyRepository(session=db).find_by_id(tenant_id)
        if tenant is None or not tenant.active:
            return None
        return StaffTenant(tenant_id=tenant.id, name=tenant.name, role=member.role.value)


def build_mcp_http_app(
    *,
    provider: LocusOAuthProvider | None = None,
    public_base_url: str | None = None,
    authenticate=authenticate_staff,
    store: MemoryOAuthStore | RedisOAuthStore | None = None,
    check_revocation=None,
    blacklist=None,
    lookup_membership=lookup_staff_membership,
    client_ttl_seconds: int | None = None,
    client_cap: int | None = None,
    rate_limiter: Limiter | None = None,
    login_rate_limit: str | None = None,
    register_rate_limit: str | None = None,
) -> Starlette:
    """App Starlette com /mcp, metadados OAuth e a tela de login."""
    base = (public_base_url or settings.mcp_public_base_url).rstrip("/")
    issuer = AnyHttpUrl(base)
    resource = AnyHttpUrl(f"{base}/mcp")
    if provider is None:
        extra = {}
        if check_revocation is not None:
            extra["check_revocation"] = check_revocation
        if blacklist is not None:
            extra["blacklist"] = blacklist
        provider = LocusOAuthProvider(
            resource_url=str(resource),
            issuer_url=str(issuer),
            authenticate=authenticate,
            store=store,
            lookup_membership=lookup_membership,
            client_ttl_seconds=client_ttl_seconds,
            client_cap=client_cap,
            **extra,
        )
    server = LocusServer(
        _resolve_from_request,
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=issuer,
            resource_server_url=resource,
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=["locus"],
                default_scopes=["locus"],
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=["locus"],
            validate_token_resource=True,
        ),
    )
    register_live_tools(server, resolve_context=_resolve_from_request, open_executor=open_tool_executor)
    register_docs_tool(
        server,
        resolve_context=_resolve_from_request,
        retrieve_knowledge=retrieve_locus_docs,
    )
    register_oauth_pages(server, provider)
    app = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True)
    if rate_limiter is None:
        from security.rate_limiter import limiter as rate_limiter
    app.state.limiter = rate_limiter
    app.add_middleware(
        OAuthRateLimitMiddleware,
        limiter=rate_limiter,
        rules={
            ("POST", "/oauth/login"): login_rate_limit or settings.mcp_oauth_login_rate_limit,
            ("POST", "/register"): register_rate_limit or settings.mcp_oauth_register_rate_limit,
        },
    )
    return app


async def _resolve_from_request():
    from mcp_server.auth import resolve_tool_context

    return await resolve_tool_context()
