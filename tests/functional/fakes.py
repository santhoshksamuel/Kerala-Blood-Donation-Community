"""In-memory fakes for the functional tests (task 16.1).

- ``FakeDynamo``: a DynamoDB low-level client (the subset the repositories use).
- ``FakeSecrets``: a Secrets Manager client returning and storing JSON secrets.

``FakeDynamo`` supports get_item, put_item, update_item, delete_item, query
(table and GSI, with filters, limits and ExclusiveStartKey), batch_get_item
and transact_write_items (all-or-nothing, with CancellationReasons), and the
expression features the code uses:
  attribute_exists / attribute_not_exists / begins_with / contains / size,
  = <> < <= > >= BETWEEN, AND / OR / NOT, parentheses, #names, :values,
  dotted paths; SET (a + :v, if_not_exists, list_append), ADD, REMOVE, DELETE.
It is not a full emulator: there are no capacity limits, item size limits or
eventual consistency, and expression syntax errors are reported loosely.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Dict, List, Optional

import helpers  # noqa: F401  (puts backend/ on sys.path)
from repositories.base import deserialize, serialize


class ClientError(Exception):
    """Shaped like botocore's ClientError, which repositories.base inspects."""

    def __init__(self, code: str, reasons: Optional[List[str]] = None):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}
        if reasons is not None:
            self.response["CancellationReasons"] = [{"Code": r} for r in reasons]


# ---------------------------------------------------------------------------
# Expression evaluation
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"\s*(?:(<>|<=|>=|=|<|>|\(|\)|,|\+|-)|([#:]?[A-Za-z_][A-Za-z0-9_]*(?:\.[#]?[A-Za-z_][A-Za-z0-9_]*)*))")
_MISSING = object()


def _tokens(expr: str) -> List[str]:
    pos, out = 0, []
    expr = expr.strip()
    while pos < len(expr):
        m = _TOKEN_RE.match(expr, pos)
        if not m or m.end() == pos:
            raise ValueError(f"Cannot parse expression near: {expr[pos:pos + 20]!r}")
        out.append(m.group(1) or m.group(2))
        pos = m.end()
    return out


class _Ctx:
    def __init__(self, names, values):
        self.names = names or {}
        self.values = {k: deserialize(v) for k, v in (values or {}).items()}

    def path(self, token: str) -> List[str]:
        return [self.names[p] if p.startswith("#") else p for p in token.split(".")]


def _get(item, parts):
    cur = item
    for p in parts:
        if not isinstance(cur, dict) or p not in cur:
            return _MISSING
        cur = cur[p]
    return cur


def _set(item, parts, value):
    cur = item
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def _remove(item, parts):
    cur = item
    for p in parts[:-1]:
        cur = cur.get(p, {})
    cur.pop(parts[-1], None)


class _CondParser:
    def __init__(self, tokens, ctx, item):
        self.t, self.i, self.ctx, self.item = tokens, 0, ctx, item

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, expected=None):
        tok = self.peek()
        if expected and (tok or "").upper() != expected:
            raise ValueError(f"Expected {expected}, got {tok}")
        self.i += 1
        return tok

    def parse(self):
        v = self.or_()
        if self.peek() is not None:
            raise ValueError(f"Trailing tokens: {self.t[self.i:]}")
        return v

    def or_(self):
        v = self.and_()
        while (self.peek() or "").upper() == "OR":
            self.take()
            r = self.and_()
            v = v or r
        return v

    def and_(self):
        v = self.not_()
        while (self.peek() or "").upper() == "AND":
            self.take()
            r = self.not_()
            v = v and r
        return v

    def not_(self):
        if (self.peek() or "").upper() == "NOT":
            self.take()
            return not self.not_()
        return self.primary()

    def operand(self):
        tok = self.take()
        if tok == "size":
            self.take("(")
            val = self.operand()
            self.take(")")
            return _MISSING if val is _MISSING else len(val)
        if tok.startswith(":"):
            return self.ctx.values[tok]
        return _get(self.item, self.ctx.path(tok))

    def primary(self):
        tok = self.peek()
        if tok == "(":
            self.take()
            v = self.or_()
            self.take(")")
            return v
        if tok in ("attribute_exists", "attribute_not_exists"):
            self.take()
            self.take("(")
            path = self.ctx.path(self.take())
            self.take(")")
            exists = _get(self.item, path) is not _MISSING
            return exists if tok == "attribute_exists" else not exists
        if tok in ("begins_with", "contains"):
            self.take()
            self.take("(")
            a = self.operand()
            self.take(",")
            b = self.operand()
            self.take(")")
            if a is _MISSING:
                return False
            return str(a).startswith(b) if tok == "begins_with" else (b in a)
        left = self.operand()
        op = self.take()
        if op.upper() == "BETWEEN":
            low = self.operand()
            self.take("AND")
            high = self.operand()
            return left is not _MISSING and low <= left <= high
        right = self.operand()
        if left is _MISSING or right is _MISSING:
            return op == "<>" and not (left is _MISSING and right is _MISSING)
        try:
            return {"=": left == right, "<>": left != right, "<": left < right, "<=": left <= right,
                    ">": left > right, ">=": left >= right}[op]
        except TypeError:
            return False


