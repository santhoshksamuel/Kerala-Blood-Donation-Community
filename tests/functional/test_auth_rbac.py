"""Authentication and authorisation tests (task 16.2, rewritten for Change 001 in C.7).

Covers donor PIN sign-in (generic errors, lockout, per-IP limits, timing),
administrator password sign-in and ``scripts/set_admin_password.py``,
refresh and logout, access token checks at the authorizer (expired,
tampered, wrong algorithm, key, issuer, audience or claims), requests
without a token, and role-based access for donors, administrators and the
super administrator, including role and status changes taking effect at once.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import base64
import io
import json
import sys
import time
from pathlib import Path
from unittest import mock

from helpers import ADMIN_PASSWORD, DEFAULT_PIN, WorldTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

DONOR = "9876500101"
OTHER = "9876500102"
ADMIN = "9876500201"
ADMIN_SECRET = "kbdc/dev/admin-credentials"


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()


def _claims(token: str) -> dict:
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def _fill(path: str) -> str:
    """A concrete path for a template path ({id} -> x)."""
    return "/".join("x" if p.startswith("{") else p for p in path.split("/"))


class AuthTestCase(WorldTestCase):
    def assertAccepted(self, r, msg=None):
        """The caller got past authentication and role checks."""
        self.assertNotIn(r.status, (401, 403), msg or r.body)

    def sign(self, **claims) -> str:
        """A correctly signed user access token with the given claims."""
        from services import auth_service
        from utils import jwt
        return jwt.issue(auth_service.signing_keys(), issuer=claims.pop("iss", auth_service.issuer()),
                         audience=claims.pop("aud", "kbdc-api"), token_type=claims.pop("typ", "access"),
                         ttl_seconds=claims.pop("ttl", 900), claims=claims, now=self.clock.epoch)

    def pin_login(self, mobile=DONOR, pin=DEFAULT_PIN, ip=None):
        return self.api.post("/auth/pin", {"mobile": mobile, "pin": pin}, source_ip=ip or self.next_ip())

    def admin_login(self, username="admin", password=ADMIN_PASSWORD, ip=None):
        return self.api.post("/auth/admin", {"username": username, "password": password}, source_ip=ip or self.next_ip())

    def accounts(self) -> list:
        """Account items in the users table (without the MOBILE# guard items)."""
        return [u for u in self.db.items("users") if not u["user_id"].startswith("MOBILE#")]

    def donor_version(self, donor_id: str) -> int:
        return next(int(d["version"]) for d in self.db.items("donors") if d["donor_id"] == donor_id)

    def everything(self) -> str:
        """All stored data, secrets and logs, for "never stored" checks."""
        return (json.dumps([self.db.items(t) for t in ("users", "donors", "security", "audit")], default=str)
                + json.dumps(self.secrets.values) + self.logs())

    def start_of_window(self):
        """Move the clock to the start of a 15-minute lockout window."""
        self.clock.set(self.clock.now.replace(minute=0, second=10))


# ---------------------------------------------------------------------------
# Donor PIN sign-in (Req 3 Change 001 criteria 1-3, 7)
# ---------------------------------------------------------------------------

class PinSignInTests(AuthTestCase):
    def test_pin_sign_in_returns_donor_tokens(self):
        reg = self.register_donor(DONOR)
        r = self.pin_login()
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual((r.body["role"], r.body["expires_in"], r.body["has_donor_profile"]), ("donor", 900, True))
        self.assertEqual(self.user_id(r.body["access_token"]), self.user_id(reg["tokens"]["access_token"]))
        self.assertEqual(self.api.get("/donors/me", token=r.body["access_token"]).status, 200)
        self.assertEqual(self.audit("LOGIN_SUCCEEDED")[0]["details"], {"method": "pin"})
        self.assertEqual(len(self.accounts()), 1)

    def test_mobile_number_formats(self):
        self.register_donor(DONOR)
        for mobile in ("+919876500101", "09876500101", "98765 00101", "919876500101"):
            self.assertEqual(self.pin_login(mobile=mobile).status, 200, mobile)
        self.assertIn("mobile", self.pin_login(mobile="12345").field_errors)

    def test_wrong_pin_and_unknown_number_look_the_same(self):
        self.register_donor(DONOR)
        wrong = self.pin_login(pin="9999")
        unknown = self.pin_login(mobile="9876500999")
        self.assertEqual((wrong.status, wrong.body["error"]), (unknown.status, unknown.body["error"]))
        self.assertEqual((wrong.status, wrong.body["error"]["message"]), (401, "Mobile number or PIN is incorrect."))
        self.assertEqual(len(self.audit("PIN_LOGIN_FAILED")), 2)
        self.assertNotIn("9999", self.everything())

    def test_missing_or_bad_input(self):
        self.register_donor(DONOR)
        self.assertEqual(self.api.post("/auth/pin", {"mobile": DONOR}).status, 400)
        self.assertEqual(self.api.post("/auth/pin", {"mobile": DONOR, "pin": ""}).status, 400)
        self.assertEqual(self.api.post("/auth/pin", {"mobile": DONOR, "pin": 4826}).status, 400)
        self.assertEqual(self.api.post("/auth/pin", raw_body="{not json").status, 400)

    def test_lockout_after_five_wrong_pins(self):
        self.register_donor(DONOR)
        self.start_of_window()
        for _ in range(5):
            self.assertEqual(self.pin_login(pin="9999").status, 401)
        r = self.pin_login()  # correct PIN, but locked
        self.assertEqual((r.status, r.error_code), (429, "RATE_LIMITED"))
        self.assertIn("15 minutes", r.body["error"]["message"])
        self.assertEqual(self.pin_login(mobile=OTHER, pin="9999").status, 401)  # other numbers are not locked
        self.clock.advance(minutes=15)
        self.assertEqual(self.pin_login().status, 200)

    def test_per_ip_limit(self):
        ip = "198.51.100.7"
        for i in range(30):
            self.assertEqual(self.pin_login(mobile=f"98765{10000 + i}", pin="9999", ip=ip).status, 401, i)
        r = self.pin_login(mobile="9876519999", pin="9999", ip=ip)
        self.assertEqual((r.status, r.error_code), (429, "RATE_LIMITED"))
        self.assertEqual(self.pin_login(mobile="9876519999", pin="9999").status, 401)  # another IP

    def test_suspended_or_deactivated_donor_refused_after_correct_pin(self):
        reg = self.register_donor(DONOR)
        from repositories import users_repository as users
        users.set_status(self.user_id(reg["tokens"]["access_token"]), "suspended")
        r = self.pin_login()
        self.assertEqual(r.status, 401)
        self.assertIn("cannot sign in", r.body["error"]["message"])
        self.assertEqual(len(self.audit("LOGIN_REFUSED")), 1)

    def test_staff_accounts_cannot_use_pin_sign_in(self):
        self.staff(ADMIN, "admin")
        self.assertEqual(self.pin_login(mobile=ADMIN).status, 401)

    def test_equal_timing_for_wrong_pin_and_unknown_number(self):
        with mock.patch("utils.pin.ITERATIONS", 210000):
            self.register_donor(DONOR)
            t0 = time.perf_counter(); self.pin_login(pin="9999"); wrong = time.perf_counter() - t0
            t0 = time.perf_counter(); self.pin_login(mobile="9876500999"); unknown = time.perf_counter() - t0
        self.assertLess(abs(wrong - unknown) / max(wrong, unknown), 0.5, (wrong, unknown))


class PinHashUnitTests(AuthTestCase):
    def test_hash_and_verify(self):
        from utils import pin
        pepper = "p" * 64
        a = pin.hash_pin("4826", pepper, iterations=1000)
        b = pin.hash_pin("4826", pepper, iterations=1000)
        self.assertNotEqual((a["pin_salt"], a["pin_hash"]), (b["pin_salt"], b["pin_hash"]))
        self.assertTrue(pin.verify_pin("4826", a, pepper))
        self.assertFalse(pin.verify_pin("4827", a, pepper))
        self.assertFalse(pin.verify_pin("4826", a, "q" * 64))  # the pepper matters
        self.assertFalse(pin.verify_pin(None, a, pepper))
        self.assertFalse(pin.verify_pin("4826", {}, pepper))

    def test_pin_rules(self):
        from utils import pin
        from utils.validation import FieldError
        for ok in ("0482", "48261", "482613", "1235", "9870"):
            self.assertEqual(pin.validate_pin(ok), ok)
        for bad in ("123", "1234567", "12a4", "1111", "000000", "1234", "123456", "4321", "654321", "", 4826, None, "０１２３"):
            with self.assertRaises(FieldError, msg=repr(bad)):
                pin.validate_pin(bad)


# ---------------------------------------------------------------------------
# Administrator sign-in and set_admin_password.py (Req 3 Change 001 criteria 4-7)
# ---------------------------------------------------------------------------

class AdminSignInTests(AuthTestCase):
    def run_script(self, password=ADMIN_PASSWORD, confirm=None, username="admin", dry_run=False):
        import set_admin_password as script
        answers = iter([password, password if confirm is None else confirm])
        out = io.StringIO()
        code = script.run("dev", username, dry_run=dry_run, secrets_client=self.secrets, dynamodb_client=self.db,
                          prompt=lambda _p: next(answers), out=out)
        from utils import config
        config.clear_secret_cache()
        return code, out.getvalue()

    def test_script_dry_run_and_bad_input_change_nothing(self):
        code, out = self.run_script(dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("No AWS calls", out)
        self.assertEqual(self.run_script(username="A")[0], 2)
        code, out = self.run_script(password="short")
        self.assertEqual(code, 2)
        self.assertIn("8 to 128", out)
        code, out = self.run_script(confirm="different1")
        self.assertEqual(code, 2)
        self.assertIn("do not match", out)
        self.assertEqual(self.run_script(password=" leading1")[0], 2)
        self.assertEqual((self.secrets.puts, self.accounts()), ([], []))

    def test_script_stores_only_a_hash_and_creates_the_account(self):
        code, out = self.run_script()
        self.assertEqual(code, 0, out)
        secret = self.secrets.values[ADMIN_SECRET]
        self.assertEqual(set(secret), {"username", "user_id", "salt", "hash", "iterations"})
        self.assertEqual((secret["username"], secret["iterations"]), ("admin", 600000))
        account, = self.accounts()
        self.assertEqual((account["user_id"], account["role"], account["account_status"]),
                         (secret["user_id"], "super_admin", "active"))
        self.assertNotIn("mobile", account)
        self.assertEqual(self.audit("ADMIN_PASSWORD_SET")[0]["details"], {"username": "admin", "account_created": True})
        self.assertNotIn(ADMIN_PASSWORD, self.everything() + out)
        r = self.admin_login()
        self.assertEqual(r.status, 200, r.body)

    def test_password_change_keeps_the_account_and_ends_sessions(self):
        self.run_script()
        old = self.admin_login().body["access_token"]
        user_id = self.secrets.values[ADMIN_SECRET]["user_id"]
        code, out = self.run_script(password="NewPassw0rd!")
        self.assertEqual(code, 0, out)
        self.assertIn("Updated", out)
        self.assertEqual(self.secrets.values[ADMIN_SECRET]["user_id"], user_id)
        self.assertEqual(len(self.accounts()), 1)
        self.assertEqual(self.api.get("/admin/settings", token=old).status, 401)
        self.assertEqual(self.admin_login().status, 401)
        self.assertEqual(self.admin_login(password="NewPassw0rd!").status, 200)

    def test_admin_signs_in_and_uses_admin_routes(self):
        body = self.admin()
        self.assertEqual((body["role"], body["expires_in"], body["has_donor_profile"]), ("super_admin", 600, False))
        token = body["access_token"]
        self.assertEqual(self.api.get("/admin/donors", token=token, query={"district_id": "ekm"}).status, 200)
        self.assertEqual(self.api.get("/admin/settings", token=token).status, 200)
        self.assertEqual(self.api.get("/admin/audit", token=token, query={"day": self.clock.today_ist().isoformat()}).status, 200)
        self.assertEqual(self.api.get("/donors/me", token=token).status, 404)  # no donor profile
        self.assertEqual(self.audit("ADMIN_LOGIN_SUCCEEDED")[0]["details"], {"method": "password"})
        self.assertEqual(self.admin_login(username="  Admin ").status, 200)  # username not case-sensitive

    def test_wrong_credentials_look_the_same(self):
        self.set_admin_password()
        a = self.admin_login(password="Test-pass-124")
        b = self.admin_login(username="root")
        c = self.admin_login(username="root", password="nothing")
        self.assertEqual({(x.status, x.body["error"]["message"]) for x in (a, b, c)},
                         {(401, "Username or password is incorrect.")})
        self.assertEqual(len(self.audit("ADMIN_LOGIN_FAILED")), 3)
        self.assertNotIn("Test-pass-124", self.everything())
        self.assertEqual(self.api.post("/auth/admin", {"username": "admin"}).status, 400)
        self.assertEqual(self.api.post("/auth/admin", {"username": "admin", "password": 123}).status, 400)

    def test_password_is_used_exactly_as_typed(self):
        self.set_admin_password("my pass  word")
        self.assertEqual(self.admin_login(password="my pass word").status, 401)
        self.assertEqual(self.admin_login(password="my pass  word").status, 200)

    def test_lockout_after_five_wrong_passwords(self):
        self.set_admin_password()
        self.start_of_window()
        for _ in range(5):
            self.assertEqual(self.admin_login(password="wrong-one").status, 401)
        r = self.admin_login()
        self.assertEqual((r.status, r.error_code), (429, "RATE_LIMITED"))
        self.assertIn("paused", r.body["error"]["message"])
        self.clock.advance(minutes=15)
        self.assertEqual(self.admin_login().status, 200)

    def test_per_ip_limit(self):
        self.set_admin_password()
        ip = "198.51.100.9"
        for i in range(20):  # successful sign-ins count towards the IP limit but not the lockout
            self.assertEqual(self.admin_login(ip=ip).status, 200, i)
        self.assertEqual(self.admin_login(ip=ip).status, 429)
        self.assertEqual(self.admin_login().status, 200)

    def test_not_set_up_yet(self):
        r = self.admin_login()
        self.assertEqual((r.status, r.error_code), (503, "SERVICE_UNAVAILABLE"))
        self.assertIn("not set up", r.body["error"]["message"])

    def test_suspended_admin_account_refused(self):
        user_id = self.set_admin_password()
        from repositories import users_repository as users
        users.set_status(user_id, "suspended")
        r = self.admin_login()
        self.assertEqual(r.status, 401)
        self.assertIn("cannot sign in", r.body["error"]["message"])

    def test_equal_timing_for_wrong_username_and_wrong_password(self):
        self.run_script()  # real 600,000 iterations
        t0 = time.perf_counter(); self.admin_login(password="wrong-one"); a = time.perf_counter() - t0
        t0 = time.perf_counter(); self.admin_login(username="root"); b = time.perf_counter() - t0
        self.assertLess(abs(a - b) / max(a, b), 0.5, (a, b))


# ---------------------------------------------------------------------------
# Refresh and logout (Req 3.6)
# ---------------------------------------------------------------------------

class RefreshLogoutTests(AuthTestCase):
    def test_refresh_rotates_tokens(self):
        first = self.register_donor(DONOR)["tokens"]
        r = self.api.post("/auth/refresh", {"refresh_token": first["refresh_token"]})
        self.assertEqual(r.status, 200, r.body)
        self.assertNotEqual(r.body["refresh_token"], first["refresh_token"])
        self.assertEqual(r.body["role"], "donor")
        self.assertAccepted(self.api.get("/donors/me", token=r.body["access_token"]))

    def test_reused_refresh_token_revokes_every_session(self):
        first = self.register_donor(DONOR)["tokens"]
        second = self.api.post("/auth/refresh", {"refresh_token": first["refresh_token"]}).body
        reuse = self.api.post("/auth/refresh", {"refresh_token": first["refresh_token"]})
        self.assertEqual((reuse.status, reuse.error_code), (401, "UNAUTHENTICATED"))
        self.assertEqual(len(self.audit("REFRESH_TOKEN_REUSED")), 1)
        self.assertEqual(self.api.get("/donors/me", token=second["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": second["refresh_token"]}).status, 401)

    def test_refresh_token_expires(self):
        tokens = self.register_donor(DONOR)["tokens"]
        self.clock.advance(days=7, seconds=1)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": tokens["refresh_token"]}).status, 401)

    def test_admin_refresh_token_lasts_eight_hours(self):
        admin = self.admin()
        self.clock.advance(hours=7, minutes=59)
        ok = self.api.post("/auth/refresh", {"refresh_token": admin["refresh_token"]})
        self.assertEqual(ok.status, 200, ok.body)
        self.clock.advance(hours=8, seconds=1)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": ok.body["refresh_token"]}).status, 401)

    def test_unknown_or_malformed_refresh_token(self):
        for value in ("x" * 43, "short", ""):
            self.assertIn(self.api.post("/auth/refresh", {"refresh_token": value}).status, (400, 401), value)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": "x" * 43}).status, 401)

    def test_logout_ends_the_session(self):
        tokens = self.register_donor(DONOR)["tokens"]
        r = self.api.post("/auth/logout", {"refresh_token": tokens["refresh_token"]}, token=tokens["access_token"])
        self.assertEqual(r.status, 204)
        self.assertEqual(self.api.get("/donors/me", token=tokens["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": tokens["refresh_token"]}).status, 401)
        self.assertEqual(len(self.audit("LOGOUT")), 1)
        self.assertEqual(self.api.post("/auth/logout", token=tokens["access_token"]).status, 401)

    def test_logout_ends_every_session_of_the_user(self):
        phone = self.register_donor(DONOR)["tokens"]
        laptop = self.login(DONOR)
        self.assertEqual(self.api.post("/auth/logout", token=laptop["access_token"]).status, 204)
        self.assertEqual(self.api.get("/donors/me", token=phone["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": phone["refresh_token"]}).status, 401)

    def test_logout_needs_a_token(self):
        r = self.api.post("/auth/logout")
        self.assertEqual((r.status, r.error_code), (401, "UNAUTHENTICATED"))
        self.assertEqual(r.body["error"]["message"], "Please sign in to continue.")

    def test_logout_does_not_affect_other_users(self):
        mine = self.register_donor(DONOR)["tokens"]
        theirs = self.register_donor(OTHER)["tokens"]
        self.api.post("/auth/logout", token=mine["access_token"])
        self.assertAccepted(self.api.get("/donors/me", token=theirs["access_token"]))

    def test_no_pin_or_token_in_logs_or_audit(self):
        tokens = self.register_donor(DONOR)["tokens"]
        self.login(DONOR)
        self.api.post("/auth/logout", {"refresh_token": tokens["refresh_token"]}, token=tokens["access_token"])
        logs, audit = self.logs(), json.dumps(self.audit(), default=str)
        for text in (tokens["access_token"], tokens["refresh_token"], DONOR, f'"{DEFAULT_PIN}"'):
            self.assertNotIn(text, logs)
            self.assertNotIn(text, audit)
        self.assertNotIn(tokens["refresh_token"], json.dumps(self.db.items("security"), default=str))


# ---------------------------------------------------------------------------
# Access token checks (authorizer and backend)
# ---------------------------------------------------------------------------

class TokenTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.reg = self.register_donor(DONOR)
        self.token = self.reg["tokens"]["access_token"]
        self.donor_id = self.user_id(self.token)

    def test_expired_access_token_with_30_second_skew(self):
        self.clock.advance(seconds=900 + 29)
        self.assertAccepted(self.api.get("/donors/me", token=self.token))
        self.clock.advance(seconds=1)
        r = self.api.get("/donors/me", token=self.token)
        self.assertEqual((r.status, r.error_code), (401, "UNAUTHENTICATED"))

    def test_admin_access_token_lasts_ten_minutes(self):
        admin = self.admin()
        self.assertEqual(admin["expires_in"], 600)
        self.clock.advance(seconds=600 + 30)
        self.assertEqual(self.api.get("/admin/settings", token=admin["access_token"]).status, 401)

    def test_tampered_payload_is_refused(self):
        header, _, signature = self.token.split(".")
        claims = _claims(self.token)
        claims["role"] = "super_admin"
        forged = f"{header}.{_b64(claims)}.{signature}"
        self.assertEqual(self.api.get("/admin/settings", token=forged).status, 401)
        self.assertEqual(self.api.get("/donors/me", token=forged).status, 401)

    def test_tampered_signature_is_refused(self):
        head, sig = self.token.rsplit(".", 1)
        flipped = head + "." + ("A" if sig[0] != "A" else "B") + sig[1:]
        self.assertEqual(self.api.get("/donors/me", token=flipped).status, 401)
        self.assertEqual(self.api.get("/donors/me", token=head + ".").status, 401)

    def test_alg_none_and_other_algorithms_are_refused(self):
        claims = _claims(self.token)
        for alg in ("none", "HS512", "RS256"):
            forged = f"{_b64({'alg': alg, 'typ': 'JWT', 'kid': 'k1'})}.{_b64(claims)}.AAAA"
            self.assertEqual(self.api.get("/donors/me", token=forged).status, 401, alg)

    def test_token_signed_with_another_key_is_refused(self):
        from utils import jwt
        other = jwt.SigningKeys(current_kid="k1", keys={"k1": b"z" * 64})
        forged = jwt.issue(other, issuer="kbdc-dev", audience="kbdc-api", token_type="access", ttl_seconds=900,
                           claims={"sub": self.donor_id, "role": "donor", "tv": 0}, now=self.clock.epoch)
        self.assertEqual(self.api.get("/donors/me", token=forged).status, 401)

    def test_wrong_issuer_audience_type_or_claims(self):
        base = {"sub": self.donor_id, "role": "donor", "tv": 0}
        cases = {
            "prod issuer": dict(base, iss="kbdc-prod"),
            "old seeker audience": dict(base, aud="kbdc-seeker"),
            "refresh type": dict(base, typ="refresh"),
            "unknown role": dict(base, role="root"),
            "missing tv": {"sub": self.donor_id, "role": "donor"},
            "missing sub": {"role": "donor", "tv": 0},
        }
        for name, claims in cases.items():
            self.assertEqual(self.api.get("/donors/me", token=self.sign(**claims)).status, 401, name)
        self.assertAccepted(self.api.get("/donors/me", token=self.sign(**base)))

    def test_previous_signing_key_still_accepted_after_rotation(self):
        from utils import config
        keys = self.secrets.values["kbdc/dev/jwt-keys"]
        self.secrets.values["kbdc/dev/jwt-keys"] = {"current_kid": "k2", "current_key": "n" * 64,
                                                    "previous_kid": keys["current_kid"], "previous_key": keys["current_key"]}
        config.clear_secret_cache()
        self.assertAccepted(self.api.get("/donors/me", token=self.token))
        new_token = self.login(DONOR)["access_token"]
        self.assertEqual(json.loads(base64.urlsafe_b64decode(new_token.split(".")[0] + "==="))["kid"], "k2")
        self.assertAccepted(self.api.get("/donors/me", token=new_token))
        self.secrets.values["kbdc/dev/jwt-keys"] = {"current_kid": "k2", "current_key": "n" * 64}
        config.clear_secret_cache()
        self.assertEqual(self.api.get("/donors/me", token=self.token).status, 401)
        self.assertAccepted(self.api.get("/donors/me", token=new_token))

    def test_signed_token_for_unknown_account_is_refused(self):
        r = self.api.get("/donors/me", token=self.sign(sub="00000000-0000-4000-8000-000000000000", role="donor", tv=0))
        self.assertEqual((r.status, r.error_code), (401, "UNAUTHENTICATED"))

    def test_signed_token_claiming_a_higher_role_is_refused(self):
        forged = self.sign(sub=self.donor_id, role="super_admin", tv=0)
        r = self.api.get("/admin/settings", token=forged)
        self.assertEqual((r.status, r.error_code), (403, "FORBIDDEN"))
        denied = self.audit("ACCESS_DENIED")
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["details"]["reason"], "role_not_allowed")

    def test_backend_refuses_missing_authorizer_context(self):
        with mock.patch.object(self.api, "_authorize", return_value={}):
            r = self.api.get("/donors/me", token="anything")
        self.assertEqual((r.status, r.error_code), (401, "UNAUTHENTICATED"))

    def test_bearer_scheme_is_required(self):
        from functions import authorizer
        arn = "arn:aws:execute-api:ap-south-1:111111111111:abcdefghij/dev/GET/donors/me"
        for header in (self.token, f"Basic {self.token}", "Bearer ", None):
            with self.assertRaises(Exception, msg=str(header)[:12]):
                authorizer.user_handler({"type": "TOKEN", "authorizationToken": header, "methodArn": arn}, None)
        policy = authorizer.user_handler({"type": "TOKEN", "authorizationToken": f"Bearer {self.token}", "methodArn": arn}, None)
        self.assertEqual(policy["policyDocument"]["Statement"][0]["Resource"], arn)
        self.assertFalse(hasattr(authorizer, "seeker_handler"))


# ---------------------------------------------------------------------------
# Unauthorised access
# ---------------------------------------------------------------------------

PUBLIC = {("POST", "/donors"), ("POST", "/donors/search"), ("POST", "/auth/pin"), ("POST", "/auth/admin"),
          ("POST", "/auth/refresh"), ("GET", "/centres")}


class UnauthorisedAccessTests(AuthTestCase):
    def test_public_routes_are_exactly_the_intended_ones(self):
        public = {(r.method, r.path) for r in self.api.routes if r.auth == "none"}
        self.assertEqual({p for p in public if not p[1].startswith("/reference/")}, PUBLIC)
        self.assertEqual(len(public), 12)

    def test_every_protected_route_needs_a_token(self):
        protected = [r for r in self.api.routes if r.auth != "none"]
        self.assertEqual(len(protected), 23)  # 35 routes, 12 public (Change 003 added one)
        for route in protected:
            r = self.api.request(route.method, _fill(route.path), {})
            self.assertEqual((r.status, r.error_code), (401, "UNAUTHENTICATED"), f"{route.method} {route.path}")
        self.assertEqual(self.db.items("audit"), [])

    def test_removed_routes_are_gone(self):
        for method, path in (("POST", "/auth/otp"), ("POST", "/auth/otp/verify"), ("POST", "/search/otp"),
                             ("POST", "/search/otp/verify"), ("POST", "/search/session/end"), ("GET", "/admin/users"),
                             ("POST", "/admin/users"), ("PUT", "/admin/users/x")):
            self.assertEqual(self.api.request(method, path, {}).status, 403, path)  # API Gateway: no such route

    def test_garbage_tokens_are_refused(self):
        for token in ("not-a-jwt", "a.b.c", "x" * 3000, "eyJ.eyJ.sig"):
            self.assertEqual(self.api.get("/donors/me", token=token).status, 401, token[:10])

    def test_public_read_routes_need_no_token(self):
        for path in ("/centres", "/reference/districts", "/reference/blood-groups", "/reference/questionnaire"):
            self.assertEqual(self.api.get(path).status, 200, path)

    def test_identity_in_body_query_or_headers_is_ignored(self):
        donor = self.register_donor(DONOR)["tokens"]
        r = self.api.get("/admin/donors", token=donor["access_token"],
                         query={"district_id": "ekm", "role": "super_admin", "user_id": "someone"},
                         headers={"X-Role": "super_admin", "X-User-Id": "someone"})
        self.assertEqual(r.status, 403)
        r = self.api.put("/admin/settings", {"role": "super_admin", "max_willingness_locations": 9},
                         token=donor["access_token"])
        self.assertEqual(r.status, 403)


# ---------------------------------------------------------------------------
# Role-based access
# ---------------------------------------------------------------------------

SUPER_ONLY = {"/admin/settings"}


class RoleTests(AuthTestCase):
    def admin_routes(self):
        return [r for r in self.api.routes if r.path.startswith("/admin")]

    def test_donor_is_refused_on_every_admin_route_and_audited(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        routes = self.admin_routes()
        self.assertEqual(len(routes), 17)  # includes DELETE /admin/donors/{id} (Change 003)
        for route in routes:
            r = self.api.request(route.method, _fill(route.path), {}, token=token)
            self.assertEqual((r.status, r.error_code), (403, "FORBIDDEN"), f"{route.method} {route.path}")
        denied = self.audit("ACCESS_DENIED")
        self.assertEqual(len(denied), 17)
        self.assertTrue(all(e["actor_role"] == "donor" and e["outcome"] == "denied" for e in denied))
        self.assertEqual({e["target"] for e in denied}, {f"ROUTE#{r.method}:{r.path}" for r in routes})

    def test_administrator_role_access(self):
        admin = self.staff(ADMIN, "admin")["access_token"]
        self.assertEqual(self.api.get("/admin/donors", token=admin, query={"district_id": "ekm"}).status, 200)
        self.assertEqual(self.api.get("/admin/centres", token=admin).status, 200)
        self.assertAccepted(self.api.get("/admin/reference/districts", token=admin))
        for route in [r for r in self.admin_routes() if r.path in SUPER_ONLY]:
            self.assertEqual(self.api.request(route.method, _fill(route.path), {}, token=admin).status, 403)
        self.assertEqual(len([e for e in self.audit("ACCESS_DENIED") if e["actor_role"] == "admin"]), 2)

    def test_super_administrator_access(self):
        token = self.admin()["access_token"]
        self.assertEqual(self.api.get("/admin/settings", token=token).status, 200)
        self.assertEqual(self.api.get("/admin/donors", token=token, query={"district_id": "ekm"}).status, 200)
        self.assertEqual(self.api.get("/admin/centres", token=token).status, 200)
        self.assertEqual(self.audit("ACCESS_DENIED"), [])

    def test_role_change_takes_effect_at_once(self):
        donor = self.register_donor(DONOR)["tokens"]
        from repositories import users_repository as users
        users.set_role(self.user_id(donor["access_token"]), "admin")
        self.assertEqual(self.api.get("/donors/me", token=donor["access_token"]).status, 401)  # old token revoked

    def test_suspended_staff_account_is_locked_out(self):
        admin = self.staff(ADMIN, "admin")
        from repositories import users_repository as users
        users.set_status(self.user_id(admin["access_token"]), "suspended")
        self.assertEqual(self.api.get("/admin/centres", token=admin["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": admin["refresh_token"]}).status, 401)
        denied = [e for e in self.audit("ACCESS_DENIED") if e["details"]["reason"] == "account_inactive"]
        self.assertEqual(len(denied), 1)

    def test_donor_suspended_by_admin_is_locked_out(self):
        donor = self.register_donor(DONOR)["tokens"]
        donor_id = self.user_id(donor["access_token"])
        admin = self.admin()["access_token"]
        r = self.api.put(f"/admin/donors/{donor_id}", {"account_status": "suspended", "reason": "Reported misuse",
                                                       "version": self.donor_version(donor_id)}, token=admin)
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(self.api.get("/donors/me", token=donor["access_token"]).status, 401)
        self.assertEqual(self.pin_login().status, 401)
        self.assertEqual(self.found(), [])


# ---------------------------------------------------------------------------
# PIN reset by an administrator (Req 17.8)
# ---------------------------------------------------------------------------

class PinResetTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.donor = self.register_donor(DONOR)["tokens"]
        self.donor_id = self.user_id(self.donor["access_token"])
        self.admin_token = self.admin()["access_token"]

    def reset(self, body, token=None, donor_id=None):
        return self.api.put(f"/admin/donors/{donor_id or self.donor_id}/pin", body, token=token or self.admin_token)

    def test_reset_sets_a_new_pin_and_ends_sessions(self):
        r = self.reset({"pin": "7391", "reason": "Forgot PIN, checked by phone"})
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.body, {"donor_id": self.donor_id, "pin_set": True})
        self.assertEqual(self.api.get("/donors/me", token=self.donor["access_token"]).status, 401)
        self.assertEqual(self.pin_login().status, 401)
        self.assertEqual(self.pin_login(pin="7391").status, 200)
        event, = self.audit("DONOR_PIN_RESET")
        self.assertEqual(event["details"], {"reason": "Forgot PIN, checked by phone"})
        self.assertNotIn("7391", self.everything())

    def test_invalid_resets(self):
        self.assertIn("pin", self.reset({"pin": "1111", "reason": "Forgot PIN"}).field_errors)
        self.assertIn("reason", self.reset({"pin": "7391"}).field_errors)
        self.assertIn("reason", self.reset({"pin": "7391", "reason": "x"}).field_errors)
        self.assertEqual(self.reset({"pin": "7391", "reason": "Test"}, donor_id="no-such-donor").status, 404)
        self.assertEqual(self.pin_login().status, 200)  # unchanged

    def test_donor_and_staff_targets_refused(self):
        r = self.reset({"pin": "7391", "reason": "Me"}, token=self.donor["access_token"])
        self.assertEqual(r.status, 403)
        other_staff = self.staff(ADMIN, "admin")
        r = self.reset({"pin": "7391", "reason": "Test"}, donor_id=self.user_id(other_staff["access_token"]))
        self.assertIn(r.status, (403, 404))


if __name__ == "__main__":
    import unittest
    unittest.main()
