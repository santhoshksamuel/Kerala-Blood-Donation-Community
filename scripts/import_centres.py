"""Import the KSACS blood centres (Change 002 part A; task D.6).

Reads ``scripts/seed/ksacs_centres_2020.json`` (181 centres from the KSACS
"List of Blood Centers in Kerala", 2020) and adds each one to
``kbdc-<env>-centres`` in ap-south-1 as a **verified** centre:

- ID ``ksacs-2020-NNN`` (the list's serial number), so a second run adds
  nothing: existing centres are reported as "exists" and left unchanged,
  including any edits an administrator has made since.
- ``source`` = the list, shown on the public page as
  "Source: KSACS 2020; details may be out of date."
- ``evidence_reference`` = the list, ``verified_by`` = ``system:import``
  (the owner accepted the list as evidence, Change 002 D2).
- No phone numbers (the list has none) and no local bodies.
- One ``CENTRE_CREATED`` audit event per centre, in the same write.

Run ``scripts/load_reference.py`` first. Each centre's district, taluk and PIN
code are checked against the reference data in the table; a centre that does
not pass is skipped and reported, and nothing is written for it.

``prod`` asks you to type ``prod`` before writing.

Usage (from the repository root):

    python scripts/import_centres.py --env dev --dry-run    # plan only, no AWS calls
    python scripts/import_centres.py --env dev              # write (needs boto3 + AWS credentials)

Credentials need ``PutItem`` on ``kbdc-<env>-centres`` and
``kbdc-<env>-audit``, and ``Query`` on ``kbdc-<env>-reference`` (with KMS
through DynamoDB).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REGION = "ap-south-1"
ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = Path(__file__).resolve().parent / "seed" / "ksacs_centres_2020.json"
sys.path.insert(0, str(ROOT / "backend"))

ACTOR = "system:import"
EVIDENCE = "KSACS List of Blood Centers in Kerala (2020)"
EXPECTED_CENTRES = 181
OWNERSHIP = ("government", "private", "co_operative", "defence")
CATEGORIES = ("BB", "BCSU")
EXIT_OK, EXIT_USAGE, EXIT_CANCELLED = 0, 2, 3


def configure_environment(env: str) -> None:
    os.environ["ENV_NAME"] = env
    for logical, physical in (("CENTRES", "centres"), ("REFERENCE", "reference"), ("AUDIT", "audit")):
        os.environ[f"TABLE_{logical}"] = f"kbdc-{env}-{physical}"


def load_data(path: Path = DATA_FILE) -> dict:
    """Read and check the data file (no AWS calls)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    centres = data["centres"]
    problems: List[str] = []
    ids = [c["id"] for c in centres]
    if len(centres) != EXPECTED_CENTRES or len(set(ids)) != EXPECTED_CENTRES:
        problems.append(f"expected {EXPECTED_CENTRES} unique centres, found {len(set(ids))}")
    for c in centres:
        where = c.get("id", "?")
        if not re.fullmatch(r"ksacs-2020-\d{3}", c.get("id", "")):
            problems.append(f"{where}: bad id")
        if not (2 <= len(c.get("name", "")) <= 200) or not c.get("address"):
            problems.append(f"{where}: name or address missing")
        if not re.fullmatch(r"6\d{5}", c.get("pin_code") or ""):
            problems.append(f"{where}: bad PIN code")
        if not c.get("district_id") or not c.get("taluk_id"):
            problems.append(f"{where}: district or taluk missing")
        if c.get("ownership") not in OWNERSHIP or c.get("category") not in CATEGORIES:
            problems.append(f"{where}: unknown ownership or category")
    if not (data.get("source") or {}).get("note"):
        problems.append("source note missing")
    if problems:
        raise ValueError("Data file check failed: " + "; ".join(problems[:10]))
    return data


def centre_fields(c: Dict[str, Any], source: Dict[str, Any], timestamp: str) -> dict:
    """The stored attributes of one imported centre (without ID and index keys)."""
    fields = {
        "name": c["name"], "address": c["address"], "pin_code": c["pin_code"],
        "district_id": c["district_id"], "taluk_id": c["taluk_id"],
        "ownership": c["ownership"], "category": c["category"], "naco_supported": bool(c.get("naco_supported")),
        "authorisation_status": "verified", "evidence_reference": EVIDENCE,
        "verified_by": ACTOR, "verified_at": timestamp, "created_by": ACTOR,
        "source": {"name": source["name"], "edition": source["edition"], "note": source["note"],
                   "serial": c["serial"]},
    }
    if c.get("category_note"):
        fields["category_note"] = c["category_note"]
    return fields


