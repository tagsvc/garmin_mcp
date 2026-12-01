"""
Unit tests for SessionManager token persistence.

Regression coverage for the garth -> garminconnect token-format bridge: the
login flow yields garth OAuth2 tokens, but garminconnect (used to restore
sessions and make API calls) persists/loads a single ``garmin_tokens.json`` with
a DI bearer token. Writing garth's two-file format here would make every
restore fail with a generic "session expired" error.

These tests verify the on-disk format only (no network / no live Garmin login).
"""

import os
from types import SimpleNamespace

import pytest

from garminconnect.client import Client
from garmin_mcp.session_manager import SessionManager

pytestmark = pytest.mark.unit


def _fake_oauth2(access="fake-di-token", refresh="fake-di-refresh"):
    # Mimics the attributes SessionManager reads off a garth OAuth2Token.
    return SimpleNamespace(access_token=access, refresh_token=refresh)


def test_persists_in_garminconnect_native_format(tmp_path):
    sm = SessionManager(str(tmp_path))
    sm.create_session_from_garth_tokens("user-1", oauth1_token=None, oauth2_token=_fake_oauth2())

    token_dir = os.path.join(str(tmp_path), "user-1")
    files = os.listdir(token_dir)

    # garminconnect restores from garmin_tokens.json, NOT the
    # garth oauth1_token.json / oauth2_token.json pair.
    assert files == ["garmin_tokens.json"]
    assert "oauth1_token.json" not in files
    assert "oauth2_token.json" not in files


def test_persisted_tokens_load_into_garminconnect_client(tmp_path):
    sm = SessionManager(str(tmp_path))
    sm.create_session_from_garth_tokens(
        "user-1", oauth1_token=None, oauth2_token=_fake_oauth2(access="di-bearer-xyz")
    )
    token_dir = os.path.join(str(tmp_path), "user-1")

    # A fresh garminconnect client must be able to load what we wrote and end up
    # authenticated (di_token present). This is exactly the load step that runs
    # inside get_client() -> Garmin().login(token_dir) before the live API call.
    client = Client()
    client.load(token_dir)
    assert client.di_token == "di-bearer-xyz"
    assert client.is_authenticated is True


# ─── one user's session work never blocks another's ──────────────────────

import json
import threading

from garmin_mcp import session_manager as session_module
from garmin_mcp.session_manager import _CachedClient

_BLOB = json.dumps({"di_token": "di-new", "di_refresh_token": "r-new", "di_client_id": "c"})


class _BlockingGarmin:
    """Stands in for garminconnect.Garmin: a login from a directory named
    "slow" waits until released, any other returns at once."""

    release = threading.Event()

    def __init__(self):
        self.client = SimpleNamespace(_tokenstore_path=None)

    def login(self, token_dir):
        if os.path.basename(token_dir) == "slow":
            assert self.release.wait(5), "the slow restore was never released"
        self.client._tokenstore_path = token_dir


def test_a_slow_restore_does_not_block_another_users_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "Garmin", _BlockingGarmin)
    _BlockingGarmin.release.clear()
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "slow")
    os.makedirs(tmp_path / "fast")

    slow = threading.Thread(target=sm.get_client, args=("slow",))
    slow.start()
    try:
        fast_result = []
        fast = threading.Thread(target=lambda: fast_result.append(sm.get_client("fast")))
        fast.start()
        fast.join(timeout=2)
        assert not fast.is_alive(), "user 'fast' waited on user 'slow''s restore"
        assert fast_result and fast_result[0] is not None
    finally:
        _BlockingGarmin.release.set()
        slow.join(timeout=5)


def test_a_replaced_session_stops_the_old_clients_token_writes(tmp_path):
    """garminconnect saves a token refresh to the directory the client loaded
    from; a client still in use after an import must not write the replaced
    tokens back over the imported ones."""
    sm = SessionManager(str(tmp_path))
    old = SimpleNamespace(client=SimpleNamespace(_tokenstore_path=str(tmp_path / "u")))
    sm._cache["u"] = _CachedClient(old, sm.CACHE_TTL)

    sm.create_session_from_token_blob("u", _BLOB)

    assert old.client._tokenstore_path is None
    assert "u" not in sm._cache
    with open(tmp_path / "u" / "garmin_tokens.json") as f:
        assert json.load(f)["di_token"] == "di-new"


def test_removing_a_session_stops_the_old_clients_token_writes(tmp_path):
    sm = SessionManager(str(tmp_path))
    sm.create_session_from_token_blob("u", _BLOB)
    old = SimpleNamespace(client=SimpleNamespace(_tokenstore_path=str(tmp_path / "u")))
    sm._cache["u"] = _CachedClient(old, sm.CACHE_TTL)

    assert sm.remove_session("u") is True

    assert old.client._tokenstore_path is None
    assert not os.path.exists(tmp_path / "u")


def test_garminconnect_saves_refreshes_to_the_loaded_directory(tmp_path):
    """_stop_token_writes relies on this attribute; a garminconnect version
    without it would let a retired client write tokens back."""
    sm = SessionManager(str(tmp_path))
    sm.create_session_from_token_blob("u", _BLOB)

    client = Client()
    client.load(str(tmp_path / "u"))

    assert client._tokenstore_path


