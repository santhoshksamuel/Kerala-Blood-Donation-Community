/*
 * Admin blood centre management (task 14.11; Req 15; AD-009).
 *
 * GET  /admin/centres?status=&district_id=&taluk_id=&local_body_id=&page_token=
 * POST /admin/centres                 create (starts as pending)
 * PUT  /admin/centres/{id}            changed fields + version; status change with
 *                                     evidence_reference when moving to verified
 *
 * Change 002: phone and local body are optional; ownership, type, type note and
 * NACO support can be set; an empty optional field is sent as null (cleared).
 */

import { api, ApiError } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { handleStaffError, nameMap } from "../admin-common.js";

const $ = ui.byId;
const pageAlert = $("page-alert");
const filterForm = $("filter-form");
const form = $("centre-form");

const STATUS = {
  pending: ["Pending", "badge-warning"],
  verified: ["Verified", "badge-success"],
  rejected: ["Rejected", "badge-error"],
  revoked: ["Revoked", "badge-neutral"]
};
// Allowed changes, mirroring the server (centre_service.TRANSITIONS).
const TRANSITIONS = {
  pending: ["verified", "rejected"],
  verified: ["revoked"],
  rejected: ["pending", "verified"],
  revoked: ["pending", "verified"]
};

let filterCascade = null;
let formCascade = null;
let lastQuery = null;
let nextToken = null;
let rows = [];
let editing = null;           // centre being edited, or null when adding
let districtNames = new Map();

const badge = (status) => {
  const [label, cls] = STATUS[status] || [String(status), "badge-neutral"];
  return ui.el("span", { class: "badge " + cls }, label);
};

// ---------- List ----------

function renderRow(c) {
  const edit = ui.el("button", { type: "button", class: "btn btn-secondary" }, "Edit");
  edit.addEventListener("click", () => openForm(c));
  return ui.el("tr", {},
    ui.el("td", {}, c.name || ""),
    ui.el("td", {}, districtNames.get(String(c.district_id)) || String(c.district_id || "")),
    ui.el("td", {}, c.phone ? ui.phoneLink(c.phone) : "Not listed"),
    ui.el("td", {}, badge(c.authorisation_status)),
    ui.el("td", {}, c.evidence_reference ? String(c.evidence_reference) : "-"),
    ui.el("td", {}, edit));
}

function renderList(append) {
  const body = $("list-body");
  if (!append) ui.clear(body);
  const start = append ? body.children.length : 0;
  rows.slice(start).forEach((c) => body.appendChild(renderRow(c)));
  ui.show("list-empty", rows.length === 0);
  ui.show("list-wrap", rows.length > 0);
  ui.setText("list-count", rows.length ? `${rows.length} centre${rows.length === 1 ? "" : "s"} shown.` : "");
  $("more-btn").hidden = !nextToken;
}

async function loadList({ append = false } = {}) {
  const button = append ? $("more-btn") : $("filter-btn");
  ui.setBusy(button, true, "Loading...");
  try {
    const query = append ? { ...lastQuery, page_token: nextToken } : lastQuery;
    const data = await api.get("/admin/centres", { query, auth: "user" });
    const centres = Array.isArray(data.centres) ? data.centres : [];
    rows = append ? rows.concat(centres) : centres;
    nextToken = data.next_page_token || null;
    renderList(append);
  } catch (err) {
    handleStaffError(err, { form: append ? null : filterForm, alertTarget: pageAlert });
  } finally {
    ui.setBusy(button, false);
  }
}

function currentFilter() {
  const status = filterForm.querySelector('input[name="status"]:checked').value;
  return {
    status,
    district_id: $("f_district").value || null,
    taluk_id: $("f_taluk").value || null,
    local_body_id: $("f_local_body").value || null
  };
}

filterForm.addEventListener("submit", (evt) => {
  evt.preventDefault();
  ui.clearErrors(filterForm);
  ui.clearAlert(pageAlert);
  lastQuery = currentFilter();
  ui.setText("list-title", `${STATUS[lastQuery.status][0]} centres`);
  loadList();
});
filterForm.querySelectorAll('input[name="status"]').forEach((r) => r.addEventListener("change", () => filterForm.requestSubmit()));
$("more-btn").addEventListener("click", () => { if (nextToken) loadList({ append: true }); });

// ---------- Form ----------

function updateEvidenceField() {
  const target = $("authorisation_status").value;
  const needs = target === "verified";
  $("evidence-field").hidden = !needs;
  if (!needs) $("evidence_reference").value = editing && editing.evidence_reference ? editing.evidence_reference : "";
}

