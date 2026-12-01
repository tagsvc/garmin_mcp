"""A browser completes the remote sign-in and returns to the OAuth client.

The sign-in and token-import forms end in a 302 to the client's redirect URI,
and browsers apply CSP form-action to that redirect. A policy that lists only
the server itself lets the form submit and then stops the browser at the last
hop, so claude.ai never receives its code; a header test cannot show this, a
browser can. See signin_browser_driver.py for the flow.

Skipped where Chromium cannot start, except in CI (where `CI` is set), which
installs it and must run this test. PLAYWRIGHT_CHROMIUM_EXECUTABLE points it at
a Chromium build of the machine's own.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

DRIVER = pathlib.Path(__file__).with_name("signin_browser_driver.py")


def _playwright_cache():
    """Where Playwright installs browsers when PLAYWRIGHT_BROWSERS_PATH is unset."""
    if sys.platform == "darwin":
        return pathlib.Path.home() / "Library" / "Caches" / "ms-playwright"
    if sys.platform == "win32":
        return pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    return pathlib.Path.home() / ".cache" / "ms-playwright"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("signin-browser")
    # HOME moves to tmp so the server cannot reach real Garmin tokens; the
    # browser Playwright installed stays where it is.
    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(_playwright_cache())
    env = {
        **os.environ,
        "PLAYWRIGHT_BROWSERS_PATH": browsers,
        "GARMIN_ALLOWED_EMAILS": "browser@example.invalid",
        "GARMIN_IMPORT_SECRET": "browser-test-import-secret",
        "DB_PATH": str(tmp / "db.sqlite"),
        "SESSION_STORAGE_PATH": str(tmp / "sessions"),
        "HOME": str(tmp),
    }
    env.pop("GARMIN_ALLOWED_REDIRECT_HOSTS", None)
    env.pop("GARMIN_MCP_PORT", None)
    proc = subprocess.run([sys.executable, str(DRIVER)], env=env, capture_output=True,
                          text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    if "skip" in result:
        if os.environ.get("CI"):
            pytest.fail(f"CI must run the browser sign-in test: {result['skip']}")
        pytest.skip(result["skip"])
    return result


@pytest.mark.parametrize("client", ["claude_ai", "loopback"])
def test_the_browser_returns_to_the_client_with_a_usable_code(run, client):
    outcome = run[client]
    assert outcome["received_code"], (run["browser_version"], outcome)
    assert outcome["state_matches"]
    assert outcome["token_status"] == 200 and outcome["got_access_token"]


@pytest.mark.parametrize("client", ["claude_ai", "loopback"])
def test_a_policy_naming_only_the_server_stops_the_browser(run, client):
    """The control: this browser enforces form-action on the redirect, so the
    test above passes because of the listed hosts, not by default."""
    outcome = run[client + "_self_only_policy"]
    assert not outcome["received_code"]
    assert outcome["blocked_by_form_action"]
