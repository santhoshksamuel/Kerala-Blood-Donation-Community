"""Seed development data (task 2.10).

Writes to the dev stack in ap-south-1:

- the 8 standard blood groups;
- a small SAMPLE of Kerala geography (scripts/seed/geography_sample.json),
  pending the authoritative source (AD-003);
- default platform settings (design 7.8), only if none are stored yet;
- questionnaire version 1 with NO questions (structure only, AD-008);
- a few test donor accounts and profiles (scripts/seed/test_donors.json),
  all with the dev-only PIN from that file (``dev_pin``); test donors seeded
  before Change 001 get the PIN added on the next run.

It never creates administrator accounts (see scripts/set_admin_password.py)
and refuses to run against prod.

Idempotent: existing items are left unchanged and reported as "exists".

Usage (from the repository root):

    python scripts/seed_data.py --env dev --dry-run    # print the plan, no AWS calls
    python scripts/seed_data.py --env dev              # write (needs boto3 + AWS credentials)

A real run needs ``pip install boto3`` locally and credentials allowed to read
the ``kbdc/dev/mobile-pepper`` secret and write the dev tables.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REGION = "ap-south-1"
ROOT = Path(__file__).resolve().parents[1]
SEED_DIR = Path(__file__).resolve().parent / "seed"
sys.path.insert(0, str(ROOT / "backend"))

_TABLES = {
    "USERS": "users",
    "DONORS": "donors",
    "DONOR_LOCATIONS": "donor-locations",
    "DONATIONS": "donations",
    "SECURITY": "security",
    "CENTRES": "centres",
    "REFERENCE": "reference",
    "AUDIT": "audit",
}


def configure_environment(env: str) -> None:
    """Point the repositories at the given environment's tables."""
    os.environ["ENV_NAME"] = env
    for logical, physical in _TABLES.items():
        os.environ[f"TABLE_{logical}"] = f"kbdc-{env}-{physical}"


def load_json(name: str) -> dict:
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


