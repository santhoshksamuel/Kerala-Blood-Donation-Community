"""Reference data reads and validation (design 5.3 T7, 5.7; Req 2.4, 5.2, 16).

Reads (cached 5 minutes by the repository) are shaped for the public API:
only active values, only display fields.

Validation helpers used by donor, willingness, centre and search services:

- ``validate_area``: district -> taluk -> local body (-> town) must exist,
  be active, and belong together. Local bodies are linked to taluks through
  ``taluk_ids`` (design 5.3).
- ``validate_blood_group``: active code from the administrator-maintained list.
- ``validate_pin_for_district``: if PIN mappings exist for a PIN, the
  district must be one of them; with no mapping the PIN is accepted (AD-003).
- ``validate_questionnaire``: answers must match the active questionnaire
  version: known question IDs only, mandatory questions answered, values of
  the right type. No medical questions are defined in code (AD-008).

All helpers raise ``ValidationError`` with field paths such as
``taluk_id`` or ``willingness_locations[1].local_body_id``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from repositories import reference_repository as ref
from utils.errors import ValidationError

NOT_FOUND = "Choose a value from the list."
NOT_IN_PARENT = "This does not belong to the selected {parent}."


# --- Public reads ------------------------------------------------------------

def _named(items: List[dict]) -> List[dict]:
    return [{"id": i["sk"], "name": i.get("name_en", i["sk"])} for i in items]


def districts() -> List[dict]:
    return _named(ref.list_districts())


def taluks(district_id: str) -> List[dict]:
    return _named(ref.list_taluks(district_id))


def local_bodies(district_id: str, taluk_id: Optional[str] = None) -> List[dict]:
    items = ref.list_local_bodies(district_id, taluk_id=taluk_id)
    return [{"id": i["sk"], "name": i.get("name_en", i["sk"]), "type": i.get("type")} for i in items]


def towns(local_body_id: str) -> List[dict]:
    return _named(ref.list_towns(local_body_id))


def blood_groups() -> List[dict]:
    return [{"code": b["sk"], "label": b.get("label", b["sk"])} for b in ref.list_blood_groups()]


def active_questionnaire() -> Optional[dict]:
    """Active questionnaire for the registration form, or ``None``."""
    q = ref.get_active_questionnaire()
    if not q:
        return None
    return {"version": int(q["sk"][1:]), "questions": list(q.get("questions") or [])}


# --- Validation ----------------------------------------------------------------

def _usable(item: Optional[dict], allow_inactive: bool) -> bool:
    return bool(item) and (allow_inactive or item.get("active", True))


def validate_area(
    district_id: str,
    taluk_id: str,
    local_body_id: str,
    town_id: Optional[str] = None,
    *,
    field_prefix: str = "",
    allow_inactive: bool = False,
    raise_errors: bool = True,
    local_body_required: bool = True,
) -> Dict[str, Any]:
    """Check the area hierarchy. Returns names for labels, or raises ``ValidationError``.

    ``allow_inactive`` lets an existing record keep a value that was later
    deactivated (A-12); new or changed values must be active.
    ``local_body_required=False`` (centres, Change 002) skips the local-body
    check when no local body is given; a given one is still checked.
    """
    errors: Dict[str, str] = {}
    names: Dict[str, Any] = {}

    def fail(field: str, message: str) -> None:
        errors[f"{field_prefix}{field}"] = message

    try:
        district = ref.get_item("district", district_id)
    except ValueError:
        district = None
    if not _usable(district, allow_inactive):
        fail("district_id", NOT_FOUND)
    else:
        names["district"] = district.get("name_en", district_id)

    if not errors:
        try:
            taluk = ref.get_item("taluk", taluk_id, parent=district_id)
        except ValueError:
            taluk = None
        if not _usable(taluk, allow_inactive):
            fail("taluk_id", NOT_IN_PARENT.format(parent="district") if taluk_id else NOT_FOUND)
        else:
            names["taluk"] = taluk.get("name_en", taluk_id)

        try:
            lb = ref.get_item("local_body", local_body_id, parent=district_id) if local_body_id else None
        except ValueError:
            lb = None
        if not local_body_id and not local_body_required:
            pass  # optional and not given
        elif not _usable(lb, allow_inactive):
            fail("local_body_id", NOT_IN_PARENT.format(parent="district") if local_body_id else NOT_FOUND)
        elif taluk_id not in (lb.get("taluk_ids") or []):
            fail("local_body_id", NOT_IN_PARENT.format(parent="taluk"))
        else:
            names["local_body"] = lb.get("name_en", local_body_id)

        if town_id and not errors:
            try:
                town = ref.get_item("town", town_id, parent=local_body_id)
            except ValueError:
                town = None
            if not _usable(town, allow_inactive):
                fail("town_id", NOT_IN_PARENT.format(parent="local body"))
            else:
                names["town"] = town.get("name_en", town_id)
                names["town_ref_point"] = town.get("ref_point")

    if errors:
        if raise_errors:
            raise ValidationError(fields=errors)
        return {"errors": errors}
    return names


def area_label(names: Mapping[str, Any]) -> str:
    """Display text, most specific first, e.g. "Kakkanad, Thrikkakara Municipality, Kanayannur, Ernakulam"."""
    parts = [names.get("town"), names.get("local_body"), names.get("taluk"), names.get("district")]
    return ", ".join(p for p in parts if p)


def validate_blood_group(code: str, *, field: str = "blood_group", allow_inactive: bool = False) -> str:
    """Return the display label for an active blood group code."""
    try:
        item = ref.get_item("blood_group", code)
    except ValueError:
        item = None
    if not _usable(item, allow_inactive):
        raise ValidationError(fields={field: "Choose a blood group from the list."})
    return item.get("label", code)


def validate_pin_for_district(pin_code: str, district_id: str, *, field: str = "pin_code") -> None:
    """Reject a PIN mapped to other districts. Unmapped PINs are accepted (AD-003)."""
    mapped = ref.districts_for_pin(pin_code)
    if mapped and district_id not in mapped:
        raise ValidationError(fields={field: "This PIN code does not match the selected district."})


_QUESTION_TYPES = ("yes_no", "choice", "text", "number")


def _check_answer(question: Mapping[str, Any], value: Any) -> Optional[str]:
    kind = question.get("type")
    if kind == "yes_no":
        return None if value in ("yes", "no") else "Answer yes or no."
    if kind == "choice":
        options = [o.get("value") if isinstance(o, Mapping) else o for o in question.get("options") or []]
        return None if value in options else "Choose one of the listed options."
    if kind == "text":
        limit = int(question.get("max_length", 200))
        if not isinstance(value, str) or len(value.strip()) > limit:
            return f"Enter up to {limit} characters."
        return None
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "Enter a number."
        low, high = question.get("min"), question.get("max")
        if (low is not None and value < low) or (high is not None and value > high):
            return "The number is out of range."
        return None
    return "This question cannot be answered."


def validate_questionnaire(submission: Any, *, field: str = "questionnaire") -> dict:
    """Validate ``{"version": n, "answers": {...}}`` against the active questionnaire.

    Returns the cleaned submission. With no active questionnaire, only an
    empty submission is accepted.
    """
    active = active_questionnaire()
    if not isinstance(submission, Mapping) or set(submission) - {"version", "answers"}:
        raise ValidationError(fields={field: "Provide the questionnaire version and answers."})
    answers = submission.get("answers") or {}
    if not isinstance(answers, Mapping):
        raise ValidationError(fields={f"{field}.answers": "Answers must be an object."})
    if active is None:
        if answers:
            raise ValidationError(fields={field: "No questionnaire is currently in use."})
        return {"version": 0, "answers": {}}
    if submission.get("version") != active["version"]:
        raise ValidationError(fields={f"{field}.version": "The questionnaire has changed. Reload the form."})

    questions = {q.get("id"): q for q in active["questions"] if isinstance(q, Mapping) and q.get("id")}
    errors: Dict[str, str] = {}
    for qid in answers:
        if qid not in questions:
            errors[f"{field}.answers.{qid}"] = "Unknown question."
    for qid, question in questions.items():
        if qid in answers and answers[qid] not in (None, ""):
            message = _check_answer(question, answers[qid])
            if message:
                errors[f"{field}.answers.{qid}"] = message
        elif question.get("required"):
            errors[f"{field}.answers.{qid}"] = "This question is required."
    if errors:
        raise ValidationError(fields=errors)
    cleaned = {qid: (v.strip() if isinstance(v, str) else v) for qid, v in answers.items() if v not in (None, "")}
    return {"version": active["version"], "answers": cleaned}


# =============================================================================
# Reference data administration (task 11.4; design 5.3 T7, 9.2; Req 16.3-16.6)
# =============================================================================
#
# ``admin_list(account, type, params)``, ``admin_create(account, type, body)``,
# ``admin_update(account, type, item_id, body)``; ``type`` is the URL slug:
# ``districts``, ``taluks``, ``local-bodies``, ``towns``, ``pin-mappings``,
# ``blood-groups``, ``questionnaire``.
#
# - No hard delete: ``{"active": false}`` deactivates. Public lists show only
#   active items; existing donors and centres keep their references
#   (``allow_inactive`` in the validators above, A-12).
# - Hierarchy checks: a new or moved child needs an active parent (taluk and
#   local body -> district; local body's ``taluk_ids`` -> taluks of the same
#   district; town -> local body; PIN mapping -> district).
# - Towns may carry ``ref_point`` ``{"lat", "lng", "verified"}`` (Kerala box);
#   a verified point records ``verified_by`` / ``verified_at`` (OD-09).
# - Questionnaire versions: ``questions`` are fixed once created (stored
#   answers refer to them); only ``active`` changes. The highest active
#   version is the one in use.
# - Every change writes ``REFERENCE_CREATED`` / ``REFERENCE_UPDATED``
#   (category ``reference``) in the same transaction.
# - The writing container's cache is cleared at once; other containers pick
#   up changes within 5 minutes (repository cache), browsers within a further
#   5 minutes (``Cache-Control`` on public reference responses).

from services import audit_service  # noqa: E402
from utils import validation as v  # noqa: E402
from utils.dates import utc_timestamp  # noqa: E402
from utils.errors import Conflict, Forbidden, NotFound  # noqa: E402

ADMIN_ROLES = ("admin", "super_admin")
TYPE_SLUGS = {
    "districts": "district", "taluks": "taluk", "local-bodies": "local_body", "towns": "town",
    "pin-mappings": "pin_mapping", "blood-groups": "blood_group", "questionnaire": "questionnaire",
}
# Body field that names the parent partition, per type.
PARENT_FIELD = {"taluk": "district_id", "local_body": "district_id", "town": "local_body_id", "pin_mapping": "pin_code"}
LOCAL_BODY_TYPES = ("municipality", "corporation", "grama_panchayat")
_INTERNAL = ("pk", "sk", "ref_type")

_NAME = v.Field(v.string(2, 150))
_NAME_ML = v.Field(v.string(1, 150), required=False, nullable=True)
_SORT = v.Field(v.integer(0, 1_000_000), required=False)
_ACTIVE = v.Field(v.boolean(), required=False)
_REF_POINT = v.Field(v.obj({"lat": v.Field(v.latitude()), "lng": v.Field(v.longitude()),
                            "verified": v.Field(v.boolean())}), required=False, nullable=True)
_QUESTION = v.obj({
    "id": v.Field(v.string(1, 40, pattern=r"[a-z0-9_]{1,40}", message="Use lower-case letters, digits or _.")),
    "label": v.Field(v.string(1, 300)),
    "type": v.Field(v.enum(_QUESTION_TYPES)),
    "required": v.Field(v.boolean(), required=False),
    "options": v.Field(v.list_of(v.obj({"value": v.Field(v.string(1, 40)), "label": v.Field(v.string(1, 150))}),
                                 min_items=1, max_items=20), required=False),
    "max_length": v.Field(v.integer(1, 1000), required=False),
    "min": v.Field(v.number(-1_000_000, 1_000_000), required=False),
    "max": v.Field(v.number(-1_000_000, 1_000_000), required=False),
})

CREATE_SCHEMAS = {
    "district": {"id": v.Field(v.ref_id()), "name_en": _NAME, "name_ml": _NAME_ML, "sort": _SORT},
    "taluk": {"district_id": v.Field(v.ref_id()), "id": v.Field(v.ref_id()), "name_en": _NAME, "sort": _SORT},
    "local_body": {"district_id": v.Field(v.ref_id()), "id": v.Field(v.ref_id()), "name_en": _NAME,
                   "type": v.Field(v.enum(LOCAL_BODY_TYPES)),
                   "taluk_ids": v.Field(v.list_of(v.ref_id(), min_items=1, max_items=10, unique=True)), "sort": _SORT},
    "town": {"district_id": v.Field(v.ref_id()), "local_body_id": v.Field(v.ref_id()), "id": v.Field(v.ref_id()),
             "name_en": _NAME, "ref_point": _REF_POINT, "sort": _SORT},
    "pin_mapping": {"pin_code": v.Field(v.pin_code()), "district_id": v.Field(v.ref_id())},
    "blood_group": {"code": v.Field(v.string(1, 16, pattern=r"[A-Z][A-Z0-9_]{0,15}", message="Use capitals, digits or _, e.g. O_POS.")),
                    "label": v.Field(v.string(1, 20)), "sort": _SORT},
    "questionnaire": {"questions": v.Field(v.list_of(_QUESTION, max_items=50)), "active": _ACTIVE},
}
UPDATE_SCHEMAS = {
    "district": {"name_en": _NAME, "name_ml": _NAME_ML, "sort": _SORT, "active": _ACTIVE},
    "taluk": {"district_id": v.Field(v.ref_id()), "name_en": _NAME, "sort": _SORT, "active": _ACTIVE},
    "local_body": {"district_id": v.Field(v.ref_id()), "name_en": _NAME, "type": v.Field(v.enum(LOCAL_BODY_TYPES)),
                   "taluk_ids": v.Field(v.list_of(v.ref_id(), min_items=1, max_items=10, unique=True)),
                   "sort": _SORT, "active": _ACTIVE},
    "town": {"local_body_id": v.Field(v.ref_id()), "name_en": _NAME, "ref_point": _REF_POINT, "sort": _SORT, "active": _ACTIVE},
    "pin_mapping": {"pin_code": v.Field(v.pin_code()), "active": _ACTIVE},
    "blood_group": {"label": v.Field(v.string(1, 20)), "sort": _SORT, "active": _ACTIVE},
    "questionnaire": {"active": _ACTIVE},
}


def _require_admin(account: Mapping[str, Any]) -> None:
    if account.get("role") not in ADMIN_ROLES:
        raise Forbidden()


def _ref_type(slug: str) -> str:
    try:
        return TYPE_SLUGS[slug]
    except KeyError:
        raise NotFound("Unknown reference type.") from None


def _admin_view(item: Mapping[str, Any]) -> dict:
    out = {k: val for k, val in item.items() if k not in _INTERNAL}
    out["id"] = item["sk"]
    if "#" in item["pk"]:
        out["parent"] = item["pk"].split("#", 1)[1]
    return out


def _active_parent(kind: str, item_id: str, parent: Optional[str], field: str) -> dict:
    try:
        item = ref.get_item(kind, item_id, parent=parent) if parent else ref.get_item(kind, item_id)
    except ValueError:
        item = None
    if not _usable(item, False):
        raise ValidationError(fields={field: "Choose an active value from the list."})
    return item


def _check_taluks(district_id: str, taluk_ids: List[str]) -> None:
    for i, taluk_id in enumerate(taluk_ids):
        _active_parent("taluk", taluk_id, district_id, f"taluk_ids[{i}]")


def _check_questions(questions: List[Mapping[str, Any]]) -> None:
    errors: Dict[str, str] = {}
    seen = set()
    for i, q in enumerate(questions):
        if q["id"] in seen:
            errors[f"questions[{i}].id"] = "Question IDs must be unique."
        seen.add(q["id"])
        if q["type"] == "choice" and not q.get("options"):
            errors[f"questions[{i}].options"] = "A choice question needs options."
        if q["type"] != "choice" and q.get("options"):
            errors[f"questions[{i}].options"] = "Only choice questions have options."
        if q.get("min") is not None and q.get("max") is not None and q["min"] > q["max"]:
            errors[f"questions[{i}].min"] = "min must not be greater than max."
    if errors:
        raise ValidationError(fields=errors)


def _ref_point(point: Optional[Mapping[str, Any]], actor: str, timestamp: str) -> Optional[dict]:
    if point is None:
        return None
    out = {"lat": point["lat"], "lng": point["lng"], "verified": bool(point["verified"])}
    if out["verified"]:
        out.update({"verified_by": actor, "verified_at": timestamp})
    return out


def _audit(account: Mapping[str, Any], action: str, ref_type: str, item_id: str, parent: Optional[str],
           details: Mapping[str, Any]) -> dict:
    target = f"{ref_type}:{parent}:{item_id}" if parent else f"{ref_type}:{item_id}"
    return audit_service.record_op(
        actor_id=account["user_id"], actor_role=account["role"], action=action, category="reference",
        target_type="REFERENCE", target_id=target, details={"type": ref_type, "id": item_id, "parent": parent, **details},
    )


def admin_list(account: Mapping[str, Any], slug: str, params: Mapping[str, Any]) -> dict:
    """All items of a type, including inactive ones (administrators can reactivate)."""
    _require_admin(account)
    ref_type = _ref_type(slug)
    field = PARENT_FIELD.get(ref_type)
    allowed = {field} if field else set()
    extra = set(params or {}) - allowed
    if extra:
        raise ValidationError(fields={k: "Unknown field." for k in sorted(extra)})
    parent = (params or {}).get(field) if field else None
    if field and not parent:
        raise ValidationError(fields={field: "This field is required."})
    try:
        items = ref.list_items(ref_type, parent, include_inactive=True)
    except ValueError:
        raise ValidationError(fields={field: "Enter a valid value."}) from None
    return {"items": [_admin_view(i) for i in items]}


def admin_create(account: Mapping[str, Any], slug: str, body: Any, *, now: Optional[str] = None) -> dict:
    _require_admin(account)
    ref_type = _ref_type(slug)
    data = v.validate(body, CREATE_SCHEMAS[ref_type])
    timestamp = now or utc_timestamp()
    parent: Optional[str] = None
    fields: Dict[str, Any] = {k: data[k] for k in ("name_en", "name_ml", "sort", "label", "type") if data.get(k) is not None}

    if ref_type == "district":
        item_id = data["id"]
    elif ref_type == "taluk":
        _active_parent("district", data["district_id"], None, "district_id")
        item_id, parent = data["id"], data["district_id"]
    elif ref_type == "local_body":
        _active_parent("district", data["district_id"], None, "district_id")
        _check_taluks(data["district_id"], data["taluk_ids"])
        item_id, parent = data["id"], data["district_id"]
        fields["taluk_ids"] = list(data["taluk_ids"])
    elif ref_type == "town":
        _active_parent("district", data["district_id"], None, "district_id")
        _active_parent("local_body", data["local_body_id"], data["district_id"], "local_body_id")
        item_id, parent = data["id"], data["local_body_id"]
        fields["district_id"] = data["district_id"]
        point = _ref_point(data.get("ref_point"), account["user_id"], timestamp)
        if point:
            fields["ref_point"] = point
    elif ref_type == "pin_mapping":
        _active_parent("district", data["district_id"], None, "district_id")
        item_id, parent = data["district_id"], data["pin_code"]
    elif ref_type == "blood_group":
        item_id = data["code"]
    else:  # questionnaire: next version number
        _check_questions(data["questions"])
        existing = ref.list_items("questionnaire", include_inactive=True)
        number = max((int(i["sk"][1:]) for i in existing), default=0) + 1
        item_id = f"v{number}"
        fields.update({"questions": [dict(q) for q in data["questions"]],
                       "active": bool(data.get("active", False))})

    # A questionnaire's number is its key (v1, v2, ...); 'version' is the optimistic lock.
    audit_op = _audit(account, "REFERENCE_CREATED", ref_type, item_id, parent,
                      {"fields": sorted(k for k in fields if k != "questions"),
                       **({"questions": len(fields["questions"])} if "questions" in fields else {})})
    item = ref.create_item(ref_type, item_id, fields, parent=parent, extra_ops=(audit_op,), now=timestamp)
    return _admin_view(item)


def admin_update(account: Mapping[str, Any], slug: str, item_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    _require_admin(account)
    ref_type = _ref_type(slug)
    schema = {"version": v.Field(v.integer(1)), **{k: v.Field(f.validator, required=False, nullable=f.nullable)
                                                    for k, f in UPDATE_SCHEMAS[ref_type].items()}}
    field = PARENT_FIELD.get(ref_type)
    if field:
        schema[field] = v.Field(UPDATE_SCHEMAS[ref_type][field].validator)
    if ref_type == "questionnaire" and isinstance(body, Mapping) and "questions" in body:
        raise ValidationError(fields={"questions": "Questions cannot be changed; create a new questionnaire version."})
    data = v.validate(body, schema)
    expected = data.pop("version")
    parent = data.pop(field) if field else None
    try:
        current = ref.get_item(ref_type, item_id, parent=parent)
    except ValueError:
        current = None
    if current is None:
        raise NotFound("The reference item was not found.")
    if current.get("version") != expected:
        raise Conflict("This item was changed elsewhere. Reload and try again.")

    timestamp = now or utc_timestamp()
    changes: Dict[str, Any] = {}
    for key, value in data.items():
        if key == "ref_point":
            if value is None:
                if current.get("ref_point") is not None:
                    changes["ref_point"] = None
                continue
            old = current.get("ref_point") or {}
            if (old.get("lat"), old.get("lng"), bool(old.get("verified"))) == (value["lat"], value["lng"], bool(value["verified"])):
                continue
            changes["ref_point"] = _ref_point(value, account["user_id"], timestamp)
        elif value != current.get(key):
            changes[key] = value
    if ref_type == "local_body" and "taluk_ids" in changes:
        _check_taluks(parent, changes["taluk_ids"])
    if not changes:
        return _admin_view(current)

    details: Dict[str, Any] = {"fields": sorted(changes)}
    if "active" in changes:
        details["active"] = changes["active"]
    audit_op = _audit(account, "REFERENCE_UPDATED", ref_type, item_id, parent, details)
    ref.update_item(ref_type, item_id, changes, expected_version=expected, parent=parent, extra_ops=(audit_op,), now=timestamp)
    updated = ref.get_item(ref_type, item_id, parent=parent)
    return _admin_view(updated)

