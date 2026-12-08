"""Load all Kerala districts, taluks and PIN mappings (Change 002 part A; task D.2).

Reads ``scripts/seed/kerala_districts_taluks.json`` (14 districts, 78 taluks
with LGD codes, PIN-code-to-district mappings; derived from the owner's
``kerala_villages.csv``) and adds whatever is missing to
``kbdc-<env>-reference`` in ap-south-1.

- **Add only.** Items that already exist are left unchanged and reported as
  "exists", so administrator edits are never overwritten and a second run
  changes nothing. The sample IDs already on dev (``tvm``, ``ekm``, ``kkd``
  and their six taluks) are the same IDs, so they are kept as they are.
- **No local bodies.** They come from a separate list (Change 002 part B).
- One ``REFERENCE_LOADED`` audit event (actor ``system:import``) records the
  counts after a real run that added anything.
- ``prod`` asks you to type ``prod`` before writing.

Usage (from the repository root):

    python scripts/load_reference.py --env dev --dry-run    # plan only, no AWS calls
    python scripts/load_reference.py --env dev              # write (needs boto3 + AWS credentials)

Credentials need ``PutItem`` and ``Query`` on ``kbdc-<env>-reference`` and
``PutItem`` on ``kbdc-<env>-audit`` (with KMS through DynamoDB).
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
DATA_FILE = Path(__file__).resolve().parent / "seed" / "kerala_districts_taluks.json"
sys.path.insert(0, str(ROOT / "backend"))

ACTOR = "system:import"
SOURCE = "kerala_villages.csv (LGD codes)"
EXIT_OK, EXIT_USAGE, EXIT_CANCELLED = 0, 2, 3


def configure_environment(env: str) -> None:
    os.environ["ENV_NAME"] = env
    for logical, physical in (("REFERENCE", "reference"), ("AUDIT", "audit")):
        os.environ[f"TABLE_{logical}"] = f"kbdc-{env}-{physical}"


def load_data(path: Path = DATA_FILE) -> dict:
    """Read and check the data file (counts, IDs, parents)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    districts, taluks, pins = data["districts"], data["taluks"], data["pin_mappings"]
    district_ids = {d["id"] for d in districts}
    problems: List[str] = []
    if len(districts) != 14 or len(district_ids) != 14:
        problems.append(f"expected 14 districts, found {len(district_ids)}")
    if len(taluks) != 78 or len({t["id"] for t in taluks}) != 78:
        problems.append(f"expected 78 taluks, found {len({t['id'] for t in taluks})}")
    problems += [f"taluk {t['id']} has unknown district {t['district_id']}" for t in taluks
                 if t["district_id"] not in district_ids]
    problems += [f"PIN {p['pin_code']} has unknown district {p['district_id']}" for p in pins
                 if p["district_id"] not in district_ids]
    if problems:
        raise ValueError("Data file check failed: " + "; ".join(problems))
    return data


class Report:
    def __init__(self) -> None:
        self.rows: List[tuple] = []

    def add(self, kind: str, key: str, status: str) -> None:
        self.rows.append((kind, key, status))

    def count(self, status: str, kind: Optional[str] = None) -> int:
        return sum(1 for k, _, s in self.rows if s == status and (kind is None or k == kind))

    def summary(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for _, _, status in self.rows:
            out[status] = out.get(status, 0) + 1
        return out


PROGRESS_EVERY = 50


def load(report: Report, data: dict, *, write: bool, out=None) -> None:
    from repositories import reference_repository as ref
    from utils.errors import Conflict

    total = len(data["districts"]) + len(data["taluks"]) + len(data["pin_mappings"])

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
        done = len(report.rows)
        if out is not None and (done % PROGRESS_EVERY == 0 or done == total):
            print(f"  ... {done} of {total} items checked or added "
                  f"({report.count('created')} added, {report.count('exists')} already there)", file=out, flush=True)

    for d in data["districts"]:
        create("district", d["id"], {"name_en": d["name_en"], "sort": d["sort"], "lgd_code": d["lgd_code"],
                                     "source": SOURCE})
    for t in data["taluks"]:
        fields = {"name_en": t["name_en"], "lgd_code": t["lgd_code"], "source": SOURCE}
        if t.get("lgd_name"):
            fields["lgd_name"] = t["lgd_name"]
        create("taluk", t["id"], fields, parent=t["district_id"])
    for p in data["pin_mappings"]:
        create("pin_mapping", p["district_id"], {"source": SOURCE}, parent=p["pin_code"])


def _confirm_prod(prompt: Callable[[str], str]) -> bool:
    return prompt("You are about to add reference data to PROD. Type 'prod' to continue: ").strip() == "prod"


def run(env: str, *, dry_run: bool, dynamodb_client: Any = None, prompt: Callable[[str], str] = input,
        out=sys.stdout, data_file: Path = DATA_FILE) -> int:
    """Returns a process exit code. The client and prompt are injectable for tests."""
    data = load_data(data_file)
    print(f"Environment {env}, region {REGION}: {len(data['districts'])} districts, {len(data['taluks'])} taluks, "
          f"{len(data['pin_mappings'])} PIN mappings in {data_file.name}", file=out)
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
        print("Writing. About 1,100 items one at a time; this takes a few minutes. Do not press Ctrl+C: "
              "if you do, just run the script again.", file=out, flush=True)
    load(report, data, write=not dry_run, out=out)
    for kind, key, status in report.rows:
        if status != "exists":
            print(f"{status:8} {kind:12} {key}", file=out)
    if report.count("exists"):
        print(f"exists   {report.count('exists')} item(s) already stored, left unchanged", file=out)

    if not dry_run and report.count("created"):
        from services import audit_service

        audit_service.record(
            actor_id=ACTOR, actor_role="system", action="REFERENCE_LOADED", category="reference",
            target_type="REFERENCE", target_id="kerala-districts-taluks",
            details={"source": SOURCE, "districts_created": report.count("created", "district"),
                     "taluks_created": report.count("created", "taluk"),
                     "pin_mappings_created": report.count("created", "pin_mapping"),
                     "already_present": report.count("exists")},
        )
    print(f"Summary: {report.summary()} (env={env}, region={REGION}, dry_run={dry_run})", file=out)
    if dry_run:
        print("Dry run: no AWS calls were made. Items that already exist are reported as 'exists' in a real run.",
              file=out)
    return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Add all Kerala districts, taluks and PIN mappings (ap-south-1).")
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
