import html

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcp_server.oauth_provider import AuthorizeError, ConsentPrompt, LocusOAuthProvider, StaffTenant


def register_oauth_pages(server, provider: LocusOAuthProvider) -> None:
    """Telas de e-mail, senha e instituição. O SDK já cobre /authorize, /token e /register."""

    @server.custom_route("/oauth/login", methods=["GET"])
    async def show_login(request: Request) -> Response:
        txn = request.query_params.get("txn", "")
        if await provider.load_login(txn) is None:
            return HTMLResponse(_page("Login expirado", "<p>Abra o conect do Cursor de novo.</p>"), status_code=400)
        return HTMLResponse(_login_form(txn, None))

    @server.custom_route("/oauth/login", methods=["POST"])
    async def submit_login(request: Request) -> Response:
        form = await request.form()
        txn = str(form.get("txn") or "")
        email = str(form.get("email") or "")
        password = str(form.get("password") or "")
        try:
            result = await provider.submit_password(txn, email, password)
        except AuthorizeError as exc:
            if await provider.load_login(txn) is None:
                return HTMLResponse(_page("Login expirado", "<p>Abra o conect do Cursor de novo.</p>"), status_code=400)
            return HTMLResponse(_login_form(txn, exc.error_description), status_code=401)
        if isinstance(result, list):
            return HTMLResponse(_tenant_form(txn, result))
        return HTMLResponse(_consent_form(txn, result))

    @server.custom_route("/oauth/login/tenant", methods=["POST"])
    async def submit_tenant(request: Request) -> Response:
        form = await request.form()
        txn = str(form.get("txn") or "")
        tenant_id = str(form.get("tenant_id") or "")
        try:
            prompt = await provider.submit_tenant(txn, tenant_id)
        except AuthorizeError as exc:
            return HTMLResponse(
                _page("Não foi possível entrar", f"<p>{html.escape(exc.error_description or '')}</p>"),
                status_code=400,
            )
        return HTMLResponse(_consent_form(txn, prompt))

    @server.custom_route("/oauth/consent", methods=["POST"])
    async def submit_consent(request: Request) -> Response:
        form = await request.form()
        txn = str(form.get("txn") or "")
        approved = str(form.get("decision") or "") == "approve"
        try:
            target = await provider.submit_consent(txn, approved)
        except AuthorizeError as exc:
            return HTMLResponse(
                _page("Não foi possível autorizar", f"<p>{html.escape(exc.error_description or '')}</p>"),
                status_code=400,
            )
        return RedirectResponse(target, status_code=302)


def _login_form(txn: str, error: str | None) -> str:
    message = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    return _page(
        "Entrar no Locus",
        f"""
        {message}
        <form method="post" action="/oauth/login">
          <input type="hidden" name="txn" value="{html.escape(txn)}">
          <label>E-mail <input name="email" type="email" autocomplete="username" required></label>
          <label>Senha <input name="password" type="password" autocomplete="current-password" required></label>
          <button type="submit">Continuar</button>
        </form>
        """,
    )


def _tenant_form(txn: str, tenants: list[StaffTenant]) -> str:
    options = []
    for item in tenants:
        options.append(
            "<label><input type='radio' name='tenant_id' value='"
            f"{html.escape(str(item.tenant_id))}' required> {html.escape(item.name)}</label>"
        )
    return _page(
        "Escolha a instituição",
        f"""
        <form method="post" action="/oauth/login/tenant">
          <input type="hidden" name="txn" value="{html.escape(txn)}">
          {''.join(options)}
          <button type="submit">Usar esta instituição</button>
        </form>
        """,
    )


def _consent_form(txn: str, prompt: ConsentPrompt) -> str:
    return _page(
        "Autorizar o aplicativo",
        f"""
        <p><strong>{html.escape(prompt.client_name)}</strong> quer acessar o Locus.</p>
        <p>Instituição: {html.escape(prompt.tenant_name)}</p>
        <p>O código de autorização volta para <code>{html.escape(prompt.redirect_uri)}</code>.</p>
        <p>Isso concede o escopo <strong>locus</strong>: consultar os dados desta instituição
        pelas ferramentas do Locus.</p>
        <form method="post" action="/oauth/consent">
          <input type="hidden" name="txn" value="{html.escape(txn)}">
          <button type="submit" name="decision" value="approve">Autorizar</button>
          <button type="submit" name="decision" value="deny">Recusar</button>
        </form>
        """,
    )


def too_many_attempts_page() -> str:
    return _page(
        "Muitas tentativas",
        "<p>Espere um momento e tente entrar de novo.</p>",
    )


def _page(title: str, body: str) -> str:
    safe_title = html.escape(title)
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <title>{safe_title}</title>
  <style>
    body {{ font-family: Georgia, serif; max-width: 28rem; margin: 4rem auto; color: #1c1915; }}
    label {{ display: block; margin: 0.8rem 0; }}
    input[type=email], input[type=password] {{ width: 100%; padding: 0.4rem; }}
    button {{ margin-top: 0.6rem; padding: 0.4rem 0.8rem; }}
    code {{ word-break: break-all; }}
    .error {{ color: #8a2b2b; }}
  </style>
</head>
<body>
  <h1>{safe_title}</h1>
  {body}
</body>
</html>"""
