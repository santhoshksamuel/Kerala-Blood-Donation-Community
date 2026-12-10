"""Delete the imported KSACS blood centres from ``kbdc-<env>-centres``.

Use this before loading an updated centre list. By default only centres whose
ID starts with ``ksacs-2020-`` (the ones ``import_centres.py`` added) are
removed; centres an administrator created by hand are left alone. Pass
``--all`` to remove every centre.

The audit table is not touched: the "centre created" events stay as history.

Usage (from the repository root, with AWS credentials set):
    python scripts/delete_centres.py --env dev              # list what would be deleted; deletes nothing
    python scripts/delete_centres.py --env dev --delete     # delete after you type the environment name
    python scripts/delete_centres.py --env dev --delete --all
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Callable, List, Optional

REGION = "ap-south-1"
IMPORT_PREFIX = "ksacs-2020-"
EXIT_OK, EXIT_CANCELLED = 0, 3


def find_centre_ids(client: Any, table: str, *, only_imported: bool) -> List[str]:
    ids: List[str] = []
    kwargs: dict = {"TableName": table, "ProjectionExpression": "centre_id"}
    while True:
        page = client.scan(**kwargs)
        for item in page.get("Items", []):
            centre_id = item["centre_id"]["S"]
            if not only_imported or centre_id.startswith(IMPORT_PREFIX):
                ids.append(centre_id)
        if "LastEvaluatedKey" not in page:
            return sorted(ids)
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def delete_ids(client: Any, table: str, ids: List[str], out=sys.stdout) -> int:
    """Delete in batches of 25. Returns how many were not deleted."""
    failed = 0
    for start in range(0, len(ids), 25):
        batch = ids[start:start + 25]
        requests = [{"DeleteRequest": {"Key": {"centre_id": {"S": i}}}} for i in batch]
        for _ in range(5):
            response = client.batch_write_item(RequestItems={table: requests})
            requests = response.get("UnprocessedItems", {}).get(table, [])
            if not requests:
                break
        failed += len(requests)
        print(f"  ... {min(start + 25, len(ids))} of {len(ids)} processed", file=out, flush=True)
    return failed


def run(env: str, *, delete: bool, everything: bool, client: Any = None,
        prompt: Callable[[str], str] = input, out=sys.stdout) -> int:
    table = f"kbdc-{env}-centres"
    if client is None:
        import boto3  # needed only for real runs
        client = boto3.client("dynamodb", region_name=REGION)
    ids = find_centre_ids(client, table, only_imported=not everything)
    scope = "all centres" if everything else f"imported centres (IDs starting {IMPORT_PREFIX})"
    print(f"{table} ({REGION}): {len(ids)} {scope} found.", file=out)
    if not delete:
        for i in ids[:5]:
            print(f"  e.g. {i}", file=out)
        print("Nothing deleted. Add --delete to delete them.", file=out)
        return EXIT_OK
    if not ids:
        print("Nothing to delete.", file=out)
        return EXIT_OK
    if prompt(f"Type '{env}' to delete {len(ids)} centres from {table}: ").strip() != env:
        print("Cancelled. Nothing was deleted.", file=out)
        return EXIT_CANCELLED
    failed = delete_ids(client, table, ids, out)
    print(f"Deleted {len(ids) - failed} centres; {failed} not deleted.", file=out)
    return EXIT_OK if not failed else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Delete imported blood centres (ap-south-1).")
    parser.add_argument("--env", required=True, choices=["dev", "prod"])
    parser.add_argument("--delete", action="store_true", help="Really delete. Without it, only list.")
    parser.add_argument("--all", dest="everything", action="store_true",
                        help="Include centres that were not imported from the KSACS list.")
    args = parser.parse_args(argv)
    return run(args.env, delete=args.delete, everything=args.everything)


if __name__ == "__main__":
    sys.exit(main())
