"""Self-checks for the functional test harness (task 16.1, updated by Change 001 / C.7).

These prove the fakes and helpers behave like the real environment closely
enough for the area tests to rely on them.
"""

import unittest
from importlib import import_module

from helpers import AREA, FixedClock, WorldTestCase, ist, load_routes


class RouteTableTests(unittest.TestCase):
    def test_routes_come_from_the_template(self):
        routes = load_routes()
        self.assertEqual(len(routes), 35)  # design 14.2 + DELETE /admin/donors/{id} (Change 003)
        self.assertTrue(all(r.auth in ("none", "user") for r in routes))
        table = {(r.method, r.path, r.auth) for r in routes}
        self.assertIn(("POST", "/auth/logout", "user"), table)
        self.assertIn(("POST", "/auth/pin", "none"), table)
        self.assertIn(("POST", "/auth/admin", "none"), table)
        self.assertIn(("POST", "/donors", "none"), table)
        self.assertIn(("POST", "/donors/search", "none"), table)
        self.assertIn(("PUT", "/admin/donors/{id}/pin", "user"), table)
        self.assertIn(("GET", "/centres", "none"), table)

    def test_every_handler_imports(self):
        for r in load_routes():
            module, func = r.handler.split(":")
            self.assertTrue(callable(getattr(import_module(module), func)), r)

    def test_template_has_no_bare_null(self):
        """CloudFormation refuses a bare ``null`` anywhere in a template ("'null' values are not
        allowed in templates"). ``sam validate`` does not catch it; only creating the change set
        does. The string "null" (quoted, as in ``type: [string, "null"]``) is fine."""
        import re
        from helpers import TEMPLATE
        offenders = []
        for number, line in enumerate(TEMPLATE.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split(" #", 1)[0]
            if code.lstrip().startswith("#"):
                continue
            if re.search(r'(?<!["\w])null(?!["\w])', code):
                offenders.append(f"line {number}: {line.strip()}")
        self.assertEqual(offenders, [])


class ClockTests(unittest.TestCase):
    def test_freezes_and_advances_both_time_sources(self):
        import time
        from utils import dates
        clock = FixedClock(ist(2027, 3, 31, 23, 30)).start()
        try:
            self.assertEqual(int(time.time()), clock.epoch)
            self.assertEqual(dates.today_ist().isoformat(), "2027-03-31")
            clock.advance(minutes=45)
            self.assertEqual(dates.today_ist().isoformat(), "2027-04-01")
            self.assertEqual(int(time.time()), clock.epoch)
        finally:
            clock.stop()
        self.assertNotEqual(int(time.time()), clock.epoch)


class WorldTests(WorldTestCase):
    def test_register_login_and_profile(self):
        reg = self.register_donor("9876500001")
        self.assertEqual(reg["tokens"]["role"], "donor")
        me = self.api.get("/donors/me", token=reg["tokens"]["access_token"])
        self.assertEqual(me.status, 200)
        self.assertEqual(me.body["mobile"], "+919876500001")
        self.assertEqual(me.body["district"]["id"], AREA["district_id"])
        again = self.login("9876500001")
        self.assertTrue(again["has_donor_profile"])
        self.assertEqual(self.user_id(again["access_token"]), self.user_id(reg["tokens"]["access_token"]))

    def test_gateway_behaviour(self):
        self.assertEqual(self.api.get("/donors/me").status, 401)                         # no token
        self.assertEqual(self.api.get("/donors/me", token="not-a-jwt").status, 401)      # bad token
        self.assertEqual(self.api.get("/no/such/route").status, 403)                     # unknown route
        self.assertEqual(self.api.get("/reference/districts").status, 200)               # public

    def test_tokens_expire_with_the_clock(self):
        token = self.register_donor("9876500003")["tokens"]["access_token"]
        self.assertEqual(self.api.get("/donors/me", token=token).status, 200)
        self.clock.advance(minutes=16)
        self.assertEqual(self.api.get("/donors/me", token=token).status, 401)

    def test_staff_helper_gives_admin_role(self):
        admin = self.staff("9876500010", "admin")
        donor = self.register_donor("9876500011")["tokens"]
        self.assertEqual(admin["role"], "admin")
        ok = self.api.get("/admin/donors", token=admin["access_token"], query={"district_id": "ekm"})
        self.assertEqual(ok.status, 200, ok.body)
        denied = self.api.get("/admin/donors", token=donor["access_token"], query={"district_id": "ekm"})
        self.assertEqual(denied.status, 403)

    def test_admin_helper_signs_in_with_password(self):
        body = self.admin()
        self.assertEqual(body["role"], "super_admin")
        self.assertEqual(self.api.get("/admin/settings", token=body["access_token"]).status, 200)

    def test_public_search_helper(self):
        self.register_donor("9876500020")
        self.assertEqual(self.found(), ["Anu Thomas"])

    def test_audit_timestamps_use_the_fixed_clock(self):
        self.register_donor("9876500030")
        created = self.audit("DONOR_CREATED")
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0]["timestamp"].startswith(self.clock.now.strftime("%Y-%m-%dT%H:%M")))

    def test_logs_are_captured_per_test(self):
        self.register_donor("9876500050")
        self.login("9876500050")
        self.assertIn('"message":"login_succeeded"', self.logs())

    def test_settings_helper(self):
        self.set_settings(max_willingness_locations=2)
        from utils import config
        self.assertEqual(config.get_settings()["max_willingness_locations"], 2)

    def test_fast_pin_hash_in_tests(self):
        self.register_donor("9876500060")
        account = next(u for u in self.db.items("users") if not u["user_id"].startswith("MOBILE#"))
        self.assertEqual(account["pin_iterations"], 1000)


class RealPinHashTests(WorldTestCase):
    FAST_PIN_HASH = False

    def test_real_iteration_count_is_stored(self):
        self.register_donor("9876500070")
        account = next(u for u in self.db.items("users") if not u["user_id"].startswith("MOBILE#"))
        self.assertEqual(account["pin_iterations"], 210000)
        self.assertEqual(self.login("9876500070")["role"], "donor")


class IsolationTests(WorldTestCase):
    def test_a_writes(self):
        self.register_donor("9876500040")
        self.assertEqual(len(self.db.items("donors")), 1)

    def test_b_starts_empty(self):
        self.assertEqual(self.db.items("donors"), [])
        self.assertEqual(self.secrets.puts, [])


if __name__ == "__main__":
    unittest.main()
