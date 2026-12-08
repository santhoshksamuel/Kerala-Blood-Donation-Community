/*
 * Admin donor record (task 14.10; Req 9.8, 12.2, 12.6, 17.1-17.3).
 *
 * GET  /admin/donors/{id}                         full record (audited by the API)
 * PUT  /admin/donors/{id}                         correction {fields..., reason, version}
 *                                                 or status  {status, reason, version}
 * DELETE /admin/donors/{id}                       {reason, confirm: "DELETE"} (Change 003, permanent)
 * PUT  /admin/donors/{id}/coordinates             {version, target, location_key?, coordinates|null, source?}
 * POST /admin/donors/{id}/donations               {donation_date}
 * PUT  /admin/donors/{id}/donations/{donationId}  {action: correct|void, donation_date?, reason}
 *
 * After every successful change the record is reloaded, so the page always
 * shows the server's state and the latest version.
 */

import { api, ApiError } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { handleStaffError, statusBadge } from "../admin-common.js";

const $ = ui.byId;
const pageAlert = $("page-alert");
const donorId = new URLSearchParams(window.location.search).get("id");
const base = "/admin/donors/" + encodeURIComponent(donorId || "");

let donor = null;
let cascade = null;
let coordsTarget = null;   // {target, location_key?, label}
let editDonation = null;   // {donation_id, action}

const CONSENT = (c) => (c && c.granted ? "Given" : "Not given");

// ---------- Rendering ----------

function renderSummary(d) {
  ui.setText("summary-title", d.full_name || "Donor");
  ui.clear($("summary-status")).appendChild(statusBadge(d.account_status));
  const rows = [
    ["Mobile", d.mobile ? ui.phoneLink(d.mobile) : "-"],
    ["Blood group", (d.blood_group && (d.blood_group.label || d.blood_group.code)) || "-"],
    ["Address", d.address || "-"],
    ["Area", [d.local_body, d.taluk, d.district].map((x) => x && (x.name || x.id)).filter(Boolean).join(", ") || "-"],
    ["PIN code", d.pin_code || "-"],
    ["Availability", d.availability === "available" ? "Available" : "Unavailable"],
    ["Listing consent", CONSENT(d.listing_consent)],
    ["Contact consent", CONSENT(d.contact_consent)],
    ["In search", d.searchable ? "Yes" : (d.hidden_until ? `No - hidden until ${ui.formatDate(d.hidden_until)}` : "No")],
    ["Registered", d.created_at ? ui.formatDateTime(d.created_at) : "-"]
  ];
  const list = ui.clear($("summary-list"));
  rows.forEach(([k, value]) => ui.append(list, ui.el("dt", {}, k), ui.el("dd", {}, value)));
  $("audit-link").setAttribute("href", "/pages/admin/audit.html?target=" + encodeURIComponent("DONOR#" + d.donor_id));
}

function renderStatus(d) {
  const controls = $("status-controls");
  const button = $("status-btn");
  if (d.account_status === "active") {
    ui.setText("status-text", "This donor is active. Suspending removes them from search and signs them out.");
    button.textContent = "Suspend donor";
    button.className = "btn btn-danger";
    controls.hidden = false;
  } else if (d.account_status === "suspended") {
    ui.setText("status-text", "This donor is suspended and does not appear in search.");
    button.textContent = "Reinstate donor";
    button.className = "btn";
    controls.hidden = false;
  } else {
    ui.setText("status-text", "The donor deactivated this account. It cannot be reinstated here.");
    controls.hidden = true;
  }
}

async function renderCorrection(d) {
  $("full_name").value = d.full_name || "";
  $("address").value = d.address || "";
  $("pin_code").value = d.pin_code || "";
  $("blood_group").value = (d.blood_group && d.blood_group.code) || "";
  $("correct_reason").value = "";
  await cascade.setValues({
    district_id: d.district && d.district.id, taluk_id: d.taluk && d.taluk.id, local_body_id: d.local_body && d.local_body.id
  });
}

function coordsText(c) {
  return c && c.lat !== undefined && c.lat !== null ? `${Number(c.lat).toFixed(5)}, ${Number(c.lng).toFixed(5)}` : "Not set";
}

function coordsRow(label, coords, target) {
  const set = ui.el("button", { type: "button", class: "btn btn-secondary" }, coords ? "Change" : "Set");
  set.addEventListener("click", () => openCoordsForm({ ...target, label }, coords));
  const actions = ui.el("div", { class: "cluster" }, set);
  if (coords) {
    const clearBtn = ui.el("button", { type: "button", class: "btn btn-link" }, "Clear");
    clearBtn.addEventListener("click", () => clearCoords({ ...target, label }));
    actions.appendChild(clearBtn);
  }
  return ui.el("tr", {},
    ui.el("td", {}, label),
    ui.el("td", {}, coordsText(coords)),
    ui.el("td", {}, coords && coords.source ? String(coords.source) : "-"),
    ui.el("td", {}, actions));
}

