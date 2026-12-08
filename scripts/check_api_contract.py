#!/usr/bin/env python3
"""Check that the frontend's API calls match the routes in template.yaml (task 15.2).

For every call in frontend/js:
    api.get(path, ...)  api.post(path, body, ...)  api.put(path, body, ...)
    request("METHOD", path, ...)  send("METHOD", buildUrl(path), ...)
the script works out the method, the path (string literals, template
literals, ``+`` concatenation and simple ``const`` aliases; any other
expression becomes a ``{param}`` path segment) and the auth mode
(``auth: "user" | "seeker"``, otherwise none). It then compares them with the
``Type: Api`` events in the SAM template:

    UserAuthorizer -> user     SeekerAuthorizer -> seeker     no Auth -> none

Reported as mismatches (exit code 1):
  - a call whose method + path has no route;
  - a call whose auth mode differs from the route's authorizer;
  - a call whose path could not be worked out.
Routes no page calls are listed for information only.

Usage:
  python scripts/check_api_contract.py
  python scripts/check_api_contract.py --verbose
  python scripts/check_api_contract.py --frontend <dir> --template <file>
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
AUTHORIZERS = {"UserAuthorizer": "user", "SeekerAuthorizer": "seeker"}
PARAM = "{p}"


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    auth: str
    line: int


@dataclass
class Call:
    file: str
    line: int
    method: str
    path: Optional[str]
    auth: str
    raw: str = ""
    problems: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Template routes
# ---------------------------------------------------------------------------

def parse_template(text: str) -> List[Route]:
    """Collect Type: Api events (Path, Method, Auth.Authorizer) without a YAML library.

    SAM tags such as !Ref and !Sub make plain YAML loading awkward, and the
    event blocks have a fixed shape, so an indentation scan is enough.
    """
    lines = text.splitlines()
    routes: List[Route] = []
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s+)Type:\s*Api\s*$", lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        start = i
        props: Dict[str, str] = {}
        j = i + 1
        while j < len(lines):
            line = lines[j]
            if line.strip() and not line.strip().startswith("#"):
                cur = len(line) - len(line.lstrip())
                if cur < indent:
                    break
                kv = re.match(r"^\s+(Path|Method|Authorizer):\s*(\S+)\s*$", line)
                if kv and kv.group(1) not in props:
                    props[kv.group(1)] = kv.group(2)
            j += 1
        if "Path" in props and "Method" in props:
            routes.append(Route(props["Method"].upper(), props["Path"],
                                AUTHORIZERS.get(props.get("Authorizer", ""), "none" if "Authorizer" not in props else "?"),
                                start + 1))
        i = j
    return routes


# ---------------------------------------------------------------------------
# Frontend calls
# ---------------------------------------------------------------------------

def _strip_comments(src: str) -> str:
    """Remove // and /* */ comments, keeping strings and line numbers intact."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "\"'`":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            chunk = src[i:(n if j < 0 else j + 2)]
            out.append("\n" * chunk.count("\n"))
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _split_args(src: str, start: int) -> Tuple[List[str], int]:
    """Split call arguments starting just after '('. Returns (args, index after ')')."""
    args, depth, cur, i = [], 0, [], start
    while i < len(src):
        c = src[i]
        if c in "\"'`":
            j = i + 1
            while j < len(src) and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            cur.append(src[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                args.append("".join(cur).strip())
                return [a for a in args if a], i + 1
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    return args, i


def _split_plus(expr: str) -> List[str]:
    parts, depth, cur, i = [], 0, [], 0
    while i < len(expr):
        c = expr[i]
        if c in "\"'`":
            j = i + 1
            while j < len(expr) and expr[j] != c:
                j += 2 if expr[j] == "\\" else 1
            cur.append(expr[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "+" and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur).strip())
    return parts


def resolve_path(expr: str, consts: Dict[str, str], depth: int = 0) -> Optional[str]:
    """Turn a path expression into a path with {p} for dynamic parts.

    Only the outermost expression must start with "/"; a const alias may hold
    any fragment (for example ``const t = listContext.type``).
    """
    if depth > 5:
        return None
    out = []
    for part in _split_plus(expr):
        if not part:
            return None
        if part[0] in "\"'" and part[-1] == part[0]:
            out.append(part[1:-1])
        elif part[0] == "`" and part[-1] == "`":
            out.append(re.sub(r"\$\{[^}]*\}", PARAM, part[1:-1]))
        elif re.fullmatch(r"[A-Za-z_$][\w$]*", part) and part in consts:
            inner = resolve_path(consts[part], consts, depth + 1)
            if inner is None:
                return None
            out.append(inner)
        else:
            out.append(PARAM)
    path = "".join(out)
    path = re.sub(r"\{p\}(\{p\})+", PARAM, path)
    if depth == 0 and not path.startswith("/"):
        return None
    return path


def parse_frontend_file(path: Path, rel: str) -> List[Call]:
    src = _strip_comments(path.read_text(encoding="utf-8"))
    consts = {m.group(1): m.group(2).strip()
              for m in re.finditer(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*([^;\n]+);", src)}
    calls: List[Call] = []
    patterns = [
        (re.compile(r"\bapi\.(get|post|put|delete|patch)\s*\("), "api"),
        (re.compile(r"(?<![\w.])request\s*\(\s*\"(GET|POST|PUT|DELETE|PATCH)\"\s*,"), "request"),
        (re.compile(r"\bsend\s*\(\s*\"(GET|POST|PUT|DELETE|PATCH)\"\s*,\s*buildUrl\s*\("), "send"),
    ]
    for regex, kind in patterns:
        for m in regex.finditer(src):
            line = src.count("\n", 0, m.start()) + 1
            method = m.group(1).upper()
            args, _ = _split_args(src, m.end())
            path_expr = args[0] if args else ""
            raw = path_expr
            if rel.endswith("js/api.js") and path_expr in ("path", "url"):
                continue  # api.js's own generic wrappers (api.get = (path) => request("GET", path))
            if kind == "send":
                auth = "none"  # send(..., buildUrl(...)) is only used for the public token refresh
            else:
                auth_m = re.search(r"\bauth\s*:\s*\"(user|seeker|none)\"", " ".join(args[1:]))
                auth = auth_m.group(1) if auth_m else "none"
            resolved = resolve_path(path_expr, consts)
            call = Call(rel, line, method, resolved, auth, raw)
            if resolved is None:
                call.problems.append(f"could not work out the path from: {raw}")
            calls.append(call)
    return calls


def parse_frontend(js_dir: Path) -> List[Call]:
    calls: List[Call] = []
    for path in sorted(js_dir.rglob("*.js")):
        if path.name in ("config.js", "config.example.js"):
            continue
        calls.extend(parse_frontend_file(path, path.relative_to(js_dir.parent).as_posix()))
    return calls


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _segments(path: str) -> List[str]:
    return [s for s in path.strip("/").split("/")]


def path_matches(call_path: str, route_path: str) -> bool:
    a, b = _segments(call_path), _segments(route_path)
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        route_param = y.startswith("{") and y.endswith("}")
        if route_param:
            if not x or x.startswith("{") and x != PARAM:
                return False
            continue  # literal or {p} fills a route parameter
        if x != y:
            return False  # {p} cannot stand for a fixed route segment
    return True


def check(calls: List[Call], routes: List[Route]) -> Tuple[List[str], List[Route]]:
    mismatches: List[str] = []
    used = set()
    for c in calls:
        where = f"{c.file}:{c.line}"
        if c.problems:
            mismatches.extend(f"{where}  {p}" for p in c.problems)
            continue
        same_path = [r for r in routes if path_matches(c.path, r.path)]
        exact = [r for r in same_path if r.method == c.method]
        if not exact:
            if same_path:
                methods = ", ".join(sorted({r.method for r in same_path}))
                mismatches.append(f"{where}  {c.method} {c.path}: method not allowed (route has {methods})")
            else:
                mismatches.append(f"{where}  {c.method} {c.path}: no such route in the template")
            continue
        route = exact[0]
        used.add(route)
        if route.auth != c.auth:
            mismatches.append(f"{where}  {c.method} {c.path}: frontend sends auth '{c.auth}', route expects '{route.auth}' (template line {route.line})")
    unused = [r for r in routes if r not in used]
    return mismatches, unused


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Compare frontend API calls with template.yaml routes.")
    parser.add_argument("--frontend", type=Path, default=ROOT / "frontend" / "js", help="Folder with the frontend JS.")
    parser.add_argument("--template", type=Path, default=ROOT / "infrastructure" / "template.yaml")
    parser.add_argument("--verbose", action="store_true", help="List every call and route.")
    args = parser.parse_args(argv)

    routes = parse_template(args.template.read_text(encoding="utf-8"))
    calls = parse_frontend(args.frontend)
    mismatches, unused = check(calls, routes)

    print(f"Template routes: {len(routes)}   Frontend calls: {len(calls)}")
    if args.verbose:
        print("\nFrontend calls:")
        for c in calls:
            print(f"  {c.method:6} {c.path or '?':45} auth={c.auth:6} {c.file}:{c.line}")
        print("\nTemplate routes:")
        for r in routes:
            print(f"  {r.method:6} {r.path:45} auth={r.auth:6} line {r.line}")
    if unused:
        print("\nRoutes not called by the frontend (information only):")
        for r in unused:
            print(f"  {r.method:6} {r.path}  auth={r.auth}")
    if mismatches:
        print(f"\nMISMATCHES: {len(mismatches)}")
        for m in mismatches:
            print("  " + m)
        return 1
    print("\nMismatches: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
