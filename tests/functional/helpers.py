"""Helpers for the functional tests (task 16.1).

- ``FixedClock``: freezes ``time.time`` and ``utils.dates.now_utc`` (the only
  two time sources the backend uses) and moves them on demand.
- ``ApiClient``: calls the real Lambda handlers the way API Gateway does.
  Routes, handlers and authorizers are read from infrastructure/template.yaml,
  and bearer tokens go through the real authorizer functions. API Gateway
  request models (JSON schema checks) are not emulated; the handlers' own
  validation still runs.
- ``WorldTestCase``: a unittest base class that installs the fakes, resets
  every module-level cache, seeds reference data and offers login helpers.

Run all functional tests from the repository root:

    python -m unittest discover tests/functional
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import time
import unittest
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "backend", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

TEMPLATE = ROOT / "infrastructure" / "template.yaml"
IST = timezone(timedelta(hours=5, minutes=30))
ALLOWED_ORIGIN = "https://d111111abcdef8.cloudfront.net"
METHOD_ARN = "arn:aws:execute-api:ap-south-1:111111111111:abcdefghij/dev/{method}{path}"


def ist(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    """An aware datetime given in India time (IST, UTC+05:30)."""
    return datetime(year, month, day, hour, minute, tzinfo=IST)


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------

class FixedClock:
    """Frozen time for ``time.time()`` and ``utils.dates.now_utc()``.

    Modules that imported ``now_utc`` by name are patched as well.
    """

    def __init__(self, start: Optional[datetime] = None):
        self._now = (start or ist(2027, 6, 1, 10, 0)).astimezone(timezone.utc)
        self._patches: List[Any] = []

    @property
    def now(self) -> datetime:
        return self._now

    @property
    def epoch(self) -> int:
        return int(self._now.timestamp())

    def today_ist(self) -> date:
        return self._now.astimezone(IST).date()

    def set(self, moment: datetime) -> None:
        self._now = moment.astimezone(timezone.utc)

    def advance(self, **delta: float) -> None:
        """``clock.advance(seconds=30)``, ``clock.advance(days=90)`` ..."""
        self._now = self._now + timedelta(**delta)

    def start(self) -> "FixedClock":
        from utils import dates
        original = dates.now_utc
        fake_now = lambda: self._now  # noqa: E731
        self._patches = [mock.patch.object(time, "time", lambda: self._now.timestamp())]
        for module in list(sys.modules.values()):
            if module is not None and getattr(module, "now_utc", None) is original:
                self._patches.append(mock.patch.object(module, "now_utc", fake_now))
        for p in self._patches:
            p.start()
        return self

    def stop(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._patches = []


# ---------------------------------------------------------------------------
# Routes from the SAM template
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Route:
    method: str
    path: str          # template path, e.g. /admin/donors/{id}
    handler: str       # e.g. functions.admin_handler:handler
    auth: str          # none | user


def load_routes(template: Path = TEMPLATE) -> List[Route]:
    """Read every API event from the template: function handler, path, method, authorizer."""
    text = template.read_text(encoding="utf-8")
    routes: List[Route] = []
    starts = [m for m in re.finditer(r"^  (\w+):\n    Type: AWS::Serverless::Function\n", text, flags=re.M)]
    for m in starts:
        end_match = re.compile(r"^  \w+:\n", re.M).search(text, m.end())
        block = text[m.end():end_match.start() if end_match else len(text)]
        handler = re.search(r"^      Handler: (\S+)", block, flags=re.M)
        if not handler:
            continue
        module, func = handler.group(1).rsplit(".", 1)
        target = module.replace("/", ".") + ":" + func
        for ev in re.finditer(r"Type: Api\n\s+Properties:\n((?:[ ]{12,}.*\n)+)", block):
            props = ev.group(1)
            path = re.search(r"^\s+Path: (\S+)", props, flags=re.M)
            method = re.search(r"^\s+Method: (\S+)", props, flags=re.M)
            authz = re.search(r"^\s+Authorizer: (\S+)", props, flags=re.M)
            if path and method:
                auth = {"UserAuthorizer": "user"}.get(authz.group(1), "?") if authz else "none"
                routes.append(Route(method.group(1).upper(), path.group(1), target, auth))
    return routes


def _match(template_path: str, path: str) -> Optional[Dict[str, str]]:
    a, b = template_path.strip("/").split("/"), path.split("?")[0].strip("/").split("/")
    if len(a) != len(b):
        return None
    params = {}
    for t, v in zip(a, b):
        if t.startswith("{") and t.endswith("}"):
            if not v:
                return None
            params[t[1:-1]] = v
        elif t != v:
            return None
    return params


# ---------------------------------------------------------------------------
# API client
# ---------------------------------------------------------------------------

@dataclass
class Response:
    status: int
    body: Any
    headers: Dict[str, str]
    raw: str

    @property
    def error_code(self) -> Optional[str]:
        return (self.body or {}).get("error", {}).get("code") if isinstance(self.body, dict) else None

    @property
    def field_errors(self) -> Dict[str, str]:
        return (self.body or {}).get("error", {}).get("fields") or {} if isinstance(self.body, dict) else {}


GATEWAY_401 = {"error": {"code": "UNAUTHENTICATED", "message": "Please sign in to continue."}}


class ApiClient:
    """Calls handlers as API Gateway would, including the TOKEN authorizers."""

    def __init__(self, routes: Optional[List[Route]] = None):
        self.routes = routes or load_routes()
        self.authorizer_calls: List[dict] = []

    def route_for(self, method: str, path: str) -> tuple:
        for r in self.routes:
            if r.method == method.upper():
                params = _match(r.path, path)
                if params is not None:
                    return r, params
        return None, None

    def _authorize(self, route: Route, method: str, path: str, token: Optional[str]) -> Optional[dict]:
        """Returns the authorizer context, or None when API Gateway would answer 401."""
        if not token:
            return None
        from functions import authorizer
        fn = authorizer.user_handler  # the only authorizer since Change 001
        event = {"type": "TOKEN", "authorizationToken": f"Bearer {token}",
                 "methodArn": METHOD_ARN.format(method=method.upper(), path=path.split("?")[0])}
        self.authorizer_calls.append({"auth": route.auth, "path": path})
        try:
            policy = fn(event, None)
        except Exception:
            return None
        # REST API passes authorizer context values to the backend as strings.
        return {k: str(v) for k, v in policy["context"].items()}

    def request(self, method: str, path: str, body: Any = None, *, token: Optional[str] = None,
                query: Optional[Dict[str, Any]] = None, raw_body: Optional[str] = None,
                source_ip: str = "203.0.113.10", headers: Optional[Dict[str, str]] = None) -> Response:
        route, params = self.route_for(method, path)
        if route is None:
            # API Gateway's answer for an unknown method/path on a REST API.
            return Response(403, {"message": "Missing Authentication Token"}, {}, "")
        context: Dict[str, str] = {}
        if route.auth == "user":
            ctx = self._authorize(route, method, path, token)
            if ctx is None:
                return Response(401, GATEWAY_401, {}, json.dumps(GATEWAY_401))
            context = ctx
        event = {
            "resource": route.path,
            "path": path.split("?")[0],
            "httpMethod": method.upper(),
            "headers": {"Content-Type": "application/json", "Origin": ALLOWED_ORIGIN, **(headers or {})},
            "queryStringParameters": {k: str(v) for k, v in query.items() if v is not None} if query else None,
            "pathParameters": params or None,
            "body": raw_body if raw_body is not None else (json.dumps(body) if body is not None else None),
            "isBase64Encoded": False,
            "requestContext": {
                "requestId": str(uuid.uuid4()), "stage": "dev", "resourcePath": route.path,
                "httpMethod": method.upper(), "identity": {"sourceIp": source_ip}, "authorizer": context,
            },
        }
        module_name, func_name = route.handler.split(":")
        result = getattr(import_module(module_name), func_name)(event, None)
        raw = result.get("body") or ""
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        return Response(result["statusCode"], parsed, result.get("headers") or {}, raw)

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body, **kw)

    def put(self, path, body=None, **kw):
        return self.request("PUT", path, body, **kw)


# ---------------------------------------------------------------------------
# Test base class
# ---------------------------------------------------------------------------

# Seeded reference values used by the helpers (scripts/seed/geography_sample.json).
AREA = {"district_id": "ekm", "taluk_id": "ekm-kny", "local_body_id": "ekm-lb-tkk"}
TOWN_ID = "ekm-town-kakkanad"
OTHER_AREA = {"district_id": "kkd", "taluk_id": "kkd-kkd", "local_body_id": "kkd-lb-corp"}


DEFAULT_PIN = "4826"
ADMIN_PASSWORD = "Test-pass-123"


class WorldTestCase(unittest.TestCase):
    """Fresh fake AWS for every test: tables, secrets, clock, caches."""

    SEED_REFERENCE = True   # districts, blood groups, questionnaire, settings
    SEED_DONORS = False     # the sample donors from scripts/seed/test_donors.json
    FAST_PIN_HASH = True    # see setUp
    CLOCK_START: Optional[datetime] = None

    def setUp(self) -> None:
        super().setUp()
        import fakes
        env = {"ENV_NAME": "dev", "ALLOWED_ORIGIN": ALLOWED_ORIGIN,
               **fakes.SECRET_ENV, **{f"TABLE_{k}": f"kbdc-dev-{v}" for k, v in fakes.TABLE_ENV.items()}}
        env_patch = mock.patch.dict(os.environ, env)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        # Import the handlers first so every module (and its now_utc import) is loaded.
        for name in ("auth_handler", "donor_handler", "search_handler", "centre_handler",
                     "reference_handler", "admin_handler", "super_admin_handler", "authorizer"):
            import_module(f"functions.{name}")
        from repositories import base, reference_repository
        from services import centre_service
        from utils import config

        self.db = fakes.FakeDynamo()
        base.set_client(self.db)
        self.secrets = fakes.FakeSecrets()
        config.set_secrets_client(self.secrets)
        config.clear_secret_cache()
        config.clear_settings_cache()
        reference_repository.clear_cache()
        centre_service.clear_cache()

        if self.FAST_PIN_HASH:
            # 1,000 PBKDF2 iterations instead of 210,000 keeps the suite fast; the
            # stored iteration count is per record, so verification is unchanged.
            from utils import pin
            pin_patch = mock.patch.object(pin, "ITERATIONS", 1000)
            pin_patch.start()
            self.addCleanup(pin_patch.stop)

        self._capture_output()
        self.clock = FixedClock(self.CLOCK_START).start()
        self.addCleanup(self.clock.stop)
        self.api = ApiClient(_ROUTES)
        if self.SEED_REFERENCE:
            self._seed()

    def _capture_output(self) -> None:
        """Collect backend logs and EMF lines in ``self.output`` (shown when KBDC_TEST_LOGS=1)."""
        import logging
        from utils import logging as ulog
        ulog.get_logger("test")  # make sure the JSON handler exists
        self.output = io.StringIO()
        if os.environ.get("KBDC_TEST_LOGS") == "1":
            return
        stdout_patch = mock.patch.object(sys, "stdout", self.output)
        stdout_patch.start()
        self.addCleanup(stdout_patch.stop)
        root = logging.getLogger(ulog._ROOT_LOGGER_NAME)
        for handler in list(root.handlers) + list(logging.getLogger().handlers):
            if isinstance(handler, logging.StreamHandler):
                previous = handler.setStream(self.output)
                self.addCleanup(handler.setStream, previous)

    def logs(self) -> str:
        """Everything the backend logged or emitted as metrics during this test."""
        return self.output.getvalue()

    def _seed(self) -> None:
        import seed_data
        report = seed_data.Report()
        names = seed_data.seed_reference(report, seed_data.load_json("geography_sample.json"), write=True)
        seed_data.seed_questionnaire(report, write=True)
        seed_data.seed_settings(report, write=True)
        if self.SEED_DONORS:
            import fakes
            seed_data.seed_donors(report, seed_data.load_json("test_donors.json"), names, write=True,
                                  mobile_pepper=fakes.MOBILE_PEPPER)
        from repositories import reference_repository
        from utils import config
        reference_repository.clear_cache()
        config.clear_settings_cache()

    # ---- settings and data access ----

    def set_settings(self, **values: Any) -> None:
        """Store platform settings (validated with the same bounds as the API)."""
        from repositories import reference_repository as ref
        from utils import config
        current = ref.get_settings_item()
        merged = config.validate_settings_update(values, (current or {}).get("values") or config.default_settings())
        ref.save_settings(merged, expected_version=(current or {}).get("version"), updated_by="test")
        config.clear_settings_cache()

    def audit(self, action: Optional[str] = None) -> List[dict]:
        events = self.db.items("audit")
        return [e for e in events if action is None or e.get("action") == action]

    # ---- people (Change 001: PIN for donors, password for the administrator) ----

    _ip_counter = 0

    def next_ip(self) -> str:
        """A fresh source IP, so per-IP limits do not interfere with unrelated steps."""
        WorldTestCase._ip_counter += 1
        n = WorldTestCase._ip_counter
        return f"10.{(n >> 16) & 255}.{(n >> 8) & 255}.{n & 255}"

    def register_donor(self, mobile: str = "9876500001", pin: str = DEFAULT_PIN, **overrides: Any) -> dict:
        """Public registration (POST /donors). Returns {"tokens", "profile"}."""
        body = {"mobile": mobile, "pin": pin, **self.donor_body(**overrides)}
        r = self.api.post("/donors", body, source_ip=self.next_ip())
        self.assertEqual(r.status, 201, r.body)
        tokens = {k: v for k, v in r.body.items() if k != "profile"}
        return {"tokens": tokens, "profile": r.body["profile"]}

    def login(self, mobile: str = "9876500001", pin: str = DEFAULT_PIN) -> dict:
        """PIN sign-in (POST /auth/pin); returns the response body (tokens, role, has_donor_profile)."""
        r = self.api.post("/auth/pin", {"mobile": mobile, "pin": pin}, source_ip=self.next_ip())
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def staff(self, mobile: str, role: str = "admin") -> dict:
        """Tokens for a staff account created directly (there is no staff sign-up route).

        Role ``admin`` exists in RBAC but has no sign-in path since Change 001;
        tests use it to check role rules. For the real administrator sign-in
        use ``admin()``.
        """
        from repositories import users_repository as users
        from services import auth_service, identity
        e164 = identity.normalise(mobile)
        account = users.create_account(e164, identity.mobile_hash_for(e164), role)
        return {**auth_service.issue_tokens(account, now=self.clock.epoch), "has_donor_profile": False}

    def set_admin_password(self, password: str = ADMIN_PASSWORD, username: str = "admin") -> str:
        """Store admin credentials the way set_admin_password.py does (fast hash). Returns the user ID."""
        import fakes
        from repositories import base, users_repository as users
        from utils import config, passwords
        from utils.dates import utc_timestamp
        current = self.secrets.values.get(fakes.ADMIN_SECRET_ID) or {}
        user_id = current.get("user_id") or str(uuid.uuid4())
        if users.get_user(user_id) is None:
            now = utc_timestamp()
            base.put_item(users.TABLE, {"user_id": user_id, "role": "super_admin", "staff_role": "super_admin",
                                        "account_status": "active", "token_version": 0, "username": username,
                                        "created_at": now, "updated_at": now})
        self.secrets.values[fakes.ADMIN_SECRET_ID] = {
            "username": username, "user_id": user_id, **passwords.hash_password(password, iterations=1000)}
        config.clear_secret_cache()
        return user_id

    def admin(self, password: str = ADMIN_PASSWORD, username: str = "admin") -> dict:
        """The administrator signed in through POST /auth/admin (credentials set first if needed)."""
        import fakes
        if not (self.secrets.values.get(fakes.ADMIN_SECRET_ID) or {}).get("hash"):
            self.set_admin_password(password, username)
        r = self.api.post("/auth/admin", {"username": username, "password": password}, source_ip=self.next_ip())
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def search(self, blood_group: str = "O_POS", area: Optional[dict] = None, **extra: Any) -> Response:
        """Public donor search (POST /donors/search, no token)."""
        body = {"blood_group": blood_group, **(AREA if area is None else area), **extra}
        return self.api.post("/donors/search", body, source_ip=self.next_ip())

    def found(self, blood_group: str = "O_POS", area: Optional[dict] = None, **extra: Any) -> List[str]:
        """Names returned by a public search (asserts 200)."""
        r = self.search(blood_group, area, **extra)
        self.assertEqual(r.status, 200, r.body)
        return [x["name"] for x in r.body["results"]]

    @staticmethod
    def user_id(access_token: str) -> str:
        """The ``sub`` claim of a token (no signature check; tests only)."""
        import base64
        part = access_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["sub"]

    def donor_body(self, **overrides: Any) -> dict:
        """The profile part of a registration (without ``mobile`` and ``pin``)."""
        body = {
            "full_name": "Anu Thomas", "address": "House 12, Example Road", "pin_code": "682030",
            **AREA, "blood_group": "O_POS", "questionnaire": {"version": 1, "answers": {}},
            "willingness_locations": [dict(AREA, town_id=None)],
            "privacy_notice_accepted": True, "privacy_notice_version": "2026-01",
            "listing_consent": True, "contact_consent": True,
        }
        body.update(overrides)
        return body



_ROUTES = load_routes()


def quiet_seed_output() -> io.StringIO:
    """A throwaway stream for scripts that print reports."""
    return io.StringIO()
