/*
 * Donor profile management (task 14.7; Req 4, 6, 7).
 *
 * Each section saves separately:
 *   availability + consents, personal details, questionnaire -> PUT /donors/me (changed fields + version)
 *   willingness areas  -> PUT /donors/me/willingness-locations {version, locations}
 *   deactivate         -> POST /donors/me/deactivate {confirm: true}
 * A 409 (profile changed elsewhere) shows a reload prompt. Saving one section
 * re-renders only that section, so unsaved edits elsewhere are kept.
 */

import { api, ApiError } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { AreaList, areaFromSelects, collectAnswers, renderQuestions } from "../donor-forms.js";

ui.initPage();

const pageAlert = ui.byId("page-alert");
let profile = null;           // latest server view of the profile
let questionnaire = null;     // active questionnaire config
let areas = null;             // AreaList
let homeCascade = null;
let areasDirty = false;

if (session.requireUser()) {
  init();
}

// ---------- Helpers ----------

function showConflict(alertTarget) {
  const box = ui.showAlert(alertTarget, "error",
    "Your profile was changed in another tab or by an administrator. Reload the page to see the latest details, then make your change again.",
    { title: "Your profile has changed", focus: true });
  const reload = ui.el("button", { type: "button", class: "btn btn-secondary mt-4" }, "Reload page");
  reload.addEventListener("click", () => window.location.reload());
  if (box) box.appendChild(reload);
}

/** PUT /donors/me with only the given fields. Returns the new profile, or null on handled error. */
async function saveProfile(changes, { form, alertTarget, button, busyLabel }) {
  ui.clearAlert(alertTarget);
  if (!Object.keys(changes).length) {
    ui.showAlert(alertTarget, "info", "There are no changes to save.");
    return null;
  }
  ui.setBusy(button, true, busyLabel);
  try {
    const updated = await api.put("/donors/me", { ...changes, version: profile.version }, { auth: "user" });
    profile = updated;
    return updated;
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) showConflict(alertTarget);
    else ui.handleError(err, { form, alertTarget, redirectOn401: true });
    return null;
  } finally {
    ui.setBusy(button, false);
  }
}

function listingSummary(p) {
  if (p.searchable) return "You are currently listed in donor search.";
  if (p.hidden_until && (p.not_listed_reasons || []).every((r) => r === "recent_donation")) {
    return `You are hidden from search until ${ui.formatDate(p.hidden_until)} after your recent donation.`;
  }
  return "You are not listed in donor search at the moment.";
}

// ---------- Availability and consent ----------

function renderStatus(p) {
  ui.byId("availability-available").checked = p.availability === "available";
  ui.byId("availability-unavailable").checked = p.availability !== "available";
  ui.byId("listing_consent").checked = Boolean(p.listing_consent && p.listing_consent.granted);
  ui.byId("contact_consent").checked = Boolean(p.contact_consent && p.contact_consent.granted);
  ui.setText("listing-summary", listingSummary(p));
}

async function onStatusSubmit(evt) {
  evt.preventDefault();
  const form = evt.target;
  ui.clearErrors(form);
  const picked = form.querySelector('input[name="availability"]:checked');
  const changes = {};
  if (picked && picked.value !== profile.availability) changes.availability = picked.value;
  const listing = ui.byId("listing_consent").checked;
  const contact = ui.byId("contact_consent").checked;
  if (listing !== Boolean(profile.listing_consent && profile.listing_consent.granted)) changes.listing_consent = listing;
  if (contact !== Boolean(profile.contact_consent && profile.contact_consent.granted)) changes.contact_consent = contact;

  const updated = await saveProfile(changes, { form, alertTarget: ui.byId("status-alert"), button: ui.byId("status-btn"), busyLabel: "Saving..." });
  if (!updated) return;
  renderStatus(updated);
  ui.showAlert(ui.byId("status-alert"), "success", "Saved. " + listingSummary(updated), { focus: true });
}

// ---------- Personal details ----------

async function renderDetails(p) {
  ui.byId("mobile").value = p.mobile ? String(p.mobile).replace(/^\+91/, "+91 ") : "";
  ui.byId("full_name").value = p.full_name || "";
  ui.byId("address").value = p.address || "";
  ui.byId("pin_code").value = p.pin_code || "";
  ui.byId("blood_group").value = (p.blood_group && p.blood_group.code) || "";
  await homeCascade.setValues({
    district_id: p.district && p.district.id,
    taluk_id: p.taluk && p.taluk.id,
    local_body_id: p.local_body && p.local_body.id
  });
}