def evaluate(expr, item, names, values) -> bool:
    if not expr:
        return True
    return _CondParser(_tokens(expr), _Ctx(names, values), item).parse()


def _split_top(tokens, sep=","):
    parts, depth, cur = [], 0, []
    for tok in tokens:
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        if tok == sep and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        parts.append(cur)
    return parts


def apply_update(item, expr, names, values):
    ctx = _Ctx(names, values)
    clauses, current = {}, None
    for tok in _tokens(expr):
        if tok.upper() in ("SET", "REMOVE", "ADD", "DELETE"):
            current = tok.upper()
            clauses.setdefault(current, [])
        else:
            clauses[current].append(tok)
    original = copy.deepcopy(item)

    def value_of(toks):
        if toks[0] in ("if_not_exists", "list_append"):
            inner = _split_top(toks[2:-1])
            a, b = value_of(inner[0]), value_of(inner[1])
            if toks[0] == "if_not_exists":
                return b if a is _MISSING else a
            return (a if a is not _MISSING else []) + b
        if len(toks) == 3 and toks[1] in ("+", "-"):
            a, b = value_of([toks[0]]), value_of([toks[2]])
            return a + b if toks[1] == "+" else a - b
        tok = toks[0]
        if tok.startswith(":"):
            return copy.deepcopy(ctx.values[tok])
        found = _get(original, ctx.path(tok))
        return found if found is _MISSING else copy.deepcopy(found)

    for action in _split_top(clauses.get("SET", [])):
        eq = action.index("=")
        val = value_of(action[eq + 1:])
        if val is _MISSING:
            raise ClientError("ValidationException")
        _set(item, ctx.path(action[0]), val)
    for action in _split_top(clauses.get("REMOVE", [])):
        _remove(item, ctx.path(action[0]))
    for action in _split_top(clauses.get("ADD", [])):
        path, val = ctx.path(action[0]), ctx.values[action[1]]
        cur = _get(item, path)
        if isinstance(val, set):
            _set(item, path, (set() if cur is _MISSING else set(cur)) | val)
        else:
            _set(item, path, (0 if cur is _MISSING else cur) + val)
    for action in _split_top(clauses.get("DELETE", [])):
        path, val = ctx.path(action[0]), ctx.values[action[1]]
        cur = _get(item, path)
        if cur is not _MISSING:
            remaining = set(cur) - val
            if remaining:
                _set(item, path, remaining)
            else:
                _remove(item, path)
    return item


# ---------------------------------------------------------------------------
# DynamoDB client fake
# ---------------------------------------------------------------------------

# Key schemas and GSIs, matching infrastructure/template.yaml for env "dev".
SCHEMAS: Dict[str, dict] = {
    "kbdc-dev-users": {"key": ["user_id"], "gsis": {"by-mobile": ["mobile_hash"], "by-staff-role": ["staff_role", "user_id"]}},
    "kbdc-dev-donors": {"key": ["donor_id"], "gsis": {"by-district": ["admin_district_key", "admin_name_key"]}},
    "kbdc-dev-donor-locations": {"key": ["donor_id", "location_key"], "gsis": {
        "by-area": ["bg_district", "area_sort"], "by-geo3": ["geo3_key", "donor_id"], "by-geo4": ["geo4_key", "donor_id"]}},
    "kbdc-dev-donations": {"key": ["donor_id", "donation_sk"], "gsis": {}},
    "kbdc-dev-security": {"key": ["pk"], "gsis": {}},
    "kbdc-dev-centres": {"key": ["centre_id"], "gsis": {"by-status-area": ["status_area_key", "area_sort"]}},
    "kbdc-dev-reference": {"key": ["pk", "sk"], "gsis": {}},
    "kbdc-dev-audit": {"key": ["target", "event_sk"], "gsis": {"by-day": ["day", "event_sk"], "by-actor": ["actor_id", "event_sk"]}},
}
TABLE_ENV = {"USERS": "users", "DONORS": "donors", "DONOR_LOCATIONS": "donor-locations", "DONATIONS": "donations",
             "SECURITY": "security", "CENTRES": "centres", "REFERENCE": "reference", "AUDIT": "audit"}


