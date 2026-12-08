/*
 * Audit log viewer (task 14.12; Req 17.5, 19).
 *
 * GET /admin/audit?day=|target=|actor=  (exactly one)  &category=&limit=&page_token=
 * Administrators cannot read the admin_mgmt and settings categories; those
 * options are offered to super administrators only (the API enforces it).
 * The page can be opened pre-filled with ?target=TYPE%23id or ?actor=id.
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import { handleStaffError } from "../admin-common.js";

const $ = ui.byId;
const form = $("filter-form");
const pageAlert = $("page-alert");

const CATEGORIES = [
  ["donor", "Donor"], ["donation", "Donation"], ["centre", "Centre"], ["reference", "Reference data"],
  ["contact", "Contact disclosure"], ["security", "Security"], ["admin_mgmt", "Administrator management"], ["settings", "Settings"]
];
const SUPER_ONLY = new Set(["admin_mgmt", "settings"]);
const TARGET_RE = /^[A-Z_]{2,20}#[A-Za-z0-9_.:-]{1,128}$/;
const ACTOR_RE = /^[A-Za-z0-9_.:-]{1,128}$/;
const OUTCOME = { success: "badge-success", denied: "badge-error", failed: "badge-warning" };

let lastQuery = null;
let nextToken = null;
let shown = 0;

const by = () => form.querySelector('input[name="by"]:checked').value;

function setMode(mode) {
  $("day-field").hidden = mode !== "day";
  $("target-field").hidden = mode !== "target";
  $("actor-field").hidden = mode !== "actor";
}

function detailsText(details) {
  if (!details || typeof details !== "object" || !Object.keys(details).length) return "-";
  const text = JSON.stringify(details);
  return text.length > 300 ? text.slice(0, 297) + "..." : text;
}

function row(e) {
  return ui.el("tr", {},
    ui.el("td", {}, ui.formatDateTime(e.timestamp)),
    ui.el("td", {}, ui.el("span", { class: "text-strong" }, String(e.actor_role || "")), ui.el("br"), ui.el("code", { class: "text-small" }, String(e.actor_id || ""))),
    ui.el("td", {}, String(e.action || "")),
    ui.el("td", {}, String(e.category || "")),
    ui.el("td", {}, ui.el("code", { class: "text-small" }, String(e.target || ""))),
    ui.el("td", {}, ui.el("span", { class: "badge " + (OUTCOME[e.outcome] || "badge-neutral") }, String(e.outcome || ""))),
    ui.el("td", { class: "text-small cell-wrap" }, detailsText(e.details)));
}

function render(data, append) {
  const body = $("results-body");
  if (!append) {
    ui.clear(body);
    shown = 0;
  }
  const events = Array.isArray(data.events) ? data.events : [];
  events.forEach((e) => body.appendChild(row(e)));
  shown += events.length;
  nextToken = data.next_page_token || null;
  $("results").hidden = false;
  ui.show("results-empty", shown === 0 && !nextToken);
  ui.show("results-wrap", shown > 0);
  ui.setText("results-count", shown ? `${shown} event${shown === 1 ? "" : "s"} shown.` : "");
  $("more-btn").hidden = !nextToken;
}

async function run(append) {
  ui.clearAlert(pageAlert);
  const button = append ? $("more-btn") : $("filter-btn");
  ui.setBusy(button, true, "Loading...");
  try {
    const query = append ? { ...lastQuery, page_token: nextToken } : lastQuery;
    const data = await api.get("/admin/audit", { query, auth: "user" });
    render(data, append);
  } catch (err) {
    handleStaffError(err, { form: append ? null : form, alertTarget: pageAlert });
  } finally {
    ui.setBusy(button, false);
  }
}

form.addEventListener("submit", (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  const mode = by();
  const errors = {};
  const query = { category: $("category").value || null, limit: $("limit").value };
  if (mode === "day") {
    const day = $("day").value;
    const error = v.donationDate(day);  // same rule: a real date, not in the future (IST)
    if (error) errors.day = error === v.REQUIRED_MESSAGE ? "Choose a day." : error.replace("donation date", "day");
    query.day = day;
  } else if (mode === "target") {
    const target = $("target").value.trim();
    if (!TARGET_RE.test(target)) errors.target = "Enter the target as TYPE#id, for example DONOR#abc-123.";
    query.target = target;
  } else {
    const actor = $("actor").value.trim();
    if (!ACTOR_RE.test(actor)) errors.actor = "Enter a valid actor ID.";
    query.actor = actor;
  }
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  lastQuery = query;
  run(false);
});

$("more-btn").addEventListener("click", () => { if (lastQuery && nextToken) run(true); });
form.querySelectorAll('input[name="by"]').forEach((r) => r.addEventListener("change", () => setMode(by())));

function init() {
  const options = CATEGORIES
    .filter(([value]) => session.isSuperAdmin() || !SUPER_ONLY.has(value))
    .map(([value, label]) => ({ value, label }));
  ui.fillSelect($("category"), options, { valueKey: "value", labelKey: "label", placeholder: "All categories I can see" });
  $("day").value = v.todayIst();
  $("day").max = v.todayIst();

  const params = new URLSearchParams(window.location.search);
  if (params.get("target")) {
    $("by-target").checked = true;
    $("target").value = params.get("target");
  } else if (params.get("actor")) {
    $("by-actor").checked = true;
    $("actor").value = params.get("actor");
  }
  setMode(by());
  if (params.get("target") || params.get("actor")) form.requestSubmit();
}

if (session.requireStaff()) {
  ui.initPage();
  init();
}
