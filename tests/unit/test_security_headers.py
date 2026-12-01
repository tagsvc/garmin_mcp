"""Unit tests for the response security-headers ASGI middleware (remote.py)."""
import pytest

from garmin_mcp.remote import _SECURITY_HEADERS, _SecurityHeadersMiddleware, security_headers


async def _run(mw, scope):
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request"}

    await mw(scope, receive, send)
    return sent


@pytest.mark.asyncio
async def test_security_headers_added_to_http_response():
    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/html; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": b"<html></html>"})

    sent = await _run(_SecurityHeadersMiddleware(app), {"type": "http"})
    start = next(m for m in sent if m["type"] == "http.response.start")
    hdrs = {k.lower(): v for k, v in start["headers"]}

    for key, val in _SECURITY_HEADERS:
        assert hdrs.get(key) == val
    # original headers are preserved
    assert hdrs[b"content-type"] == b"text/html; charset=utf-8"


@pytest.mark.asyncio
async def test_csp_blocks_scripts_and_framing():
    csp = dict(_SECURITY_HEADERS)[b"content-security-policy"].decode()
    assert "default-src 'none'" in csp        # no scripts by default
    assert "frame-ancestors 'none'" in csp    # anti-clickjacking
    assert "form-action 'self' " in csp       # login form can still POST


def _form_action(headers):
    csp = dict(headers)[b"content-security-policy"].decode()
    directive = next(d.strip() for d in csp.split(";") if d.strip().startswith("form-action"))
    return directive.split()[1:]


def test_form_action_lists_every_sign_in_return_host():
    """The sign-in form ends in a redirect to the client, which browsers check
    against form-action: each host redirect_uri_allowed accepts is listed."""
    sources = _form_action(_SECURITY_HEADERS)
    assert sources[0] == "'self'"
    assert "https://claude.ai:*" in sources and "https://claude.com:*" in sources
    for loopback in ("http://localhost:*", "http://127.0.0.1:*",
                     "https://localhost:*", "https://127.0.0.1:*"):
        assert loopback in sources


def test_configured_hosts_replace_the_defaults():
    sources = _form_action(security_headers(["Connector.Example.com"]))
    assert "https://connector.example.com:*" in sources
    assert "https://claude.ai:*" not in sources
    assert "http://127.0.0.1:*" in sources  # loopback is always allowed


def test_an_empty_host_list_leaves_self_and_loopback():
    sources = _form_action(security_headers([]))
    assert not any(s.startswith("https://") and "localhost" not in s
                   and "127.0.0.1" not in s for s in sources)


def test_a_host_that_is_not_a_host_name_stays_out_of_the_header():
    """GARMIN_ALLOWED_REDIRECT_HOSTS is configuration, but a value that could
    end the directive early or break the header is never written into it."""
    headers = security_headers(["claude.ai", "evil.example; script-src *", "bad\r\nx: y", "*"])
    csp = dict(headers)[b"content-security-policy"]
    assert b"script-src" not in csp and b"\r" not in csp and b"\n" not in csp
    assert _form_action(headers).count("https://claude.ai:*") == 1
    assert "https://*:*" not in _form_action(headers)


@pytest.mark.asyncio
async def test_the_middleware_serves_the_headers_it_is_given():
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 302, "headers": []})

    custom = security_headers(["connector.example.com"])
    sent = await _run(_SecurityHeadersMiddleware(app, headers=custom), {"type": "http"})
    hdrs = dict(sent[0]["headers"])
    assert hdrs[b"content-security-policy"] == dict(custom)[b"content-security-policy"]


@pytest.mark.asyncio
async def test_lifespan_passes_through_untouched():
    called = {"n": 0}

    async def app(scope, receive, send):
        called["n"] += 1

    await _run(_SecurityHeadersMiddleware(app), {"type": "lifespan"})
    assert called["n"] == 1


@pytest.mark.asyncio
async def test_existing_header_not_duplicated_or_overwritten():
    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"x-frame-options", b"SAMEORIGIN")],
            }
        )

    sent = await _run(_SecurityHeadersMiddleware(app), {"type": "http"})
    xfo = [v for k, v in sent[0]["headers"] if k.lower() == b"x-frame-options"]
    assert xfo == [b"SAMEORIGIN"]  # left as-is, not duplicated