async function openForm(centre) {
  editing = centre || null;
  ui.clearErrors(form);
  ui.clearAlert($("form-alert"));
  ui.setText("form-title", centre ? `Edit ${centre.name}` : "Add a centre");
  $("name").value = centre ? centre.name || "" : "";
  $("address").value = centre ? centre.address || "" : "";
  $("pin_code").value = centre ? centre.pin_code || "" : "";
  $("phone").value = centre ? centre.phone || "" : "";
  $("ownership").value = centre && centre.ownership ? centre.ownership : "";
  $("category").value = centre && centre.category ? centre.category : "";
  $("category_note").value = centre && centre.category_note ? centre.category_note : "";
  $("naco_supported").checked = Boolean(centre && centre.naco_supported);
  const sourceNote = centre && centre.source && centre.source.note ? `Imported: ${centre.source.note}` : "";
  ui.setText("source-note", sourceNote);
  $("source-note").hidden = !sourceNote;
  $("directions_url").value = centre && centre.directions_url ? centre.directions_url : "";
  const coords = centre && centre.coords ? centre.coords : null;
  $("lat").value = coords && coords.lat != null ? coords.lat : "";
  $("lng").value = coords && coords.lng != null ? coords.lng : "";
  await formCascade.setValues(centre
    ? { district_id: centre.district_id, taluk_id: centre.taluk_id, local_body_id: centre.local_body_id }
    : {});

  $("status-section").hidden = !centre;
  if (centre) {
    const status = centre.authorisation_status;
    ui.setText("current-status", `Current status: ${STATUS[status] ? STATUS[status][0] : status}` +
      (centre.evidence_reference ? `. Evidence: ${centre.evidence_reference}` : "") +
      (centre.verified_at ? `. Verified ${ui.formatDateTime(centre.verified_at)}` : "") + ".");
    const options = (TRANSITIONS[status] || []).map((s) => ({ value: s, label: STATUS[s][0] }));
    ui.fillSelect($("authorisation_status"), options, { valueKey: "value", labelKey: "label", placeholder: "No change" });
    $("evidence_reference").value = centre.evidence_reference || "";
    updateEvidenceField();
  }
  $("save-btn").textContent = centre ? "Save changes" : "Add centre (pending)";
  form.hidden = false;
  $("name").focus();
}

function readForm() {
  const val = (id) => $(id).value.trim();
  const errors = {};
  if (val("name").length < 2) errors.name = "Enter the centre name (at least 2 characters).";
  const addr = v.address(val("address")); if (addr) errors.address = addr;
  const pin = v.pinCode(val("pin_code")); if (pin) errors.pin_code = pin;
  // Phone and local body are optional (Change 002); a phone that is given must be valid.
  if (val("phone") && !/^(?:\+91|91|0)?[1-9]\d{9}$/.test(val("phone").replace(/[\s()-]/g, ""))) {
    errors.phone = "Enter a phone number with STD code, for example 0484 2000000, or leave it empty.";
  }
  ["district_id", "taluk_id"].forEach((k) => { if (!val(k)) errors[k] = v.REQUIRED_MESSAGE; });
  const note = val("category_note");
  if (note && note.length < 3) errors.category_note = "Enter at least 3 characters, or leave it empty.";
  const url = val("directions_url");
  if (url && !/^https:\/\/[^\s]+$/i.test(url)) errors.directions_url = "Enter an https:// link, or leave it empty.";
  const latRaw = val("lat"), lngRaw = val("lng");
  let coords = null;
  if (latRaw || lngRaw) {
    const lat = Number(latRaw), lng = Number(lngRaw);
    if (!latRaw || !(lat >= 8 && lat <= 13)) errors["coords.lat"] = "Enter a latitude between 8.0 and 13.0.";
    if (!lngRaw || !(lng >= 74.5 && lng <= 77.5)) errors["coords.lng"] = "Enter a longitude between 74.5 and 77.5.";
    coords = { lat, lng };
  }
  // Empty optional fields are sent as null (clears them on update, omitted on create).
  const fields = {
    name: val("name"), address: val("address"), pin_code: val("pin_code"), phone: val("phone") || null,
    district_id: val("district_id"), taluk_id: val("taluk_id"), local_body_id: val("local_body_id") || null,
    ownership: val("ownership") || null, category: val("category") || null, category_note: note || null,
    naco_supported: $("naco_supported").checked,
    directions_url: url || null, coords
  };
  return { errors, fields };
}

const OPTIONAL = ["local_body_id", "ownership", "category", "category_note"];

