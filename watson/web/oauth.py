"""OAuth endpoints for the remote MCP connector (see watson.core.oauth).

Metadata, registration and token live on the MCP host; the consent page
(/oauth/authorize) is served only on the board host, so Cloudflare Access plus
the in-app JWT check decide who may approve. watson.web.auth enforces the split.
"""
import os
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from watson.core import oauth
from watson.model import me
from watson.web.routes import get_conn, page

MCP_URL = os.environ.get("WATSON_MCP_URL", "https://watson-mcp.awade.sh").rstrip("/")
BOARD_URL = os.environ.get("WATSON_BOARD_URL", "https://watson.awade.sh").rstrip("/")
RESOURCE = f"{MCP_URL}/mcp"
AUTH_PARAMS = ("client_id", "redirect_uri", "response_type", "code_challenge", "code_challenge_method",
               "state", "scope", "resource")

router = APIRouter()


def _error(e: oauth.OAuthError, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": e.error, "error_description": e.description}, status_code=status,
                        headers={"Cache-Control": "no-store"})


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource():
    return {"resource": RESOURCE, "authorization_servers": [MCP_URL], "bearer_methods_supported": ["header"],
            "resource_name": "Watson"}


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-authorization-server/mcp")
def authorization_server():
    return {
        "issuer": MCP_URL,
        "authorization_endpoint": f"{BOARD_URL}/oauth/authorize",
        "token_endpoint": f"{MCP_URL}/oauth/token",
        "registration_endpoint": f"{MCP_URL}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": ["watson"],
    }


@router.post("/oauth/register")
async def register(request: Request, conn=Depends(get_conn)):
    try:
        body = await request.json()
    except ValueError:
        return _error(oauth.OAuthError("invalid_client_metadata", "JSON body required"))
    try:
        client = oauth.register_client(conn, body.get("redirect_uris"), body.get("client_name") or "")
    except oauth.OAuthError as e:
        return _error(e)
    return JSONResponse({
        "client_id": client["client_id"], "client_name": client["client_name"],
        "redirect_uris": client["redirect_uris"], "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
    }, status_code=201)


def _redirect(uri: str, **params) -> RedirectResponse:
    sep = "&" if "?" in uri else "?"
    return RedirectResponse(uri + sep + urlencode({k: v for k, v in params.items() if v}), status_code=302)


@router.get("/oauth/authorize", response_class=HTMLResponse)
def authorize_page(request: Request, conn=Depends(get_conn)):
    params = {k: request.query_params.get(k, "") for k in AUTH_PARAMS}
    try:
        client = oauth.check_authorize(conn, params)
    except oauth.OAuthError as e:
        return HTMLResponse(f"<p>Can't connect: {e.description}</p>", status_code=400)
    try:
        oauth.check_authorize_params(params)
    except oauth.OAuthError as e:
        return _redirect(params["redirect_uri"], error=e.error, error_description=e.description,
                         state=params["state"])
    return page(request, conn, "authorize", active="", client=client, params=params,
                redirect_host=params["redirect_uri"].split("/")[2],
                email=getattr(request.state, "user", None) or "local admin")


@router.post("/oauth/authorize")
async def authorize_decision(request: Request, decision: str = Form(...), conn=Depends(get_conn)):
    # CSRF: the consent form must be posted from the board itself.
    origin = request.headers.get("origin")
    if origin and origin not in (BOARD_URL, f"http://{request.headers.get('host')}"):
        return HTMLResponse("Forbidden", status_code=403)
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return HTMLResponse("Forbidden", status_code=403)
    form = await request.form()
    params = {k: str(form.get(k, "")) for k in AUTH_PARAMS}
    try:
        oauth.check_authorize(conn, params)
    except oauth.OAuthError as e:
        return HTMLResponse(f"<p>Can't connect: {e.description}</p>", status_code=400)
    if decision != "approve":
        return _redirect(params["redirect_uri"], error="access_denied", state=params["state"])
    email = getattr(request.state, "user", None) or "local"
    try:
        code = oauth.create_code(conn, me("board"), params, email)
    except oauth.OAuthError as e:
        return _redirect(params["redirect_uri"], error=e.error, error_description=e.description,
                         state=params["state"])
    return _redirect(params["redirect_uri"], code=code, state=params["state"])


@router.post("/oauth/token")
async def token(request: Request, conn=Depends(get_conn)):
    form = await request.form()
    f = {k: str(v) for k, v in form.items()}
    try:
        if f.get("grant_type") == "authorization_code":
            out = oauth.exchange_code(conn, f.get("client_id", ""), f.get("code", ""),
                                      f.get("redirect_uri", ""), f.get("code_verifier", ""))
        elif f.get("grant_type") == "refresh_token":
            out = oauth.refresh(conn, f.get("client_id", ""), f.get("refresh_token", ""))
        else:
            raise oauth.OAuthError("unsupported_grant_type", "use authorization_code or refresh_token")
    except oauth.OAuthError as e:
        return _error(e, 401 if e.error == "invalid_client" else 400)
    return JSONResponse(out, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