async function onDetailsSubmit(evt) {
  evt.preventDefault();
  const form = evt.target;
  const alertTarget = ui.byId("details-alert");
  ui.clearAlert(alertTarget);
  const val = (id) => ui.byId(id).value.trim();
  const errors = v.collect({
    full_name: [v.fullName, val("full_name")],
    blood_group: [v.required, val("blood_group")],
    address: [v.address, val("address")],
    district_id: [v.required, val("district_id")],
    taluk_id: [v.required, val("taluk_id")],
    pin_code: [v.pinCode, val("pin_code")]
  });
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  ui.clearErrors(form);

  const current = {
    full_name: profile.full_name, address: profile.address, pin_code: profile.pin_code,
    district_id: profile.district && profile.district.id, taluk_id: profile.taluk && profile.taluk.id,
    local_body_id: profile.local_body && profile.local_body.id, blood_group: profile.blood_group && profile.blood_group.code
  };
  const changes = {};
  Object.keys(current).forEach((key) => {
    if (val(key) !== (current[key] || "")) changes[key] = val(key);
  });
  // An empty local body clears it: it is optional (Change 004), so it is sent as null.
  if ("local_body_id" in changes && !changes.local_body_id) changes.local_body_id = null;

  if (changes.blood_group) {
    const label = ui.byId("blood_group").selectedOptions[0].textContent;
    const ok = await ui.confirmDialog(
      `Change your blood group to ${label}? Seekers search by blood group, so please make sure this is correct.`,
      { confirmLabel: "Change blood group" });
    if (!ok) return;
  }

  const updated = await saveProfile(changes, { form, alertTarget, button: ui.byId("details-btn"), busyLabel: "Saving..." });
  if (!updated) return;
  await renderDetails(updated);
  ui.showAlert(alertTarget, "success", "Your details have been saved.", { focus: true });
}

// ---------- Willingness areas ----------

function markAreasDirty(dirty) {
  areasDirty = dirty;
  ui.show("areas-unsaved", dirty);
}

async function onAreasSubmit(evt) {
  evt.preventDefault();
  const form = evt.target;
  const alertTarget = ui.byId("areas-alert");
  ui.clearAlert(alertTarget);
  ui.clearErrors(form);
  if (!areas.items.length) {
    ui.showFieldErrors(form, { locations: "Keep at least one area where you are willing to donate." });
    return;
  }
  if (!areasDirty) {
    ui.showAlert(alertTarget, "info", "There are no changes to save.");
    return;
  }
  const button = ui.byId("areas-btn");
  ui.setBusy(button, true, "Saving...");
  try {
    const result = await api.put("/donors/me/willingness-locations",
      { version: profile.version, locations: areas.payload() }, { auth: "user" });
    profile.version = result.version;
    profile.willingness_locations = result.willingness_locations;
    areas.set(result.willingness_locations);
    markAreasDirty(false);
    ui.showAlert(alertTarget, "success", "Your areas have been saved.", { focus: true });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) showConflict(alertTarget);
    else ui.handleError(err, { form, alertTarget, redirectOn401: true });
  } finally {
    ui.setBusy(button, false);
  }
}

// ---------- Questionnaire ----------

function renderQuestionnaireSection(p) {
  const saved = p.questionnaire || { version: 0, answers: {} };
  const sameVersion = questionnaire && saved.version === questionnaire.version;
  const shown = renderQuestions(ui.byId("questions"), questionnaire, sameVersion ? saved.answers : {});
  ui.show("questionnaire-form", shown);
  ui.show("q-changed", shown && !sameVersion && saved.version > 0);
}

async function onQuestionnaireSubmit(evt) {
  evt.preventDefault();
  const form = evt.target;
  const errors = {};
  const answers = collectAnswers(form, questionnaire, errors);
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  ui.clearErrors(form);
  const saved = profile.questionnaire || {};
  const unchanged = saved.version === answers.version && JSON.stringify(saved.answers || {}) === JSON.stringify(answers.answers);
  const updated = await saveProfile(unchanged ? {} : { questionnaire: answers },
    { form, alertTarget: ui.byId("q-alert"), button: ui.byId("q-btn"), busyLabel: "Saving..." });
  if (!updated) return;
  renderQuestionnaireSection(updated);
  ui.showAlert(ui.byId("q-alert"), "success", "Your answers have been saved.", { focus: true });
}

