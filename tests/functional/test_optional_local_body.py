"""Functional tests: the local body (and town) is optional for donors (Change 004, task F.4).

Covers registration with and without a local body, willingness areas (keys,
labels, towns, duplicates, replacing the list), search results for donors
without a local body, "Edit my details" (clear, set, move, blood-group change
in the same request), the administrator's view and correction, and the API
request models in the template.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import io
import re

from helpers import AREA, TEMPLATE, TOWN_ID, WorldTestCase

NO_LB = {"district_id": "ekm", "taluk_id": "ekm-kny"}
MOBILE_A, MOBILE_B, MOBILE_C = "9876500701", "9876500702", "9876500703"


class OptionalLocalBodyCase(WorldTestCase):
    def register_without_local_body(self, mobile=MOBILE_B, name="No Local Body", **extra):
        """A donor in Kanayannur taluk who chose no local body, for the home area and the willingness area."""
        return self.register_donor(mobile, full_name=name, local_body_id=None,
                                   willingness_locations=[dict(NO_LB)], **extra)

    def stored_donor(self, token):
        donor_id = self.user_id(token)
        return donor_id, next(d for d in self.db.items("donors") if d["donor_id"] == donor_id)

    def locations(self, token):
        donor_id = self.user_id(token)
        return [i for i in self.db.items("donor-locations") if i["donor_id"] == donor_id]

    def me(self, token):
        r = self.api.get("/donors/me", token=token)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def put_me(self, token, **fields):
        return self.api.put("/donors/me", {"version": self.me(token)["version"], **fields}, token=token)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

class RegistrationTests(OptionalLocalBodyCase):
    def test_registers_without_a_local_body(self):
        reg = self.register_without_local_body()
        profile = reg["profile"]
        self.assertIsNone(profile["local_body"])
        self.assertEqual(profile["taluk"]["name"], "Kanayannur")
        self.assertEqual([x["local_body_id"] for x in profile["willingness_locations"]], [None])
        _, stored = self.stored_donor(reg["tokens"]["access_token"])
        self.assertNotIn("local_body_id", stored)

    def test_a_missing_field_and_an_explicit_null_are_the_same(self):
        body = {"mobile": MOBILE_C, "pin": "4826", **self.donor_body(willingness_locations=[dict(NO_LB)])}
        del body["local_body_id"]
        r = self.api.post("/donors", body, source_ip=self.next_ip())
        self.assertEqual(r.status, 201, r.body)
        self.assertIsNone(r.body["profile"]["local_body"])

    def test_a_given_local_body_must_belong_to_the_taluk(self):
        body = {"mobile": MOBILE_A, "pin": "4826", **self.donor_body(local_body_id="ekm-lb-alv")}  # Aluva, not Kanayannur
        r = self.api.post("/donors", body, source_ip=self.next_ip())
        self.assertEqual((r.status, r.error_code), (400, "VALIDATION_ERROR"))
        self.assertIn("local_body_id", r.field_errors)
        self.assertEqual(self.db.items("donors"), [])

    def test_district_and_taluk_are_still_required(self):
        body = {"mobile": MOBILE_A, "pin": "4826", **self.donor_body()}
        del body["taluk_id"]
        r = self.api.post("/donors", body, source_ip=self.next_ip())
        self.assertEqual(r.status, 400)
        self.assertIn("taluk_id", r.field_errors)

    def test_donors_with_a_local_body_register_as_before(self):
        reg = self.register_donor(MOBILE_A)
        self.assertEqual(reg["profile"]["local_body"]["name"], "Thrikkakara Municipality")
        _, stored = self.stored_donor(reg["tokens"]["access_token"])
        self.assertEqual(stored["local_body_id"], "ekm-lb-tkk")

    def test_taluk_with_no_local_bodies_at_all(self):
        import load_reference
        load_reference.run("dev", dry_run=False, dynamodb_client=self.db, out=io.StringIO())
        from repositories import reference_repository
        reference_repository.clear_cache()
        r = self.api.get("/reference/local-bodies", query={"district_id": "idk", "taluk_id": "idk-thodupuzha"})
        self.assertEqual(r.body["items"], [])
        reg = self.register_donor(MOBILE_A, district_id="idk", taluk_id="idk-thodupuzha", pin_code="685584",
                                  local_body_id=None,
                                  willingness_locations=[{"district_id": "idk", "taluk_id": "idk-thodupuzha"}])
        self.assertEqual(reg["profile"]["willingness_locations"][0]["label"], "Thodupuzha, Idukki")


# ---------------------------------------------------------------------------
# Willingness areas
# ---------------------------------------------------------------------------

class WillingnessAreaTests(OptionalLocalBodyCase):
    def test_area_without_a_local_body_uses_the_placeholder_in_its_keys(self):
        token = self.register_without_local_body()["tokens"]["access_token"]
        item, = self.locations(token)
        self.assertEqual(item["location_key"], "WILL#ekm#ekm-kny#_#-")
        self.assertEqual(item["area_sort"].split("#")[:3], ["ekm-kny", "_", "-"])
        self.assertNotIn("local_body_id", item)
        self.assertEqual(item["area_label"], "Kanayannur, Ernakulam")

    def test_a_town_needs_a_local_body(self):
        token = self.register_donor(MOBILE_A)["tokens"]["access_token"]
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"],
            "locations": [{**NO_LB, "town_id": TOWN_ID}]}, token=token)
        self.assertEqual(r.status, 400, r.body)
        self.assertEqual(r.field_errors, {"locations[0].town_id": "Choose a local body before choosing a town."})
        # Still fine with the local body.
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"],
            "locations": [{**AREA, "town_id": TOWN_ID}]}, token=token)
        self.assertEqual(r.status, 200, r.body)

    def test_areas_with_and_without_a_local_body_are_different_areas(self):
        token = self.register_donor(MOBILE_A)["tokens"]["access_token"]
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"],
            "locations": [dict(AREA), dict(NO_LB), {**NO_LB, "local_body_id": None}]}, token=token)
        self.assertEqual(r.status, 400, r.body)  # the last two are the same area
        self.assertEqual(list(r.field_errors), ["locations[2]"])
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"], "locations": [dict(AREA), dict(NO_LB)]}, token=token)
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(sorted(i["location_key"] for i in self.locations(token)),
                         ["WILL#ekm#ekm-kny#_#-", "WILL#ekm#ekm-kny#ekm-lb-tkk#-"])
        self.assertEqual([x["local_body_id"] for x in r.body["willingness_locations"]], ["ekm-lb-tkk", None])

    def test_replacing_an_area_with_one_without_a_local_body(self):
        token = self.register_donor(MOBILE_A)["tokens"]["access_token"]
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"], "locations": [dict(NO_LB)]}, token=token)
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual([i["location_key"] for i in self.locations(token)], ["WILL#ekm#ekm-kny#_#-"])
        self.assertEqual(self.audit("WILLINGNESS_UPDATED")[-1]["details"], {"count": 1, "added": 1, "removed": 1})

    def test_a_local_body_from_another_taluk_is_refused_in_an_area(self):
        token = self.register_donor(MOBILE_A)["tokens"]["access_token"]
        r = self.api.put("/donors/me/willingness-locations", {
            "version": self.me(token)["version"],
            "locations": [{**NO_LB, "local_body_id": "ekm-lb-alv"}]}, token=token)
        self.assertEqual(r.status, 400)
        self.assertIn("locations[0].local_body_id", r.field_errors)


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

class SearchTests(OptionalLocalBodyCase):
    def setUp(self):
        super().setUp()
        self.register_donor(MOBILE_A, full_name="With Local Body")
        self.register_without_local_body(MOBILE_B, "No Local Body")

    def test_a_local_body_search_lists_the_matching_donor_first_then_the_taluk(self):
        r = self.search()  # AREA: Kanayannur taluk, Thrikkakara local body
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual([x["name"] for x in r.body["results"]], ["With Local Body", "No Local Body"])
        self.assertEqual(r.body["results"][1]["area"], "Kanayannur, Ernakulam")
        self.assertEqual({x["match"] for x in r.body["results"]}, {"area"})

    def test_a_search_without_a_local_body_finds_both(self):
        r = self.search(area={"district_id": "ekm", "taluk_id": "ekm-kny"})
        self.assertEqual(sorted(x["name"] for x in r.body["results"]), ["No Local Body", "With Local Body"])
        r = self.search(area={"district_id": "ekm"})
        self.assertEqual(sorted(x["name"] for x in r.body["results"]), ["No Local Body", "With Local Body"])

    def test_a_search_in_another_local_body_of_the_taluk_still_finds_the_donor_without_one(self):
        r = self.search(area={"district_id": "ekm", "taluk_id": "ekm-kny", "local_body_id": "ekm-lb-kochi"})
        self.assertEqual(sorted(x["name"] for x in r.body["results"]), ["No Local Body", "With Local Body"])

    def test_results_never_show_the_placeholder(self):
        r = self.search()
        self.assertNotIn('"_"', str(r.body))
        self.assertNotIn("local_body_id", str(r.body))

    def test_index_keys_are_decoded_with_and_without_a_local_body(self):
        """The by-area index projects keys only, so search decodes each donor's area from ``area_sort``."""
        from services import search_service as s
        without = s.location_from_index({"bg_district": "O_POS#ekm", "area_sort": "ekm-kny#_#-#donor-1", "area_label": "A"})
        with_lb = s.location_from_index({"bg_district": "O_POS#ekm", "area_sort": "ekm-kny#ekm-lb-tkk#-#donor-2", "area_label": "B"})
        self.assertEqual((without["local_body_id"], without["taluk_id"], without["donor_id"]), (None, "ekm-kny", "donor-1"))
        self.assertEqual((with_lb["local_body_id"], with_lb["donor_id"]), ("ekm-lb-tkk", "donor-2"))
        chosen = s.AreaCriteria("ekm", "ekm-kny", "ekm-lb-tkk")
        self.assertEqual(s.area_tier(with_lb, chosen), "local_body")
        self.assertEqual(s.area_tier(without, chosen), "taluk")
        self.assertEqual(s.area_tier(without, s.AreaCriteria("ekm", "ekm-kny")), "taluk")
        self.assertEqual(s.area_tier(without, s.AreaCriteria("ekm", "ekm-alv")), "district")
        self.assertIsNone(s.area_tier(without, s.AreaCriteria("kkd")))


