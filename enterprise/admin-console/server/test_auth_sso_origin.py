"""
Tests for the SSO login origin check (VDP H1-4090944: open redirect via ?origin=).

Run with:
  cd enterprise/admin-console/server
  python test_auth_sso_origin.py
"""

import os
import sys
import types
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# auth_sso imports db (DynamoDB) and auth at import time; the origin logic only
# needs db.get_config, so stub both instead of touching AWS.
_CONFIG = {}
_db = types.ModuleType("db")
_db.get_config = lambda name: dict(_CONFIG.get(name) or {})
_auth = types.ModuleType("auth")
sys.modules["db"] = _db
sys.modules["auth"] = _auth

from starlette.requests import Request  # noqa: E402

from routers import auth_sso  # noqa: E402


def make_request(query="", headers=None, cookies=None, scheme="https", host="portal.example.com"):
    hdrs = {"host": host}
    hdrs.update(headers or {})
    if cookies:
        hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    scope = {
        "type": "http", "method": "GET", "path": "/api/v1/auth/sso/login", "scheme": scheme,
        "query_string": query.encode(), "server": ("testserver", 443),
        "headers": [(k.lower().encode(), v.encode()) for k, v in hdrs.items()],
    }
    return Request(scope)


def q(origin):
    return "origin=" + urllib.parse.quote(origin, safe="")


class OriginTests(unittest.TestCase):
    def setUp(self):
        _CONFIG.clear()

    def test_foreign_origin_param_is_ignored(self):
        for evil in ["https://evil.example", "https://evil.example/", "https://portal.example.com.evil.example",
                     "https://evil.example/portal.example.com", "https://portal.example.com@evil.example",
                     "https://evil.example\\@portal.example.com", "//evil.example", "javascript:alert(1)",
                     "https://portal.example.com/path", "https://portal.example.com?x=1",
                     "https://portal.example.com#x", "https://user:pw@portal.example.com",
                     "https://portal.example.com:8443", "http://portal.example.com"]:
            req = make_request(q(evil))
            self.assertEqual(auth_sso._origin(req), "https://portal.example.com", evil)

    def test_same_site_origin_param_is_kept(self):
        req = make_request(q("https://portal.example.com/"))
        self.assertEqual(auth_sso._origin(req), "https://portal.example.com")
        req = make_request(q("HTTPS://Portal.Example.com"))
        self.assertEqual(auth_sso._origin(req), "https://portal.example.com")

    def test_portal_url_and_forwarded_host_are_trusted(self):
        _CONFIG["sso"] = {"portalUrl": "https://portal.corp.example/"}
        req = make_request(q("https://portal.corp.example"), host="internal-alb.local")
        self.assertEqual(auth_sso._origin(req), "https://portal.corp.example")
        req = make_request(q("https://evil.example"), host="internal-alb.local")
        self.assertEqual(auth_sso._origin(req), "https://portal.corp.example")
        _CONFIG.clear()
        req = make_request(q("https://pub.example"), host="internal-alb.local",
                           headers={"x-forwarded-host": "pub.example", "x-forwarded-proto": "https"})
        self.assertEqual(auth_sso._origin(req), "https://pub.example")

    def test_localhost_dev_origin_still_works(self):
        req = make_request(q("http://localhost:3000"), host="localhost:8000", scheme="http")
        self.assertEqual(auth_sso._origin(req), "http://localhost:3000")
        req = make_request(q("http://localhost.evil.example"), host="localhost:8000", scheme="http")
        self.assertEqual(auth_sso._origin(req), "http://localhost:8000")

    def test_localhost_origin_is_ignored_on_a_public_host(self):
        req = make_request(q("http://localhost:8099"))
        self.assertEqual(auth_sso._origin(req), "https://portal.example.com")
        req = make_request(cookies={auth_sso._COOKIE_ORIGIN: "http://localhost:8099"})
        self.assertEqual(auth_sso._cookie_origin(req), "")

    def test_load_balancer_forwarded_proto_keeps_https(self):
        # ALB: Host is the public name, TLS ends at the balancer, the app sees plain http
        req = make_request(q("https://pub.example"), host="pub.example", scheme="http",
                           headers={"x-forwarded-proto": "https"})
        self.assertEqual(auth_sso._origin(req), "https://pub.example")
        req = make_request(host="pub.example", scheme="http", headers={"x-forwarded-proto": "https"})
        self.assertEqual(auth_sso._origin(req), "https://pub.example")
        req = make_request(q("https://evil.example"), host="pub.example", scheme="http",
                           headers={"x-forwarded-proto": "https"})
        self.assertEqual(auth_sso._origin(req), "https://pub.example")

    def test_portal_origin_setting_value(self):
        self.assertEqual(auth_sso.portal_origin(" https://Portal.Example.com/ "), "https://portal.example.com")
        self.assertEqual(auth_sso.portal_origin("http://localhost:3000"), "http://localhost:3000")
        for bad in ["http://portal.example.com", "https://portal.example.com/path", "portal.example.com",
                    "https://user@portal.example.com", "javascript:alert(1)", ""]:
            self.assertEqual(auth_sso.portal_origin(bad), "", bad)

    def test_no_origin_param_falls_back_to_server_values(self):
        self.assertEqual(auth_sso._origin(make_request()), "https://portal.example.com")

    def test_tampered_cookie_origin_is_not_used(self):
        req = make_request(cookies={auth_sso._COOKIE_ORIGIN: "https://evil.example"})
        self.assertEqual(auth_sso._cookie_origin(req), "")
        resp = auth_sso._redirect_with_error(req, "sso_disabled")
        self.assertTrue(resp.headers["location"].startswith("https://portal.example.com/login?"))
        good = make_request(cookies={auth_sso._COOKIE_ORIGIN: "https://portal.example.com"})
        self.assertEqual(auth_sso._cookie_origin(good), "https://portal.example.com")

    def test_login_with_sso_disabled_does_not_redirect_off_site(self):
        _CONFIG["sso"] = {"enabled": False}
        resp = auth_sso.sso_login(make_request(q("https://evil.example")))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["location"].startswith("https://portal.example.com/login?error=sso_disabled"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
