"""
OAuth2 Authorization Server Provider for Garmin MCP remote server.

Implements OAuthAuthorizationServerProvider from the MCP SDK with SQLite storage.
Users authenticate directly with their Garmin Connect credentials (email + password),
with support for 2FA via a second web page.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    OAuthToken,
    RefreshToken,
    AccessToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

logger = logging.getLogger(__name__)

# Imported as a function (not the `html` module) because the page builders use a
# local variable named `html` for the rendered markup.
from html import escape as _html_escape  # noqa: E402

# TTL for pending MFA state (seconds)
_MFA_TTL = 300  # 5 minutes

# Lifetimes of the tokens issued to an MCP client (seconds). The client renews
# its access token with the refresh token, and a renewal it misses leaves the
# connector refused until the user signs in again. A one-day access token keeps
# renewals to about one a day instead of one an hour of use. It adds little
# exposure: the client also holds the 30-day refresh token, which can mint new
# access tokens, and both are stored hashed and can be revoked.
ACCESS_TOKEN_TTL = 86400  # 1 day
REFRESH_TOKEN_TTL = 86400 * 30  # 30 days

# One message for every "we will not log you in" outcome on the browser path, so
# the response cannot be differenced to reveal allowlist membership.
_GENERIC_LOGIN_ERROR = "Invalid email or password."

# Hosts an OAuth client may send the user back to after sign-in, unless
# GARMIN_ALLOWED_REDIRECT_HOSTS says otherwise: claude.ai's connector callback
# (the web and phone apps) on either of its domains. The user's own computer
# (loopback, for Claude Code and Claude Desktop) is always allowed, since a
# code sent there reaches no one else. Any other host is refused: registration
# is open, so without this a stranger's app could register its own address and
# a link to this server's genuine sign-in page would hand it the account.
DEFAULT_REDIRECT_HOSTS = frozenset({"claude.ai", "claude.com"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Dynamically registered clients kept at most. At the cap, the oldest clients
# holding no code or token are dropped to make room; registration is refused
# only when every stored client is in use.
MAX_REGISTERED_CLIENTS = 200

# Retry status codes for the Garmin login client. garth's default also retries
# on 429, which multiplies requests against Garmin's rate-limited OAuth endpoints
# and makes throttling worse. We keep retries for genuinely transient errors but
# drop 429 so a rate-limited login fails fast (one request) instead of ~4.
_LOGIN_RETRY_STATUS_FORCELIST = (408, 500, 502, 503, 504)


def _safe_log(value: str, limit: int = 200) -> str:
    """Make an untrusted string safe to embed in a log line.

    Email (and similar user-supplied) values are attacker-controlled: embedded
    CR/LF would let them forge additional log lines. Escape the line breaks and
    bound the length rather than dropping the value, so logs stay useful for
    diagnosing rejected logins.
    """
    text = (value or "")[:limit]
    return text.replace("\r", "\\r").replace("\n", "\\n")


def normalize_redirect_hosts(hosts: Iterable[str] | None) -> frozenset[str]:
    """Lowercased host names, blanks dropped; None gives DEFAULT_REDIRECT_HOSTS."""
    if hosts is None:
        return DEFAULT_REDIRECT_HOSTS
    return frozenset(h.strip().lower() for h in hosts if h and h.strip())


def redirect_uri_allowed(uri: Any, hosts: frozenset[str]) -> bool:
    """True if a client may send the user back to ``uri`` after sign-in.

    Loopback over http or https always; any other host only over https and
    only when listed. A fragment is refused (RFC 6749 section 3.1.2), and the
    host is the parsed one, so ``https://claude.ai@evil.example`` is evil.example.
    """
    try:
        parts = urlsplit(str(uri))
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if not host or parts.fragment:
        return False
    scheme = parts.scheme.lower()
    if host in _LOOPBACK_HOSTS:
        return scheme in ("http", "https")
    return scheme == "https" and host in hosts


def _hash_token(token: str) -> str:
    """SHA-256 of a bearer token, for storage at rest.

    Access/refresh tokens are stored hashed so a read of the SQLite DB (or the
    /data volume) does not yield usable bearer tokens. The plaintext is only ever
    held in memory and returned to the client; lookups hash the incoming token.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def _new_login_client():
    """Build a garth HTTP client that fails fast on HTTP 429 (rate limiting)."""
    from garth import http as garth_http

    client = garth_http.Client()
    client.configure(status_forcelist=_LOGIN_RETRY_STATUS_FORCELIST)
    return client