class FakeDynamo:
    def __init__(self, schemas: Dict[str, dict] = SCHEMAS):
        self.schemas = schemas
        self.tables: Dict[str, dict] = {name: {} for name in schemas}
        self.calls: list = []
        self.fail_next: Optional[str] = None  # set to an error code to fail the next call

    def _key(self, table, item):
        return tuple(item[k] for k in self.schemas[table]["key"])

    def items(self, table: str) -> List[dict]:
        """All items of a table, by physical name or short name (e.g. "audit")."""
        if table not in self.tables:
            table = f"kbdc-dev-{table}"
        return [copy.deepcopy(i) for i in self.tables[table].values()]

    def _maybe_fail(self):
        if self.fail_next:
            code, self.fail_next = self.fail_next, None
            raise ClientError(code)

    def _check(self, table, key_dict, condition, names, values):
        current = self.tables[table].get(self._key(table, key_dict), {})
        return evaluate(condition, current, names, values)

    def get_item(self, TableName, Key, ConsistentRead=False, **_):
        self.calls.append("get_item")
        self._maybe_fail()
        key = {k: deserialize(v) for k, v in Key.items()}
        item = self.tables[TableName].get(self._key(TableName, key))
        return {"Item": {k: serialize(v) for k, v in item.items()}} if item else {}

    def put_item(self, TableName, Item, ConditionExpression=None, ExpressionAttributeNames=None,
                 ExpressionAttributeValues=None, **_):
        self.calls.append("put_item")
        self._maybe_fail()
        item = {k: deserialize(v) for k, v in Item.items()}
        if not self._check(TableName, item, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
            raise ClientError("ConditionalCheckFailedException")
        self.tables[TableName][self._key(TableName, item)] = item
        return {}

    def update_item(self, TableName, Key, UpdateExpression, ConditionExpression=None, ExpressionAttributeNames=None,
                    ExpressionAttributeValues=None, ReturnValues="NONE", **_):
        self.calls.append("update_item")
        self._maybe_fail()
        key = {k: deserialize(v) for k, v in Key.items()}
        if not self._check(TableName, key, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
            raise ClientError("ConditionalCheckFailedException")
        current = copy.deepcopy(self.tables[TableName].get(self._key(TableName, key), dict(key)))
        updated = apply_update(current, UpdateExpression, ExpressionAttributeNames, ExpressionAttributeValues)
        self.tables[TableName][self._key(TableName, key)] = updated
        return {"Attributes": {k: serialize(v) for k, v in updated.items()}} if ReturnValues == "ALL_NEW" else {}

    def delete_item(self, TableName, Key, ConditionExpression=None, ExpressionAttributeNames=None,
                    ExpressionAttributeValues=None, **_):
        self.calls.append("delete_item")
        self._maybe_fail()
        key = {k: deserialize(v) for k, v in Key.items()}
        if not self._check(TableName, key, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
            raise ClientError("ConditionalCheckFailedException")
        self.tables[TableName].pop(self._key(TableName, key), None)
        return {}

    def query(self, TableName, KeyConditionExpression, ExpressionAttributeValues=None, ExpressionAttributeNames=None,
              IndexName=None, FilterExpression=None, Limit=None, ExclusiveStartKey=None, ScanIndexForward=True,
              ProjectionExpression=None, ConsistentRead=False, **_):
        self.calls.append(("query", IndexName))
        self._maybe_fail()
        schema = self.schemas[TableName]
        keys = schema["gsis"][IndexName] if IndexName else schema["key"]
        candidates = [i for i in self.tables[TableName].values() if all(k in i for k in keys)]
        matched = [i for i in candidates if evaluate(KeyConditionExpression, i, ExpressionAttributeNames, ExpressionAttributeValues)]
        sort_attr = keys[1] if len(keys) > 1 else None
        table_keys = schema["key"]
        order = lambda i: tuple(str(i.get(k, "")) for k in ([sort_attr] if sort_attr else []) + table_keys)
        matched.sort(key=order, reverse=not ScanIndexForward)
        if ExclusiveStartKey:
            start = {k: deserialize(v) for k, v in ExclusiveStartKey.items()}
            pos = next((n for n, i in enumerate(matched) if all(i.get(k) == start.get(k) for k in start)), -1)
            matched = matched[pos + 1:]
        page = matched[:Limit] if Limit else matched
        last = None
        if Limit and len(matched) > Limit:
            last_item = page[-1]
            last = {k: serialize(last_item[k]) for k in set(keys) | set(table_keys)}
        result = [i for i in page if evaluate(FilterExpression, i, ExpressionAttributeNames, ExpressionAttributeValues)]
        out = {"Items": [{k: serialize(v) for k, v in i.items()} for i in result]}
        if last:
            out["LastEvaluatedKey"] = last
        return out

    def batch_get_item(self, RequestItems):
        self.calls.append("batch_get_item")
        self._maybe_fail()
        responses = {}
        for table, req in RequestItems.items():
            found = []
            for key in req["Keys"]:
                k = {a: deserialize(v) for a, v in key.items()}
                item = self.tables[table].get(self._key(table, k))
                if item:
                    found.append({a: serialize(v) for a, v in item.items()})
            responses[table] = found
        return {"Responses": responses}

    def transact_write_items(self, TransactItems):
        self.calls.append("transact_write_items")
        self._maybe_fail()
        reasons, staged = [], copy.deepcopy(self.tables)
        for op in TransactItems:
            (kind, spec), = op.items()
            table = spec["TableName"]
            names, values = spec.get("ExpressionAttributeNames"), spec.get("ExpressionAttributeValues")
            if kind == "Put":
                item = {k: deserialize(v) for k, v in spec["Item"].items()}
                key = item
            else:
                key = {k: deserialize(v) for k, v in spec["Key"].items()}
            current = self.tables[table].get(self._key(table, key), {})
            passed = evaluate(spec.get("ConditionExpression"), current, names, values)
            reasons.append("None" if passed else "ConditionalCheckFailed")
            if not passed:
                continue
            k = self._key(table, key)
            if kind == "Put":
                staged[table][k] = item
            elif kind == "Delete":
                staged[table].pop(k, None)
            elif kind == "Update":
                base_item = copy.deepcopy(staged[table].get(k, dict(key)))
                staged[table][k] = apply_update(base_item, spec["UpdateExpression"], names, values)
        if any(r != "None" for r in reasons):
            raise ClientError("TransactionCanceledException", reasons)
        self.tables = staged
        return {}


# ---------------------------------------------------------------------------
# Secrets Manager fake (Change 001: no OTP secrets; admin credentials added)
# ---------------------------------------------------------------------------

MOBILE_PEPPER = "m" * 64
ADMIN_SECRET_ID = "kbdc/dev/admin-credentials"

SECRET_VALUES: Dict[str, dict] = {
    "kbdc/dev/jwt-keys": {"current_kid": "k1", "current_key": "j" * 64},
    "kbdc/dev/mobile-pepper": {"pepper": MOBILE_PEPPER},
    "kbdc/dev/page-token-key": {"key": "p" * 64},
    # The template's placeholder; set_admin_password.py replaces it.
    ADMIN_SECRET_ID: {"configured": False},
}
SECRET_ENV = {
    "SECRET_JWT_KEYS": "kbdc/dev/jwt-keys",
    "SECRET_MOBILE_PEPPER": "kbdc/dev/mobile-pepper",
    "SECRET_PAGE_TOKEN_KEY": "kbdc/dev/page-token-key",
    "SECRET_ADMIN_CREDENTIALS": ADMIN_SECRET_ID,
}


class FakeSecrets:
    """``get_secret_value`` / ``put_secret_value`` over an in-memory dict. Counts reads."""

    def __init__(self, values: Optional[Dict[str, dict]] = None):
        self.values = copy.deepcopy(values or SECRET_VALUES)
        self.reads: List[str] = []
        self.puts: List[str] = []

    def get_secret_value(self, SecretId: str, **_: Any) -> dict:
        self.reads.append(SecretId)
        if SecretId not in self.values:
            raise ClientError("ResourceNotFoundException")
        return {"SecretString": json.dumps(self.values[SecretId])}

    def put_secret_value(self, SecretId: str, SecretString: str, **_: Any) -> dict:
        if SecretId not in self.values:
            raise ClientError("ResourceNotFoundException")
        self.puts.append(SecretId)
        self.values[SecretId] = json.loads(SecretString)
        return {"VersionId": f"v{len(self.puts)}"}