// ---------- Deactivate ----------

async function onDeactivateSubmit(evt) {
  evt.preventDefault();
  const form = evt.target;
  const alertTarget = ui.byId("deactivate-alert");
  ui.clearAlert(alertTarget);
  ui.clearErrors(form);
  if (!ui.byId("confirm").checked) {
    ui.showFieldErrors(form, { confirm: "Tick the box to confirm that you want to deactivate your account." });
    return;
  }
  const ok = await ui.confirmDialog(
    "Deactivate your donor account now? You will be removed from search and signed out. This cannot be undone from this site.",
    { confirmLabel: "Yes, deactivate", cancelLabel: "Keep my account", danger: true });
  if (!ok) return;

  const button = ui.byId("deactivate-btn");
  ui.setBusy(button, true, "Deactivating...");
  try {
    await api.post("/donors/me/deactivate", { confirm: true }, { auth: "user" });
    // All tokens are revoked by the server; clear the local session too.
    session.clearUser();
    window.location.assign("/index.html?deactivated=1");
  } catch (err) {
    ui.setBusy(button, false);
    if (err instanceof ApiError && err.status === 409) showConflict(alertTarget);
    else ui.handleError(err, { form, alertTarget, redirectOn401: true });
  }
}

// ---------- Init ----------

async function init() {
  const reportLoadError = (err) => ui.handleError(err, { alertTarget: pageAlert, redirectOn401: true });
  homeCascade = geo.bindCascade({
    district: ui.byId("district_id"), taluk: ui.byId("taluk_id"), localBody: ui.byId("local_body_id"), onError: reportLoadError,
    placeholders: geo.DONOR_NO_LOCAL_BODY
  });
  const w = {
    district: ui.byId("w_district"), taluk: ui.byId("w_taluk"), localBody: ui.byId("w_local_body"), town: ui.byId("w_town")
  };
  geo.bindCascade({ ...w, onError: reportLoadError, placeholders: geo.DONOR_NO_LOCAL_BODY });
  areas = new AreaList({
    chips: ui.byId("area-chips"), empty: ui.byId("no-areas"), status: ui.byId("area-status"),
    onChange: () => markAreasDirty(true)
  });

  try {
    const [p, , q] = await Promise.all([
      api.get("/donors/me", { auth: "user" }),
      geo.fillBloodGroups(ui.byId("blood_group")),
      geo.loadQuestionnaire(),
      homeCascade.ready
    ]);
    profile = p;
    questionnaire = q;
  } catch (err) {
    ui.hide("loading");
    if (err instanceof ApiError && err.status === 404) {
      session.setHasDonorProfile(false);
      window.location.replace("/pages/register.html");
      return;
    }
    reportLoadError(err);
    return;
  }

  renderStatus(profile);
  await renderDetails(profile);
  areas.set(profile.willingness_locations);
  renderQuestionnaireSection(profile);
  ui.hide("loading");
  ui.show("profile");

  ui.byId("add-area").addEventListener("click", () => {
    const area = areaFromSelects(w.district, w.taluk, w.localBody, w.town);
    if (!area) {
      ui.setText("area-status", "Choose a district and taluk first. The local body is optional.");
      return;
    }
    areas.add(area);
  });
  ui.byId("pin_code").addEventListener("input", (evt) => {
    const digits = evt.target.value.replace(/\D/g, "").slice(0, 6);
    if (digits !== evt.target.value) evt.target.value = digits;
  });

  ui.byId("status-form").addEventListener("submit", onStatusSubmit);
  ui.byId("details-form").addEventListener("submit", onDetailsSubmit);
  ui.byId("areas-form").addEventListener("submit", onAreasSubmit);
  ui.byId("questionnaire-form").addEventListener("submit", onQuestionnaireSubmit);
  ui.byId("deactivate-form").addEventListener("submit", onDeactivateSubmit);

  window.addEventListener("beforeunload", (evt) => {
    if (areasDirty) {
      evt.preventDefault();
      evt.returnValue = "";
    }
  });
}
