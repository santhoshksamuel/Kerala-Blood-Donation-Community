"""Functional tests: Kerala districts and taluks, KSACS centres (Change 002 part A, task D.6).

Covers the two data files, ``scripts/load_reference.py`` (add only, second
run, admin edits kept, prod confirmation, dry run), ``scripts/import_centres.py``
(181 verified centres once, audit, admin edits kept, skips without reference
data), the public directory with the imported data (fields, source note,
widening local body -> taluk -> district), admin centre create/update with
optional local body and phone, and donor registration in a district that has
no local bodies yet.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

from helpers import ROOT, WorldTestCase

SEED = ROOT / "scripts" / "seed"
GEO = json.loads((SEED / "kerala_districts_taluks.json").read_text(encoding="utf-8"))
CENTRES = json.loads((SEED / "ksacs_centres_2020.json").read_text(encoding="utf-8"))


def load_reference(db, **kw):
    import load_reference as loader
    out = io.StringIO()
    code = loader.run("dev", dry_run=False, dynamodb_client=db, out=out, **kw)
    return code, out.getvalue()


def import_centres(db, **kw):
    import import_centres as importer
    out = io.StringIO()
    code = importer.run("dev", dry_run=False, dynamodb_client=db, out=out, **kw)
    return code, out.getvalue()


def clear_caches():
    from repositories import reference_repository
    from services import centre_service
    reference_repository.clear_cache()
    centre_service.clear_cache()


# ---------------------------------------------------------------------------
# Data files
# ---------------------------------------------------------------------------

class DataFileTests(WorldTestCase):
    SEED_REFERENCE = False

    def test_reference_file(self):
        districts = {d["id"] for d in GEO["districts"]}
        self.assertEqual(len(districts), 14)
        self.assertEqual([d["sort"] for d in GEO["districts"]], list(range(1, 15)))
        self.assertEqual(len({t["id"] for t in GEO["taluks"]}), 78)
        self.assertTrue(all(t["district_id"] in districts and t["lgd_code"] for t in GEO["taluks"]))
        self.assertTrue(all(p["district_id"] in districts for p in GEO["pin_mappings"]))
        # The IDs already used on dev are kept.
        self.assertLessEqual({"tvm", "ekm", "kkd"}, districts)
        self.assertLessEqual({"tvm-tvm", "tvm-nta", "ekm-kny", "ekm-koc", "ekm-alv", "kkd-kkd"},
                             {t["id"] for t in GEO["taluks"]})

    def test_centre_file_matches_the_reference_file(self):
        taluk_district = {t["id"]: t["district_id"] for t in GEO["taluks"]}
        pins = {}
        for p in GEO["pin_mappings"]:
            pins.setdefault(p["pin_code"], set()).add(p["district_id"])
        centres = CENTRES["centres"]
        self.assertEqual(len({c["id"] for c in centres}), 181)
        for c in centres:
            self.assertEqual(taluk_district.get(c["taluk_id"]), c["district_id"], c["id"])
            if c["pin_code"] in pins:
                self.assertIn(c["district_id"], pins[c["pin_code"]], c["id"])
            self.assertIn(c["pin_code"], c["address"], c["id"])
        self.assertEqual(CENTRES["source"]["note"], "Source: KSACS 2020; details may be out of date.")


# ---------------------------------------------------------------------------
# Reference loader
# ---------------------------------------------------------------------------

class LoadReferenceTests(WorldTestCase):
    def test_adds_everything_once_and_keeps_admin_edits(self):
        from repositories import reference_repository as ref
        item = ref.get_item("district", "ekm")
        ref.update_item("district", "ekm", {"name_en": "Ernakulam (edited)"}, expected_version=item["version"])

        code, out = load_reference(self.db)
        self.assertEqual(code, 0, out)
        clear_caches()
        districts = self.api.get("/reference/districts").body["items"]
        self.assertEqual(len(districts), 14)
        self.assertEqual(districts[0]["id"], "tvm")
        self.assertEqual(districts[-1]["id"], "ksd")
        self.assertIn({"id": "ekm", "name": "Ernakulam (edited)"}, districts)
        taluks = self.api.get("/reference/taluks", query={"district_id": "idk"}).body["items"]
        self.assertEqual([t["name"] for t in taluks], ["Devikulam", "Idukki", "Peerumade", "Thodupuzha", "Udumbanchola"])
        event, = self.audit("REFERENCE_LOADED")
        self.assertEqual((event["details"]["districts_created"], event["details"]["taluks_created"]), (11, 72))

        before = len(self.db.items("reference"))
        code, out = load_reference(self.db)
        self.assertEqual(code, 0)
        self.assertNotIn("'created'", out)
        self.assertEqual(len(self.db.items("reference")), before)
        self.assertEqual(len(self.audit("REFERENCE_LOADED")), 1)

    def test_prod_needs_typed_confirmation(self):
        before = len(self.db.items("reference"))
        import load_reference as loader
        out = io.StringIO()
        code = loader.run("prod", dry_run=False, dynamodb_client=self.db, prompt=lambda _: "yes", out=out)
        self.assertEqual(code, loader.EXIT_CANCELLED)
        self.assertEqual(len(self.db.items("reference")), before)
        self.assertEqual(os.environ["TABLE_REFERENCE"], "kbdc-dev-reference")

    def test_dry_run_makes_no_database_calls(self):
        import load_reference as loader
        calls = len(self.db.calls)
        self.assertEqual(loader.run("dev", dry_run=True, out=io.StringIO()), 0)
        self.assertEqual(len(self.db.calls), calls)


# ---------------------------------------------------------------------------
# Centre importer and the public directory with the imported data
# ---------------------------------------------------------------------------

class ImportCentresTests(WorldTestCase):
    def setUp(self):
        super().setUp()
        load_reference(self.db)
        clear_caches()

    def centres(self, district_id, taluk_id=None, local_body_id=None):
        query = {k: v for k, v in {"district_id": district_id, "taluk_id": taluk_id,
                                   "local_body_id": local_body_id}.items() if v}
        r = self.api.get("/centres", query=query)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def test_imports_181_verified_centres_once(self):
        code, out = import_centres(self.db)
        self.assertEqual(code, 0, out)
        items = self.db.items("centres")
        self.assertEqual(len(items), 181)
        self.assertTrue(all(i["authorisation_status"] == "verified" and i["status_area_key"] == "verified" for i in items))
        self.assertTrue(all(i["verified_by"] == "system:import" and "phone" not in i for i in items))
        self.assertTrue(all(i["area_sort"].split("#")[2] == "_" for i in items))  # no local bodies yet
        created = self.audit("CENTRE_CREATED")
        self.assertEqual(len(created), 181)
        self.assertTrue(all(e["actor_id"] == "system:import" and e["details"]["status"] == "verified" for e in created))

        code, out = import_centres(self.db)
        self.assertIn("'exists': 181", out)
        self.assertEqual(len(self.db.items("centres")), 181)
        self.assertEqual(len(self.audit("CENTRE_CREATED")), 181)

    def test_admin_edits_survive_a_second_import(self):
        import_centres(self.db)
        admin = self.admin()["access_token"]
        from repositories import centres_repository
        c = centres_repository.get_centre("ksacs-2020-040")
        r = self.api.put("/admin/centres/ksacs-2020-040", {"version": c["version"], "phone": "04862222222"}, token=admin)
        self.assertEqual(r.status, 200, r.body)
        import_centres(self.db)
        self.assertEqual(centres_repository.get_centre("ksacs-2020-040")["phone"], "+914862222222")

    def test_centres_are_skipped_until_the_reference_data_exists(self):
        # Back to only the 3-district sample: most centres cannot be placed yet.
        for item in self.db.items("reference"):
            if item.get("source", "").startswith("kerala_villages"):
                del self.db.tables["kbdc-dev-reference"][(item["pk"], item["sk"])]
        clear_caches()
        code, out = import_centres(self.db)
        self.assertEqual(code, 0)
        sample_taluks = {"tvm-tvm", "tvm-nta", "ekm-kny", "ekm-koc", "ekm-alv", "kkd-kkd"}
        expected = sum(1 for c in CENTRES["centres"] if c["taluk_id"] in sample_taluks)
        self.assertEqual(len(self.db.items("centres")), expected)
        self.assertIn("skipped", out)
        self.assertIn("Run scripts/load_reference.py first", out)

    def test_public_directory_shows_imported_centres(self):
        import_centres(self.db)
        clear_caches()
        body = self.centres("idk", "idk-thodupuzha")
        names = sorted(r["name"] for r in body["results"])
        self.assertEqual(names, ["Al-Azhar Medical College & Super Speciality Hospital", "Chazhikattu Hospital (P) Ltd",
                                 "Holy Family Hospital", "IMA Blood Bank Society"])
        self.assertIsNone(body["widened_to"])
        first = body["results"][0]
        self.assertEqual(first["source_note"], "Source: KSACS 2020; details may be out of date.")
        self.assertIsNone(first["phone"])
        self.assertIn(first["ownership"], ("private", "government"))
        self.assertIn(first["category"], ("BB", "BCSU"))
        self.assertEqual(len(self.centres("idk")["results"]), 9)
        self.assertEqual(len(self.api.get("/centres").body["results"]), 181)

    def test_taluk_without_a_centre_widens_to_the_district(self):
        import_centres(self.db)
        clear_caches()
        body = self.centres("idk", "idk-peerumade")
        self.assertEqual(body["widened_to"], "district")
        self.assertEqual(len(body["results"]), 9)
        self.assertEqual(body["notices"], ["No blood centres are listed for this taluk. Showing centres in Idukki district."])

    def test_moved_centre_is_listed_in_kottayam(self):
        import_centres(self.db)
        clear_caches()
        names = [r["name"] for r in self.centres("ktm", "ktm-kanjirappally")["results"]]
        self.assertIn("M.M.T.Hospital, (Mundakkayam Medical Trust Hospital)", names)


# ---------------------------------------------------------------------------
# Admin centres with optional local body and phone; widening from a local body
# ---------------------------------------------------------------------------

class AdminCentreTests(WorldTestCase):
    def setUp(self):
        super().setUp()
        self.admin_token = self.admin()["access_token"]

    def create(self, **body):
        return self.api.post("/admin/centres", body, token=self.admin_token)

    def verify(self, centre):
        r = self.api.put(f"/admin/centres/{centre['centre_id']}",
                         {"version": centre["version"], "authorisation_status": "verified",
                          "evidence_reference": "Licence 123"}, token=self.admin_token)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def test_local_body_and_phone_are_optional(self):
        r = self.create(name="Aluva Centre", address="Aluva town", pin_code="683101", district_id="ekm",
                        taluk_id="ekm-alv", ownership="government", category="BCSU", naco_supported=True)
        self.assertEqual(r.status, 201, r.body)
        self.assertNotIn("phone", r.body)
        self.assertNotIn("local_body_id", r.body)
        self.assertEqual((r.body["ownership"], r.body["category"], r.body["naco_supported"]), ("government", "BCSU", True))

    def test_checks_still_apply(self):
        bad_lb = self.create(name="Wrong", address="Aluva", pin_code="683101", district_id="ekm", taluk_id="ekm-alv",
                             local_body_id="ekm-lb-kochi")
        self.assertIn("local_body_id", bad_lb.field_errors)
        bad_pin = self.create(name="Wrong", address="Aluva", pin_code="695001", district_id="ekm", taluk_id="ekm-alv")
        self.assertIn("pin_code", bad_pin.field_errors)
        bad_type = self.create(name="Wrong", address="Aluva", pin_code="683101", district_id="ekm", taluk_id="ekm-alv",
                               ownership="charity")
        self.assertIn("ownership", bad_type.field_errors)
        self.assertEqual(self.db.items("centres"), [])

    def test_clearing_optional_fields(self):
        c = self.create(name="Kochi Centre", address="MG Road", pin_code="682030", district_id="ekm", taluk_id="ekm-kny",
                        local_body_id="ekm-lb-kochi", phone="04842345678", category="BB").body
        r = self.api.put(f"/admin/centres/{c['centre_id']}",
                         {"version": c["version"], "phone": None, "local_body_id": None, "category": None},
                         token=self.admin_token)
        self.assertEqual(r.status, 200, r.body)
        stored, = self.db.items("centres")
        self.assertFalse({"phone", "local_body_id", "category"} & set(stored))
        self.assertEqual(stored["area_sort"], f"ekm#ekm-kny#_#{c['centre_id']}")
        event = self.audit("CENTRE_UPDATED")[-1]
        self.assertEqual(event["details"]["fields"], ["category", "local_body_id", "phone"])

    def test_local_body_without_a_centre_widens_to_the_taluk(self):
        self.verify(self.create(name="Kochi Centre", address="MG Road", pin_code="682030", district_id="ekm",
                                taluk_id="ekm-kny", local_body_id="ekm-lb-kochi").body)
        r = self.api.get("/centres", query={"district_id": "ekm", "taluk_id": "ekm-kny", "local_body_id": "ekm-lb-tkk"})
        self.assertEqual(r.body["widened_to"], "taluk")
        self.assertEqual([x["name"] for x in r.body["results"]], ["Kochi Centre"])
        self.assertEqual(r.body["notices"],
                         ["No blood centres are listed for this local body. Showing centres in Kanayannur taluk."])
        r = self.api.get("/centres", query={"district_id": "ekm", "taluk_id": "ekm-kny", "local_body_id": "ekm-lb-kochi"})
        self.assertIsNone(r.body["widened_to"])
        self.assertIsNone(r.body["results"][0]["source_note"])
        r = self.api.get("/centres", query={"district_id": "tvm", "taluk_id": "tvm-tvm"})
        self.assertEqual((r.body["results"], r.body["widened_to"]), ([], None))
        self.assertEqual(r.body["message"], "No verified blood centres were found for this area.")


# ---------------------------------------------------------------------------
# Donors in a district without local bodies (option "b")
# ---------------------------------------------------------------------------

class DonorWithoutLocalBodiesTests(WorldTestCase):
    def setUp(self):
        super().setUp()
        load_reference(self.db)
        clear_caches()

    def test_no_local_bodies_are_listed_and_registration_works_without_one(self):
        # Change 004: the local body is optional, so a donor in a taluk without local bodies can register.
        r = self.api.get("/reference/local-bodies", query={"district_id": "idk", "taluk_id": "idk-thodupuzha"})
        self.assertEqual((r.status, r.body["items"]), (200, []))
        body = {"mobile": "9876500501", "pin": "4826",
                **self.donor_body(district_id="idk", taluk_id="idk-thodupuzha", pin_code="685584")}
        body.pop("local_body_id", None)
        body["willingness_locations"] = [{"district_id": "idk", "taluk_id": "idk-thodupuzha"}]
        r = self.api.post("/donors", body, source_ip=self.next_ip())
        self.assertEqual(r.status, 201, r.body)
        self.assertIsNone(r.body["profile"]["local_body"])
        self.assertEqual(len(self.db.items("donors")), 1)

    def test_registration_in_a_sample_area_still_works(self):
        self.register_donor("9876500502")
        self.assertEqual(len(self.db.items("donors")), 1)
