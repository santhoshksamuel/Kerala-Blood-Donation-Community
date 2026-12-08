"""Donation tests (task 16.5; Req 12, 13).

Covers recording a donation (by the donor and by an administrator), the
three-calendar-month cooldown with month-end and leap-year cases, exclusion
from search during the cooldown, eligibility again on the end date itself
(IST), the latest end date winning across several donations, and
administrator corrections and voiding.

Run from the repository root:

    python -m unittest discover -v tests/functional
"""

from __future__ import annotations

import unittest
from datetime import date

from helpers import WorldTestCase, ist

DONOR = "9876500101"
ADMIN = "9876500201"


class SuppressionRuleTests(unittest.TestCase):
    """The cooldown rule itself: three calendar months, clamped to the month end, never 90 days."""

    CASES = [
        ("2027-06-01", "2027-09-01"),   # ordinary date
        ("2027-01-15", "2027-04-15"),
        ("2027-01-31", "2027-04-30"),   # 31 -> 30-day month
        ("2027-03-31", "2027-06-30"),
        ("2027-08-31", "2027-11-30"),
        ("2027-10-31", "2028-01-31"),   # across the year end, day kept
        ("2027-11-29", "2028-02-29"),   # leap year
        ("2027-11-30", "2028-02-29"),   # clamped to 29 Feb in a leap year
        ("2027-12-31", "2028-03-31"),
        ("2026-11-30", "2027-02-28"),   # clamped to 28 Feb
        ("2026-11-28", "2027-02-28"),
        ("2028-02-29", "2028-05-29"),   # from a leap day
        ("2027-12-01", "2028-03-01"),
    ]

    def test_three_calendar_months(self):
        from services.donation_service import suppression_end
        for start, end in self.CASES:
            self.assertEqual(suppression_end(date.fromisoformat(start)).isoformat(), end, start)

    def test_not_a_fixed_number_of_days(self):
        from services.donation_service import suppression_end
        lengths = {(suppression_end(date.fromisoformat(s)) - date.fromisoformat(s)).days for s, _ in self.CASES}
        self.assertGreater(len(lengths), 1)
        self.assertNotIn(90, {(suppression_end(date(2027, 6, 1)) - date(2027, 6, 1)).days})

    def test_latest_end_ignores_voided_donations(self):
        from services.donation_service import latest_suppression
        items = [{"suppression_until": "2027-09-01", "status": "recorded"},
                 {"suppression_until": "2027-12-15", "status": "voided"},
                 {"suppression_until": "2027-10-01", "status": "corrected"}]
        self.assertEqual(latest_suppression(items), "2027-10-01")
        self.assertIsNone(latest_suppression([{"suppression_until": "2027-09-01", "status": "voided"}]))


class DonationTestCase(WorldTestCase):
    """``found()`` (public search, from helpers) is used for search visibility."""

    def at(self, *args):
        """Move the clock to an IST moment (before anyone signs in)."""
        self.clock.set(ist(*args))

    def report(self, token: str, donation_date: str):
        return self.api.post("/donors/me/donations", {"donation_date": donation_date}, token=token)

    def me(self, token: str) -> dict:
        r = self.api.get("/donors/me", token=token)
        self.assertEqual(r.status, 200, r.body)
        return r.body

    def stored_until(self):
        return self.db.items("donors")[0].get("suppression_until")


# ---------------------------------------------------------------------------
# Recording by the donor (Req 12.1, 12.3-12.5)
# ---------------------------------------------------------------------------

