"""Demo login: credentials, session cookie, protected routes, logout, static assets and the AUTH_ENABLED switch.

Requests go through http.client so redirects and cookies are seen exactly as the browser would receive them."""

import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlencode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai  # noqa: E402
import auth  # noqa: E402
import engine  # noqa: E402
import server  # noqa: E402

USER, PASSWORD = auth.DEFAULT_USERNAME, auth.DEFAULT_PASSWORD


def offline_client(url, headers, body, timeout):  # never reaches Groq
    raise OSError("AI disabled in auth tests")


class AuthServerTestCase(unittest.TestCase):
    AUTH = None  # set per class

    @classmethod
    def setUpClass(cls):
        cls.cache_dir = tempfile.mkdtemp(prefix="ag101-ai-cache-")
        cls.server = server.make_server(port=0, quiet=True, auth_settings=cls.AUTH or auth.Auth(),
                                        ai_service=ai.AIService(client=offline_client, model="test-model",
                                                                cache_dir=cls.cache_dir))
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        engine.reset()
        shutil.rmtree(cls.cache_dir, ignore_errors=True)

    def call(self, method, path, body=None, cookie=None, form=False):
        """(status, headers, body bytes). Never follows redirects."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {}
        data = None
        if body is not None:
            data = (urlencode(body) if form else json.dumps(body)).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        if cookie:
            headers["Cookie"] = cookie
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.headers, resp.read()
        finally:
            conn.close()

    def login(self, email=USER, password=PASSWORD, **extra):
        return self.call("POST", "/api/auth/login", dict(email=email, password=password, **extra))

    def session_cookie(self):
        status, headers, _ = self.login()
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";")[0]


class TestLogin(AuthServerTestCase):
    def test_successful_login_sets_session_cookie(self):
        status, headers, body = self.login()
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["redirect"], "/")
        self.assertTrue(payload["signed_in"])
        cookie = headers["Set-Cookie"]
        self.assertTrue(cookie.startswith(auth.COOKIE_NAME + "="))
        for attr in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age=1800"):
            self.assertIn(attr, cookie)
        status, _, _ = self.call("GET", "/api/scenarios", cookie=cookie.split(";")[0])
        self.assertEqual(status, 200)

    def test_email_is_not_case_sensitive(self):
        self.assertEqual(self.login(email="  Money2020@Demo.com ")[0], 200)

    def test_wrong_password(self):
        status, headers, body = self.login(password="demo@money2021")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body)["error"], "Invalid email or password")
        self.assertIsNone(headers["Set-Cookie"])

    def test_wrong_username(self):
        status, headers, body = self.login(email="someone@demo.com")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body)["error"], "Invalid email or password")  # same text: no hint which was wrong
        self.assertIsNone(headers["Set-Cookie"])

    def test_missing_fields(self):
        self.assertEqual(self.call("POST", "/api/auth/login", {})[0], 401)
        self.assertEqual(self.call("POST", "/api/auth/login", {"email": USER, "password": 123})[0], 401)

    def test_redirects_to_requested_page_only_within_the_site(self):
        for asked, expected in (("/simulator", "/simulator"), ("/#case/CASE-S2-01", "/#case/CASE-S2-01"),
                                ("//elsewhere.example/", "/"), ("https://elsewhere.example/", "/"),
                                ("/\\elsewhere.example", "/"), ("/login", "/"), ("/logout", "/")):
            with self.subTest(asked=asked):
                self.assertEqual(json.loads(self.login(next=asked)[2])["redirect"], expected)

    def test_form_post_fallback(self):
        status, headers, _ = self.call("POST", "/api/auth/login", {"email": USER, "password": PASSWORD,
                                                                   "next": "/simulator"}, form=True)
        self.assertEqual((status, headers["Location"]), (303, "/simulator"))
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        status, headers, _ = self.call("POST", "/api/auth/login", {"email": USER, "password": "nope",
                                                                   "next": "/simulator"}, form=True)
        self.assertEqual((status, headers["Location"]), (303, "/login?next=/simulator&error=1"))
        self.assertIsNone(headers["Set-Cookie"])

    def test_password_never_logged(self):
        self.server.quiet = False
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                self.login()
                self.login(password="a-wrong-guess")
                self.call("POST", "/api/auth/login", {"email": USER, "password": PASSWORD}, form=True)
        finally:
            self.server.quiet = True
        self.assertIn("/api/auth/login", err.getvalue())  # the request was logged ...
        for secret in (PASSWORD, "a-wrong-guess"):     # ... but no password was
            self.assertNotIn(secret, err.getvalue())
        self.assertNotIn(PASSWORD, repr(self.server.auth))


class TestProtectedRoutes(AuthServerTestCase):
    def test_ui_routes_redirect_to_login_when_signed_out(self):
        for path, location in (("/", "/login"), ("/index.html", "/login?next=/index.html"),
                               ("/simulator", "/login?next=/simulator"),
                               ("/simulator?x=1", "/login?next=/simulator%3Fx%3D1")):
            with self.subTest(path=path):
                status, headers, _ = self.call("GET", path)
                self.assertEqual((status, headers["Location"]), (302, location))

    def test_api_routes_return_401_json_when_signed_out(self):
        for method, path in (("GET", "/api/scenarios"), ("GET", "/api/cases"), ("GET", "/api/overview"),
                             ("POST", "/api/reset"), ("GET", "/api/live/state"), ("GET", "/api/live/events"),
                             ("GET", "/api/replay/stream?scenario=S2"), ("POST", "/api/live/payments")):
            with self.subTest(path=path):
                status, headers, body = self.call(method, path, {} if method == "POST" else None)
                self.assertEqual(status, 401)
                self.assertTrue(headers["Content-Type"].startswith("application/json"))
                self.assertEqual(json.loads(body)["error"], "Sign in required")

    def test_signed_in_pages_load(self):
        cookie = self.session_cookie()
        for path in ("/", "/simulator"):
            with self.subTest(path=path):
                status, headers, _ = self.call("GET", path, cookie=cookie)
                self.assertEqual(status, 200)
                self.assertTrue(headers["Content-Type"].startswith("text/html"))

    def test_bad_cookies_are_refused(self):
        good = self.session_cookie()
        name, value = good.split("=", 1)
        body, sig = value.split(".")
        forged = auth.Auth(secret="another-server").issue()  # right shape, signed with a different key
        for cookie in (f"{name}={body}.{sig[:-2]}xx", f"{name}={forged}", f"{name}=garbage", f"{name}=",
                       "other=1", 'bad"cookie'):
            with self.subTest(cookie=cookie):
                self.assertEqual(self.call("GET", "/api/scenarios", cookie=cookie)[0], 401)

    def test_static_assets_and_login_page_load_without_login(self):
        for path, ctype in (("/styles/theme.css", "text/css"), ("/styles/components.css", "text/css"),
                            ("/styles/theme.js", "text/javascript"), ("/login", "text/html")):
            with self.subTest(path=path):
                status, headers, body = self.call("GET", path)
                self.assertEqual(status, 200)
                self.assertTrue(headers["Content-Type"].split(";")[0] in (ctype, "application/javascript"))
                self.assertTrue(body)
        with open(os.path.join(ROOT, "ui", "login.html"), "rb") as f:
            self.assertEqual(self.call("GET", "/login")[2], f.read())

    def test_static_route_does_not_expose_other_files(self):
        for path in ("/styles/../index.html", "/styles/..\\index.html", "/styles/../simulator.html"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[0], 302)  # escapes ui/styles, so it still needs a session
        self.assertEqual(self.call("GET", "/styles/missing.css")[0], 404)

    def test_login_page_when_already_signed_in(self):
        cookie = self.session_cookie()
        status, headers, _ = self.call("GET", "/login?next=/simulator", cookie=cookie)
        self.assertEqual((status, headers["Location"]), (302, "/simulator"))

    def test_activity_renews_the_session(self):
        cookie = self.session_cookie()
        for path in ("/api/scenarios", "/"):
            with self.subTest(path=path):
                status, headers, _ = self.call("GET", path, cookie=cookie)
                self.assertEqual(status, 200)
                renewed = headers["Set-Cookie"]
                self.assertTrue(renewed.startswith(auth.COOKIE_NAME + "="))
                self.assertIn("Max-Age=1800", renewed)
                self.assertEqual(self.server.auth.verify(renewed.split(";")[0].split("=", 1)[1]), USER)
        self.assertIsNone(self.call("GET", "/api/scenarios")[1]["Set-Cookie"])  # nothing renewed when signed out

    def test_session_endpoint(self):
        self.assertEqual(json.loads(self.call("GET", "/api/auth/session")[2])["signed_in"], False)
        cookie = self.session_cookie()
        payload = json.loads(self.call("GET", "/api/auth/session", cookie=cookie)[2])
        self.assertEqual((payload["signed_in"], payload["auth_enabled"]), (True, True))


class TestLogout(AuthServerTestCase):
    def test_logout_link_clears_the_session(self):
        cookie = self.session_cookie()
        status, headers, _ = self.call("GET", "/logout", cookie=cookie)
        self.assertEqual((status, headers["Location"]), (302, "/login"))
        cleared = headers["Set-Cookie"]
        self.assertTrue(cleared.startswith(auth.COOKIE_NAME + "=;"))
        self.assertIn("Max-Age=0", cleared)
        # The browser now sends the cleared (empty) cookie, which is signed out.
        self.assertEqual(self.call("GET", "/api/scenarios", cookie=cleared.split(";")[0])[0], 401)
        self.assertEqual(self.call("GET", "/", cookie=cleared.split(";")[0])[0], 302)

    def test_logout_endpoint(self):
        status, headers, body = self.call("POST", "/api/auth/logout", {}, cookie=self.session_cookie())
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["signed_in"])
        self.assertIn("Max-Age=0", headers["Set-Cookie"])


class TestSessionToken(unittest.TestCase):
    def test_expires_after_thirty_minutes(self):
        now = [1_000_000.0]
        settings = auth.Auth(secret="s", clock=lambda: now[0])
        token = settings.issue()
        self.assertEqual(settings.verify(token), USER)
        now[0] += auth.SESSION_TTL_S - 1
        self.assertEqual(settings.verify(token), USER)
        now[0] += 1
        self.assertIsNone(settings.verify(token))

    def test_secret(self):
        token = auth.Auth(secret="one").issue()
        self.assertEqual(auth.Auth(secret="one").verify(token), USER)  # a configured secret survives a restart
        self.assertIsNone(auth.Auth(secret="two").verify(token))
        self.assertIsNone(auth.Auth().verify(auth.Auth().issue()))     # random secret per start when unset

    def test_token_for_old_username_is_refused(self):
        token = auth.Auth(secret="s", username="old@demo.com").issue()
        self.assertIsNone(auth.Auth(secret="s").verify(token))


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        settings = auth.Auth.from_env({})
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.username, "money2020@demo.com")
        self.assertTrue(settings.check("money2020@demo.com", "demo@money2020"))

    def test_env_overrides(self):
        settings = auth.Auth.from_env({"DEMO_USERNAME": "booth@demo.com", "DEMO_PASSWORD": "pw-2", "SESSION_SECRET": "k"})
        self.assertTrue(settings.check("booth@demo.com", "pw-2"))
        self.assertFalse(settings.check(USER, PASSWORD))
        self.assertEqual(auth.Auth(secret="k", username="booth@demo.com").verify(settings.issue()), "booth@demo.com")

    def test_session_timeout_setting(self):
        for value, seconds in (("15", 900), ("", 1800), ("abc", 1800), ("0", 1800), ("-5", 1800)):
            with self.subTest(value=value):
                self.assertEqual(auth.Auth.from_env({"SESSION_TIMEOUT_MINUTES": value}).ttl_s, seconds)
        self.assertEqual(auth.Auth.from_env({}).ttl_s, 1800)

    def test_auth_enabled_switch(self):
        for value, enabled in (("false", False), ("0", False), ("No", False), (" off ", False), ("true", True),
                               ("1", True), ("", True)):
            with self.subTest(value=value):
                self.assertEqual(auth.Auth.from_env({"AUTH_ENABLED": value}).enabled, enabled)


class TestAuthDisabled(AuthServerTestCase):
    AUTH = auth.Auth(enabled=False)

    def test_everything_open_and_login_page_skipped(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/simulator")[0], 200)
        self.assertEqual(self.call("GET", "/api/scenarios")[0], 200)
        status, headers, _ = self.call("GET", "/login")
        self.assertEqual((status, headers["Location"]), (302, "/"))
        self.assertFalse(json.loads(self.call("GET", "/api/auth/session")[2])["auth_enabled"])


if __name__ == "__main__":
    unittest.main()
