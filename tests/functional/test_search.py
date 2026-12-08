"""Public donor search tests (task 16.4, rewritten for Change 001 in C.7; Req 8, 9 and their Change 001 blocks).

Covers blood group and area search (exact blood group, area tiers,
validation), paging with signed page tokens, radius search with fallback,
and contact visibility: search needs no sign-in and has no reveal limit,
but shows only consenting, available, active donors, only the allowed
fields, and every page that shows contacts is audited (fail closed).

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import base64
import json
from unittest import mock

from helpers import AREA, OTHER_AREA, TOWN_ID, WorldTestCase

RESULT_KEYS = {"name", "phone", "area", "match", "distance"}
KOCHI_CORP = {"district_id": "ekm", "taluk_id": "ekm-kny", "local_body_id": "ekm-lb-kochi"}
ALUVA = {"district_id": "ekm", "taluk_id": "ekm-alv", "local_body_id": "ekm-lb-alv"}
KAKKANAD = (10.0159, 76.3419)


def letters(i: int) -> str:
    """AA, AB, ... (donor names may not contain digits)."""
    return chr(65 + i // 26) + chr(65 + i % 26)


class SearchTestCase(WorldTestCase):
    _n = 0

    def donor(self, name: str, area=AREA, town_id=None, **overrides) -> str:
        """Register a donor with one willingness location; returns the donor ID."""
        SearchTestCase._n += 1
        mobile = f"98765{10000 + SearchTestCase._n:05d}"[-10:]
        if area["district_id"] == "kkd":
            overrides.setdefault("pin_code", "673001")
        result = self.register_donor(mobile, full_name=name, **area,
                                     willingness_locations=[dict(area, town_id=town_id)], **overrides)
        return self.user_id(result["tokens"]["access_token"])

    def names(self, r) -> list:
        self.assertEqual(r.status, 200, r.body)
        return [x["name"] for x in r.body["results"]]


# ---------------------------------------------------------------------------
# Blood group and area search (Req 8)
# ---------------------------------------------------------------------------

class AreaSearchTests(SearchTestCase):
    def test_search_needs_no_token(self):
        self.donor("Anu Thomas")
        r = self.search()
        self.assertEqual(self.names(r), ["Anu Thomas"])
        self.assertEqual(set(r.body), {"results", "notices", "next_page_token"})
        self.assertNotIn("contacts_remaining", r.body)

    def test_exact_blood_group_only(self):
        self.donor("Anu Thomas", blood_group="O_POS")
        self.donor("Biju Mathew", blood_group="O_NEG")
        self.assertEqual(self.found("O_POS"), ["Anu Thomas"])
        self.assertEqual(self.found("O_NEG"), ["Biju Mathew"])
        self.assertEqual(self.found("AB_NEG"), [])

    def test_unknown_blood_group_and_bad_area(self):
        self.assertIn("blood_group", self.search("Z_POS").field_errors)
        self.assertIn("district_id", self.search(area={"district_id": "xyz"}).field_errors)
        self.assertIn("taluk_id", self.search(area={"district_id": "ekm", "local_body_id": "ekm-lb-tkk"}).field_errors)
        r = self.search(area={"district_id": "ekm", "taluk_id": "ekm-alv", "local_body_id": "ekm-lb-tkk"})
        self.assertIn("local_body_id", r.field_errors)
        r = self.search(area={"district_id": "ekm", "taluk_id": "ekm-kny", "town_id": TOWN_ID})
        self.assertIn("local_body_id", r.field_errors)
        self.assertIn("town_id", self.search(area=dict(KOCHI_CORP, town_id=TOWN_ID)).field_errors)
        self.assertIn("district_id", self.search(area={}).field_errors)
        self.assertEqual(self.search(lat=10.0, lng=76.3).field_errors.get("lat"), "Unknown field.")

    def test_area_tiers_in_order(self):
        self.donor("District Donor", area=ALUVA)
        self.donor("Taluk Donor", area=KOCHI_CORP)
        self.donor("Local Body Donor", area=AREA)
        self.donor("Town Donor", area=AREA, town_id=TOWN_ID)
        self.donor("Other District", area=OTHER_AREA)
        r = self.search(area=dict(AREA, town_id=TOWN_ID))
        self.assertEqual(self.names(r), ["Town Donor", "Local Body Donor", "Taluk Donor", "District Donor"])
        self.assertTrue(all(x["match"] == "area" and x["distance"] is None for x in r.body["results"]))
        self.assertEqual(len(self.found(area={"district_id": "ekm"})), 4)
        self.assertEqual(self.found(area={"district_id": "kkd"}), ["Other District"])

    def test_donor_with_several_locations_appears_once_under_the_best_match(self):
        self.register_donor("9876511111", full_name="Multi Place", willingness_locations=[
            dict(ALUVA, town_id=None), dict(AREA, town_id=TOWN_ID), dict(KOCHI_CORP, town_id=None)])
        r = self.search(area=dict(AREA, town_id=TOWN_ID))
        self.assertEqual(self.names(r), ["Multi Place"])
        self.assertIn("Kakkanad", r.body["results"][0]["area"])

    def test_no_results_message(self):
        r = self.search()
        self.assertEqual(r.body["results"], [])
        self.assertIn("No donors are available", r.body["message"])
        self.assertIsNone(r.body["next_page_token"])
        self.assertEqual(self.audit("CONTACT_DISCLOSED"), [])


# ---------------------------------------------------------------------------
# Paging with signed page tokens (design 14.5)
# ---------------------------------------------------------------------------

class PagingTests(SearchTestCase):
    def test_all_results_over_several_pages_without_any_limit(self):
        for i in range(25):
            self.donor(f"Donor {letters(i)}")
        seen, pages = [], 0
        r = self.search()
        while True:
            pages += 1
            seen += self.names(r)
            if not r.body["next_page_token"]:
                break
            r = self.search(page_token=r.body["next_page_token"])
        self.assertEqual((pages, len(seen), len(set(seen))), (3, 25, 25))
        for _ in range(20):  # many searches; there is no reveal limit any more
            self.assertEqual(len(self.found()), 10)

    def test_order_stable_across_pages_and_different_between_searches(self):
        for i in range(15):
            self.donor(f"Donor {letters(i)}")
        first = self.search()
        second = self.search(page_token=first.body["next_page_token"])
        self.assertEqual(len(set(self.names(first)) | set(self.names(second))), 15)
        orders = {tuple(self.found()) for _ in range(6)}
        self.assertGreater(len(orders), 1)  # a new random order per search

    def test_bad_page_tokens_are_refused(self):
        for i in range(12):
            self.donor(f"Donor {letters(i)}")
        token = self.search().body["next_page_token"]
        body, sig = token.split(".")
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        payload["k"]["o"] = 0
        forged = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("=")
        self.assertIn("page_token", self.search(page_token=f"{forged}.{sig}").field_errors)
        self.assertIn("page_token", self.search(page_token="abc.def").field_errors)
        self.assertIn("page_token", self.search("O_NEG", page_token=token).field_errors)  # other criteria
        self.clock.advance(hours=1, seconds=1)
        self.assertIn("page_token", self.search(page_token=token).field_errors)  # expired

    def test_consent_withdrawal_applies_to_the_next_page(self):
        ids = [self.donor(f"Donor {letters(i)}") for i in range(12)]
        page1 = self.search()
        shown = set(self.names(page1))
        hidden = next(i for i in range(12) if f"Donor {letters(i)}" not in shown)
        self.db.tables["kbdc-dev-donors"][(ids[hidden],)]["listing_consent"]["granted"] = False
        page2 = self.search(page_token=page1.body["next_page_token"])
        self.assertNotIn(f"Donor {letters(hidden)}", self.names(page2))
        self.assertEqual(len(self.names(page2)), 1)


# ---------------------------------------------------------------------------
# Radius search (Req 9)
# ---------------------------------------------------------------------------

class RadiusSearchTests(SearchTestCase):
    def verify_town(self, lat, lng):
        from repositories import reference_repository
        town = next(i for i in self.db.tables["kbdc-dev-reference"].values()
                    if TOWN_ID in (i.get("id"), i.get("sk"), i.get("town_id")))
        town["ref_point"] = {"lat": lat, "lng": lng, "verified": True}
        reference_repository.clear_cache()

    def verify_location(self, donor_id, lat, lng):
        from services import willingness_service
        table = self.db.tables["kbdc-dev-donor-locations"]
        for key, item in list(table.items()):
            if item["donor_id"] == donor_id:
                table[key] = willingness_service.with_verified_coordinates(
                    item, "O_POS", lat=lat, lng=lng, source="admin", verified_by="test",
                    verified_at="2027-05-01T00:00:00.000Z")

    def radius(self, km=20):
        return self.search(area=AREA, radius={"km": km, "origin_town_id": TOWN_ID})

    def test_radius_disabled_falls_back_to_area(self):
        self.donor("Anu Thomas")
        r = self.radius()
        self.assertEqual((r.body["notices"], self.names(r)), (["RADIUS_DISABLED"], ["Anu Thomas"]))

    def test_unverified_origin_falls_back_to_area(self):
        self.set_settings(radius_search_enabled=True)
        self.donor("Anu Thomas")
        r = self.radius()
        self.assertEqual((r.body["notices"], self.names(r)), (["RADIUS_FALLBACK_AREA"], ["Anu Thomas"]))

    def test_radius_matches_by_distance_then_area_matches(self):
        self.set_settings(radius_search_enabled=True)
        self.verify_town(*KAKKANAD)
        near = self.donor("Near Donor", area=KOCHI_CORP)
        nearest = self.donor("Nearest Donor", area=AREA)
        far = self.donor("Far Donor", area=ALUVA)
        self.donor("No Coordinates", area=AREA)
        self.verify_location(nearest, 10.0170, 76.3430)   # about 0.2 km
        self.verify_location(near, 10.0261, 76.3086)      # about 4 km
        self.verify_location(far, 10.1076, 76.3516)       # about 10 km
        r = self.radius(km=5)
        self.assertEqual(r.body["notices"], [])
        self.assertEqual(self.names(r), ["Nearest Donor", "Near Donor", "No Coordinates"])
        self.assertEqual([(x["match"], x["distance"] is not None) for x in r.body["results"]],
                         [("radius", True), ("radius", True), ("area", False)])
        self.assertEqual(self.names(self.radius(km=20))[:3], ["Nearest Donor", "Near Donor", "Far Donor"])

    def test_radius_values(self):
        self.set_settings(radius_search_enabled=True)
        self.assertIn("radius.km", self.radius(km=2).field_errors)
        self.assertIn("radius.km", self.radius(km=151).field_errors)
        self.assertEqual(self.radius(km=35).status, 200)
        r = self.search(area={"district_id": "ekm", "taluk_id": "ekm-kny"}, radius={"km": 20, "origin_town_id": TOWN_ID})
        self.assertIn("local_body_id", r.field_errors)
        r = self.search(area=AREA, radius={"km": 20, "origin_town_id": TOWN_ID, "lat": 10.0})
        self.assertIn("radius.lat", r.field_errors)


# ---------------------------------------------------------------------------
# Contact visibility and audit (Req 8.4, 8.7-8.8, 8.10 and the Change 001 block)
# ---------------------------------------------------------------------------

class ContactVisibilityTests(SearchTestCase):
    def test_only_the_allowed_fields_are_returned(self):
        donor_id = self.donor("Anu Thomas")
        r = self.search()
        (result,) = r.body["results"]
        self.assertEqual(set(result), RESULT_KEYS)
        self.assertEqual(result["phone"], self.db.items("donors")[0]["mobile"])
        self.assertEqual(result["area"], "Thrikkakara Municipality, Kanayannur, Ernakulam")
        for hidden in (donor_id, "House 12", "682030", "O_POS", "questionnaire", "consent", "donor_id", "pin"):
            self.assertNotIn(hidden, r.raw, hidden)

    def test_only_consenting_available_active_donors_are_shown(self):
        self.donor("Listed Donor")
        self.donor("No Listing", listing_consent=False)
        self.donor("No Contact", contact_consent=False)
        self.donor("Unavailable", availability="unavailable")
        suspended = self.donor("Suspended Donor")
        admin = self.admin()["access_token"]
        version = next(d["version"] for d in self.db.items("donors") if d["donor_id"] == suspended)
        r = self.api.put(f"/admin/donors/{suspended}", {"account_status": "suspended", "reason": "Test case",
                                                         "version": version}, token=admin)
        self.assertEqual(r.status, 200, r.body)
        r = self.search()
        self.assertEqual(self.names(r), ["Listed Donor"])
        self.assertNotIn("hidden", r.raw.lower())

    def test_every_page_with_contacts_is_audited(self):
        ids = [self.donor(f"Donor {letters(i)}") for i in range(12)]
        p1 = self.search()
        self.search(page_token=p1.body["next_page_token"])
        events = sorted(self.audit("CONTACT_DISCLOSED"), key=lambda e: e["details"]["offset"])
        self.assertEqual(len(events), 2)
        self.assertEqual((events[0]["actor_role"], events[0]["actor_id"]), ("anonymous", "anonymous"))
        self.assertEqual(events[0]["target"], events[1]["target"])  # same search ID on both pages
        self.assertTrue(events[0]["target"].startswith("SEARCH#"))
        self.assertEqual(sorted(events[0]["details"]["donor_ids"] + events[1]["details"]["donor_ids"]), sorted(ids))
        self.assertEqual(events[0]["details"]["search"]["blood_group"], "O_POS")

    def test_nothing_is_disclosed_when_the_audit_write_fails(self):
        self.donor("Anu Thomas")
        from services import audit_service
        with mock.patch.object(audit_service, "record", side_effect=RuntimeError("audit down")):
            r = self.search()
        self.assertEqual(r.status, 500)
        self.assertNotIn("Anu", r.raw)
        self.assertNotIn("9876", r.raw)

    def test_seeker_ip_is_not_stored_by_default(self):
        self.donor("Anu Thomas")
        self.api.post("/donors/search", {"blood_group": "O_POS", **AREA}, source_ip="198.51.100.77")
        self.assertNotIn("198.51.100.77", json.dumps(self.audit(), default=str) + self.logs())


if __name__ == "__main__":
    import unittest
    unittest.main()