class ReportDonationTests(DonationTestCase):
    def test_report_hides_the_donor_until_the_end_date(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.found(), ["Anu Thomas"])
        r = self.report(token, "2027-06-01")
        self.assertEqual(r.status, 201, r.body)
        self.assertEqual(r.body["suppression_until"], "2027-09-01")
        self.assertEqual(set(r.body), {"donation_id", "donation_date", "suppression_until"})
        profile = self.me(token)
        self.assertFalse(profile["searchable"])
        self.assertEqual(profile["not_listed_reasons"], ["recent_donation"])
        self.assertEqual(profile["hidden_until"], "2027-09-01")
        self.assertEqual(profile["donations"], [{"donation_id": r.body["donation_id"], "donation_date": "2027-06-01",
                                                 "source": "donor", "suppression_until": "2027-09-01",
                                                 "status": "recorded"}])
        self.assertEqual(self.found(), [])
        event, = self.audit("DONATION_RECORDED")
        self.assertEqual(event["details"]["source"], "donor")
        self.assertEqual(event["details"]["donor_suppression_until"], "2027-09-01")

    def test_future_dates_are_refused_using_the_ist_calendar(self):
        # 00:30 IST on 1 June is still 31 May in UTC; 1 June is "today".
        self.at(2027, 6, 1, 0, 30)
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.report(token, "2027-06-02")
        self.assertEqual(r.field_errors.get("donation_date"), "The donation date cannot be in the future.")
        self.assertEqual(self.report(token, "2027-06-01").status, 201)

    def test_late_evening_ist_is_still_the_same_day(self):
        # 23:50 IST on 31 May is 18:20 UTC; 1 June is still in the future.
        self.at(2027, 5, 31, 23, 50)
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.report(token, "2027-06-01").status, 400)
        self.assertEqual(self.report(token, "2027-05-31").status, 201)

    def test_invalid_bodies(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        for value in ("01-06-2027", "2027-02-30", "2027-6-1", "", 20270601, None):
            r = self.api.post("/donors/me/donations", {"donation_date": value}, token=token)
            self.assertEqual(r.status, 400, value)
            self.assertIn("donation_date", r.field_errors, value)
        r = self.api.post("/donors/me/donations", {"donation_date": "2027-05-01", "source": "admin"}, token=token)
        self.assertEqual(r.field_errors.get("source"), "Unknown field.")
        self.assertEqual(self.db.items("donations"), [])

    def test_same_date_twice_is_refused(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.report(token, "2027-05-20").status, 201)
        r = self.report(token, "2027-05-20")
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertEqual(len(self.db.items("donations")), 1)

    def test_no_profile(self):
        # Since Change 001 only staff accounts can be signed in without a donor profile.
        token = self.staff(ADMIN, "admin")["access_token"]
        self.assertEqual(self.report(token, "2027-05-20").status, 404)

    def test_old_donation_with_a_past_end_date_does_not_hide_the_donor(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.report(token, "2027-01-10")
        self.assertEqual(r.body["suppression_until"], "2027-04-10")
        self.assertTrue(self.me(token)["searchable"])
        self.assertIsNone(self.me(token)["hidden_until"])
        self.assertEqual(self.found(), ["Anu Thomas"])

    def test_latest_end_date_wins(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.report(token, "2027-05-25")                       # until 2027-08-25
        self.assertEqual(self.stored_until(), "2027-08-25")
        self.report(token, "2027-04-01")                       # older: until 2027-07-01
        self.assertEqual(self.stored_until(), "2027-08-25")
        self.report(token, "2027-05-31")                       # newer: until 2027-08-31
        self.assertEqual(self.stored_until(), "2027-08-31")
        self.assertEqual(self.me(token)["hidden_until"], "2027-08-31")
        self.assertEqual(len(self.me(token)["donations"]), 3)

    def test_donors_cannot_edit_or_delete_donations(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        donation_id = self.report(token, "2027-05-20").body["donation_id"]
        self.assertEqual(self.api.put(f"/donors/me/donations/{donation_id}", {"donation_date": "2027-05-01"},
                                      token=token).status, 403)  # no such route
        self.assertEqual(self.api.request("DELETE", f"/donors/me/donations/{donation_id}", token=token).status, 403)
        donor_id = self.user_id(token)
        r = self.api.put(f"/admin/donors/{donor_id}/donations/{donation_id}",
                         {"action": "void", "reason": "Mistake"}, token=token)
        self.assertEqual((r.status, r.error_code), (403, "FORBIDDEN"))
        self.assertEqual(self.db.items("donations")[0]["status"], "recorded")

    def test_donor_reported_donation_is_audited_with_the_donor_role(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.assertEqual(self.report(token, "2027-05-20").status, 201)
        event, = self.audit("DONATION_RECORDED")
        self.assertEqual((event["actor_role"], event["actor_id"]), ("donor", self.user_id(token)))


# ---------------------------------------------------------------------------
# Cooldown boundaries through search (Req 13.1-13.4, A-09)
# ---------------------------------------------------------------------------

class CooldownBoundaryTests(DonationTestCase):
    def check_boundary(self, donated: str, end: tuple, report_at: tuple):
        """Donate on ``donated``; hidden at 23:59 IST the day before ``end``, shown at 00:00 IST on ``end``."""
        self.at(*report_at)
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        r = self.report(token, donated)
        self.assertEqual(r.status, 201, r.body)
        self.assertEqual(r.body["suppression_until"], date(*end).isoformat())
        from datetime import timedelta
        day_before = date(*end) - timedelta(days=1)
        self.at(day_before.year, day_before.month, day_before.day, 23, 59)
        self.assertEqual(self.found(), [], f"still hidden on {day_before}")
        self.at(*end, 0, 0)
        self.assertEqual(self.found(), ["Anu Thomas"], f"listed again on {date(*end)}")

    def test_ordinary_date(self):
        self.check_boundary("2027-06-01", (2027, 9, 1), (2027, 6, 1, 10))

    def test_31_august_ends_30_november(self):
        self.check_boundary("2027-08-31", (2027, 11, 30), (2027, 9, 2, 10))

    def test_30_november_ends_29_february_in_a_leap_year(self):
        self.check_boundary("2027-11-30", (2028, 2, 29), (2027, 12, 1, 10))

    def test_30_november_ends_28_february(self):
        self.check_boundary("2026-11-30", (2027, 2, 28), (2026, 12, 1, 10))

    def test_31_december_across_the_year_end(self):
        self.check_boundary("2027-12-31", (2028, 3, 31), (2028, 1, 2, 10))

    def test_eligible_after_the_end_date_without_any_action(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.report(token, "2027-06-01")
        self.at(2027, 12, 25, 9)
        self.assertEqual(self.found(), ["Anu Thomas"])
        # The stored end date stays as history; the dashboard shows the donor as listed.
        self.assertEqual(self.stored_until(), "2027-09-01")
        self.clock.advance(seconds=61)
        token = self.login(DONOR)["access_token"]
        profile = self.me(token)
        self.assertTrue(profile["searchable"])
        self.assertIsNone(profile["hidden_until"])

    def test_cooldown_and_other_exclusions_combine(self):
        token = self.register_donor(DONOR)["tokens"]["access_token"]
        self.report(token, "2027-06-01")
        version = self.me(token)["version"]
        self.api.put("/donors/me", {"version": version, "availability": "unavailable"}, token=token)
        self.assertEqual(self.me(token)["not_listed_reasons"], ["unavailable", "recent_donation"])
        self.at(2027, 9, 1, 9)
        self.assertEqual(self.found(), [])  # end date reached, but still unavailable


# ---------------------------------------------------------------------------
# Administrator recording, correction and voiding (Req 12.2, 12.6, 13.8)
# ---------------------------------------------------------------------------

class AdminDonationTests(DonationTestCase):
    def setUp(self):
        super().setUp()
        self.donor_tokens = self.register_donor(DONOR)["tokens"]
        self.donor_id = self.user_id(self.donor_tokens["access_token"])
        self.admin = self.staff(ADMIN, "admin")["access_token"]

    def admin_record(self, donation_date: str):
        return self.api.post(f"/admin/donors/{self.donor_id}/donations", {"donation_date": donation_date},
                             token=self.admin)

    def admin_update(self, donation_id: str, body: dict):
        return self.api.put(f"/admin/donors/{self.donor_id}/donations/{donation_id}", body, token=self.admin)

    def test_admin_records_a_donation(self):
        r = self.admin_record("2027-05-28")
        self.assertEqual(r.status, 201, r.body)
        self.assertEqual((r.body["source"], r.body["suppression_until"], r.body["status"]),
                         ("admin", "2027-08-28", "recorded"))
        self.assertEqual(self.found(), [])
        event, = self.audit("DONATION_RECORDED")
        self.assertEqual((event["actor_role"], event["details"]["source"]), ("admin", "admin"))
        self.assertEqual(self.admin_record("2027-06-02").field_errors.get("donation_date"),
                         "The donation date cannot be in the future.")
        self.assertEqual(self.api.post("/admin/donors/no-such-donor/donations", {"donation_date": "2027-05-01"},
                                       token=self.admin).status, 404)

    def test_correction_recalculates_the_end_date(self):
        donation_id = self.admin_record("2027-05-28").body["donation_id"]
        r = self.admin_update(donation_id, {"action": "correct", "donation_date": "2027-02-28",
                                            "reason": "Date entered wrongly"})
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual((r.body["donation_date"], r.body["suppression_until"], r.body["status"]),
                         ("2027-02-28", "2027-05-28", "corrected"))
        self.assertEqual(self.stored_until(), "2027-05-28")
        self.assertEqual(self.found(), ["Anu Thomas"])  # end date already passed
        event, = self.audit("DONATION_CORRECTED")
        self.assertEqual(event["details"]["old"]["donation_date"], "2027-05-28")
        self.assertEqual(event["details"]["new"]["donation_date"], "2027-02-28")
        self.assertEqual(event["details"]["donor_suppression_until"], {"old": "2027-08-28", "new": "2027-05-28"})
        self.assertEqual(event["details"]["reason"], "Date entered wrongly")

    def test_voiding_the_only_donation_clears_the_cooldown(self):
        donation_id = self.report(self.donor_tokens["access_token"], "2027-05-30").body["donation_id"]
        self.assertEqual(self.found(), [])
        r = self.admin_update(donation_id, {"action": "void", "reason": "Reported by mistake"})
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.body["status"], "voided")
        self.assertIsNone(self.stored_until())
        self.assertEqual(self.found(), ["Anu Thomas"])
        self.assertEqual(len(self.audit("DONATION_VOIDED")), 1)
        # A voided donation cannot be changed again; its date may be reported again.
        r = self.admin_update(donation_id, {"action": "correct", "donation_date": "2027-05-29", "reason": "Again"})
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertEqual(self.report(self.donor_tokens["access_token"], "2027-05-30").status, 201)

    def test_voiding_one_of_several_keeps_the_latest_remaining(self):
        older = self.admin_record("2027-04-10").body["donation_id"]
        newer = self.admin_record("2027-05-20").body["donation_id"]
        self.assertEqual(self.stored_until(), "2027-08-20")
        self.admin_update(newer, {"action": "void", "reason": "Duplicate entry"})
        self.assertEqual(self.stored_until(), "2027-07-10")
        self.admin_update(older, {"action": "void", "reason": "Duplicate entry"})
        self.assertIsNone(self.stored_until())

    def test_invalid_corrections(self):
        donation_id = self.admin_record("2027-05-20").body["donation_id"]
        other = self.admin_record("2027-04-01").body["donation_id"]
        cases = [
            ({"action": "correct", "reason": "No date"}, 400, "donation_date"),
            ({"action": "void", "donation_date": "2027-05-01", "reason": "Date with void"}, 400, "donation_date"),
            ({"action": "correct", "donation_date": "2027-05-20", "reason": "Same date"}, 400, "donation_date"),
            ({"action": "correct", "donation_date": "2027-06-05", "reason": "Future"}, 400, "donation_date"),
            ({"action": "void"}, 400, "reason"),
            ({"action": "void", "reason": "x"}, 400, "reason"),
            ({"action": "delete", "reason": "Not allowed"}, 400, "action"),
        ]
        for body, status, field in cases:
            r = self.admin_update(donation_id, body)
            self.assertEqual(r.status, status, body)
            self.assertIn(field, r.field_errors, body)
        r = self.admin_update(donation_id, {"action": "correct", "donation_date": "2027-04-01", "reason": "Clash"})
        self.assertEqual((r.status, r.error_code), (409, "CONFLICT"))
        self.assertEqual(self.admin_update("no-such-donation", {"action": "void", "reason": "Missing"}).status, 404)
        self.assertEqual(self.stored_until(), "2027-08-20")
        self.assertTrue(other)


if __name__ == "__main__":
    unittest.main()