class Report:
    def __init__(self) -> None:
        self.rows: List[tuple] = []

    def add(self, key: str, status: str, note: str = "") -> None:
        self.rows.append((key, status, note))

    def count(self, status: str) -> int:
        return sum(1 for _, s, _ in self.rows if s == status)

    def summary(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for _, status, _ in self.rows:
            out[status] = out.get(status, 0) + 1
        return out


PROGRESS_EVERY = 10


def import_all(report: Report, data: dict, *, write: bool, out=None) -> None:
    from repositories import centres_repository as centres
    from services import audit_service, reference_service
    from utils.dates import utc_timestamp
    from utils.errors import Conflict, ValidationError

    source = data["source"]
    total = len(data["centres"])
    for c in data["centres"]:
        done = len(report.rows)
        if write and out is not None and done and done % PROGRESS_EVERY == 0:
            print(f"  ... {done} of {total} centres done "
                  f"({report.count('created')} added, {report.count('exists')} already there, "
                  f"{report.count('skipped')} skipped)", file=out, flush=True)
        key = c["id"]
        if not write:
            report.add(key, "planned", f"{c['district_id']}/{c['taluk_id']} {c['name']}")
            continue
        if centres.get_centre(key) is not None:
            report.add(key, "exists")
            continue
        try:
            reference_service.validate_area(c["district_id"], c["taluk_id"], None, local_body_required=False)
            reference_service.validate_pin_for_district(c["pin_code"], c["district_id"])
        except ValidationError as exc:
            report.add(key, "skipped", f"reference check failed: {exc.fields or exc}")
            continue
        timestamp = utc_timestamp()
        item = centres.new_centre_item(key, centre_fields(c, source, timestamp), now=timestamp)
        audit_op = audit_service.record_op(
            actor_id=ACTOR, actor_role="system", action="CENTRE_CREATED", category="centre",
            target_type="CENTRE", target_id=key,
            details={"name": c["name"], "district_id": c["district_id"], "status": "verified",
                     "has_coordinates": False, "source": f"{source['name']} {source['edition']}",
                     "evidence_reference": EVIDENCE},
        )
        try:
            centres.create_centre(item, extra_ops=[audit_op])
            report.add(key, "created")
        except Conflict:
            report.add(key, "exists")


def _confirm_prod(prompt: Callable[[str], str]) -> bool:
    return prompt("You are about to add blood centres to PROD. Type 'prod' to continue: ").strip() == "prod"


def run(env: str, *, dry_run: bool, dynamodb_client: Any = None, prompt: Callable[[str], str] = input,
        out=sys.stdout, data_file: Path = DATA_FILE) -> int:
    """Returns a process exit code. The client and prompt are injectable for tests."""
    data = load_data(data_file)
    print(f"Environment {env}, region {REGION}: {len(data['centres'])} centres in {data_file.name} "
          f"({data['source']['name']} {data['source']['edition']})", file=out)
    if not dry_run and env == "prod" and not _confirm_prod(prompt):
        print("Cancelled. Nothing was written.", file=out)
        return EXIT_CANCELLED
    configure_environment(env)  # only after the prod confirmation: a cancelled run changes nothing
    if not dry_run:
        from repositories import base

        if dynamodb_client is None:
            import boto3  # needed only for real runs

            dynamodb_client = boto3.client("dynamodb", region_name=REGION)
        base.set_client(dynamodb_client)

    report = Report()
    if not dry_run:
        print(f"Writing {len(data['centres'])} centres one at a time; this takes a few minutes. "
              "Do not press Ctrl+C: if you do, just run the script again.", file=out, flush=True)
    import_all(report, data, write=not dry_run, out=out)
    for key, status, note in report.rows:
        if status != "exists":
            print(f"{status:8} {key}  {note}".rstrip(), file=out)
    if report.count("exists"):
        print(f"exists   {report.count('exists')} centre(s) already stored, left unchanged", file=out)
    print(f"Summary: {report.summary()} (env={env}, region={REGION}, dry_run={dry_run})", file=out)
    if dry_run:
        print("Dry run: no AWS calls were made. Centres already stored are reported as 'exists' in a real run.",
              file=out)
    elif report.count("skipped"):
        print("Some centres were skipped. Run scripts/load_reference.py first, then run this script again.", file=out)
    return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Import the KSACS 2020 blood centres as verified centres (ap-south-1).")
    parser.add_argument("--env", required=True, choices=["dev", "prod"])
    parser.add_argument("--dry-run", action="store_true", help="Print the plan; make no AWS calls.")
    args = parser.parse_args(argv)
    try:
        return run(args.env, dry_run=args.dry_run)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