function renderCoords(d) {
  const body = ui.clear($("coords-body"));
  (d.willingness_locations || []).forEach((l) => {
    body.appendChild(coordsRow(l.label || l.location_key, l.coordinates, { target: "location", location_key: l.location_key }));
  });
  const res = d.residence_coords && d.residence_coords.verified ? d.residence_coords : null;
  body.appendChild(coordsRow("Residence (only if enabled, AD-002)", res, { target: "residence" }));
  $("coords-form").hidden = true;
}

function renderDonations(d) {
  const body = ui.clear($("donations-body"));
  const list = (d.donations || []).slice().sort((a, b) => String(b.donation_date).localeCompare(String(a.donation_date)));
  list.forEach((x) => {
    const voided = x.status === "voided";
    const actions = ui.el("div", { class: "cluster" });
    if (!voided) {
      const correct = ui.el("button", { type: "button", class: "btn btn-secondary" }, "Correct date");
      correct.addEventListener("click", () => openDonationEdit(x, "correct"));
      const voidBtn = ui.el("button", { type: "button", class: "btn btn-link" }, "Void");
      voidBtn.addEventListener("click", () => openDonationEdit(x, "void"));
      ui.append(actions, correct, voidBtn);
    }
    body.appendChild(ui.el("tr", {},
      ui.el("td", {}, ui.formatDate(x.donation_date)),
      ui.el("td", {}, x.source === "admin" ? "Administrator" : "Donor"),
      ui.el("td", {}, voided ? "Not applied" : ui.formatDate(x.suppression_until)),
      ui.el("td", {}, ui.el("span", { class: voided ? "badge badge-neutral" : "badge badge-success" }, voided ? "Voided" : "Recorded")),
      ui.el("td", {}, voided ? "-" : actions)));
  });
  ui.show("donations-empty", list.length === 0);
  ui.show("donations-wrap", list.length > 0);
  $("donation-edit-form").hidden = true;
}

async function load() {
  try {
    donor = await api.get(base, { auth: "user" });
  } catch (err) {
    ui.hide("loading");
    $("record").hidden = true;
    handleStaffError(err, { alertTarget: pageAlert });
    return false;
  }
  renderSummary(donor);
  renderStatus(donor);
  await renderCorrection(donor);
  renderCoords(donor);
  renderDonations(donor);
  ui.hide("loading");
  $("record").hidden = false;
  return true;
}

/** Run a change, then reload. 409 explains that the record changed. */
async function change(fn, { button, busyLabel = "Saving...", form = null, alertTarget, success }) {
  ui.clearAlert(alertTarget);
  ui.setBusy(button, true, busyLabel);
  try {
    await fn();
  } catch (err) {
    ui.setBusy(button, false);
    if (err instanceof ApiError && err.status === 409) {
      ui.showAlert(alertTarget, "error", err.message || "This record was changed elsewhere. It has been reloaded; check it and try again.", { focus: true });
      await load();
      return;
    }
    handleStaffError(err, { form, alertTarget });
    return;
  }
  ui.setBusy(button, false);
  await load();
  ui.showAlert(alertTarget, "success", success, { focus: true });
}

// ---------- Status ----------

$("status-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const reason = $("status_reason").value.trim();
  const error = v.reason(reason);
  if (error) {
    ui.showFieldErrors(form, { reason: error });
    return;
  }
  const suspending = donor.account_status === "active";
  if (suspending) {
    const ok = await ui.confirmDialog(`Suspend ${donor.full_name}? They will be removed from search and signed out.`,
      { confirmLabel: "Suspend", danger: true });
    if (!ok) return;
  }
  // The API field is account_status (AdminDonorUpdateRequest, admin_handler).
  await change(() => api.put(base, { account_status: suspending ? "suspended" : "active", reason, version: donor.version }, { auth: "user" }), {
    button: $("status-btn"), form, alertTarget: $("status-alert"),
    success: suspending ? "The donor has been suspended." : "The donor has been reinstated."
  });
  $("status_reason").value = "";
});

// ---------- PIN reset (Change 001; Req 17.8) ----------
// The new PIN is read at submit time only, sent once and cleared; never stored.

