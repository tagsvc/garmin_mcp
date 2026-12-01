"""Findings from the security review of the remote sign-in code, each forced
deterministically: a race is made to happen at the step it would happen at."""
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

import garmin_mcp
from garmin_mcp.oauth_provider import GarminOAuthProvider
from garmin_mcp.session_manager import SessionManager
from tests.unit.oauth_helpers import pending_sign_in


def _provider(tmp_path, **kw):
    kw.setdefault("allowed_emails", {"ok@x.com"})
    return GarminOAuthProvider(db_path=str(tmp_path / "t.db"), server_url="https://example.com", **kw)


class _Racing:
    """A connection that lets a rival connection act just before a statement."""

    def __init__(self, conn, trigger, rival):
        self._conn, self._trigger, self._rival = conn, trigger, rival

    def execute(self, sql, *args):
        if self._trigger in sql and self._rival:
            rival, self._rival = self._rival, None
            rival()
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _codes(provider):
    conn = provider._get_conn()
    try:
        return conn.execute("SELECT code, user_id FROM auth_codes").fetchall()
    finally:
        conn.close()


def test_a_sign_in_claimed_by_a_concurrent_submit_mints_no_second_code(tmp_path, monkeypatch):
    p = _provider(tmp_path)
    pending_sign_in(p, "state-1")
    user_id = p._get_or_create_user("ok@x.com")

    def rival_claims_it():
        conn = sqlite3.connect(p.db_path)
        conn.execute("DELETE FROM auth_codes WHERE code = 'state-1'")
        conn.commit()
        conn.close()

    real = p._get_conn
    monkeypatch.setattr(p, "_get_conn",
                        lambda: _Racing(real(), "DELETE FROM auth_codes", rival_claims_it))
    response = p._complete_auth_flow("state-1", user_id)

    assert response.status_code == 400
    assert _codes(p) == []  # nothing minted for the lost race


def test_two_first_sign_ins_for_one_email_are_one_user(tmp_path, monkeypatch):
    p = _provider(tmp_path)
    rival_id = "rival-user"

    def rival_creates_it():
        conn = sqlite3.connect(p.db_path)
        conn.execute("INSERT INTO users (id, garmin_email) VALUES (?, 'ok@x.com')", (rival_id,))
        conn.commit()
        conn.close()

    real = p._get_conn
    monkeypatch.setattr(p, "_get_conn",
                        lambda: _Racing(real(), "INTO users", rival_creates_it))
    assert p._get_or_create_user("ok@x.com") == rival_id


class _JsonRequest:
    def __init__(self, body):
        self.headers = {"X-Import-Secret": "s3cr3t"}
        self._body = body

    async def json(self):
        return self._body


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [["ok@x.com", "token"], "text", 42])
async def test_an_import_body_that_is_not_an_object_is_refused(tmp_path, body):
    p = _provider(tmp_path, session_manager=SessionManager(str(tmp_path / "s")),
                  import_secret="s3cr3t")
    response = await p.handle_import_token(_JsonRequest(body))
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_the_sign_in_page_points_a_failing_sign_in_at_token_import(tmp_path):
    p = _provider(tmp_path)
    pending_sign_in(p, "s")
    page = (await p.get_login_page("s")).body.decode()
    assert "If sign-in keeps failing" in page
    assert "fails with a rate-limit error" not in page  # an error the page never shows


def test_a_runtime_login_is_not_overwritten_by_the_background_one():
    """login_to_garmin activates its client while the background login is
    storing its own: the activated client must win."""
    pending = garmin_mcp._PendingGarminClient(timeout=5)
    runtime, background = SimpleNamespace(name="runtime"), SimpleNamespace(name="background")
    real_lock = pending._lock

    class _Lock:
        def __enter__(self):
            real_lock.acquire()

        def __exit__(self, *exc):
            real_lock.release()
            if threading.current_thread().name == "garmin-login":
                pending._lock = real_lock
                pending.activate(runtime)  # lands right after the worker's check

    pending._lock = _Lock()
    pending.start(lambda: background)
    assert pending._ready.wait(5)
    time.sleep(0.05)
    assert pending._client is runtime
