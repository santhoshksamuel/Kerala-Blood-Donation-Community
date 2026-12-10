#!/usr/bin/env python3
"""Build the frontend for one environment (task 15.1; Req 22.4).

What it does:
  1. Finds the public URLs for the environment:
     - from the CloudFormation stack outputs ``ApiBaseUrl`` and ``WebsiteUrl``,
       read with ``aws cloudformation describe-stacks`` (read-only), or
     - from ``--stack-outputs-file`` (saved ``describe-stacks`` JSON), or
     - from ``--api-url`` (offline / local use; no AWS call at all).
  2. Writes ``frontend/js/config.js`` with public values only.
  3. Copies the frontend into ``dist/<env>/`` ready for upload.

What it never does: upload, deploy, invalidate caches, or call any AWS API
that changes something. Uploading ``dist/<env>/`` is a separate, approved
step (see docs/DEPLOYMENT.md, task 17.5).

Examples:
  python scripts/build_frontend.py --env dev
  python scripts/build_frontend.py --env dev --api-url https://abc123.execute-api.ap-south-1.amazonaws.com/dev
  python scripts/build_frontend.py --env prod --stack-outputs-file outputs.json --privacy-notice-version 2026-01
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PARAMETERS = ROOT / "infrastructure" / "parameters"
REGION = "ap-south-1"
ENVIRONMENTS = ("dev", "prod")

# Files that must not be shipped.
EXCLUDE_NAMES = {".gitkeep", "config.example.js", ".DS_Store", "Thumbs.db"}

API_URL_RE = re.compile(r"^https://[a-z0-9]{10}\.execute-api\.ap-south-1\.amazonaws\.com/[A-Za-z0-9_-]{1,128}$")
SITE_URL_RE = re.compile(r"^https://[a-z0-9.-]+\.cloudfront\.net$")
NOTICE_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


class BuildError(Exception):
    """A problem the user can fix; printed without a traceback."""


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def stack_settings(env: str) -> Dict[str, str]:
    """Stack name and region from infrastructure/parameters/<env>.toml."""
    path = PARAMETERS / f"{env}.toml"
    if not path.is_file():
        raise BuildError(f"Missing {path.relative_to(ROOT)}")
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    # samconfig layout: [default.global.parameters], overridden by [default.deploy.parameters].
    default = data.get("default", {})
    params = {**default.get("global", {}).get("parameters", {}), **default.get("deploy", {}).get("parameters", {})}
    name = params.get("stack_name")
    region = params.get("region")
    if not name or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,127}", str(name)):
        raise BuildError(f"stack_name not found or invalid in {path.name}")
    if region != REGION:
        raise BuildError(f"region in {path.name} must be {REGION} (found {region!r})")
    return {"stack_name": str(name), "region": REGION}


def outputs_from_describe(doc: dict, stack_name: str) -> Dict[str, str]:
    """Pick OutputKey -> OutputValue from ``describe-stacks`` JSON."""
    stacks = doc.get("Stacks") if isinstance(doc, dict) else None
    if not stacks:
        raise BuildError("The stack description has no 'Stacks' entry.")
    stack = next((s for s in stacks if s.get("StackName") == stack_name), stacks[0])
    status = str(stack.get("StackStatus", ""))
    if status.endswith("_FAILED") or status.startswith("DELETE") or status.endswith("ROLLBACK_COMPLETE"):
        raise BuildError(f"Stack {stack_name} is in status {status}; build stopped.")
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", []) if "OutputKey" in o and "OutputValue" in o}


def read_stack_outputs(stack_name: str, region: str) -> Dict[str, str]:
    """Read-only call: aws cloudformation describe-stacks."""
    aws = shutil.which("aws")
    if not aws:
        raise BuildError("AWS CLI not found. Install it, or use --api-url for an offline build.")
    cmd = [aws, "cloudformation", "describe-stacks", "--stack-name", stack_name, "--region", region, "--output", "json"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        raise BuildError("The AWS CLI did not answer within 60 seconds.") from None
    if result.returncode != 0:
        # The CLI's message is safe to show (no secrets); keep it short.
        message = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or ["unknown error"]
        raise BuildError(f"Could not read stack {stack_name}: {message[0]}")
    try:
        return outputs_from_describe(json.loads(result.stdout), stack_name)
    except json.JSONDecodeError:
        raise BuildError("The AWS CLI returned output that is not JSON.") from None


def check_api_url(url: str, *, strict: bool) -> str:
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise BuildError("The API URL must be a plain https:// URL (no credentials, query or fragment).")
    if strict and not API_URL_RE.fullmatch(url):
        raise BuildError("The API URL must look like https://<api-id>.execute-api.ap-south-1.amazonaws.com/<stage>.")
    return url


def check_site_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    url = url.strip().rstrip("/")
    if not SITE_URL_RE.fullmatch(url):
        raise BuildError("WebsiteUrl must look like https://<id>.cloudfront.net.")
    return url


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------

def config_js(env: str, api_url: str, site_url: Optional[str], notice: str) -> str:
    """config.js content. Values are JSON-encoded, so they are valid JS literals."""
    values = {"environment": env, "apiBaseUrl": api_url, "privacyNoticeVersion": notice}
    if site_url:
        values["siteUrl"] = site_url
    body = ",\n".join(f"  {k}: {json.dumps(v)}" for k, v in values.items())
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        "/*\n"
        f" * Generated by scripts/build_frontend.py for '{env}' at {stamp}.\n"
        " * Public values only. Do not edit by hand; run the script again instead.\n"
        " */\n"
        f"window.KBDC_CONFIG = Object.freeze({{\n{body}\n}});\n"
    )


def build_dist(target: Path) -> int:
    """Copy frontend/ to target (replacing it). Returns the number of files copied."""
    target = target.resolve()
    dist_root = (ROOT / "dist").resolve()
    # Only ever delete a directory inside <repo>/dist.
    if dist_root not in target.parents:
        raise BuildError(f"The output folder must be inside {dist_root}.")
    if target.exists():
        shutil.rmtree(target)
    count = 0
    for src in FRONTEND.rglob("*"):
        rel = src.relative_to(FRONTEND)
        if src.is_dir() or src.name in EXCLUDE_NAMES or any(p.startswith(".") for p in rel.parts):
            continue
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        count += 1
    add_version_tags(target)
    return count


ASSET_REF_RE = re.compile(r'((?:href|src)=")(/(?:css|js)/[^"?#]+)(")')


def add_version_tags(target: Path) -> str:
    """Add ``?v=<hash>`` to the CSS and JS links in the copied HTML pages.

    The hash comes from the content of every non-HTML file, so it changes
    whenever a stylesheet, script or image changes. Browsers then fetch the
    new files instead of reusing an old cached copy. The source files in
    ``frontend/`` are not touched.
    """
    digest = hashlib.sha1()
    for path in sorted(p for p in target.rglob("*") if p.is_file() and p.suffix != ".html"):
        digest.update(path.relative_to(target).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    version = digest.hexdigest()[:10]
    for page in target.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        tagged = ASSET_REF_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={version}{m.group(3)}", text)
        if tagged != text:
            page.write_text(tagged, encoding="utf-8", newline="")
    return version


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate frontend/js/config.js and dist/<env>/ (no upload).")
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--api-url", help="Offline build: API stage URL to use instead of reading the stack.")
    source.add_argument("--stack-outputs-file", type=Path, help="Saved 'aws cloudformation describe-stacks' JSON.")
    parser.add_argument("--site-url", help="With --api-url: the CloudFront site URL (optional).")
    parser.add_argument("--privacy-notice-version", default="draft-1",
                        help="Version label of the approved privacy notice (AD-013). Default: draft-1.")
    parser.add_argument("--allow-non-aws-api-url", action="store_true",
                        help="With --api-url: accept any https URL (for local testing against a stub).")
    parser.add_argument("--no-dist", action="store_true", help="Only write frontend/js/config.js.")
    args = parser.parse_args(argv)

    try:
        if not NOTICE_RE.fullmatch(args.privacy_notice_version):
            raise BuildError("--privacy-notice-version: use 1-40 letters, digits, '.', '_' or '-'.")
        if args.allow_non_aws_api_url and not args.api_url:
            raise BuildError("--allow-non-aws-api-url only applies with --api-url.")
        if args.site_url and not args.api_url:
            raise BuildError("--site-url only applies with --api-url (otherwise it comes from the stack).")

        if args.api_url:
            api_url = check_api_url(args.api_url, strict=not args.allow_non_aws_api_url)
            site_url = check_site_url(args.site_url)
            source_text = "command line (offline)"
        else:
            settings = stack_settings(args.env)
            if args.stack_outputs_file:
                try:
                    doc = json.loads(args.stack_outputs_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise BuildError(f"Cannot read {args.stack_outputs_file}: {exc}") from None
                outputs = outputs_from_describe(doc, settings["stack_name"])
                source_text = f"{args.stack_outputs_file}"
            else:
                outputs = read_stack_outputs(settings["stack_name"], settings["region"])
                source_text = f"stack {settings['stack_name']} ({settings['region']})"
            if "ApiBaseUrl" not in outputs:
                raise BuildError("The stack has no ApiBaseUrl output. Was it deployed from this template?")
            api_url = check_api_url(outputs["ApiBaseUrl"], strict=True)
            site_url = check_site_url(outputs.get("WebsiteUrl"))

        content = config_js(args.env, api_url, site_url, args.privacy_notice_version)
        config_path = FRONTEND / "js" / "config.js"
        config_path.write_text(content, encoding="utf-8", newline="\n")

        print(f"Source:          {source_text}")
        print(f"API base URL:    {api_url}")
        print(f"Website URL:     {site_url or '(not set)'}")
        print(f"Privacy notice:  {args.privacy_notice_version}")
        print(f"Wrote            {config_path.relative_to(ROOT)}")
        if not args.no_dist:
            target = ROOT / "dist" / args.env
            count = build_dist(target)
            print(f"Copied {count} files to {target.relative_to(ROOT)}")
        print("Nothing was uploaded. Uploading dist/ is a separate, approved step.")
        return 0
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