$("pin-reset-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const pin = $("new_pin").value;
  const reason = $("pin_reason").value.trim();
  const errors = v.collect({ pin: [v.newPin, pin], reason: [v.reason, reason] });
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  const ok = await ui.confirmDialog(`Set a new PIN for ${donor.full_name}? Their current PIN stops working and they are signed out.`,
    { confirmLabel: "Set new PIN" });
  if (!ok) return;
  await change(() => api.put(base + "/pin", { pin, reason }, { auth: "user" }), {
    button: $("pin-reset-btn"), form, alertTarget: $("pin-reset-alert"),
    success: "The new PIN is set. Tell the donor the new PIN directly; it is not shown again."
  });
  $("new_pin").value = "";
  $("pin_reason").value = "";
});

$("new_pin").addEventListener("input", (evt) => {
  const digits = evt.target.value.replace(/\D/g, "").slice(0, 6);
  if (digits !== evt.target.value) evt.target.value = digits;
});

// ---------- Correction ----------

$("correct-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const val = (id) => $(id).value.trim();
  const current = {
    full_name: donor.full_name, address: donor.address, pin_code: donor.pin_code,
    district_id: donor.district && donor.district.id, taluk_id: donor.taluk && donor.taluk.id,
    local_body_id: donor.local_body && donor.local_body.id, blood_group: donor.blood_group && donor.blood_group.code
  };
  const changes = {};
  Object.keys(current).forEach((k) => {
    if (val(k) !== (current[k] || "")) changes[k] = val(k);
  });
  // An empty local body clears it: it is optional (Change 004), so it is sent as null.
  if ("local_body_id" in changes && !changes.local_body_id) changes.local_body_id = null;
  const errors = {};
  if ("full_name" in changes) { const m = v.fullName(changes.full_name); if (m) errors.full_name = m; }
  if ("address" in changes) { const m = v.address(changes.address); if (m) errors.address = m; }
  if ("pin_code" in changes) { const m = v.pinCode(changes.pin_code); if (m) errors.pin_code = m; }
  ["district_id", "taluk_id"].forEach((k) => { if (k in changes && !changes[k]) errors[k] = v.REQUIRED_MESSAGE; });
  const reasonError = v.reason(val("correct_reason"));
  if (reasonError) errors.reason = reasonError;
  if (!Object.keys(changes).length) errors.full_name = errors.full_name || "Change at least one field.";
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  await change(() => api.put(base, { ...changes, reason: val("correct_reason"), version: donor.version }, { auth: "user" }), {
    button: $("correct-btn"), form, alertTarget: $("correct-alert"), success: "The correction has been saved."
  });
});

// ---------- Coordinates ----------

function openCoordsForm(target, coords) {
  coordsTarget = target;
  ui.setText("coords-form-title", "Coordinates for " + target.label);
  $("lat").value = coords && coords.lat != null ? coords.lat : "";
  $("lng").value = coords && coords.lng != null ? coords.lng : "";
  $("source").value = "";
  ui.clearErrors($("coords-form"));
  $("coords-form").hidden = false;
  $("lat").focus();
}

$("coords-cancel").addEventListener("click", () => { $("coords-form").hidden = true; });

function coordsBody(target, coordinates, source) {
  const body = { version: donor.version, target: target.target, coordinates };
  if (target.target === "location") body.location_key = target.location_key;
  if (coordinates) body.source = source;
  return body;
}

$("coords-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const lat = Number($("lat").value);
  const lng = Number($("lng").value);
  const source = $("source").value.trim();
  const errors = {};
  if ($("lat").value === "" || !(lat >= 8 && lat <= 13)) errors["coordinates.lat"] = "Enter a latitude between 8.0 and 13.0.";
  if ($("lng").value === "" || !(lng >= 74.5 && lng <= 77.5)) errors["coordinates.lng"] = "Enter a longitude between 74.5 and 77.5.";
  if (source.length < 3) errors.source = "Say how the coordinates were verified (at least 3 characters).";
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  await change(() => api.put(base + "/coordinates", coordsBody(coordsTarget, { lat, lng }, source), { auth: "user" }), {
    button: $("coords-btn"), form, alertTarget: $("coords-alert"), success: "Coordinates saved."
  });
});

async function clearCoords(target) {
  const ok = await ui.confirmDialog(`Clear the verified coordinates for ${target.label}? Distance search will no longer use them.`,
    { confirmLabel: "Clear coordinates", danger: true });
  if (!ok) return;
  await change(() => api.put(base + "/coordinates", coordsBody(target, null, null), { auth: "user" }), {
    button: null, alertTarget: $("coords-alert"), success: "Coordinates cleared."
  });
}

// ---------- Donations ----------

