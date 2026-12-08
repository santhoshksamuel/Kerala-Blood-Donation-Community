"""Functional tests: administrator permanently deletes a donor (Change 003, task E.4).

Covers ``DELETE /admin/donors/{id}`` (Req 17.9, design 15): what is erased,
what is kept, the audit event, search and sign-in afterwards, re-registration
with the same number, refusals, large histories, and finishing a deletion
that failed part-way.

Donors and unsigned callers being refused on this route is covered by the
route-wide checks in ``test_auth_rbac.py``.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import json
from unittest import mock

from helpers import DEFAULT_PIN, WorldTestCase

DONOR = "9876500301"
OTHER = "9876500302"
STAFF = "9876500303"
REASON = "Test registration"


class DeleteTestCase(WorldTestCase):
    def setUp(self):
        super().setUp()
        reg = self.register_donor(DONOR)
        self.tokens = reg["tokens"]
        self.donor_id = self.user_id(self.tokens["access_token"])
        self.admin_token = self.admin()["access_token"]

    def delete(self, donor_id=None, body=None, token=None):
        body = {"reason": REASON, "confirm": "DELETE"} if body is None else body
        return self.api.request("DELETE", f"/admin/donors/{donor_id or self.donor_id}", body,
                                token=token or self.admin_token)

    def items_of(self, table: str, donor_id=None) -> list:
        donor_id = donor_id or self.donor_id
        key = "user_id" if table == "users" else "donor_id"
        return [i for i in self.db.items(table) if i.get(key) == donor_id]

    def guards(self) -> list:
        return [i for i in self.db.items("users") if i["user_id"].startswith("MOBILE#")]

    def guard_owners(self) -> set:
        return {g["owner_user_id"] for g in self.guards()}

    def add_donations(self, count: int) -> None:
        """Put ``count`` donation items straight into the table (dates must be unique through the API)."""
        table = self.db.tables["kbdc-dev-donations"]
        for n in range(count):
            day = f"2025-{1 + n // 28:02d}-{1 + n % 28:02d}"
            sk = f"{day}#d{n:04d}"
            table[(self.donor_id, sk)] = {"donor_id": self.donor_id, "donation_sk": sk, "donation_id": f"d{n:04d}",
                                          "donation_date": day, "source": "admin", "status": "recorded"}


# ---------------------------------------------------------------------------
# What is erased and what is kept
# ---------------------------------------------------------------------------

class DeleteDonorTests(DeleteTestCase):
    def test_delete_erases_the_donor_and_writes_one_audit_event(self):
        donation = self.api.post("/donors/me/donations", {"donation_date": self.clock.today_ist().isoformat()},
                                 token=self.tokens["access_token"])
        self.assertEqual(donation.status, 201, donation.body)
        other = self.user_id(self.register_donor(OTHER)["tokens"]["access_token"])
        self.assertEqual(len(self.items_of("donor-locations")), 1)

        r = self.delete()
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.body, {"donor_id": self.donor_id, "deleted": True})

        self.assertEqual(self.items_of("users"), [])
        self.assertEqual(self.items_of("donors"), [])
        self.assertEqual(self.items_of("donor-locations"), [])
        self.assertEqual(self.items_of("donations"), [])
        self.assertNotIn(self.donor_id, self.guard_owners())

        # The other donor is untouched.
        self.assertEqual(len(self.items_of("users", other)), 1)
        self.assertEqual(len(self.items_of("donors", other)), 1)
        self.assertIn(other, self.guard_owners())

        event, = self.audit("DONOR_DELETED")
        self.assertEqual(event["target"], f"DONOR#{self.donor_id}")
        self.assertEqual(event["category"], "donor")
        self.assertEqual(event["actor_role"], "super_admin")
        self.assertEqual(event["details"]["reason"], REASON)
        self.assertEqual(event["details"], {"reason": REASON, "locations_deleted": 1, "donations_deleted": 1})
        text = json.dumps(event)
        for personal in ("Anu Thomas", "9876500301", "+919876500301", DEFAULT_PIN):
            self.assertNotIn(personal, text)

    def test_earlier_audit_events_are_kept(self):
        before = [e for e in self.db.items("audit") if e["target"] == f"DONOR#{self.donor_id}"]
        self.assertTrue(before)
        self.assertEqual(self.delete().status, 200)
        after = [e for e in self.db.items("audit") if e["target"] == f"DONOR#{self.donor_id}"]
        self.assertEqual(len(after), len(before) + 1)
        for event in before:
            self.assertIn(event, after)

    def test_deleted_donor_leaves_search_and_cannot_sign_in(self):
        self.assertEqual(self.found(), ["Anu Thomas"])
        self.assertEqual(self.delete().status, 200)
        self.assertEqual(self.found(), [])
        self.assertEqual(self.api.get("/donors/me", token=self.tokens["access_token"]).status, 401)
        self.assertEqual(self.api.post("/auth/refresh", {"refresh_token": self.tokens["refresh_token"]},
                                       source_ip=self.next_ip()).status, 401)
        r = self.api.post("/auth/pin", {"mobile": DONOR, "pin": DEFAULT_PIN}, source_ip=self.next_ip())
        self.assertEqual(r.status, 401)

    def test_same_number_can_register_again_as_a_new_donor(self):
        self.assertEqual(self.delete().status, 200)
        again = self.register_donor(DONOR)
        new_id = self.user_id(again["tokens"]["access_token"])
        self.assertNotEqual(new_id, self.donor_id)
        self.assertEqual(again["profile"]["mobile"], "+919876500301")
        self.assertEqual(self.found(), ["Anu Thomas"])
        self.assertEqual(self.login(DONOR)["role"], "donor")

    def test_admin_view_of_a_deleted_donor_is_not_found(self):
        self.assertEqual(self.delete().status, 200)
        self.assertEqual(self.api.get(f"/admin/donors/{self.donor_id}", token=self.admin_token).status, 404)
        r = self.api.get("/admin/donors", token=self.admin_token, query={"mobile": DONOR})
        self.assertEqual((r.status, r.body["donors"]), (200, []))


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

class DeleteRefusalTests(DeleteTestCase):
    def assert_nothing_deleted(self):
        self.assertEqual(len(self.items_of("users")), 1)
        self.assertEqual(len(self.items_of("donors")), 1)
        self.assertEqual(len(self.items_of("donor-locations")), 1)
        self.assertIn(self.donor_id, self.guard_owners())
        self.assertEqual(self.audit("DONOR_DELETED"), [])

    def test_confirmation_must_be_exactly_delete(self):
        for word in ("delete", "Delete", "DELETE ME", "yes"):
            r = self.delete(body={"reason": REASON, "confirm": word})
            self.assertEqual((r.status, r.error_code), (400, "VALIDATION_ERROR"), word)
            self.assertIn("confirm", r.field_errors)
        self.assert_nothing_deleted()

    def test_reason_and_confirmation_are_required(self):
        self.assertIn("reason", self.delete(body={"reason": "ab", "confirm": "DELETE"}).field_errors)
        self.assertIn("reason", self.delete(body={"confirm": "DELETE"}).field_errors)
        self.assertIn("confirm", self.delete(body={"reason": REASON}).field_errors)
        self.assertEqual(self.delete(body={}).status, 400)
        self.assert_nothing_deleted()

    def test_unknown_or_already_deleted_donor_is_not_found(self):
        self.assertEqual(self.delete(donor_id="00000000-0000-0000-0000-000000000000").status, 404)
        self.assertEqual(self.delete().status, 200)
        self.assertEqual(self.delete().status, 404)
        self.assertEqual(len(self.audit("DONOR_DELETED")), 1)

    def test_admin_cannot_delete_own_account(self):
        admin_id = self.user_id(self.admin_token)
        r = self.delete(donor_id=admin_id)
        self.assertEqual((r.status, r.error_code), (403, "FORBIDDEN"))
        self.assertEqual(len(self.items_of("users", admin_id)), 1)

    def test_staff_accounts_cannot_be_deleted(self):
        staff_id = self.user_id(self.staff(STAFF, "admin")["access_token"])
        r = self.delete(donor_id=staff_id)
        self.assertEqual((r.status, r.error_code), (403, "FORBIDDEN"))
        self.assertEqual(len(self.items_of("users", staff_id)), 1)
        self.assertIn(staff_id, self.guard_owners())


# ---------------------------------------------------------------------------
# Large histories and partial failures
# ---------------------------------------------------------------------------

class DeleteRobustnessTests(DeleteTestCase):
    def test_many_donations_are_deleted_in_batches(self):
        self.add_donations(205)  # more than one query page (200) and more than two batches (90)
        calls = []
        from repositories import base
        real = base.transact_write

        def counting(ops):
            ops = list(ops)
            calls.append(len(ops))
            return real(ops)

        with mock.patch.object(base, "transact_write", side_effect=counting):
            r = self.delete()
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(self.items_of("donations"), [])
        self.assertTrue(all(n <= 100 for n in calls), calls)
        self.assertEqual(self.audit("DONOR_DELETED")[0]["details"]["donations_deleted"], 205)

    def test_a_failed_deletion_can_be_finished_by_trying_again(self):
        self.add_donations(3)
        from services import admin_service
        with mock.patch.object(admin_service.audit_service, "record_op", side_effect=RuntimeError("audit down")):
            r = self.delete()
        self.assertEqual(r.status, 500)
        # Steps 1-2 ran: no longer in search, history gone; the account and audit event are not written yet.
        self.assertEqual(self.found(), [])
        self.assertEqual(self.items_of("donations"), [])
        self.assertEqual(len(self.items_of("users")), 1)
        self.assertEqual(self.audit("DONOR_DELETED"), [])

        r = self.delete()
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(self.items_of("users"), [])
        self.assertEqual(self.items_of("donors"), [])
        self.assertNotIn(self.donor_id, self.guard_owners())
        event, = self.audit("DONOR_DELETED")
        self.assertEqual((event["details"]["locations_deleted"], event["details"]["donations_deleted"]), (0, 0))

    def test_missing_mobile_guard_does_not_block_deletion(self):
        table = self.db.tables["kbdc-dev-users"]
        for key in [k for k, v in table.items() if v.get("owner_user_id") == self.donor_id]:
            del table[key]
        self.assertEqual(self.delete().status, 200)
        self.assertEqual(self.items_of("users"), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
