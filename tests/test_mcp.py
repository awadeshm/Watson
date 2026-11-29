import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from watson import db, mcp_server
from watson.core import projects, tasks
from watson.model import me, watson

MCP = {"Host": "watson-mcp.awade.sh", "Cf-Ray": "x"}
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "watson.db"
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(path))
    from watson import service
    monkeypatch.setattr(service, "RUN_SCHEDULER", False)
    monkeypatch.setattr(service, "request_sync", lambda: None)
    conn = real_connect(path)
    p = projects.create_project(conn, me("t"), "pdfEddie", "own_product", "high", key="PE")
    src = projects.link_repo(conn, me("t"), "pe", "8apps-co/pdfEddie")
    t = tasks.create_source_task(conn, watson("git"), title="Ship 2.0", project_id=p["id"],
                                 source_id=src["id"], source_url="https://x", priority="medium")
    yield conn, t, service
    conn.close()


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def connect(c) -> dict:
    """Run the claude.ai connector flow: register, consent (board, local here), token."""
    meta = c.get("/.well-known/oauth-authorization-server", headers=MCP).json()
    assert meta["authorization_endpoint"].startswith("https://watson.awade.sh/")
    reg = c.post("/oauth/register", headers=MCP, json={"client_name": "Claude", "redirect_uris": [REDIRECT]})
    assert reg.status_code == 201
    client_id = reg.json()["client_id"]
    verifier, challenge = pkce()
    params = {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
              "code_challenge": challenge, "code_challenge_method": "S256", "state": "st8", "scope": "",
              "resource": "https://watson-mcp.awade.sh/mcp"}
    page = c.get("/oauth/authorize", params=params)
    assert page.status_code == 200 and "Connect Claude to Watson" in page.text
    r = c.post("/oauth/authorize", data={**params, "decision": "approve"}, follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["state"] == ["st8"]
    tok = c.post("/oauth/token", headers=MCP, data={
        "grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier})
    assert tok.status_code == 200, tok.text
    return {**tok.json(), "client_id": client_id, "code": q["code"][0], "verifier": verifier}


def test_oauth_flow_and_token_rules(env):
    _, _, service = env
    c = TestClient(service.app, base_url="http://localhost")
    g = connect(c)
    # code replay fails and revokes what the code produced
    again = c.post("/oauth/token", headers=MCP, data={
        "grant_type": "authorization_code", "code": g["code"], "redirect_uri": REDIRECT,
        "client_id": g["client_id"], "code_verifier": g["verifier"]})
    assert again.json()["error"] == "invalid_grant"
    h = {**MCP, "Authorization": f"Bearer {g['access_token']}"}
    assert c.post("/mcp", headers=h, json={}).status_code == 401

    g = connect(c)
    r = c.post("/oauth/token", headers=MCP, data={"grant_type": "refresh_token",
                                                   "refresh_token": g["refresh_token"], "client_id": g["client_id"]})
    new = r.json()
    assert new["refresh_token"] != g["refresh_token"]
    # reusing the rotated refresh token ends the grant
    r = c.post("/oauth/token", headers=MCP, data={"grant_type": "refresh_token",
                                                   "refresh_token": g["refresh_token"], "client_id": g["client_id"]})
    assert r.json()["error"] == "invalid_grant"
    r = c.post("/oauth/token", headers=MCP, data={"grant_type": "refresh_token",
                                                   "refresh_token": new["refresh_token"], "client_id": g["client_id"]})
    assert r.json()["error"] == "invalid_grant"


def test_oauth_rejects_bad_requests(env):
    _, _, service = env
    c = TestClient(service.app, base_url="http://localhost")
    r = c.post("/oauth/register", headers=MCP, json={"redirect_uris": ["https://evil.example/cb"]})
    assert r.json()["error"] == "invalid_redirect_uri"
    client_id = c.post("/oauth/register", headers=MCP, json={"redirect_uris": [REDIRECT]}).json()["client_id"]
    verifier, challenge = pkce()
    base = {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
            "code_challenge": challenge, "code_challenge_method": "S256", "state": "s"}
    assert c.get("/oauth/authorize", params={**base, "redirect_uri": "https://claude.ai/other"}).status_code == 400
    r = c.get("/oauth/authorize", params={**base, "code_challenge_method": "plain"}, follow_redirects=False)
    assert "error=invalid_request" in r.headers["location"]
    r = c.post("/oauth/authorize", data={**base, "decision": "deny"}, follow_redirects=False)
    assert "error=access_denied" in r.headers["location"]
    # cross-site consent post is refused
    r = c.post("/oauth/authorize", data={**base, "decision": "approve"},
               headers={"Origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 403
    r = c.post("/oauth/authorize", data={**base, "decision": "approve"}, follow_redirects=False)
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    r = c.post("/oauth/token", headers=MCP, data={"grant_type": "authorization_code", "code": code,
                                                   "redirect_uri": REDIRECT, "client_id": client_id,
                                                   "code_verifier": pkce()[0]})
    assert r.json()["error"] == "invalid_grant"  # wrong PKCE verifier


def test_mcp_host_rules(env):
    _, _, service = env
    c = TestClient(service.app, base_url="http://localhost")
    r = c.post("/mcp", headers=MCP, json={})
    assert r.status_code == 401
    assert 'resource_metadata="https://watson-mcp.awade.sh/.well-known/oauth-protected-resource"' \
        in r.headers["www-authenticate"]
    assert c.post("/mcp", headers={**MCP, "Authorization": "Bearer nope"}, json={}).status_code == 401
    assert c.get("/oauth/authorize", headers=MCP).status_code == 404  # consent only behind Access
    assert c.get("/today", headers=MCP).status_code == 404
    assert c.get("/.well-known/oauth-protected-resource", headers=MCP).json()["resource"] \
        == "https://watson-mcp.awade.sh/mcp"


def test_mcp_over_http_with_token(env):
    _, _, service = env
    with TestClient(service.app, base_url="http://localhost") as c:
        g = connect(c)
        h = {**MCP, "Authorization": f"Bearer {g['access_token']}", "Accept": "application/json, text/event-stream"}
        init = c.post("/mcp", headers=h, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "test", "version": "1"}}})
        assert init.status_code == 200, init.text
        assert init.json()["result"]["serverInfo"]["name"] == "Watson"
        h["MCP-Protocol-Version"] = init.json()["result"]["protocolVersion"]
        tools = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
        names = {t["name"] for t in tools["result"]["tools"]}
        assert {"get_open_work", "plan_day", "add_task", "update_task", "onboard_project",
                "set_project_priority", "review_queue", "approve_archive", "sync_now",
                "get_project", "list_projects"} <= names
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                             "params": {"name": "add_task", "arguments": {
                                                 "title": "Call the bank", "due": "tomorrow"}}}).json()
        import json
        assert json.loads(r["result"]["content"][0]["text"])["id"] == "IN-1"