function changesFor(centre, fields) {
  const body = {};
  ["name", "address", "pin_code", "district_id", "taluk_id"].forEach((k) => {
    if (fields[k] !== (centre[k] || "")) body[k] = fields[k];
  });
  OPTIONAL.forEach((k) => {
    if ((fields[k] || null) !== (centre[k] || null)) body[k] = fields[k];
  });
  if (fields.naco_supported !== Boolean(centre.naco_supported)) body.naco_supported = fields.naco_supported;
  // Phone is stored normalised (+91...); compare digits only.
  const digits = (p) => String(p || "").replace(/\D/g, "").slice(-10);
  if (digits(fields.phone) !== digits(centre.phone)) body.phone = fields.phone;
  if ((fields.directions_url || null) !== (centre.directions_url || null)) body.directions_url = fields.directions_url;
  const old = centre.coords || null;
  if (!fields.coords && old) body.coords = null;
  if (fields.coords && (!old || Number(old.lat) !== fields.coords.lat || Number(old.lng) !== fields.coords.lng)) body.coords = fields.coords;
  return body;
}

form.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  const alertTarget = $("form-alert");
  ui.clearAlert(alertTarget);
  const { errors, fields } = readForm();

  let body;
  if (editing) {
    body = changesFor(editing, fields);
    const target = $("authorisation_status").value;
    if (target) {
      body.authorisation_status = target;
      if (target === "verified") {
        const evidence = $("evidence_reference").value.trim();
        if (evidence.length < 3) errors.evidence_reference = "Enter the evidence reference used to verify this centre.";
        body.evidence_reference = evidence;
      }
    }
    if (!Object.keys(body).length && !v.hasErrors(errors)) {
      ui.showAlert(alertTarget, "info", "There are no changes to save.");
      return;
    }
    body.version = editing.version;
  } else {
    body = { ...fields };
    ["directions_url", "coords", "phone", ...OPTIONAL].forEach((k) => { if (!body[k]) delete body[k]; });
    if (!body.naco_supported) delete body.naco_supported;
  }
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  if (editing && body.authorisation_status === "revoked") {
    const ok = await ui.confirmDialog(`Revoke ${editing.name}? It will be removed from the public directory within a few minutes.`,
      { confirmLabel: "Revoke", danger: true });
    if (!ok) return;
  }

  const button = $("save-btn");
  ui.setBusy(button, true, "Saving...");
  try {
    if (editing) await api.put("/admin/centres/" + encodeURIComponent(editing.centre_id), body, { auth: "user" });
    else await api.post("/admin/centres", body, { auth: "user" });
    form.hidden = true;
    const message = editing
      ? (body.authorisation_status ? `Saved. The centre is now ${STATUS[body.authorisation_status][0].toLowerCase()}.` : "The centre has been updated.")
      : "The centre has been added as pending. Verify it with evidence to show it in the public directory.";
    editing = null;
    await loadList();
    ui.showAlert(pageAlert, "success", message, { focus: true });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      ui.showAlert(alertTarget, "error", "This centre was changed elsewhere. The list has been reloaded; open the centre again and repeat your change.", { focus: true });
      await loadList();
    } else {
      handleStaffError(err, { form, alertTarget });
    }
  } finally {
    ui.setBusy(button, false);
  }
});

$("authorisation_status").addEventListener("change", updateEvidenceField);
$("cancel-btn").addEventListener("click", () => { form.hidden = true; editing = null; });
$("add-btn").addEventListener("click", () => openForm(null));
$("pin_code").addEventListener("input", (evt) => {
  const digits = evt.target.value.replace(/\D/g, "").slice(0, 6);
  if (digits !== evt.target.value) evt.target.value = digits;
});

// ---------- Init ----------

async function init() {
  const report = (err) => handleStaffError(err, { alertTarget: pageAlert });
  filterCascade = geo.bindCascade({ district: $("f_district"), taluk: $("f_taluk"), localBody: $("f_local_body"), onError: report,
    placeholders: { district: "All districts", taluk: "Any taluk", localBody: "Any local body" } });
  formCascade = geo.bindCascade({ district: $("district_id"), taluk: $("taluk_id"), localBody: $("local_body_id"), onError: report });
  try {
    const [districts] = await Promise.all([geo.loadDistricts(), filterCascade.ready, formCascade.ready]);
    districtNames = nameMap(districts);
  } catch (_err) {
    return;
  }
  lastQuery = currentFilter();
  loadList();
}

if (session.requireStaff()) {
  ui.initPage();
  init();
}
