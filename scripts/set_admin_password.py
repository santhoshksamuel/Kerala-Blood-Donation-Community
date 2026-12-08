"""Set the administrator username and password (Change 001; design 14.4).

There is one administrator account (role ``super_admin``). An operator with
AWS credentials runs this after deploying, and again whenever the password
should change:

    python scripts/set_admin_password.py --env dev --dry-run
    python scripts/set_admin_password.py --env dev                 # username "admin"
    python scripts/set_admin_password.py --env dev --username kbdcadmin

The password is typed twice at a hidden prompt (``getpass``): it is never a
command-line argument, so it does not end up in shell history, and it is
never printed, logged or written to a file.

What it does:

1. Hashes the password: PBKDF2-HMAC-SHA256, 600,000 iterations, random
   16-byte salt (``backend/utils/passwords.py``).
2. One DynamoDB transaction in ``kbdc-<env>-users`` / ``kbdc-<env>-audit``:
   creates the administrator account (``super_admin``, active, no mobile
   number), or updates it and increments ``token_version`` so existing admin
   sessions end; writes ``ADMIN_PASSWORD_SET`` (actor ``system:operator``).
3. Stores ``{username, user_id, salt, hash, iterations}`` in the
   ``kbdc/<env>/admin-credentials`` secret. The plain password is not stored.

The account ID is kept in the secret, so running the script again changes
the password of the same account. Region is always ``ap-south-1``.

Credentials need ``secretsmanager:GetSecretValue`` and ``PutSecretValue`` on
``kbdc/<env>/admin-credentials`` (with KMS through Secrets Manager), DynamoDB
``GetItem``/``PutItem``/``UpdateItem`` on ``kbdc-<env>-users`` and ``PutItem``
on ``kbdc-<env>-audit``. A real run needs ``pip install boto3``.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, List, Optional

REGION = "ap-south-1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 3, 2
ACTOR = "system:operator"
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")


def secret_id(env: str) -> str:
    return f"kbdc/{env}/admin-credentials"


def configure_environment(env: str) -> None:
    os.environ["ENV_NAME"] = env
    for logical, physical in (("USERS", "users"), ("AUDIT", "audit")):
        os.environ[f"TABLE_{logical}"] = f"kbdc-{env}-{physical}"


def read_password_twice(prompt: Callable[[str], str] = getpass.getpass, out=sys.stdout) -> Optional[str]:
    from utils.passwords import check_strength

    first = prompt("New admin password (hidden): ")
    try:
        check_strength(first)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=out)
        return None
    if prompt("Type it again: ") != first:
        print("ERROR: the two passwords do not match. Nothing was changed.", file=out)
        return None
    return first


def run(env: str, username: str, *, dry_run: bool = False, secrets_client: Any = None, dynamodb_client: Any = None,
        prompt: Callable[[str], str] = getpass.getpass, out=sys.stdout) -> int:
    """Returns a process exit code. Clients and the prompt are injectable for tests."""
    username = (username or "").strip().lower()
    if not USERNAME_RE.match(username):
        print("ERROR: the username must be 3-32 characters: lower-case letters, digits, '.', '_' or '-'.", file=out)
        return EXIT_USAGE
    configure_environment(env)
    print(f"Environment {env}, region {REGION}, username {username}", file=out)
    if dry_run:
        print(f"Dry run: would ask for a password, store its hash in {secret_id(env)} and create or update the "
              "administrator account. No AWS calls made.", file=out)
        return EXIT_OK

    password = read_password_twice(prompt, out)
    if password is None:
        return EXIT_USAGE

    from repositories import base, users_repository as users
    from services import audit_service
    from utils.crypto import new_uuid
    from utils.dates import utc_timestamp
    from utils.passwords import hash_password

    if secrets_client is None or dynamodb_client is None:
        import boto3  # needed only for real runs

        secrets_client = secrets_client or boto3.client("secretsmanager", region_name=REGION)
        dynamodb_client = dynamodb_client or boto3.client("dynamodb", region_name=REGION)
    base.set_client(dynamodb_client)

    try:
        current = json.loads(secrets_client.get_secret_value(SecretId=secret_id(env))["SecretString"])
    except Exception as exc:  # noqa: BLE001 - the message may name the secret, never its value
        print(f"ERROR: could not read {secret_id(env)} ({type(exc).__name__}). Is the stack deployed?", file=out)
        return EXIT_FAILED
    user_id = current.get("user_id") if isinstance(current, dict) and isinstance(current.get("user_id"), str) else None
    user_id = user_id or new_uuid()

    credentials = {"username": username, "user_id": user_id, **hash_password(password)}
    password = None  # drop the plaintext reference

    timestamp = utc_timestamp()
    existing = users.get_user(user_id)
    ops: List[dict] = []
    if existing is None:
        ops.append(base.put_op(users.TABLE, {
            "user_id": user_id, "role": "super_admin", "staff_role": "super_admin", "account_status": "active",
            "token_version": 0, "username": username, "created_at": timestamp, "updated_at": timestamp,
        }, condition="attribute_not_exists(user_id)"))
    else:
        ops.append(base.update_op(
            users.TABLE, {"user_id": user_id},
            "SET #role = :r, staff_role = :r, account_status = :a, username = :u, updated_at = :now "
            "ADD token_version :one",
            condition="attribute_exists(user_id)",
            names={"#role": "role"},
            values={":r": "super_admin", ":a": "active", ":u": username, ":now": timestamp, ":one": 1},
        ))
    ops.append(audit_service.record_op(
        actor_id=ACTOR, actor_role="system", action="ADMIN_PASSWORD_SET", category="admin_mgmt",
        target_type="USER", target_id=user_id,
        details={"username": username, "account_created": existing is None},
    ))
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        print("ERROR: the account changed while this script ran. Nothing was written; run it again.", file=out)
        return EXIT_FAILED

    try:
        secrets_client.put_secret_value(SecretId=secret_id(env), SecretString=json.dumps(credentials))
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: could not store the new password ({type(exc).__name__}). The old password still works; "
              "run the script again.", file=out)
        return EXIT_FAILED

    verb = "Created" if existing is None else "Updated"
    print(f"{verb} the administrator account '{username}'. The new password works within 5 minutes "
          "(Lambda secret cache); existing admin sessions have ended.", file=out)
    return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Set the KBDC administrator username and password (ap-south-1).")
    parser.add_argument("--env", required=True, choices=["dev", "prod"])
    parser.add_argument("--username", default="admin", help="Administrator username (default: admin).")
    parser.add_argument("--dry-run", action="store_true", help="Show what would happen; make no AWS calls.")
    args = parser.parse_args(argv)
    return run(args.env, args.username, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