# ---------------------------------------------------------------------------
# Edit my details
# ---------------------------------------------------------------------------

class UpdateTests(OptionalLocalBodyCase):
    def setUp(self):
        super().setUp()
        self.token = self.register_donor(MOBILE_A)["tokens"]["access_token"]
        self.donor_id = self.user_id(self.token)

    def test_clear_set_and_clear_again(self):
        r = self.put_me(self.token, local_body_id=None)
        self.assertEqual(r.status, 200, r.body)
        self.assertIsNone(r.body["local_body"])
        _, stored = self.stored_donor(self.token)
        self.assertNotIn("local_body_id", stored)
        self.assertEqual(self.audit("DONOR_UPDATED")[-1]["details"]["fields"], ["local_body_id"])

        r = self.put_me(self.token, local_body_id="ekm-lb-tkk")
        self.assertEqual((r.status, r.body["local_body"]["id"]), (200, "ekm-lb-tkk"))
        self.assertEqual(self.stored_donor(self.token)[1]["local_body_id"], "ekm-lb-tkk")

    def test_clearing_nothing_changes_nothing(self):
        self.put_me(self.token, local_body_id=None)
        before = self.me(self.token)
        r = self.put_me(self.token, local_body_id=None)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["version"], before["version"])

    def test_clearing_marks_verified_coordinates_unverified(self):
        self.db.tables["kbdc-dev-donors"][(self.donor_id,)]["residence_coords"] = {"lat": 10.01, "lng": 76.35, "verified": True}
        self.assertTrue(self.me(self.token)["coordinates_verified"])
        self.assertEqual(self.put_me(self.token, local_body_id=None).status, 200)
        self.assertFalse(self.me(self.token)["coordinates_verified"])

    def test_moving_to_another_taluk_needs_a_matching_or_no_local_body(self):
        r = self.put_me(self.token, taluk_id="ekm-alv")  # keeps Thrikkakara, which is not in Aluva taluk
        self.assertEqual(r.status, 400)
        self.assertIn("local_body_id", r.field_errors)
        r = self.put_me(self.token, taluk_id="ekm-alv", local_body_id=None)
        self.assertEqual((r.status, r.body["taluk"]["id"], r.body["local_body"]), (200, "ekm-alv", None))
        r = self.put_me(self.token, local_body_id="ekm-lb-alv")
        self.assertEqual((r.status, r.body["local_body"]["id"]), (200, "ekm-lb-alv"))

    def test_a_local_body_of_another_taluk_is_refused(self):
        r = self.put_me(self.token, local_body_id="ekm-lb-alv")
        self.assertEqual(r.status, 400)
        self.assertIn("local_body_id", r.field_errors)
        self.assertEqual(self.stored_donor(self.token)[1]["local_body_id"], "ekm-lb-tkk")

    def test_clearing_and_changing_blood_group_in_one_request(self):
        r = self.put_me(self.token, blood_group="B_NEG", local_body_id=None)
        self.assertEqual(r.status, 200, r.body)
        _, stored = self.stored_donor(self.token)
        self.assertEqual(stored["blood_group"], "B_NEG")
        self.assertNotIn("local_body_id", stored)
        self.assertEqual({i["bg_district"] for i in self.locations(self.token)}, {"B_NEG#ekm"})

    def test_blood_group_change_rekeys_an_area_without_a_local_body(self):
        token = self.register_without_local_body()["tokens"]["access_token"]
        self.assertEqual(self.put_me(token, blood_group="A_POS").status, 200)
        item, = self.locations(token)
        self.assertEqual((item["bg_district"], item["location_key"]), ("A_POS#ekm", "WILL#ekm#ekm-kny#_#-"))
        self.assertEqual(self.found(blood_group="A_POS", area={"district_id": "ekm", "taluk_id": "ekm-kny"}),
                         ["No Local Body"])