# ─── a failed restore says why, and Garmin is not asked again at once ─────

import requests
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from garmin_mcp import client_resolver
from garmin_mcp.session_manager import SessionUnavailable


def _failing_garmin(error, logins):
    class _Garmin:
        def __init__(self):
            self.client = SimpleNamespace(_tokenstore_path=None)

        def login(self, token_dir):
            logins.append(token_dir)
            if error is not None:
                raise error

    return _Garmin


def _rate_limit_inside_auth_error():
    try:
        raise GarminConnectTooManyRequestsError("429")
    except GarminConnectTooManyRequestsError as inner:
        try:
            raise GarminConnectAuthenticationError("Failed to retrieve social profile") from inner
        except GarminConnectAuthenticationError as outer:
            return outer


@pytest.mark.parametrize("error, says", [
    (GarminConnectTooManyRequestsError("Failed to retrieve social profile: rate limited (HTTP 429)"),
     r"limiting requests from this server \(HTTP 429\)"),
    (_rate_limit_inside_auth_error(), r"limiting requests from this server \(HTTP 429\)"),
    (GarminConnectConnectionError("Failed to retrieve social profile: HTTP 503"), "did not answer"),
    (requests.exceptions.ConnectionError("reset"), "did not answer"),
    (GarminConnectAuthenticationError("token rejected (HTTP 401)"), "Please re-authenticate"),
    (ValueError("something else"), "could not be loaded"),
])
def test_a_failed_restore_names_its_cause(tmp_path, monkeypatch, error, says):
    logins = []
    monkeypatch.setattr(session_module, "Garmin", _failing_garmin(error, logins))
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "u")
    with pytest.raises(SessionUnavailable, match=says):
        sm.get_client("u")


def test_transient_failures_do_not_tell_the_user_to_sign_in_again(tmp_path, monkeypatch):
    for error in (GarminConnectTooManyRequestsError("429"), GarminConnectConnectionError("503")):
        monkeypatch.setattr(session_module, "Garmin", _failing_garmin(error, []))
        sm = SessionManager(str(tmp_path / type(error).__name__))
        os.makedirs(tmp_path / type(error).__name__ / "u")
        with pytest.raises(SessionUnavailable) as raised:
            sm.get_client("u")
        assert "re-authenticate" not in str(raised.value)
        assert "session is kept" in str(raised.value)


def test_a_failed_restore_is_not_retried_until_its_backoff_ends(tmp_path, monkeypatch):
    logins = []
    monkeypatch.setattr(session_module, "Garmin",
                        _failing_garmin(GarminConnectTooManyRequestsError("429"), logins))
    clock = [1000.0]
    monkeypatch.setattr(session_module.time, "monotonic", lambda: clock[0])
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "u")

    for _ in range(5):
        with pytest.raises(SessionUnavailable, match="HTTP 429"):
            sm.get_client("u")
    assert len(logins) == 1  # four calls answered without asking Garmin

    clock[0] += session_module._RESTORE_BACKOFF_SECONDS["rate_limited"]
    monkeypatch.setattr(session_module, "Garmin", _failing_garmin(None, logins))
    assert sm.get_client("u") is not None
    assert len(logins) == 2


def test_saving_a_new_session_ends_the_backoff(tmp_path, monkeypatch):
    logins = []
    monkeypatch.setattr(session_module, "Garmin",
                        _failing_garmin(GarminConnectAuthenticationError("401"), logins))
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "u")
    with pytest.raises(SessionUnavailable):
        sm.get_client("u")

    monkeypatch.setattr(session_module, "Garmin", _failing_garmin(None, logins))
    sm._write_session("u", SimpleNamespace(dump=lambda d: None))
    assert sm.get_client("u") is not None  # restored at once, not after 60 s
    assert len(logins) == 2


def test_backoff_is_per_user(tmp_path, monkeypatch):
    logins = []
    monkeypatch.setattr(session_module, "Garmin",
                        _failing_garmin(GarminConnectTooManyRequestsError("429"), logins))
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "a")
    os.makedirs(tmp_path / "b")
    with pytest.raises(SessionUnavailable):
        sm.get_client("a")
    monkeypatch.setattr(session_module, "Garmin", _failing_garmin(None, logins))
    assert sm.get_client("b") is not None


def test_the_resolver_passes_the_reason_through(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "Garmin",
                        _failing_garmin(GarminConnectConnectionError("503"), []))
    sm = SessionManager(str(tmp_path))
    os.makedirs(tmp_path / "u")
    sm.set_token_user_mapping("tok", "u")
    monkeypatch.setattr(client_resolver, "_session_manager", sm)
    import mcp.server.auth.middleware.auth_context as auth_context
    monkeypatch.setattr(auth_context, "get_access_token",
                        lambda: SimpleNamespace(token="tok"))
    with pytest.raises(SessionUnavailable, match="did not answer"):
        client_resolver.get_client()

    sm.set_token_user_mapping("tok2", "nobody")
    monkeypatch.setattr(auth_context, "get_access_token",
                        lambda: SimpleNamespace(token="tok2"))
    with pytest.raises(RuntimeError, match="No Garmin session is saved"):
        client_resolver.get_client()
