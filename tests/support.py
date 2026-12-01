"""Shared test helper: sign in to a test server with the demo account."""

import http.cookiejar
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import auth  # noqa: E402


def sign_in(server):
    """Turn on demo login for a test server (default account, whatever the local environment says), sign in through
    the real login endpoint, and make every later urllib.request.urlopen call send that session cookie.

    Each server test class calls this in setUpClass, right after starting its server, so the installed cookie always
    belongs to the server under test."""
    server.auth = auth.Auth()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    body = json.dumps({"email": auth.DEFAULT_USERNAME, "password": auth.DEFAULT_PASSWORD}).encode("utf-8")
    req = urllib.request.Request(base + "/api/auth/login", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=10) as resp:
        if resp.status != 200:
            raise AssertionError(f"demo sign-in failed: HTTP {resp.status}")
    urllib.request.install_opener(opener)