# ---------------------------------------------------------------------------
# Administrator
# ---------------------------------------------------------------------------

class AdminTests(OptionalLocalBodyCase):
    def setUp(self):
        super().setUp()
        self.token = self.register_without_local_body()["tokens"]["access_token"]
        self.donor_id = self.user_id(self.token)
        self.admin_token = self.admin()["access_token"]

    def view(self):
        r = self.api.get(f"/admin/donors/{self.donor_id}", token=self.admin_token)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def correct(self, **fields):
        return self.api.put(f"/admin/donors/{self.donor_id}",
                            {"version": self.view()["version"], "reason": "Correction", **fields}, token=self.admin_token)

    def test_view_of_a_donor_without_a_local_body(self):
        view = self.view()
        self.assertIsNone(view["local_body"])
        self.assertEqual([x["local_body_id"] for x in view["willingness_locations"]], [None])

    def test_the_donor_list_shows_a_donor_without_a_local_body(self):
        r = self.api.get("/admin/donors", token=self.admin_token, query={"district_id": "ekm"})
        self.assertEqual(r.status, 200, r.body)
        row, = r.body["donors"]
        self.assertIsNone(row["local_body_id"])
        self.assertEqual(row["taluk_id"], "ekm-kny")

    def test_set_and_clear_the_local_body(self):
        r = self.correct(local_body_id="ekm-lb-tkk")
        self.assertEqual((r.status, r.body["fields"]), (200, ["local_body_id"]))
        self.assertEqual(self.view()["local_body"]["id"], "ekm-lb-tkk")
        r = self.correct(local_body_id=None)
        self.assertEqual((r.status, r.body["fields"]), (200, ["local_body_id"]))
        self.assertIsNone(self.view()["local_body"])
        self.assertEqual(self.audit("DONOR_CORRECTED")[-1]["details"]["reason"], "Correction")

    def test_a_wrong_local_body_is_refused(self):
        r = self.correct(local_body_id="ekm-lb-alv")
        self.assertEqual(r.status, 400)
        self.assertIn("local_body_id", r.field_errors)

    def test_deleting_a_donor_without_a_local_body(self):
        r = self.api.request("DELETE", f"/admin/donors/{self.donor_id}", {"reason": "Test", "confirm": "DELETE"},
                             token=self.admin_token)
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(self.locations(self.token), [])


# ---------------------------------------------------------------------------
# API request models in the template
# ---------------------------------------------------------------------------

class TemplateModelTests(OptionalLocalBodyCase):
    SEED_REFERENCE = False

    def test_no_request_model_requires_a_local_body(self):
        text = TEMPLATE.read_text(encoding="utf-8")
        required = re.findall(r"required:\s*\[([^\]]*)\]", text)
        offenders = [r for r in required if "local_body_id" in r]
        self.assertEqual(offenders, [])

    def test_the_donor_models_allow_a_null_local_body(self):
        text = TEMPLATE.read_text(encoding="utf-8")
        for model in ("DonorCreateRequest", "DonorUpdateRequest", "AdminDonorUpdateRequest"):
            start = text.index(f"        {model}:")
            # The model ends at the next line indented exactly 8 spaces that names another model.
            block = re.split(r"\n        [A-Za-z]+:\n", text[start:], maxsplit=1)[0]
            self.assertRegex(block, r'local_body_id: \{type: \[string, "null"\]', model)


if __name__ == "__main__":
    import unittest
    unittest.main()
