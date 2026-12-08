"""Donor tests (task 16.3, updated for Change 001 in C.7; Req 2, 4, 6, 7).

Covers public donor registration (mobile number and PIN, validation, privacy
notice, area and PIN-code checks, questionnaire, one profile per number,
per-IP limit), viewing and updating the donor's own profile, willingness
locations, consent withdrawal and self-deactivation. Search visibility is
checked through the public search endpoint.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import json

from helpers import AREA, DEFAULT_PIN, OTHER_AREA, TOWN_ID, WorldTestCase

DONOR = "9876500101"
SECOND = "9876500102"
ADMIN = "9876500201"


class DonorTestCase(WorldTestCase):
    def me(self, token: str) -> dict:
        r = self.api.get("/donors/me", token=token)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def update(self, token: str, **fields):
        version = self.me(token)["version"]
        return self.api.put("/donors/me", {"version": version, **fields}, token=token)

    def register_raw(self, mobile=DONOR, pin=DEFAULT_PIN, ip=None, **overrides):
        body = self.donor_body(**overrides)
        if mobile is not None:
            body["mobile"] = mobile
        if pin is not None:
            body["pin"] = pin
        return self.api.post("/donors", body, source_ip=ip or self.next_ip())

    def register_error(self, mobile=DONOR, pin=DEFAULT_PIN, **overrides):
        """Try to register; expect 400 and nothing written. Returns the field errors."""
        before = len(self.db.items("donors"))
        r = self.register_raw(mobile, pin, **overrides)
        self.assertEqual((r.status, r.error_code), (400, "VALIDATION_ERROR"), r.body)
        self.assertEqual(len(self.db.items("donors")), before)
        return r.field_errors

    def no_profile_token(self) -> str:
        """A signed-in account without a donor profile (only staff accounts can be like this)."""
        return self.staff(ADMIN, "admin")["access_token"]

    def donor_key(self, token: str) -> tuple:
        return (self.user_id(token),)


# ---------------------------------------------------------------------------
# Public registration (Req 2 and its Change 001 block)
# ---------------------------------------------------------------------------

class RegistrationTests(DonorTestCase):
    def test_successful_registration(self):
        result = self.register_donor(DONOR)
        profile, tokens = result["profile"], result["tokens"]
        self.assertEqual(set(tokens), {"access_token", "refresh_token", "expires_in", "role"})
        self.assertEqual(tokens["role"], "donor")
        self.assertEqual(profile["mobile"], "+919876500101")
        self.assertEqual(profile["blood_group"], {"code": "O_POS", "label": "O+"})
        self.assertEqual(profile["local_body"]["name"], "Thrikkakara Municipality")
        self.assertEqual(profile["availability"], "available")
        self.assertTrue(profile["searchable"])
        self.assertEqual((profile["not_listed_reasons"], profile["version"]), ([], 1))
        self.assertEqual(len(profile["willingness_locations"]), 1)
        self.assertEqual(self.me(tokens["access_token"])["full_name"], "Anu Thomas")
        stored = self.db.items("donors")[0]
        self.assertEqual(stored["donor_id"], self.user_id(tokens["access_token"]))
        self.assertEqual(stored["privacy_notice"]["version"], "2026-01")
        self.assertEqual(stored["listing_consent"]["notice_version"], "2026-01")
        self.assertEqual(len(self.db.items("donor-locations")), 1)
        self.assertEqual({e["action"] for e in self.audit()}, {"ACCOUNT_CREATED", "DONOR_CREATED"})
        details = json.dumps(self.audit("DONOR_CREATED")[0]["details"])
        self.assertNotIn("9876500101", details)
        self.assertNotIn("Anu", details)
        self.assertEqual(self.found(), ["Anu Thomas"])
        self.assertTrue(self.login(DONOR)["has_donor_profile"])

    def test_pin_is_stored_only_as_a_hash(self):
        self.register_donor(DONOR, pin="4826")
        account = next(u for u in self.db.items("users") if not u["user_id"].startswith("MOBILE#"))
        self.assertTrue(account["pin_hash"] and account["pin_salt"] and account["pin_set_at"])
        self.assertNotIn("pin", account)
        everything = json.dumps([self.db.items(t) for t in ("users", "donors", "security", "audit")], default=str)
        self.assertNotIn('"4826"', everything + self.logs())

    def test_mobile_and_pin_are_required_and_checked(self):
        errors = self.register_error(mobile=None, pin=None)
        self.assertEqual((errors.get("mobile"), errors.get("pin")), ("This field is required.", "This field is required."))
        self.assertIn("mobile", self.register_error(mobile="12345"))
        cases = {"12a4": "4 to 6", "123": "4 to 6", "1234567": "4 to 6", "1111": "easy", "1234": "easy",
                 "654321": "easy", "０１２３": "4 to 6"}
        for value, word in cases.items():
            self.assertIn(word, self.register_error(pin=value).get("pin", ""), value)
        self.assertIn("pin", self.register_error(pin=4826))

    def test_mobile_number_is_normalised(self):
        profile = self.register_donor("+91 98765-00101")["profile"]
        self.assertEqual(profile["mobile"], "+919876500101")

    def test_coordinates_are_not_accepted_from_the_body(self):
        errors = self.register_error(lat=10.0, lng=76.3, residence_coords={"lat": 10})
        for field in ("lat", "lng", "residence_coords"):
            self.assertEqual(errors.get(field), "Unknown field.", field)

    def test_every_field_error_is_reported_at_once(self):
        errors = self.register_error(pin="1", full_name="1", address="abc", pin_code="12345", blood_group=None,
                                     listing_consent="yes", privacy_notice_version="")
        self.assertEqual(set(errors), {"pin", "full_name", "address", "pin_code", "blood_group", "listing_consent",
                                       "privacy_notice_version"})

    def test_missing_body_and_wrong_types(self):
        self.assertEqual(self.api.post("/donors", source_ip=self.next_ip()).status, 400)
        self.assertEqual(self.api.post("/donors", raw_body="[]", source_ip=self.next_ip()).status, 400)
        r = self.api.post("/donors", {}, source_ip=self.next_ip())
        self.assertEqual(r.status, 400)
        self.assertTrue({"mobile", "pin", "full_name"} <= set(r.field_errors))

    def test_privacy_notice_must_be_accepted(self):
        self.assertEqual(set(self.register_error(privacy_notice_accepted=False)), {"privacy_notice_accepted"})

    def test_area_hierarchy_is_checked(self):
        self.assertIn("taluk_id", self.register_error(taluk_id="kkd-kkd"))
        self.assertIn("local_body_id", self.register_error(local_body_id="ekm-lb-alv"))  # Aluva is not in Kanayannur
        self.assertIn("district_id", self.register_error(district_id="xyz"))

    def test_pin_code_must_match_the_district(self):
        self.assertEqual(set(self.register_error(pin_code="673001")), {"pin_code"})  # mapped to Kozhikode
        self.assertEqual(self.register_donor(DONOR, pin_code="682999")["profile"]["pin_code"], "682999")  # unmapped

    def test_unknown_blood_group(self):
        self.assertIn("blood_group", self.register_error(blood_group="O_PLUS"))

    def test_one_profile_per_mobile_number(self):
        self.register_donor(DONOR)
        r = self.register_raw(mobile="+919876500101", full_name="Someone Else")
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertIn("Edit my details", r.body["error"]["message"])
        self.assertEqual(len(self.db.items("donors")), 1)
        self.assertEqual(self.found(), ["Anu Thomas"])

    def test_registration_limit_per_ip(self):
        ip = "198.51.100.40"
        for i in range(10):
            self.assertEqual(self.register_raw(mobile=f"98765{20000 + i}", ip=ip).status, 201, i)
        r = self.register_raw(mobile="9876529999", ip=ip)
        self.assertEqual((r.status, r.error_code), (429, "RATE_LIMITED"))
        self.assertEqual(self.register_raw(mobile="9876529999").status, 201)  # another IP

    def test_invalid_attempts_count_towards_the_limit(self):
        ip = "198.51.100.41"
        for _ in range(10):
            self.assertEqual(self.register_raw(pin="1111", ip=ip).status, 400)
        self.assertEqual(self.register_raw(ip=ip).status, 429)

    def test_consent_may_be_refused_at_registration(self):
        profile = self.register_donor(DONOR, listing_consent=False, contact_consent=False)["profile"]
        self.assertFalse(profile["searchable"])
        self.assertEqual(profile["not_listed_reasons"], ["no_listing_consent", "no_contact_consent"])
        self.assertEqual(self.found(), [])

    def test_unavailable_at_registration_is_not_listed(self):
        profile = self.register_donor(DONOR, availability="unavailable")["profile"]
        self.assertEqual(profile["not_listed_reasons"], ["unavailable"])
        self.assertEqual(self.found(), [])

    def test_willingness_rules_at_registration(self):
        self.assertIn("willingness_locations", self.register_error(willingness_locations=[]))
        self.assertIn("willingness_locations", self.register_error(willingness_locations=[dict(AREA, town_id=None)] * 6))
        errors = self.register_error(willingness_locations=[dict(AREA, town_id=None), dict(AREA, town_id=None)])
        self.assertIn("willingness_locations[1]", errors)
        errors = self.register_error(willingness_locations=[dict(AREA, town_id=None), dict(AREA, town_id="ekm-town-edappally")])
        self.assertIn("willingness_locations[1].town_id", errors)  # Edappally is in Kochi Corporation
        self.assertIn("willingness_locations[0].taluk_id", self.register_error(willingness_locations=[{"district_id": "ekm"}]))

    def test_town_level_willingness_location(self):
        profile = self.register_donor(DONOR, willingness_locations=[dict(AREA, town_id=TOWN_ID)])["profile"]
        self.assertEqual(profile["willingness_locations"][0]["town_id"], TOWN_ID)
        self.assertIn("Kakkanad", profile["willingness_locations"][0]["label"])

    def test_names_in_malayalam_and_control_characters(self):
        self.assertEqual(self.register_donor(DONOR, full_name="അനു തോമസ്")["profile"]["full_name"], "അനു തോമസ്")
        other = self.register_donor(SECOND, full_name="Anu\n\tMaria", address="Flat 3,\r\nMG Road")["profile"]
        self.assertEqual((other["full_name"], other["address"]), ("Anu Maria", "Flat 3, MG Road"))
        self.assertIn("full_name", self.register_error(mobile="9876500103", full_name="<script>"))

    def test_questionnaire_is_checked_against_the_active_version(self):
        self.assertIn("questionnaire.version", self.register_error(questionnaire={"version": 9, "answers": {}}))
        self.assertIn("questionnaire.answers.weight_ok",
                      self.register_error(questionnaire={"version": 1, "answers": {"weight_ok": True}}))
        self.assertIn("questionnaire", self.register_error(questionnaire={"version": 1, "answers": {}, "extra": 1}))

    def test_required_question_in_a_new_questionnaire_version(self):
        admin = self.admin()["access_token"]
        r = self.api.post("/admin/reference/questionnaire", {"active": True, "questions": [
            {"id": "weight_ok", "label": "Do you weigh at least 45 kg?", "type": "yes_no", "required": True}]},
            token=admin)
        self.assertEqual(r.status, 201, r.body)
        self.assertEqual(self.api.get("/reference/questionnaire").body["questionnaire"]["version"], 2)
        errors = self.register_error(questionnaire={"version": 2, "answers": {}})
        self.assertEqual(errors["questionnaire.answers.weight_ok"], "This question is required.")
        errors = self.register_error(questionnaire={"version": 2, "answers": {"weight_ok": True}})
        self.assertEqual(errors["questionnaire.answers.weight_ok"], "Answer yes or no.")
        self.assertIn("questionnaire.version", self.register_error(questionnaire={"version": 1, "answers": {}}))
        profile = self.register_donor(DONOR, questionnaire={"version": 2, "answers": {"weight_ok": "yes"}})["profile"]
        self.assertEqual(profile["questionnaire"], {"version": 2, "answers": {"weight_ok": "yes"}})


# ---------------------------------------------------------------------------
# Own profile: view and update (Req 4)
# ---------------------------------------------------------------------------

class ProfileTests(DonorTestCase):
    def test_view_own_profile_only(self):
        a = self.register_donor(DONOR)["tokens"]["access_token"]
        b = self.register_donor(SECOND, full_name="Beena Paul")["tokens"]["access_token"]
        self.assertEqual(self.me(a)["full_name"], "Anu Thomas")
        self.assertEqual(self.me(b)["full_name"], "Beena Paul")
        self.assertEqual(self.api.get(f"/admin/donors/{self.user_id(b)}", token=a).status, 403)
        self.assertEqual(self.api.get(f"/donors/{self.user_id(b)}", token=a).status, 403)  # no such route

    def test_account_without_profile_gets_404(self):
        token = self.no_profile_token()
        r = self.api.get("/donors/me", token=token)
        self.assertEqual((r.status, r.error_code), (404, "NOT_FOUND"))
        self.assertEqual(self.api.put("/donors/me", {"version": 1, "full_name": "Nobody"}, token=token).status, 404)

    def test_partial_update_bumps_version_and_is_audited(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.update(token, full_name="Anu Maria Thomas")
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual((r.body["full_name"], r.body["version"]), ("Anu Maria Thomas", 2))
        self.assertEqual(r.body["address"], "House 12, Example Road")
        updated, = self.audit("DONOR_UPDATED")
        self.assertEqual(updated["details"]["fields"], ["full_name"])
        self.assertNotIn("Anu", json.dumps(updated["details"]))
        self.assertEqual(self.found(), ["Anu Maria Thomas"])

    def test_stale_version_is_refused(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, full_name="First Change").status, 200)
        r = self.api.put("/donors/me", {"version": 1, "full_name": "Second Change"}, token=token)
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertEqual(self.me(token)["full_name"], "First Change")

    def test_invalid_updates(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, mobile="9999999999").field_errors.get("mobile"), "Unknown field.")
        self.assertEqual(self.update(token, pin="7391").field_errors.get("pin"), "Unknown field.")
        self.assertEqual(self.update(token).status, 400)
        self.assertIn("version", self.api.put("/donors/me", {"full_name": "No Version"}, token=token).field_errors)
        self.assertEqual(set(self.update(token, pin_code="1", availability="maybe").field_errors), {"pin_code", "availability"})
        self.assertEqual(self.me(token)["version"], 1)

    def test_unchanged_values_write_nothing(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.update(token, full_name="Anu Thomas", listing_consent=True)
        self.assertEqual((r.status, r.body["version"]), (200, 1))
        self.assertEqual((self.audit("DONOR_UPDATED"), self.audit("CONSENT_CHANGED")), ([], []))

    def test_area_and_pin_changes_are_validated(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.update(token, district_id="kkd")
        self.assertEqual(r.status, 400)
        self.assertTrue({"taluk_id", "local_body_id"} & set(r.field_errors))
        self.assertEqual(set(self.update(token, pin_code="673001").field_errors), {"pin_code"})
        r = self.update(token, **OTHER_AREA, pin_code="673001")
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.body["district"]["name"], "Kozhikode")

    def test_blood_group_change_rekeys_search(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, blood_group="B_NEG").status, 200)
        self.assertEqual({i["bg_district"] for i in self.db.items("donor-locations")}, {"B_NEG#ekm"})
        self.assertEqual(self.found(blood_group="O_POS"), [])
        self.assertIn("Anu Thomas", self.found(blood_group="B_NEG"))
        self.assertEqual(self.audit("DONOR_UPDATED")[0]["details"]["blood_group"], {"old": "O_POS", "new": "B_NEG"})

    def test_address_change_marks_verified_coordinates_unverified(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.db.tables["kbdc-dev-donors"][self.donor_key(token)]["residence_coords"] = {"lat": 10.01, "lng": 76.35, "verified": True}
        self.assertTrue(self.me(token)["coordinates_verified"])
        self.assertEqual(self.update(token, address="House 14, New Road").status, 200)
        self.assertFalse(self.me(token)["coordinates_verified"])
        self.assertTrue(self.audit("DONOR_UPDATED")[0]["details"]["residence_coordinates_unverified"])

    def test_availability_controls_search_visibility(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, availability="unavailable").status, 200)
        self.assertEqual(self.me(token)["not_listed_reasons"], ["unavailable"])
        self.assertEqual(self.found(), [])
        self.assertEqual(self.update(token, availability="available").status, 200)
        self.assertEqual(self.found(), ["Anu Thomas"])
        # Both updates can share a millisecond timestamp, so compare without order.
        details = [e["details"]["availability"] for e in self.audit("DONOR_UPDATED")]
        self.assertCountEqual(details, [{"old": "available", "new": "unavailable"}, {"old": "unavailable", "new": "available"}])


# ---------------------------------------------------------------------------
# Willingness locations (Req 6)
# ---------------------------------------------------------------------------

class WillingnessTests(DonorTestCase):
    def replace(self, token: str, locations, version=None):
        version = self.me(token)["version"] if version is None else version
        return self.api.put("/donors/me/willingness-locations", {"version": version, "locations": locations}, token=token)

    def test_replace_moves_the_donor_between_areas(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.replace(token, [dict(OTHER_AREA, town_id=None)])
        self.assertEqual((r.status, r.body["version"]), (200, 2))
        self.assertEqual([l["district_id"] for l in r.body["willingness_locations"]], ["kkd"])
        self.assertEqual(self.found(area=OTHER_AREA), ["Anu Thomas"])
        self.assertEqual(self.found(), [])
        self.assertEqual(len(self.db.items("donor-locations")), 1)
        self.assertEqual(self.audit("WILLINGNESS_UPDATED")[0]["details"], {"count": 1, "added": 1, "removed": 1})

    def test_several_locations(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.replace(token, [dict(AREA, town_id=None), dict(AREA, town_id=TOWN_ID), dict(OTHER_AREA, town_id=None)])
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(len(self.me(token)["willingness_locations"]), 3)
        self.assertEqual(self.found(), ["Anu Thomas"])  # one result per donor
        self.assertEqual(self.found(area=OTHER_AREA), ["Anu Thomas"])

    def test_invalid_lists_are_refused_and_nothing_changes(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        cases = {
            "empty": ([], "locations"),
            "too many": ([dict(AREA, town_id=None)] * 6, "locations"),
            "duplicate": ([dict(AREA, town_id=None), dict(AREA, town_id=None)], "locations[1]"),
            "wrong taluk": ([dict(AREA, taluk_id="kkd-kkd")], "locations[0].taluk_id"),
            "not a list": ({"district_id": "ekm"}, "locations"),
        }
        for name, (locations, field) in cases.items():
            r = self.replace(token, locations)
            self.assertEqual(r.status, 400, name)
            self.assertIn(field, r.field_errors, name)
        self.assertEqual(self.me(token)["version"], 1)
        self.assertEqual(self.found(), ["Anu Thomas"])

    def test_limit_follows_the_platform_setting(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.set_settings(max_willingness_locations=2)
        r = self.replace(token, [dict(AREA, town_id=None), dict(AREA, town_id=TOWN_ID), dict(OTHER_AREA, town_id=None)])
        self.assertEqual(r.field_errors.get("locations"), "Add no more than 2 locations.")

    def test_stale_version_and_missing_profile(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, full_name="Changed Name").status, 200)
        r = self.replace(token, [dict(OTHER_AREA, town_id=None)], version=1)
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertEqual(self.replace(self.no_profile_token(), [dict(AREA, town_id=None)], version=1).status, 404)

    def test_verified_coordinates_are_kept_for_unchanged_locations(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        (_key, item), = self.db.tables["kbdc-dev-donor-locations"].items()
        item.update({"lat": 10.01, "lng": 76.35, "coords_source": "admin", "coords_verified_by": "x",
                     "coords_verified_at": "2027-05-01T00:00:00.000Z"})
        r = self.replace(token, [dict(AREA, town_id=None), dict(OTHER_AREA, town_id=None)])
        self.assertEqual(r.status, 200, r.body)
        verified = {l["district_id"]: l["coordinates_verified"] for l in r.body["willingness_locations"]}
        self.assertEqual(verified, {"ekm": True, "kkd": False})


# ---------------------------------------------------------------------------
# Consent and deactivation (Req 7 and its Change 001 block, Req 4.6)
# ---------------------------------------------------------------------------

class ConsentTests(DonorTestCase):
    def test_withdrawing_listing_consent_removes_the_donor_from_search(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.found(), ["Anu Thomas"])
        r = self.update(token, listing_consent=False)
        self.assertEqual(r.status, 200, r.body)
        self.assertFalse(r.body["listing_consent"]["granted"])
        self.assertEqual(r.body["not_listed_reasons"], ["no_listing_consent"])
        self.assertEqual(self.found(), [])
        event, = self.audit("CONSENT_CHANGED")
        self.assertEqual(event["details"], {"consent": "listing_consent", "granted": False, "notice_version": "2026-01"})

    def test_withdrawing_contact_consent_removes_the_donor_from_search(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, contact_consent=False).status, 200)
        self.assertEqual(self.found(), [])
        self.assertEqual(self.me(token)["not_listed_reasons"], ["no_contact_consent"])

    def test_consent_can_be_given_again_with_a_new_timestamp(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        first_at = self.me(token)["listing_consent"]["at"]
        self.update(token, listing_consent=False)
        self.clock.advance(minutes=5)
        r = self.update(token, listing_consent=True, privacy_notice_version="2026-02")
        self.assertEqual(r.status, 200, r.body)
        self.assertTrue(r.body["listing_consent"]["granted"])
        self.assertNotEqual(r.body["listing_consent"]["at"], first_at)
        self.assertEqual(self.found(), ["Anu Thomas"])
        events = sorted(self.audit("CONSENT_CHANGED"), key=lambda e: e["timestamp"])
        self.assertEqual([e["details"]["granted"] for e in events], [False, True])
        self.assertEqual(self.db.items("donors")[0]["listing_consent"]["notice_version"], "2026-02")

    def test_withdrawing_both_consents_in_one_update(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.update(token, listing_consent=False, contact_consent=False).status, 200)
        self.assertEqual(len(self.audit("CONSENT_CHANGED")), 2)
        self.assertEqual(self.found(), [])

    def test_administrator_cannot_change_consent(self):
        donor = self.register_donor(DONOR)["tokens"]["access_token"]
        admin = self.admin()["access_token"]
        r = self.api.put(f"/admin/donors/{self.user_id(donor)}",
                         {"version": 1, "reason": "Asked by phone", "listing_consent": False}, token=admin)
        self.assertEqual(r.status, 400)
        self.assertIn("listing_consent", r.field_errors)
        self.assertTrue(self.me(donor)["listing_consent"]["granted"])

    def test_deactivation_needs_confirmation(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertIn("confirm", self.api.post("/donors/me/deactivate", {"confirm": False}, token=token).field_errors)
        self.assertEqual(self.api.post("/donors/me/deactivate", {}, token=token).status, 400)
        self.assertEqual(self.me(token)["account_status"], "active")

    def test_deactivation_ends_sessions_and_listing_but_keeps_data(self):
        tokens = self.register_donor(DONOR)["tokens"]
        self.assertEqual(self.api.post("/donors/me/deactivate", {"confirm": True}, token=tokens["access_token"]).status, 204)
        self.assertEqual(self.api.get("/donors/me", token=tokens["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": tokens["refresh_token"]}).status, 401)
        self.assertEqual(self.found(), [])
        stored = self.db.items("donors")[0]
        self.assertEqual((stored["account_status"], stored["full_name"]), ("deactivated", "Anu Thomas"))
        self.assertEqual(len(self.db.items("donor-locations")), 1)
        self.assertEqual(self.audit("ACCOUNT_DEACTIVATED")[0]["details"], {"by": "self"})
        # Signing in again is refused (reactivation is open decision OD-12) and the number stays taken.
        r = self.api.post("/auth/pin", {"mobile": DONOR, "pin": DEFAULT_PIN}, source_ip=self.next_ip())
        self.assertEqual(r.status, 401)
        self.assertEqual(self.register_raw().status, 409)

    def test_deactivation_without_profile(self):
        r = self.api.post("/donors/me/deactivate", {"confirm": True}, token=self.no_profile_token())
        self.assertEqual(r.status, 404)


if __name__ == "__main__":
    import unittest
    unittest.main()
