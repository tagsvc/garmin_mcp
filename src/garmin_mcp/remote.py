"""
Remote MCP server entry point with OAuth2 authentication.

Runs the Garmin MCP server in remote mode with:
- Streamable HTTP transport (network accessible)
- OAuth2 authentication (integrated authorization server)
- Multi-user support (each user links their own Garmin account)
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Iterable

from pydantic import AnyHttpUrl
from mcp.server.fastmcp import FastMCP
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from starlette.requests import Request
from starlette.responses import Response

from garmin_mcp.oauth_provider import normalize_redirect_hosts

# Where a sign-in form may send the browser. Browsers apply CSP form-action to
# every redirect that follows a form submission, so the sign-in and token-import
# forms, which end in a 302 to the OAuth client's redirect URI, need each host
# that `oauth_provider.redirect_uri_allowed` accepts listed here as well, or the
# browser stops at the last hop and the client never receives its code. Loopback
# on any port, as there; "[::1]" is left out because CSP host sources cannot
# name an IPv6 literal.
_LOOPBACK_FORM_TARGETS = (
    "http://localhost:*",
    "https://localhost:*",
    "http://127.0.0.1:*",
    "https://127.0.0.1:*",
)
# A host name as a CSP host source may carry it. A configured host that is not
# one (a typo, or text meant to end the directive early) is left out of the
# header; the server would refuse a redirect URI on it anyway.
_CSP_HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")


def _form_action_sources(redirect_hosts: Iterable[str] | None) -> str:
    hosts = sorted(
        h for h in normalize_redirect_hosts(redirect_hosts) if _CSP_HOST.fullmatch(h)
    )
    return " ".join(
        ["'self'", *_LOOPBACK_FORM_TARGETS, *(f"https://{h}:*" for h in hosts)]
    )


def security_headers(redirect_hosts: Iterable[str] | None = None) -> list[tuple[bytes, bytes]]:
    """Defense-in-depth response headers for every response.

    Most relevant to the browser-rendered login/MFA pages, which collect
    Garmin credentials: the CSP blocks script execution (belt-and-braces over
    the output escaping) and lets forms send the browser only to this server
    and the sign-in return hosts (``redirect_hosts``, as
    GARMIN_ALLOWED_REDIRECT_HOSTS gives them; None means the defaults);
    X-Frame-Options and frame-ancestors stop clickjacking; Referrer-Policy keeps
    the `state` token out of the Referer header.
    """
    csp = (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
        f"form-action {_form_action_sources(redirect_hosts)}; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    return [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer"),
        (b"content-security-policy", csp.encode("ascii")),
        (b"strict-transport-security", b"max-age=31536000"),
    ]


_SECURITY_HEADERS = security_headers()


class _SecurityHeadersMiddleware:
    """Pure-ASGI middleware that adds security headers to HTTP responses.

    Pure ASGI (not Starlette BaseHTTPMiddleware) so it is robust across Starlette
    versions and transparently passes through lifespan and streaming messages.
    ``headers`` defaults to the headers for the default sign-in return hosts.
    """

    def __init__(self, app, headers=None):
        self.app = app
        self.headers = _SECURITY_HEADERS if headers is None else headers

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {k.lower() for k, _ in headers}
                for key, value in self.headers:
                    if key not in present:
                        headers.append((key, value))
            await send(message)

        await self.app(scope, receive, send_wrapper)


from garmin_mcp.config import get_config
from garmin_mcp import oauth_claude
from garmin_mcp.oauth_provider import GarminOAuthProvider, _RateLimiter, _client_ip


# Attempts allowed per client IP on the SDK's unauthenticated OAuth endpoints,
# as (attempts, window in seconds). Each /register stores a client and each
# /authorize a pending sign-in, so without a limit anyone could fill the /data
# volume, which also holds every Garmin session. A real client registers once
# and starts a sign-in only when the user connects, far below these.
_OAUTH_ENDPOINT_LIMITS = {
    "/register": (10, 3600),
    "/authorize": (30, 300),
}


class _OAuthEndpointRateLimit:
    """Pure-ASGI middleware that rate-limits /register and /authorize per IP."""

    def __init__(self, app, limits=None):
        self.app = app
        self._limiters = {
            path: _RateLimiter(max_attempts=attempts, window_seconds=window)
            for path, (attempts, window) in (limits or _OAUTH_ENDPOINT_LIMITS).items()
        }

    async def __call__(self, scope, receive, send):
        limiter = (
            self._limiters.get(scope.get("path", "").rstrip("/") or "/")
            if scope.get("type") == "http"
            else None
        )
        if limiter is not None:
            from starlette.requests import Request as _Request
            from starlette.responses import JSONResponse

            ip = _client_ip(_Request(scope))
            if not limiter.allow(ip):
                logger.warning("Rate-limited %s from %s", scope.get("path"), ip)
                response = JSONResponse(
                    {"error": "temporarily_unavailable",
                     "error_description": "Too many requests. Try again later."},
                    status_code=429,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
from garmin_mcp.session_manager import SessionManager
from garmin_mcp.client_resolver import (
    _ResolvingGarminProxy,
    set_session_manager,
)

# Import all tool modules
from garmin_mcp import activity_management
from garmin_mcp import health_wellness
from garmin_mcp import user_profile
from garmin_mcp import devices
from garmin_mcp import gear_management
from garmin_mcp import weight_management
from garmin_mcp import challenges
from garmin_mcp import training
from garmin_mcp import workouts
from garmin_mcp import workout_templates
from garmin_mcp import data_management
from garmin_mcp import womens_health
from garmin_mcp import nutrition
from garmin_mcp import courses
from garmin_mcp import workout_builders
from garmin_mcp import activity_analysis
from garmin_mcp import analytics
from garmin_mcp import calendar_events
from garmin_mcp import diagnostics
from garmin_mcp import health_snapshots

# Every module that exposes tools and therefore needs a `garmin_client` global.
# workout_templates is absent deliberately: it registers resources, not tools,
# and has no configure().
_CONFIGURED_MODULES = (
    activity_management,
    health_wellness,
    user_profile,
    devices,
    gear_management,
    weight_management,
    challenges,
    training,
    workouts,
    data_management,
    womens_health,
    nutrition,
    courses,
    workout_builders,
    activity_analysis,
    analytics,
    calendar_events,
    diagnostics,
    health_snapshots,
)



logger = logging.getLogger(__name__)


# --- Remote tool set ---------------------------------------------------------
# Individual tools that stdio registers but this network server withholds.
# (auth_tools is withheld at module level instead: remote.py never registers it.)
#
#   delete_activity -- irreversible. An activity is training history: Garmin
#   Coach grades it, and training load, acute/chronic balance and every
#   historical analytic here are computed from it. Its confirm=true gate stops
#   an accidental call but not a deliberate one, and on the remote server the
#   caller is a model acting on whatever content it was given. Delete from
#   Garmin Connect itself, or over stdio. delete_workout / delete_course stay
#   exposed: a workout or course is a plan, recreatable, not a record.
REMOTE_EXCLUDED_TOOLS = frozenset({"delete_activity"})


def register_remote_tools(app, disabled_tools=frozenset()):
    """Register every remote-mode tool on ``app`` and return the wrapper.

    disabled_tools are further tools the deployment withholds, from
    GARMIN_DISABLED_TOOLS (e.g. the women's health tools on an account they
    do not apply to). A withheld tool is not offered to the client at all, so
    its description costs no context.

    Goes through ``garmin_mcp._ToolFilter``, the wrapper stdio registers through,
    so remote tools get the same treatment: effect annotations
    (readOnlyHint/destructiveHint, which clients use to decide when to ask
    first), and ``structured_output=False``, without which FastMCP re-wraps every
    JSON string a tool returns as ``{"result": "<escaped json>"}`` and doubles
    the payload. Registered on the bare FastMCP app, remote tools would get
    neither.

    Fails closed: if a name in REMOTE_EXCLUDED_TOOLS matches no registered tool
    (an upstream rename, say), startup raises rather than silently serving it.
    A disabled_tools name that matches nothing is a typo in configuration and
    only logged, so it cannot stop a deploy.
    """
    from garmin_mcp import _ToolFilter

    tool_filter = _ToolFilter(app, set(), set(REMOTE_EXCLUDED_TOOLS) | set(disabled_tools))
    app = tool_filter
    app = activity_management.register_tools(app)
    app = health_wellness.register_tools(app)
    app = user_profile.register_tools(app)
    app = devices.register_tools(app)
    app = gear_management.register_tools(app)
    app = weight_management.register_tools(app)
    app = challenges.register_tools(app)
    app = training.register_tools(app)
    app = workouts.register_tools(app)
    app = data_management.register_tools(app)
    app = womens_health.register_tools(app)
    app = nutrition.register_tools(app)
    app = courses.register_tools(app)
    app = workout_builders.register_tools(app)
    app = activity_analysis.register_tools(app)
    app = analytics.register_tools(app)
    app = calendar_events.register_tools(app)
    app = diagnostics.register_tools(app)
    app = health_snapshots.register_tools(app)

    unmatched = [name for name in tool_filter.unknown_filter_names() if name in REMOTE_EXCLUDED_TOOLS]
    unknown_disabled = sorted(set(disabled_tools) - tool_filter._seen)
    if unknown_disabled:
        logger.warning(
            "GARMIN_DISABLED_TOOLS names no registered tool (ignored): %s",
            ", ".join(unknown_disabled),
        )
    if unmatched:
        raise RuntimeError(
            f"REMOTE_EXCLUDED_TOOLS names no registered tool: {unmatched}. "
            "It was probably renamed upstream; update the exclusion rather than "
            "let the tool reach the network server."
        )
    return app


def _configure_logging(level: int) -> None:
    """Send routine log lines to stdout and warnings and errors to stderr.

    Railway labels every stderr line an error, so with everything on stderr a
    startup INFO line reads as a failure and the dashboard's error filter
    shows nothing but noise. Only the remote server does this: the stdio
    server's stdout carries the MCP protocol and must hold nothing else.
    """
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    routine = logging.StreamHandler(sys.stdout)
    routine.setLevel(logging.DEBUG)
    routine.addFilter(lambda record: record.levelno < logging.WARNING)
    problems = logging.StreamHandler(sys.stderr)
    problems.setLevel(logging.WARNING)
    root = logging.getLogger()
    for handler in (routine, problems):
        handler.setFormatter(formatter)
    root.handlers[:] = [routine, problems]
    root.setLevel(level)
    # urllib3 warns each time it closes a connection its pool has no room to
    # keep, which a tool fanning out over many Garmin requests does in bursts.
    # The requests succeed; the warning would fill the error filter. Other
    # urllib3 warnings (retries, broken connections) still show.
    pool = logging.getLogger("urllib3.connectionpool")
    if _pool_full_filter not in pool.filters:
        pool.addFilter(_pool_full_filter)


def _pool_full_filter(record: logging.LogRecord) -> bool:
    return not record.getMessage().startswith("Connection pool is full")


def main():
    """Start the remote MCP server with OAuth2 authentication."""
    # Configure logging so our own logs (session restore failures, OAuth
    # discovery patches) and the underlying garth/garminconnect detail are
    # visible. Set LOG_LEVEL=DEBUG to surface garminconnect's token
    # load/refresh failure reasons when diagnosing session issues.
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    _configure_logging(getattr(logging, log_level, logging.INFO))

    # Load configuration
    try:
        config = get_config()
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Starting Garmin MCP remote server...", file=sys.stdout)
    print(f"  Server URL: {config.server_url}", file=sys.stdout)
    print(f"  Listen: {config.host}:{config.port}", file=sys.stdout)
    print(f"  MCP path: {config.path}", file=sys.stdout)
    print(f"  DB: {config.db_path}", file=sys.stdout)
    print(f"  Sessions: {config.session_storage_path}", file=sys.stdout)

    # Initialize session manager
    session_manager = SessionManager(config.session_storage_path)
    set_session_manager(session_manager)

    # Email allowlist (fail-closed). An empty allowlist rejects every login.
    if config.allowed_emails:
        print(
            f"  Allowlist: {len(config.allowed_emails)} email(s) permitted",
            file=sys.stdout,
        )
    else:
        print(
            "  WARNING: GARMIN_ALLOWED_EMAILS is not set — ALL logins will be "
            "rejected (fail-closed). Set it to a comma-separated email list.",
            file=sys.stderr,
        )

    if config.import_secret:
        print("  Token import endpoint: enabled (/import-token)", file=sys.stdout)
    else:
        print(
            "  Token import endpoint: disabled (set GARMIN_IMPORT_SECRET to enable)",
            file=sys.stdout,
        )

    # Initialize OAuth provider
    oauth_provider = GarminOAuthProvider(
        db_path=config.db_path,
        server_url=config.server_url,
        session_manager=session_manager,
        allowed_emails=config.allowed_emails,
        import_secret=config.import_secret,
        allowed_redirect_hosts=config.allowed_redirect_hosts,
    )
    hosts = sorted(oauth_provider.allowed_redirect_hosts)
    print(
        f"  Sign-in return hosts: {', '.join(hosts) or '(none)'} and this computer (loopback)",
        file=sys.stdout,
    )

    # Pre-register clients that skip dynamic registration (e.g. Claude.ai,
    # which uses the static client_id "https://claude.ai").
    oauth_provider.seed_clients(oauth_claude.build_static_clients(config.scope))

    # Make OAuth discovery work for RFC 9728 clients like Claude.ai. These
    # patch the MCP SDK before the Starlette app is built (in app.run()), so
    # they must run before FastMCP.streamable_http_app() is invoked:
    #   - advertise the "none" token-endpoint auth method (PKCE public clients)
    #   - emit `resource_metadata` in WWW-Authenticate on 401s, distinguishing
    #     "no token" (bare challenge) from "invalid token" (error=invalid_token)
    oauth_claude.patch_token_endpoint_auth_methods()
    oauth_claude.patch_require_auth_middleware(
        oauth_claude.resource_metadata_url(config.server_url)
    )

    # Create the MCP app with OAuth2 authentication
    app = FastMCP(
        name="Garmin Connect v1.0",
        auth_server_provider=oauth_provider,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(config.server_url),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=[config.scope],
                default_scopes=[config.scope],
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=[config.scope],
            resource_server_url=None,  # Combined AS+RS mode
        ),
        host=config.host,
        port=config.port,
        streamable_http_path=config.path,
        # Stateless Streamable HTTP: a fresh transport per request, no
        # Mcp-Session-Id, no per-session server state. Two reasons:
        #  - CVE-2026-59951 (mcp <= 1.29.1): stateful servers never reclaimed
        #    sessions, so any token holder could grow memory without bound.
        #    1.30.0 caps and expires them; stateless keeps none at all.
        #  - 1.30.0 expires a stateful session after 30 min idle, and claude.ai
        #    connectors then report the first call after an idle gap as failed
        #    rather than replaying it.
        # No tool uses session-bound features, and the caller is identified per
        # request from the OAuth bearer token, so nothing depends on sessions.
        # Pinned end to end by tests/integration/test_remote_end_to_end.py.
        stateless_http=True,
    )

    # RFC 9728 protected resource metadata. Claude.ai requires this endpoint
    # before it will begin OAuth discovery; in combined AS+RS mode the SDK does
    # not register it, so we serve it ourselves, at two locations: the root one
    # the 401 challenge points to, and the path-suffixed one RFC 9728 derives
    # from the resource, which a client without that pointer tries first.
    async def protected_resource_metadata(request: Request) -> Response:
        return oauth_claude.protected_resource_response(
            request, config.server_url, config.path, [config.scope]
        )

    for metadata_path in dict.fromkeys((
        oauth_claude.WELL_KNOWN_PROTECTED_RESOURCE,
        oauth_claude.path_resource_metadata_path(config.path),
    )):
        app.custom_route(metadata_path, methods=["GET", "OPTIONS"])(
            protected_resource_metadata
        )

    # Register custom routes for login pages
    @app.custom_route("/login", methods=["GET"])
    async def login_page(request: Request) -> Response:
        state = request.query_params.get("state", "")
        return await oauth_provider.get_login_page(state)

    @app.custom_route("/login/callback", methods=["POST"])
    async def login_callback(request: Request) -> Response:
        return await oauth_provider.handle_login_callback(request)

    @app.custom_route("/login/mfa", methods=["GET"])
    async def mfa_page(request: Request) -> Response:
        state = request.query_params.get("state", "")
        return await oauth_provider.get_mfa_page(state)

    @app.custom_route("/login/mfa/callback", methods=["POST"])
    async def mfa_callback(request: Request) -> Response:
        return await oauth_provider.handle_mfa_callback(request)

    @app.custom_route("/import-token", methods=["POST"])
    async def import_token(request: Request) -> Response:
        return await oauth_provider.handle_import_token(request)

    # Give every module a `garmin_client` global, exactly as stdio does. In
    # remote mode it is a proxy that resolves the CALLING USER's client on each
    # attribute access rather than a single shared client -- see
    # _ResolvingGarminProxy. Without this the global stays None here and any
    # tool using it (all upstream tools do) fails at runtime in remote mode.
    #
    # Keep this list in step with the register_tools() calls below;
    # test_remote_module_configuration.py fails if they diverge.
    _client = _ResolvingGarminProxy()
    for _module in _CONFIGURED_MODULES:
        _module.configure(_client)

    # Register tools from all modules -- through the same filter stdio uses,
    # minus REMOTE_EXCLUDED_TOOLS. Tests measure the remote tool set by calling
    # this same function, so documented counts cannot drift from what is served.
    from garmin_mcp import _parse_tool_set

    disabled_tools = frozenset(_parse_tool_set(os.getenv("GARMIN_DISABLED_TOOLS")))
    if disabled_tools:
        logger.info("Withholding %d tool(s) from GARMIN_DISABLED_TOOLS", len(disabled_tools))
    app = register_remote_tools(app, disabled_tools)

    # Register resources (workout templates)
    app = workout_templates.register_resources(app)

    print("Server ready.", file=sys.stdout)

    # Build the streamable-HTTP app, wrap it with the security-headers middleware,
    # and serve it ourselves (FastMCP.run() offers no middleware hook). This
    # mirrors FastMCP.run_streamable_http_async() but adds the wrapper.
    import uvicorn

    starlette_app = app.streamable_http_app()
    wrapped = _SecurityHeadersMiddleware(
        _OAuthEndpointRateLimit(starlette_app),
        headers=security_headers(oauth_provider.allowed_redirect_hosts),
    )
    uvicorn.run(
        wrapped,
        host=config.host,
        port=config.port,
        log_level=log_level.lower(),
        # uvicorn's own config sends its INFO lines to stderr; without it its
        # loggers reach the root handlers set up by _configure_logging.
        log_config=None,
    )


if __name__ == "__main__":
    main()
