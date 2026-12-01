"""The deployment settings FORK.md and OPERATIONS.md rely on, which Railway
reads from these files and nothing else checks."""
import io
import json
import logging
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("env, port", [
    ({"PORT": "4321"}, 4321),
    ({"PORT": "4321", "GARMIN_MCP_PORT": "9000"}, 9000),
    ({}, 8000),
])
def test_the_port_railway_injects_is_used_unless_overridden(monkeypatch, env, port):
    from garmin_mcp.config import RemoteConfig
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("GARMIN_MCP_PORT", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert RemoteConfig().port == port


def test_the_remote_image_declares_no_volume():
    """Railway's builder rejects the VOLUME instruction; /data is a Railway volume."""
    text = (ROOT / "Dockerfile.remote").read_text()
    assert not re.search(r"^\s*VOLUME\b", text, re.MULTILINE | re.IGNORECASE)


def test_railway_builds_the_remote_image():
    """Without the pin Railway picks the bare Dockerfile, the stdio server."""
    config = json.loads((ROOT / "railway.json").read_text())
    assert config["build"]["builder"] == "DOCKERFILE"
    assert config["build"]["dockerfilePath"] == "Dockerfile.remote"


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "Dockerfile.remote"])
def test_images_take_uv_by_version_and_digest(dockerfile):
    uv = [line for line in (ROOT / dockerfile).read_text().splitlines()
          if "astral-sh/uv" in line and line.startswith("COPY")]
    assert uv and all(re.search(r"astral-sh/uv:\d+\.\d+\.\d+@sha256:[0-9a-f]{64} ", line) for line in uv)


def test_the_entrypoint_drops_root_and_checks_the_sessions_directory():
    text = (ROOT / "scripts" / "docker-entrypoint.sh").read_text()
    assert 'exec gosu appuser "$@"' in text
    assert "stat -c '%u' /data/garmin_sessions" in text


def test_a_full_connection_pool_is_not_logged_as_a_problem(monkeypatch):
    from garmin_mcp import remote
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        remote._configure_logging(logging.INFO)
        pool = logging.getLogger("urllib3.connectionpool")
        pool.warning("Connection pool is full, discarding connection: %s. Connection pool size: %s",
                     "connectapi.garmin.com", 20)
        pool.warning("Retrying (Retry(total=2)) after connection broken")
    finally:
        root.handlers[:], level = saved
        root.setLevel(level)
        logging.getLogger("urllib3.connectionpool").removeFilter(remote._pool_full_filter)
    assert "Connection pool is full" not in stderr.getvalue()
    assert "Retrying" in stderr.getvalue()


def test_the_database_and_sessions_live_on_the_volume(monkeypatch):
    from garmin_mcp.config import RemoteConfig
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("SESSION_STORAGE_PATH", raising=False)
    config = RemoteConfig()
    assert config.db_path == "/data/garmin_mcp.db"
    assert config.session_storage_path == "/data/garmin_sessions"