class _RateLimiter:
    """Simple in-memory fixed-window rate limiter, keyed by an arbitrary string.

    Defense-in-depth for the auth endpoints (login / MFA / token import): caps
    repeated attempts to slow credential-stuffing and MFA brute-force, and to
    avoid hammering Garmin's own rate-limited SSO. In-memory and per-process —
    adequate for the single-replica deployment; not a distributed limiter.
    """

    def __init__(self, max_attempts: int, window_seconds: int):
        self._max = max_attempts
        self._window = window_seconds
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Record an attempt for ``key``; return False if it exceeds the limit."""
        now = time.time()
        with self._lock:
            recent = [t for t in self._hits.get(key, []) if now - t < self._window]
            if len(recent) >= self._max:
                self._hits[key] = recent  # keep pruned window; do not record
                return False
            recent.append(now)
            self._hits[key] = recent
            # Opportunistic cleanup so stale keys don't accumulate unbounded.
            if len(self._hits) > 2048:
                self._hits = {
                    k: [t for t in v if now - t < self._window]
                    for k, v in self._hits.items()
                    if any(now - t < self._window for t in v)
                }
            return True


def _client_ip(request: Request) -> str:
    """Best-effort client IP for rate-limiting.

    X-Real-IP first: an edge proxy sets it to the address that connected to
    it, replacing any value the client sent. Railway's edge does not append to
    X-Forwarded-For: eleven requests each sending a different made-up
    X-Forwarded-For all reached the limiter with it as the last entry
    (verified 2026-12-01 against /register on Railway), so keying on that
    header let anyone take a fresh bucket per request. Its last entry is used
    only where no X-Real-IP comes in, then the connecting peer.
    """
    # Sanitised on the way OUT, not at each log site: the value comes from a
    # request header, and callers use it both as a rate-limit key and in log
    # lines. Escaping here means a caller cannot forget, and it also bounds the
    # key length so a huge header cannot bloat the limiter.
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return _safe_log(real_ip, limit=64)
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return _safe_log(xff.split(",")[-1].strip(), limit=64)
    client = getattr(request, "client", None)
    return _safe_log(getattr(client, "host", "") or "unknown", limit=64)


@dataclass
class _PendingMfa:
    """Temporary storage for garth client_state during 2FA flow."""

    client_state: dict[str, Any]
    garmin_email: str
    created_at: float = field(default_factory=time.time)

    def is_expired(self) -> bool:
        return time.time() - self.created_at > _MFA_TTL


def _expired_page() -> HTMLResponse:
    """The reply to a sign-in whose state is unknown, used or expired."""
    return HTMLResponse(
        "<h1>Authorization expired</h1><p>Please start again from your app.</p>",
        status_code=400,
    )


def _email_key(email: str | None) -> str:
    """A Garmin email as users are stored and matched: trimmed, lowercased the
    way the allowlist compares (Python's ``str.lower``, Unicode included)."""
    return (email or "").strip().lower()


def _merge_case_variant_users(conn) -> list[tuple[str, str]]:
    """Make each Garmin email one user, stored as ``_email_key`` gives it.

    Users whose emails differ only by case or surrounding spaces are one
    account. The oldest of them is kept; the others' authorization codes,
    access tokens and refresh tokens move to it, so a claude.ai connection
    signed in under any of them keeps working, and their rows are deleted.
    Returns (kept id, merged id) pairs; the caller merges what is stored
    outside the database (the Garmin session, saved reports). Idempotent.
    """
    rows = conn.execute(
        "SELECT id, garmin_email FROM users ORDER BY created_at, rowid"
    ).fetchall()
    groups: dict[str, list[str]] = {}
    for row in rows:
        groups.setdefault(_email_key(row["garmin_email"]), []).append(row["id"])

    merged: list[tuple[str, str]] = []
    for key, ids in groups.items():
        keep_id, others = ids[0], ids[1:]
        for other in others:
            for table in ("auth_codes", "access_tokens", "refresh_tokens"):
                conn.execute(
                    f"UPDATE {table} SET user_id = ? WHERE user_id = ?", (keep_id, other)
                )
            conn.execute("DELETE FROM users WHERE id = ?", (other,))
            merged.append((keep_id, other))
        conn.execute("UPDATE users SET garmin_email = ? WHERE id = ?", (key, keep_id))
    return merged


def _purge_expired(conn) -> None:
    """Delete codes, unfinished sign-ins and tokens past their expiry."""
    now = time.time()
    conn.execute("DELETE FROM auth_codes WHERE expires_at < ?", (now,))
    conn.execute("DELETE FROM access_tokens WHERE expires_at < ?", (now,))
    conn.execute(
        "DELETE FROM refresh_tokens WHERE expires_at IS NOT NULL AND expires_at < ?",
        (now,),
    )


def _make_room_for_client(conn) -> bool:
    """Keep stored clients under MAX_REGISTERED_CLIENTS; False if none can go.

    Drops the oldest clients that hold no code or token (a client that
    registered and never signed in, or whose tokens have expired) and never
    the pre-registered Claude.ai client.
    """
    count = conn.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0]
    excess = count - MAX_REGISTERED_CLIENTS + 1
    if excess <= 0:
        return True
    from garmin_mcp.oauth_claude import CLAUDE_AI_CLIENT_ID

    _purge_expired(conn)
    conn.execute(
        """DELETE FROM oauth_clients WHERE rowid IN (
               SELECT rowid FROM oauth_clients
               WHERE client_id != ?
                 AND client_id NOT IN (SELECT client_id FROM auth_codes)
                 AND client_id NOT IN (SELECT client_id FROM access_tokens)
                 AND client_id NOT IN (SELECT client_id FROM refresh_tokens)
               ORDER BY rowid LIMIT ?)""",
        (CLAUDE_AI_CLIENT_ID, excess),
    )
    count = conn.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0]
    return count < MAX_REGISTERED_CLIENTS


class GarminOAuthProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]
):
    """OAuth2 provider backed by SQLite for the Garmin MCP server."""

    def __init__(
        self,
        db_path: str,
        server_url: str,
        session_manager=None,
        allowed_emails=None,
        import_secret: str = "",
        allowed_redirect_hosts=None,
    ):
        self.db_path = db_path
        self.server_url = server_url.rstrip("/")
        self.session_manager = session_manager
        # Shared secret for programmatic token import. Empty = endpoint disabled.
        self.import_secret = (import_secret or "").strip()
        # Normalized email allowlist. Fail-closed: an empty/None allowlist
        # rejects every login attempt.
        self.allowed_emails = frozenset(
            (email or "").strip().lower()
            for email in (allowed_emails or ())
            if (email or "").strip()
        )
        self.allowed_redirect_hosts = normalize_redirect_hosts(allowed_redirect_hosts)
        self._pending_mfa: dict[str, _PendingMfa] = {}
        self._mfa_lock = threading.Lock()
        # Defense-in-depth rate limiters for the auth endpoints.
        self._login_limiter = _RateLimiter(max_attempts=8, window_seconds=300)
        self._mfa_limiter = _RateLimiter(max_attempts=8, window_seconds=300)
        self._import_limiter = _RateLimiter(max_attempts=10, window_seconds=300)
        self._init_db()

    def _is_email_allowed(self, email: str) -> bool:
        """Return True only if ``email`` is on the configured allowlist.

        Fail-closed: an empty allowlist rejects everyone.
        """
        if not self.allowed_emails:
            return False
        return (email or "").strip().lower() in self.allowed_emails

    async def handle_import_token(self, request: Request) -> Response:
        """Programmatically import a pre-minted Garmin token for a user.

        Lets a trusted client (e.g. a local Claude Code skill on a residential
        IP) refresh the server's stored Garmin session without the browser
        login flow. Guarded by a shared secret (``GARMIN_IMPORT_SECRET``) and
        the email allowlist. Fail-closed: disabled entirely when no secret is set.

        Request: ``POST /import-token`` with header ``X-Import-Secret`` and JSON
        body ``{"email": "...", "token": "<garmin_tokens.json contents or base64>"}``.
        """
        if not self.import_secret:
            return JSONResponse({"error": "Token import is disabled."}, status_code=404)

        if not self._import_limiter.allow(_client_ip(request)):
            logger.warning("Rate-limited /import-token from %s", _client_ip(request))
            return JSONResponse({"error": "Too many requests."}, status_code=429)

        provided = request.headers.get("X-Import-Secret", "")
        # Compared as bytes: compare_digest refuses str holding non-ASCII
        # characters, which a header can carry.
        if not hmac.compare_digest(provided.encode("utf-8"), self.import_secret.encode("utf-8")):
            logger.warning("Rejected /import-token with bad or missing secret")
            return JSONResponse({"error": "Unauthorized."}, status_code=401)

        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse(
                {"error": "The body must be a JSON object with 'email' and 'token'."},
                status_code=400,
            )

        email = str(body.get("email", "")).strip()
        token = str(body.get("token", "")).strip()
        if not email or not token:
            return JSONResponse(
                {"error": "Both 'email' and 'token' are required."}, status_code=400
            )

        if not self._is_email_allowed(email):
            logger.warning("Rejected /import-token for non-allowlisted email: %s", _safe_log(email))
            return JSONResponse(
                {"error": "This email is not authorized."}, status_code=403
            )

        if not self.session_manager:
            return JSONResponse(
                {"error": "Sessions are unavailable on this server."}, status_code=503
            )

        user_id = self._get_or_create_user(email)
        try:
            # Off the event loop: the write waits for this user's lock, which a
            # restore holds across live Garmin requests.
            await asyncio.to_thread(
                self.session_manager.create_session_from_token_blob, user_id, token
            )
        except Exception as e:
            logger.warning("Token import via endpoint failed for %s: %s", _safe_log(email), e)
            return JSONResponse({"error": f"Invalid token: {e}"}, status_code=400)

        logger.info("Imported Garmin token via endpoint for %s", _safe_log(email))
        return JSONResponse({"status": "ok", "email": email})

    # ─── Database ────────────────────────────────────────────────────

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self):
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = self._get_conn()
        try:
            # Check if old schema exists (with username/password_hash columns)
            # Migrate users table if old schema (username/password_hash)
            user_cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "username" in user_cols:
                conn.executescript("DROP TABLE IF EXISTS users;")

            # Migrate auth_codes table if missing client_state column
            ac_cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(auth_codes)").fetchall()
            }
            if ac_cols and "client_state" not in ac_cols:
                conn.execute(
                    "ALTER TABLE auth_codes ADD COLUMN client_state TEXT"
                )

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    garmin_email TEXT UNIQUE NOT NULL,
                    created_at REAL NOT NULL DEFAULT (strftime('%s', 'now'))
                );
                CREATE TABLE IF NOT EXISTS oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    client_info_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_codes (
                    code TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    user_id TEXT,
                    scopes TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    redirect_uri_provided_explicitly INTEGER NOT NULL DEFAULT 1,
                    client_state TEXT,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS access_tokens (
                    token TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    user_id TEXT,
                    scopes TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS refresh_tokens (
                    token TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    user_id TEXT,
                    scopes TEXT NOT NULL,
                    expires_at REAL
                );
                """
            )

            # One-time migration for the at-rest token hashing rollout: hash any
            # pre-existing PLAINTEXT access/refresh tokens so live sessions keep
            # working after deploy (no forced re-link). A stored value that is
            # already a 64-char lowercase-hex SHA-256 digest is left as-is, so
            # this is idempotent across restarts.
            def _is_hashed(value: str) -> bool:
                return len(value) == 64 and all(c in "0123456789abcdef" for c in value)

            for table in ("access_tokens", "refresh_tokens"):
                rows = conn.execute(f"SELECT token FROM {table}").fetchall()
                for row in rows:
                    tok = row["token"]
                    if not _is_hashed(tok):
                        conn.execute(
                            f"UPDATE {table} SET token = ? WHERE token = ?",
                            (_hash_token(tok), tok),
                        )

            merged = _merge_case_variant_users(conn)
            _purge_expired(conn)
            conn.commit()
        finally:
            conn.close()

        for keep_id, merged_id in merged:
            logger.info("Merged user %s into %s: same Garmin email", merged_id, keep_id)
            if self.session_manager:
                self.session_manager.merge_sessions(keep_id, merged_id)
            from garmin_mcp.analytics import merge_saved_reports

            merge_saved_reports(keep_id, merged_id)

    # ─── User helpers ─────────────────────────────────────────────────

    def _get_or_create_user(self, garmin_email: str) -> str:
        """Upsert a user by Garmin email, ignoring case. Returns user_id.

        The allowlist ignores case, so the user must too: otherwise the same
        account signed in as "Me@x.com" and imported as "me@x.com" becomes two
        users, and an import lands on the one the claude.ai connection does not
        use. Emails are stored as ``_email_key`` gives them, which ``_init_db``
        applies to every stored row, so an exact match finds the user.
        """
        email = _email_key(garmin_email)
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT id FROM users WHERE garmin_email = ?", (email,)
            ).fetchone()
            if row:
                return row["id"]

            # INSERT OR IGNORE, then read back: two first sign-ins for one email
            # at once both reach here, and a plain INSERT fails the second on
            # the unique email with an IntegrityError (a 500 on the sign-in).
            conn.execute(
                "INSERT OR IGNORE INTO users (id, garmin_email) VALUES (?, ?)",
                (secrets.token_hex(16), email),
            )
            conn.commit()
            return conn.execute(
                "SELECT id FROM users WHERE garmin_email = ?", (email,)
            ).fetchone()["id"]
        finally:
            conn.close()

    def _user_still_allowed(self, conn: sqlite3.Connection, user_id: Optional[str]) -> bool:
        """True if ``user_id`` is a user whose email is still on the allowlist.

        The allowlist is read at every token use, not only at sign-in, so taking
        an email off GARMIN_ALLOWED_EMAILS cuts off the connections already made
        under it. Their tokens are refused, not deleted: an allowlist emptied by
        mistake costs no one their connection once it is restored.
        """
        if not user_id:
            return False
        row = conn.execute(
            "SELECT garmin_email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        return bool(row) and self._is_email_allowed(row["garmin_email"])

    def _pending_authorization(self, state: str) -> Optional[sqlite3.Row]:
        """The sign-in ``state`` names, while it waits for a user and is unexpired."""
        if not state:
            return None
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM auth_codes WHERE code = ? AND user_id IS NULL", (state,)
            ).fetchone()
        finally:
            conn.close()
        if row is None or row["expires_at"] < time.time():
            return None
        return row

    def _complete_auth_flow(self, state: str, user_id: str) -> Response:
        """Shared helper: look up pending auth, create auth code, redirect."""
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM auth_codes WHERE code = ? AND user_id IS NULL",
                (state,),
            ).fetchone()

            if not row:
                # Check if the state exists but already has a user_id (double submit)
                used = conn.execute(
                    "SELECT code FROM auth_codes WHERE code = ?", (state,)
                ).fetchone()
                if used:
                    logger.warning(
                        "Auth state %s already consumed (user_id set)", _safe_log(state[:8])
                    )
                else:
                    logger.warning("Auth state %s not found in DB", _safe_log(state[:8]))
                return HTMLResponse(
                    "<h1>Authorization expired</h1><p>Please try again.</p>",
                    status_code=400,
                )

            if row["expires_at"] < time.time():
                logger.warning(
                    "Auth state %s expired: created at %.0f, "
                    "expired at %.0f, now %.0f (%.0fs late)",
                    _safe_log(state[:8]),
                    row["expires_at"] - 900,
                    row["expires_at"],
                    time.time(),
                    time.time() - row["expires_at"],
                )
                return HTMLResponse(
                    "<h1>Authorization expired</h1><p>Please try again.</p>",
                    status_code=400,
                )

            # Claim the pending sign-in before minting its code: the DELETE that
            # removes nothing lost a race with another submit of the same form,
            # which would otherwise mint a second code for one sign-in.
            claimed = conn.execute(
                "DELETE FROM auth_codes WHERE code = ? AND user_id IS NULL", (state,)
            ).rowcount
            if claimed != 1:
                conn.rollback()
                logger.warning(
                    "Auth state %s claimed by a concurrent submit", _safe_log(state[:8])
                )
                return HTMLResponse(
                    "<h1>Authorization expired</h1><p>Please try again.</p>",
                    status_code=400,
                )

            # Generate actual authorization code
            auth_code = secrets.token_urlsafe(32)

            conn.execute(
                """INSERT INTO auth_codes
                   (code, client_id, user_id, scopes, code_challenge, redirect_uri,
                    redirect_uri_provided_explicitly, client_state, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    auth_code,
                    row["client_id"],
                    user_id,
                    row["scopes"],
                    row["code_challenge"],
                    row["redirect_uri"],
                    row["redirect_uri_provided_explicitly"],
                    row["client_state"],
                    time.time() + 300,  # 5 min to exchange
                ),
            )

            conn.commit()

            redirect_uri = row["redirect_uri"]
            client_state = row["client_state"]
        finally:
            conn.close()

        redirect_url = construct_redirect_uri(
            redirect_uri, code=auth_code, state=client_state
        )
        return RedirectResponse(url=redirect_url, status_code=302)

    def _cleanup_expired_mfa(self) -> None:
        """Remove expired pending MFA entries. Must be called under _mfa_lock."""
        expired = [k for k, v in self._pending_mfa.items() if v.is_expired()]
        for k in expired:
            del self._pending_mfa[k]

    # ─── OAuthAuthorizationServerProvider methods ─────────────────────

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT client_info_json FROM oauth_clients WHERE client_id = ?",
                (client_id,),
            ).fetchone()
            if not row:
                return None
            client = OAuthClientInformationFull.model_validate_json(row["client_info_json"])
        finally:
            conn.close()
        # Applied to clients already stored, not only at registration, so one
        # registered before the rule existed, or under a wider
        # GARMIN_ALLOWED_REDIRECT_HOSTS, cannot be sent a code at another host.
        allowed = [
            uri for uri in client.redirect_uris or []
            if redirect_uri_allowed(uri, self.allowed_redirect_hosts)
        ]
        if not allowed:
            logger.warning(
                "Refused OAuth client %s: no redirect URI on an allowed host",
                _safe_log(client_id, 80),
            )
            return None
        if len(allowed) != len(client.redirect_uris or []):
            client = client.model_copy(update={"redirect_uris": allowed})
        return client

    async def register_client(
        self, client_info: OAuthClientInformationFull
    ) -> None:
        refused = [
            str(uri) for uri in client_info.redirect_uris or []
            if not redirect_uri_allowed(uri, self.allowed_redirect_hosts)
        ]
        if refused:
            logger.warning("Refused client registration for redirect URI(s): %s",
                           _safe_log(", ".join(refused)))
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description=(
                    "This server only returns sign-ins to approved hosts or to this "
                    "computer (localhost)."
                ),
            )
        conn = self._get_conn()
        try:
            if not _make_room_for_client(conn):
                raise RegistrationError(
                    error="invalid_client_metadata",
                    error_description="Too many registered clients.",
                )
            conn.execute(
                "INSERT OR REPLACE INTO oauth_clients (client_id, client_info_json) VALUES (?, ?)",
                (client_info.client_id, client_info.model_dump_json()),
            )
            conn.commit()
        finally:
            conn.close()

    def seed_clients(self, clients: list[OAuthClientInformationFull]) -> None:
        """Pre-register static clients that skip dynamic registration.

        Some clients (e.g. Claude.ai) use a fixed ``client_id`` and go straight
        to ``/authorize`` without calling ``/register``, so their client entry
        must already exist. Synchronous so it can run during startup.
        """
        conn = self._get_conn()
        try:
            for client in clients:
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_clients (client_id, client_info_json) VALUES (?, ?)",
                    (client.client_id, client.model_dump_json()),
                )
            conn.commit()
        finally:
            conn.close()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Redirect to login page with state info."""
        state_token = secrets.token_urlsafe(32)
        conn = self._get_conn()
        try:
            # Sign-ins that were started and never finished expire here, so an
            # unauthenticated caller cannot grow the table without bound.
            _purge_expired(conn)
            conn.execute(
                """INSERT INTO auth_codes
                   (code, client_id, user_id, scopes, code_challenge, redirect_uri,
                    redirect_uri_provided_explicitly, client_state, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    state_token,
                    client.client_id,
                    None,  # user not yet authenticated
                    ",".join(params.scopes or []),
                    params.code_challenge,
                    str(params.redirect_uri),
                    1 if params.redirect_uri_provided_explicitly else 0,
                    params.state,
                    time.time() + 900,  # 15 min to complete login
                ),
            )
            conn.commit()
        finally:
            conn.close()

        return f"{self.server_url}/login?state={state_token}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> Optional[AuthorizationCode]:
        conn = self._get_conn()
        try:
            row = conn.execute(
                """SELECT * FROM auth_codes
                   WHERE code = ? AND client_id = ? AND user_id IS NOT NULL""",
                (authorization_code, client.client_id),
            ).fetchone()
            if not row or row["expires_at"] < time.time():
                return None
            if not self._user_still_allowed(conn, row["user_id"]):
                return None
            return AuthorizationCode(
                code=row["code"],
                client_id=row["client_id"],
                scopes=row["scopes"].split(",") if row["scopes"] else [],
                code_challenge=row["code_challenge"],
                redirect_uri=row["redirect_uri"],
                redirect_uri_provided_explicitly=bool(
                    row["redirect_uri_provided_explicitly"]
                ),
                expires_at=row["expires_at"],
            )
        finally:
            conn.close()

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT user_id FROM auth_codes WHERE code = ?",
                (authorization_code.code,),
            ).fetchone()
            user_id = row["user_id"] if row else None

            # The DELETE decides who redeems the code: SQLite serialises
            # writers, so of two concurrent exchanges only one deletes a row.
            deleted = conn.execute(
                "DELETE FROM auth_codes WHERE code = ? AND user_id IS NOT NULL",
                (authorization_code.code,),
            ).rowcount
            if not deleted:
                conn.rollback()
                raise TokenError(
                    error="invalid_grant",
                    error_description="The authorization code has already been used.",
                )

            access_token_str = secrets.token_urlsafe(48)
            refresh_token_str = secrets.token_urlsafe(48)
            access_expires = time.time() + ACCESS_TOKEN_TTL
            refresh_expires = time.time() + REFRESH_TOKEN_TTL

            conn.execute(
                """INSERT INTO access_tokens (token, client_id, user_id, scopes, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    _hash_token(access_token_str),
                    client.client_id,
                    user_id,
                    ",".join(authorization_code.scopes),
                    access_expires,
                ),
            )
            conn.execute(
                """INSERT INTO refresh_tokens (token, client_id, user_id, scopes, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    _hash_token(refresh_token_str),
                    client.client_id,
                    user_id,
                    ",".join(authorization_code.scopes),
                    refresh_expires,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        if user_id and self.session_manager:
            self.session_manager.set_token_user_mapping(access_token_str, user_id)

        return OAuthToken(
            access_token=access_token_str,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL,
            refresh_token=refresh_token_str,
            scope=" ".join(authorization_code.scopes),
        )

    async def load_access_token(self, token: str) -> Optional[AccessToken]:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM access_tokens WHERE token = ?", (_hash_token(token),)
            ).fetchone()
            if not row or row["expires_at"] < time.time():
                return None
            if not self._user_still_allowed(conn, row["user_id"]):
                return None

            if row["user_id"] and self.session_manager:
                self.session_manager.set_token_user_mapping(token, row["user_id"])

            return AccessToken(
                token=token,
                client_id=row["client_id"],
                scopes=row["scopes"].split(",") if row["scopes"] else [],
                expires_at=int(row["expires_at"]),
            )
        finally:
            conn.close()

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> Optional[RefreshToken]:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM refresh_tokens WHERE token = ? AND client_id = ?",
                (_hash_token(refresh_token), client.client_id),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] and row["expires_at"] < time.time():
                return None
            if not self._user_still_allowed(conn, row["user_id"]):
                return None
            return RefreshToken(
                token=refresh_token,
                client_id=row["client_id"],
                scopes=row["scopes"].split(",") if row["scopes"] else [],
                expires_at=int(row["expires_at"]) if row["expires_at"] else None,
            )
        finally:
            conn.close()

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT user_id FROM refresh_tokens WHERE token = ?",
                (_hash_token(refresh_token.token),),
            ).fetchone()
            user_id = row["user_id"] if row else None

            # As with codes: only the request whose DELETE removes the row
            # gets new tokens, so a replayed refresh token cannot fork the chain.
            deleted = conn.execute(
                "DELETE FROM refresh_tokens WHERE token = ?",
                (_hash_token(refresh_token.token),),
            ).rowcount
            if not deleted:
                conn.rollback()
                raise TokenError(
                    error="invalid_grant",
                    error_description="The refresh token has already been used.",
                )

            new_access = secrets.token_urlsafe(48)
            new_refresh = secrets.token_urlsafe(48)
            access_expires = time.time() + ACCESS_TOKEN_TTL
            refresh_expires = time.time() + REFRESH_TOKEN_TTL

            use_scopes = scopes or refresh_token.scopes
            scopes_str = ",".join(use_scopes)

            conn.execute(
                """INSERT INTO access_tokens (token, client_id, user_id, scopes, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (_hash_token(new_access), client.client_id, user_id, scopes_str, access_expires),
            )
            conn.execute(
                """INSERT INTO refresh_tokens (token, client_id, user_id, scopes, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (_hash_token(new_refresh), client.client_id, user_id, scopes_str, refresh_expires),
            )
            conn.commit()
        finally:
            conn.close()

        if user_id and self.session_manager:
            self.session_manager.set_token_user_mapping(new_access, user_id)

        return OAuthToken(
            access_token=new_access,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL,
            refresh_token=new_refresh,
            scope=" ".join(use_scopes),
        )

    async def revoke_token(
        self, token: AccessToken | RefreshToken
    ) -> None:
        conn = self._get_conn()
        try:
            h = _hash_token(token.token)
            conn.execute("DELETE FROM access_tokens WHERE token = ?", (h,))
            conn.execute("DELETE FROM refresh_tokens WHERE token = ?", (h,))
            conn.commit()
        finally:
            conn.close()

    # ─── Login pages ─────────────────────────────────────────────────

    # Garmin delta logo as inline SVG
    _GARMIN_LOGO_SVG = (
        '<svg viewBox="0 0 40 40" width="48" height="48" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M20 0 L40 20 L20 40 L0 20 Z" fill="#1a8fc4"/>'
        '<path d="M20 6 L34 20 L20 34 L6 20 Z" fill="white"/>'
        '<path d="M20 12 L28 20 L20 28 L12 20 Z" fill="#1a8fc4"/>'
        "</svg>"
    )

    _PAGE_STYLE = """
        * { box-sizing: border-box; }
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
               display: flex; flex-direction: column; justify-content: center; align-items: center;
               min-height: 100vh; margin: 0; background: #f7f8fa; color: #2c3e50; }
        .card { background: white; padding: 2.5rem 2rem 2rem; border-radius: 12px;
                box-shadow: 0 4px 24px rgba(0,0,0,0.08); width: 100%; max-width: 420px; }
        .logo { text-align: center; margin-bottom: 0.5rem; }
        h1 { margin: 0 0 0.25rem; font-size: 1.35rem; text-align: center; color: #1a1a2e; }
        .subtitle { text-align: center; color: #6b7280; font-size: 0.9rem; margin-bottom: 1.5rem; }
        label { display: block; margin-bottom: 0.3rem; font-weight: 600; font-size: 0.85rem;
                color: #374151; }
        input[type="email"], input[type="password"], input[type="text"] {
            width: 100%; padding: 0.65rem 0.75rem; margin-bottom: 1rem;
            border: 1.5px solid #d1d5db; border-radius: 6px; font-size: 0.95rem;
            transition: border-color 0.2s; outline: none; }
        input:focus { border-color: #1a8fc4; box-shadow: 0 0 0 3px rgba(26,143,196,0.12); }
        button { width: 100%; padding: 0.75rem; background: #1a8fc4; color: white;
                 border: none; border-radius: 6px; font-size: 1rem; font-weight: 600;
                 cursor: pointer; transition: background 0.2s; }
        button:hover { background: #157aab; }
        button:active { background: #12688f; }
        .error { color: #991b1b; margin-bottom: 1rem; padding: 0.75rem 1rem;
                 background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px;
                 font-size: 0.9rem; }
        .info { color: #1e40af; margin-bottom: 1rem; padding: 0.75rem 1rem;
                background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px;
                text-align: center; font-size: 0.9rem; }
        .privacy { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid #e5e7eb;
                   text-align: center; font-size: 0.8rem; color: #6b7280; line-height: 1.5; }
        .privacy svg { vertical-align: middle; margin-right: 0.25rem; }
        .step { display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.75rem;
                font-weight: 700; padding: 0.2rem 0.6rem; border-radius: 10px;
                margin-bottom: 0.75rem; }
    """

    _LOCK_ICON = (
        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"/>'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
    )

    async def _requester_html(self, state: str) -> Optional[str]:
        """Who the sign-in is for and where it returns, or None if ``state`` is dead.

        Shown above the form so a sign-in started by a link someone sent names
        the app that would receive the account, and the host it goes back to.
        """
        pending = self._pending_authorization(state)
        if pending is None:
            return None
        client = await self.get_client(pending["client_id"])
        name = (client.client_name if client else None) or pending["client_id"]
        host = urlsplit(pending["redirect_uri"]).hostname or pending["redirect_uri"]
        return (
            '<div class="info">'
            f"<strong>{_html_escape(str(name))}</strong> is asking to read and change "
            "your Garmin data. After you sign in you return to "
            f"<strong>{_html_escape(host)}</strong>. If you did not start this, "
            "close this page.</div>"
        )

    async def get_login_page(self, state: str, error: str = "") -> Response:
        """Render the Garmin Connect login form."""
        requester_html = await self._requester_html(state)
        if requester_html is None:
            return _expired_page()
        error_html = f'<div class="error">{_html_escape(error)}</div>' if error else ""

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <title>Garmin MCP - Sign In</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta charset="utf-8">
    <style>{self._PAGE_STYLE}</style>
</head>
<body>
    <div class="card">
        <div class="logo">{self._GARMIN_LOGO_SVG}</div>
        <h1>Connect to Garmin</h1>
        <p class="subtitle">Sign in with your Garmin Connect account to grant access to your fitness data.</p>
        {requester_html}
        {error_html}
        <form method="POST" action="/login/callback">
            <input type="hidden" name="state" value="{_html_escape(state, quote=True)}">
            <label for="email">Garmin Connect Email</label>
            <input type="email" id="email" name="email" required autofocus
                   placeholder="you@example.com">
            <label for="password">Password</label>
            <input type="password" id="password" name="password"
                   placeholder="Your Garmin password">
            <details style="margin-top:0.75rem;">
                <summary style="cursor:pointer; font-size:0.85rem; color:#0369a1;">
                    Advanced: import an existing Garmin token instead
                </summary>
                <p style="font-size:0.8rem; color:#6b7280; margin:0.5rem 0;">
                    If sign-in keeps failing, Garmin may be rate-limiting this server
                    (the error does not say so, to keep the allowed accounts private):
                    paste the contents of your locally generated
                    <code>garmin_tokens.json</code> here. Leave the password blank when
                    using a token.
                </p>
                <textarea id="garmin_token" name="garmin_token" rows="4"
                          style="width:100%; box-sizing:border-box; font-family:monospace; font-size:0.8rem;"
                          placeholder='{{"di_token": "...", "di_refresh_token": "...", "di_client_id": "..."}}'></textarea>
                <label for="import_secret" style="margin-top:0.5rem;">Import secret</label>
                <input type="password" id="import_secret" name="import_secret"
                       placeholder="Required to import a token">
            </details>
            <button type="submit">Sign In with Garmin</button>
        </form>
        <div class="privacy">
            {self._LOCK_ICON} Your credentials are used only to authenticate with Garmin
            and are <strong>never stored</strong> on this server. Only secure session tokens are kept.
        </div>
    </div>
</body>
</html>"""
        return HTMLResponse(html)

    async def handle_login_callback(self, request: Request) -> Response:
        """Handle Garmin Connect login form submission."""
        form = await request.form()
        state = str(form.get("state", ""))
        email = str(form.get("email", ""))
        password = str(form.get("password", ""))
        garmin_token = str(form.get("garmin_token", "")).strip()
        import_secret = str(form.get("import_secret", ""))

        if not state or not email:
            return await self.get_login_page(state, "Email is required.")
        if not password and not garmin_token:
            return await self.get_login_page(
                state, "Enter your password, or paste an existing Garmin token."
            )

        # Throttle repeated attempts per (account, client) pair. Keying on the
        # email ALONE would let anyone lock an allowlisted account out indefinitely by
        # sending one request every ~37s; including the client IP confines a
        # bad actor to their own bucket while still slowing credential-stuffing
        # and avoiding hammering Garmin's own rate-limited SSO.
        if not self._login_limiter.allow(
            f"login:{email.strip().lower()}|{_client_ip(request)}"
        ):
            logger.warning("Rate-limited login attempts for %s", _safe_log(email))
            return await self.get_login_page(
                state, "Too many attempts. Please wait a few minutes and try again."
            )

        # The sign-in must be live before anything else happens: otherwise this
        # endpoint would try any email and password against Garmin for anyone,
        # telling a right password from a wrong one by the reply, and each try
        # would count against the account at Garmin.
        if self._pending_authorization(state) is None:
            return _expired_page()

        # Token import is decided on the import secret before the allowlist, so
        # its refusals read the same for every email and say nothing of who is
        # on the list.
        if garmin_token:
            if not self.session_manager:
                return await self.get_login_page(
                    state, "Token import is unavailable on this server."
                )
            if not self.import_secret:
                return await self.get_login_page(
                    state, "Token import is disabled on this server."
                )
            # Compared as bytes: compare_digest refuses str holding non-ASCII
            # characters, which a form field can carry.
            if not hmac.compare_digest(
                import_secret.encode("utf-8"), self.import_secret.encode("utf-8")
            ):
                logger.warning("Rejected token import with bad/missing secret for %s", _safe_log(email))
                return await self.get_login_page(
                    state, "Invalid import secret."
                )

        # Enforce the email allowlist before contacting Garmin. Fail-closed:
        # if no allowlist is configured, every login is rejected.
        if not self._is_email_allowed(email):
            # Deliberately the SAME message the failed-credentials path returns.
            # A distinct "not authorized" reply would confirm allowlist membership
            # to anyone who could reach /login, letting an attacker enumerate which
            # accounts exist by differencing the responses. The specific reason
            # is still recorded server-side for diagnosis.
            logger.warning(
                "Rejected login for non-allowlisted email: %s", _safe_log(email)
            )
            return await self.get_login_page(state, _GENERIC_LOGIN_ERROR)

        # Token-import path: the user minted tokens from a trusted IP and pasted
        # them. The server persists them directly and performs NO Garmin SSO /
        # token-mint call, avoiding 429 rate-limiting of those endpoints from
        # datacenter IPs.
        #
        # Gated by a shared secret (checked above) in addition to the email
        # allowlist: writing a session is a state-changing action, and an email
        # is not a secret, so without this gate anyone who knew an allowlisted
        # email could overwrite that user's session with a bogus token (denial
        # of service). Requiring the secret means only the operator can import.
        # Fail-closed: if no secret is configured, token import is disabled.
        if garmin_token:
            user_id = self._get_or_create_user(email)
            try:
                await asyncio.to_thread(
                    self.session_manager.create_session_from_token_blob,
                    user_id,
                    garmin_token,
                )
            except Exception as e:
                logger.warning("Token import failed for %s: %s", _safe_log(email), e)
                return await self.get_login_page(
                    state, f"Could not import token: {e}"
                )
            return self._complete_auth_flow(state, user_id)

        try:
            from garth import sso as garth_sso

            # Use a client that fails fast on 429 so a rate-limited login (and
            # the later token exchange in resume_login, which reuses this client)
            # hits Garmin once instead of retrying and deepening the throttle.
            login_client = _new_login_client()

            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(
                None,
                partial(
                    garth_sso.login,
                    email,
                    password,
                    client=login_client,
                    return_on_mfa=True,
                ),
            )
        except Exception as e:
            logger.warning("Garmin login failed for %s: %s", _safe_log(email), e)
            return await self.get_login_page(state, _GENERIC_LOGIN_ERROR)

        # Check if MFA is required
        if isinstance(result, tuple) and len(result) == 2 and result[0] == "needs_mfa":
            client_state = result[1]
            with self._mfa_lock:
                self._cleanup_expired_mfa()
                self._pending_mfa[state] = _PendingMfa(
                    client_state=client_state,
                    garmin_email=email,
                )
            return RedirectResponse(
                url=f"{self.server_url}/login/mfa?state={state}",
                status_code=302,
            )

        # Login succeeded without MFA
        oauth1_token, oauth2_token = result
        user_id = self._get_or_create_user(email)

        if self.session_manager:
            await asyncio.to_thread(
                self.session_manager.create_session_from_garth_tokens,
                user_id,
                oauth1_token,
                oauth2_token,
            )

        return self._complete_auth_flow(state, user_id)

    async def get_mfa_page(self, state: str, error: str = "") -> Response:
        """Render the 2FA verification form."""
        # Verify the state is valid
        with self._mfa_lock:
            pending = self._pending_mfa.get(state)
            if not pending or pending.is_expired():
                return HTMLResponse(
                    "<h1>Session expired</h1><p>Please start the login process again.</p>",
                    status_code=400,
                )

        error_html = f'<div class="error">{_html_escape(error)}</div>' if error else ""

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <title>Garmin MCP - Verification</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta charset="utf-8">
    <style>{self._PAGE_STYLE}</style>
</head>
<body>
    <div class="card">
        <div class="logo">{self._GARMIN_LOGO_SVG}</div>
        <h1>Verify Your Identity</h1>
        <p class="subtitle">One more step to secure your account.</p>
        <div class="info">
            Garmin has sent a verification code to your email or phone.
            Check your inbox and enter the code below.
        </div>
        {error_html}
        <form method="POST" action="/login/mfa/callback">
            <input type="hidden" name="state" value="{_html_escape(state, quote=True)}">
            <label for="mfa_code">Verification Code</label>
            <input type="text" id="mfa_code" name="mfa_code"
                   inputmode="numeric" pattern="[0-9]*" maxlength="7"
                   autocomplete="one-time-code" required autofocus
                   placeholder="Enter 6-digit code"
                   style="text-align:center; font-size:1.5rem; letter-spacing:0.3rem; padding:0.75rem;">
            <button type="submit">Verify &amp; Connect</button>
        </form>
        <div class="privacy">
            {self._LOCK_ICON} This code is sent directly by Garmin.
            We <strong>never</strong> have access to it after verification.
        </div>
    </div>
</body>
</html>"""
        return HTMLResponse(html)

    async def handle_mfa_callback(self, request: Request) -> Response:
        """Handle 2FA verification form submission."""
        form = await request.form()
        state = str(form.get("state", ""))
        mfa_code = str(form.get("mfa_code", "")).strip()

        if not state or not mfa_code:
            return await self.get_mfa_page(state, "Verification code is required.")

        # Throttle MFA code attempts per pending login to cap brute-force of the
        # ~6-digit code (Garmin also limits server-side; this is defense-in-depth).
        if not self._mfa_limiter.allow(f"mfa:{state}"):
            logger.warning("Rate-limited MFA attempts for state %s", _safe_log(state[:8]))
            return await self.get_mfa_page(
                state, "Too many attempts. Please wait a few minutes and try again."
            )

        # Pop pending MFA (single use)
        with self._mfa_lock:
            pending = self._pending_mfa.pop(state, None)

        if not pending or pending.is_expired():
            return HTMLResponse(
                "<h1>Session expired</h1><p>Please start the login process again.</p>",
                status_code=400,
            )

        try:
            from garth import sso as garth_sso

            loop = asyncio.get_running_loop()
            oauth1_token, oauth2_token = await loop.run_in_executor(
                None,
                partial(garth_sso.resume_login, pending.client_state, mfa_code),
            )
        except Exception as e:
            logger.warning("MFA verification failed: %s", e)
            # Put the state back so the user can retry
            with self._mfa_lock:
                self._pending_mfa[state] = pending
            return await self.get_mfa_page(state, "Invalid verification code. Please try again.")

        user_id = self._get_or_create_user(pending.garmin_email)

        if self.session_manager:
            await asyncio.to_thread(
                self.session_manager.create_session_from_garth_tokens,
                user_id,
                oauth1_token,
                oauth2_token,
            )

        return self._complete_auth_flow(state, user_id)