function openDonationEdit(donation, action) {
  editDonation = { donation_id: donation.donation_id, action };
  ui.setText("donation-edit-title", action === "void"
    ? `Void the donation of ${ui.formatDate(donation.donation_date)}`
    : `Correct the date of the donation of ${ui.formatDate(donation.donation_date)}`);
  $("edit-date-field").hidden = action === "void";
  $("edit_date").value = action === "void" ? "" : donation.donation_date;
  $("edit_date").max = v.todayIst();
  $("edit_reason").value = "";
  $("edit-btn").textContent = action === "void" ? "Void donation" : "Save new date";
  $("edit-btn").className = action === "void" ? "btn btn-danger" : "btn";
  ui.clearErrors($("donation-edit-form"));
  $("donation-edit-form").hidden = false;
  (action === "void" ? $("edit_reason") : $("edit_date")).focus();
}

$("edit-cancel").addEventListener("click", () => { $("donation-edit-form").hidden = true; });

$("donation-edit-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const reason = $("edit_reason").value.trim();
  const errors = {};
  const reasonError = v.reason(reason);
  if (reasonError) errors.reason = reasonError;
  const body = { action: editDonation.action, reason };
  if (editDonation.action === "correct") {
    const dateError = v.donationDate($("edit_date").value);
    if (dateError) errors.donation_date = dateError;
    body.donation_date = $("edit_date").value;
  }
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  if (editDonation.action === "void") {
    const ok = await ui.confirmDialog("Void this donation? The donor's recovery period is recalculated without it.",
      { confirmLabel: "Void donation", danger: true });
    if (!ok) return;
  }
  const path = base + "/donations/" + encodeURIComponent(editDonation.donation_id);
  await change(() => api.put(path, body, { auth: "user" }), {
    button: $("edit-btn"), form, alertTarget: $("donations-alert"),
    success: editDonation.action === "void" ? "The donation has been voided." : "The donation date has been corrected."
  });
});

$("record_date").max = v.todayIst();
$("donation-record-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const date = $("record_date").value;
  const error = v.donationDate(date);
  if (error) {
    ui.showFieldErrors(form, { donation_date: error });
    return;
  }
  await change(() => api.post(base + "/donations", { donation_date: date }, { auth: "user" }), {
    button: $("record-btn"), form, alertTarget: $("donations-alert"), success: "The donation has been recorded."
  });
  $("record_date").value = "";
});

// ---------- Permanent deletion (Change 003; Req 17.9) ----------
// The button stays disabled until the box says exactly DELETE. On success the
// record no longer exists, so the page goes back to donor search.

const DELETE_WORD = "DELETE";

$("delete_confirm").addEventListener("input", (evt) => {
  $("delete-btn").disabled = evt.target.value.trim() !== DELETE_WORD;
});

$("delete-form").addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const form = evt.target;
  const alertTarget = $("delete-alert");
  ui.clearErrors(form);
  ui.clearAlert(alertTarget);
  const reason = $("delete_reason").value.trim();
  const confirm = $("delete_confirm").value.trim();
  const errors = {};
  const reasonError = v.reason(reason);
  if (reasonError) errors.reason = reasonError;
  if (confirm !== DELETE_WORD) errors.confirm = `Type ${DELETE_WORD} to confirm.`;
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  const ok = await ui.confirmDialog(
    `Permanently delete ${donor.full_name}? This cannot be undone.`,
    { confirmLabel: "Delete permanently", danger: true });
  if (!ok) return;
  const button = $("delete-btn");
  ui.setBusy(button, true, "Deleting...");
  try {
    await api.delete(base, { reason, confirm }, { auth: "user" });
  } catch (err) {
    ui.setBusy(button, false);
    if (err instanceof ApiError && err.status === 404) {
      ui.showAlert(alertTarget, "error", "This donor no longer exists. Go back to donor search.", { focus: true });
      return;
    }
    if (err instanceof ApiError && err.status === 409) {
      ui.showAlert(alertTarget, "error", err.message || "The account changed while it was being deleted. Try again.", { focus: true });
      return;
    }
    handleStaffError(err, { form, alertTarget });
    return;
  }
  window.location.assign("/pages/admin/donors.html?deleted=1");
});

// ---------- Init ----------

async function init() {
  if (!donorId || !/^[\w-]{1,64}$/.test(donorId)) {
    ui.hide("loading");
    ui.showAlert(pageAlert, "error", "No donor was selected. Go back to donor search and choose a donor.");
    return;
  }
  cascade = geo.bindCascade({
    district: $("district_id"), taluk: $("taluk_id"), localBody: $("local_body_id"),
    onError: (err) => handleStaffError(err, { alertTarget: pageAlert })
  });
  try {
    await Promise.all([cascade.ready, geo.fillBloodGroups($("blood_group"))]);
  } catch (_err) {
    return;
  }
  $("pin_code").addEventListener("input", (evt) => {
    const digits = evt.target.value.replace(/\D/g, "").slice(0, 6);
    if (digits !== evt.target.value) evt.target.value = digits;
  });
  await load();
}

if (session.requireStaff()) {
  ui.initPage();
  init();
}