def test_tools_go_through_core(env):
    conn, t, _ = env
    work = mcp_server.get_open_work()
    assert work["today"] == db.today() and work["next_todo"][0]["id"] == "PE-1"
    added = mcp_server.add_task("Renew certificate", project="PE", priority="high", due="today", effort_hours=2)
    assert added["id"] == "PE-2" and added["yours"] == ["due", "effort_hours", "priority", "project", "status"]
    r = mcp_server.update_task("PE-1", status="in progress", append_note="started")
    assert r["changed"] == ["notes", "status"] and r["task"]["notes"].endswith("started")
    assert tasks.get_task(conn, "PE-1")["user_fields"] == ["notes", "status"]
    with pytest.raises(ValueError):
        mcp_server.update_task("PE-99", status="done")

    plan = mcp_server.plan_day(2.5)
    assert [p["id"] for p in plan["plan"]] == ["PE-2"]  # due today, 2h; PE-1 (1h est.) doesn't fit
    assert plan["next_if_time"][0]["id"] == "PE-1"

    p = mcp_server.set_project_priority("pdfEddie", "urgent", type="client")
    assert p["priority"] == "Urgent" and p["type"] == "Client"
    new = mcp_server.onboard_project("Curate", "client", "low")
    assert new["key"] and new["priority"] == "Low"

    tasks.mark_removed_from_source(conn, watson("git"), t["id"])
    q = mcp_server.review_queue()
    assert q[0]["task"] == "PE-1" and q[0]["decisions"] == ["done", "keep", "archive"]
    assert mcp_server.approve_archive("PE-1")["status"] == "Archived"
    assert mcp_server.review_queue() == []