class Report:
    def __init__(self) -> None:
        self.rows: List[tuple] = []

    def add(self, kind: str, key: str, status: str) -> None:
        self.rows.append((kind, key, status))

    def summary(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for _, _, status in self.rows:
            out[status] = out.get(status, 0) + 1
        return out


def seed_reference(report: Report, geography: dict, *, write: bool) -> Dict[str, str]:
    """Blood groups and sample geography. Returns ID -> display name."""
    from repositories import reference_repository as ref
    from utils.errors import Conflict

    names: Dict[str, str] = {}

    def create(ref_type: str, item_id: str, fields: dict, parent: Optional[str] = None) -> None:
        key = f"{ref_type}:{parent + '/' if parent else ''}{item_id}"
        if not write:
            report.add(ref_type, key, "planned")
            return
        try:
            ref.create_item(ref_type, item_id, fields, parent=parent)
            report.add(ref_type, key, "created")
        except Conflict:
            report.add(ref_type, key, "exists")

    for bg in geography["blood_groups"]:
        create("blood_group", bg["code"], {"label": bg["label"], "sort": bg["sort"]})
    for d in geography["districts"]:
        names[d["id"]] = d["name_en"]
        create("district", d["id"], {"name_en": d["name_en"], "sort": d["sort"], "sample": True})
    for t in geography["taluks"]:
        names[t["id"]] = t["name_en"]
        create("taluk", t["id"], {"name_en": t["name_en"], "sample": True}, parent=t["district_id"])
    for lb in geography["local_bodies"]:
        names[lb["id"]] = lb["name_en"]
        create("local_body", lb["id"], {"name_en": lb["name_en"], "type": lb["type"],
                                        "taluk_ids": lb["taluk_ids"], "sample": True}, parent=lb["district_id"])
    for town in geography["towns"]:
        names[town["id"]] = town["name_en"]
        create("town", town["id"], {"name_en": town["name_en"], "sample": True}, parent=town["local_body_id"])
    for pin in geography["pin_mappings"]:
        create("pin_mapping", pin["district_id"], {"sample": True}, parent=pin["pin_code"])
    return names


def seed_questionnaire(report: Report, *, write: bool) -> None:
    from repositories import reference_repository as ref
    from utils.errors import Conflict

    fields = {
        "active": True,
        "questions": [],
        "note": "Placeholder with no questions. Content pending approval by qualified stakeholders (AD-008).",
    }
    if not write:
        report.add("questionnaire", "v1", "planned")
        return
    try:
        ref.create_item("questionnaire", "v1", fields)
        report.add("questionnaire", "v1", "created")
    except Conflict:
        report.add("questionnaire", "v1", "exists")


def seed_settings(report: Report, *, write: bool) -> None:
    from repositories import reference_repository as ref
    from utils import config

    if not write:
        report.add("settings", "platform", "planned")
        return
    if ref.get_settings_item() is not None:
        report.add("settings", "platform", "exists")
        return
    ref.save_settings(config.default_settings(), expected_version=None, updated_by="system:seed")
    report.add("settings", "platform", "created")


def seed_donors(report: Report, donors_file: dict, names: Dict[str, str], *, write: bool,
                mobile_pepper: Optional[str]) -> None:
    from repositories import base, donor_locations_repository as locs, donors_repository as donors
    from repositories import users_repository as users
    from services import willingness_service
    from utils import pin as pins
    from utils.crypto import mobile_hash
    from utils.dates import utc_timestamp
    from utils.validation import normalise_mobile

    notice = donors_file["privacy_notice_version"]
    dev_pin = donors_file["dev_pin"]  # dev-only shared PIN for the fictitious test donors (Change 001)
    for entry in donors_file["donors"]:
        mobile = normalise_mobile(entry["mobile"])
        masked = "+91******" + mobile[-4:]
        if not write:
            report.add("donor", masked, "planned")
            continue
        mhash = mobile_hash(mobile_pepper, mobile)
        existing = users.find_user_by_mobile_hash(mhash)
        if existing:
            if existing.get("role") == "donor" and not existing.get("pin_hash"):
                # Seeded before Change 001: give it the dev PIN so it can be edited.
                base.transact_write([users.set_pin_op(existing["user_id"], pins.hash_pin(dev_pin, mobile_pepper))])
                report.add("donor", masked, "pin added")
            else:
                report.add("donor", masked, "exists")
            continue
        now = utc_timestamp()
        account = users.new_account_item(mobile, mhash, "donor", now=now,
                                          pin_fields=pins.hash_pin(dev_pin, mobile_pepper))
        donor_id = account["user_id"]
        consent = lambda granted: {"granted": bool(granted), "at": now, "notice_version": notice}
        profile = donors.new_donor_item(donor_id, {
            "mobile": mobile,
            "full_name": entry["full_name"],
            "address": entry["address"],
            "pin_code": entry["pin_code"],
            "district_id": entry["district_id"],
            "taluk_id": entry["taluk_id"],
            "local_body_id": entry["local_body_id"],
            "blood_group": entry["blood_group"],
            "questionnaire": {"version": 1, "answers": {}},
            "availability": entry["availability"],
            "account_status": "active",
            "listing_consent": consent(entry["listing_consent"]),
            "contact_consent": consent(entry["contact_consent"]),
            "privacy_notice_version": notice,
            "seed": True,
        }, now=now)
        location_items = willingness_service.build_items(
            donor_id, entry["blood_group"], willingness_service.validate_locations(entry["willingness_locations"])
        )
        base.transact_write(
            users.create_account_ops(account)
            + [donors.create_op(profile)]
            + locs.put_ops(donor_id, location_items)
        )
        report.add("donor", masked, "created")


def read_mobile_pepper(env: str) -> str:
    import boto3  # needed only for real runs

    client = boto3.client("secretsmanager", region_name=REGION)
    value = json.loads(client.get_secret_value(SecretId=f"kbdc/{env}/mobile-pepper")["SecretString"])
    return value["pepper"]


def run(env: str, *, dry_run: bool, dynamodb_client: Any = None,
        pepper_reader: Callable[[str], str] = read_mobile_pepper, out=sys.stdout) -> Report:
    if env != "dev":
        raise SystemExit("Refusing to seed: this script only runs against the dev environment.")
    configure_environment(env)
    from repositories import base

    if not dry_run:
        if dynamodb_client is None:
            import boto3

            dynamodb_client = boto3.client("dynamodb", region_name=REGION)
        base.set_client(dynamodb_client)

    report = Report()
    geography = load_json("geography_sample.json")
    donors_file = load_json("test_donors.json")
    write = not dry_run
    names = seed_reference(report, geography, write=write)
    seed_questionnaire(report, write=write)
    seed_settings(report, write=write)
    seed_donors(report, donors_file, names, write=write, mobile_pepper=None if dry_run else pepper_reader(env))

    for kind, key, status in report.rows:
        print(f"{status:8} {kind:14} {key}", file=out)
    print(f"Summary: {report.summary()} (env={env}, region={REGION}, dry_run={dry_run})", file=out)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Seed KBDC development data (dev only).")
    parser.add_argument("--env", required=True, choices=["dev", "prod"])
    parser.add_argument("--dry-run", action="store_true", help="Print what would be written; make no AWS calls.")
    args = parser.parse_args(argv)
    if args.env == "prod":
        print("ERROR: seed data must never be loaded into prod.", file=sys.stderr)
        return 2
    run(args.env, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
