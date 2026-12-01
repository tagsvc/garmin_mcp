"""Driver for test_signin_redirect_browser.py -- run in a subprocess, not collected.

Boots the real remote main() on a local port and signs in through Chromium the
way a person does: claude.ai (or Claude Code on loopback) registers, sends the
browser to /authorize, the browser lands on the sign-in page, and the form is
submitted with the token-import fields, which persist a session without any
Garmin call. The server then answers the form with a 302 to the client's
redirect URI, which the browser must be allowed to follow. Nothing is stubbed.

Each sign-in runs twice: with the headers the server serves, and with a policy
whose form-action names only the server itself, as a control showing that the
browser enforces form-action on that redirect at all. Prints one JSON line.
"""
import base64
import hashlib
import json
import os
import secrets
import socket
import threading
import time
import urllib.parse

import httpx
import uvicorn

EMAIL = "browser@example.invalid"
IMPORT_SECRET = "browser-test-import-secret"
TOKEN_BLOB = json.dumps(
    {"di_token": "t", "di_refresh_token": "r", "di_client_id": "c"}
)
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
# claude.ai resolves nowhere and no proxy is used, so the redirect the test
# follows never leaves the machine; nothing listens on the loopback callback.
_LAUNCH_ARGS = [
    "--no-proxy-server",
    "--host-resolver-rules=MAP claude.ai ~NOTFOUND, MAP claude.com ~NOTFOUND",
]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()
CALLBACK_PORT = _free_port()
BASE = f"http://127.0.0.1:{PORT}"
LOOPBACK_CALLBACK = f"http://127.0.0.1:{CALLBACK_PORT}/callback"
os.environ["GARMIN_MCP_SERVER_URL"] = BASE

captured = {}
uvicorn.run = lambda app, **kw: captured.update(app=app)
from garmin_mcp import remote  # noqa: E402

remote.main()
app = captured["app"]
served_headers = app.headers
self_only_headers = [
    (k, v.replace(remote._form_action_sources(None).encode(), b"'self'"))
    for k, v in served_headers
]

server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)


def _register(redirect_uri):
    resp = httpx.post(f"{BASE}/register", json={
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": "browser test",
    })
    resp.raise_for_status()
    return resp.json()["client_id"]


def _sign_in(browser, redirect_uri):
    """Run one sign-in; the code and state the client received, or why not."""
    client_id = _register(redirect_uri)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    authorize = f"{BASE}/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id,
        "redirect_uri": redirect_uri, "state": state, "scope": "garmin",
        "code_challenge": challenge, "code_challenge_method": "S256",
    })

    context = browser.new_context()
    page = context.new_page()
    landed = {}
    blocked = []
    page.on("console", lambda m: "form-action" in m.text and blocked.append(m.text))
    # The browser's request for the client's redirect URI is the client
    # receiving its code. The request itself goes nowhere (see _LAUNCH_ARGS).
    page.on("request", lambda r: r.url.startswith(redirect_uri + "?")
            and landed.setdefault("url", r.url))
    page.goto(authorize)
    page.fill("#email", EMAIL)
    page.evaluate("document.querySelector('details').open = true")
    page.fill("#garmin_token", TOKEN_BLOB)
    page.fill("#import_secret", IMPORT_SECRET)
    page.click("button[type=submit]")
    page.wait_for_timeout(1500)
    context.close()

    if "url" not in landed:
        return {"received_code": False, "blocked_by_form_action": bool(blocked)}
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(landed["url"]).query)
    token = httpx.post(f"{BASE}/token", data={
        "grant_type": "authorization_code", "code": query["code"][0],
        "redirect_uri": redirect_uri, "client_id": client_id,
        "code_verifier": verifier,
    })
    return {
        "received_code": True,
        "state_matches": query.get("state") == [state],
        "token_status": token.status_code,
        "got_access_token": bool(token.json().get("access_token")),
    }


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        print(json.dumps({"skip": f"playwright not installed: {e}"}))
        return
    results = {"form_action": remote._form_action_sources(None)}
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None,
                args=_LAUNCH_ARGS,
            )
        except Exception as e:  # no browser on this machine
            print(json.dumps({"skip": f"Chromium did not start: {str(e).splitlines()[0]}"}))
            return
        results["browser_version"] = browser.version
        for name, uri in (("claude_ai", CLAUDE_CALLBACK), ("loopback", LOOPBACK_CALLBACK)):
            app.headers = served_headers
            results[name] = _sign_in(browser, uri)
            app.headers = self_only_headers
            results[name + "_self_only_policy"] = _sign_in(browser, uri)
        browser.close()
    print(json.dumps(results))


main()
server.should_exit = True
