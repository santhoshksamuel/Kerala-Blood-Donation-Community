/*
 * Donor registration (task 14.5; Req 2, 7.1, 20.2, 20.3; BRD wireframe 10.2).
 *
 * Public since Change 001 (design 14.3, 14.8): POST /donors with the mobile
 * number, a 4-6 digit PIN, the profile, questionnaire answers, willingness
 * areas, two separate consents (never pre-ticked) and the privacy notice
 * acceptance. The response holds donor tokens, so the donor goes straight to
 * the dashboard. The PIN is cleared from the inputs after every attempt and
 * never stored. Server field errors are shown next to the matching fields.
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { AreaList, areaFromSelects, collectAnswers, renderQuestions } from "../donor-forms.js";

ui.initPage();

const form = ui.byId("register-form");
const alertBox = ui.byId("page-alert");
const submitBtn = ui.byId("submit-btn");
const areaStatus = ui.byId("area-status");

let questionnaire = null;      // active questionnaire from the API, or null
let areas = null;              // AreaList

// ---------- Guards ----------
// Public since Change 001: no sign-in needed. A signed-in donor already has a
// profile (one per number), so they go to their dashboard.

if (session.isSignedIn() && session.hasDonorProfile()) {
  window.location.replace("/pages/dashboard.html");
} else {
  init();
}

// ---------- Form ----------

function collect() {
  const errors = {};
  const val = (id) => ui.byId(id).value.trim();
  const pin = ui.byId("pin").value;
  Object.assign(errors, v.collect({
    mobile: [v.mobile, val("mobile")],
    pin: [v.newPin, pin],
    full_name: [v.fullName, val("full_name")],
    blood_group: [v.required, val("blood_group")],
    address: [v.address, val("address")],
    district_id: [v.required, val("district_id")],
    taluk_id: [v.required, val("taluk_id")],
    pin_code: [v.pinCode, val("pin_code")]
  }));
  if (!errors.pin && ui.byId("pin_confirm").value !== pin) errors.pin_confirm = "The two PINs do not match.";
  if (!areas.items.length) errors.willingness_locations = "Add at least one area where you are willing to donate.";
  if (!ui.byId("privacy_notice_accepted").checked) {
    errors.privacy_notice_accepted = "Please accept the privacy notice to continue.";
  }
  const answers = collectAnswers(form, questionnaire, errors);
  const cfg = window.KBDC_CONFIG || {};
  const body = {
    mobile: v.normaliseMobile(val("mobile")) || val("mobile"),
    pin,
    full_name: val("full_name"),
    address: val("address"),
    pin_code: val("pin_code"),
    district_id: val("district_id"),
    taluk_id: val("taluk_id"),
    ...(val("local_body_id") ? { local_body_id: val("local_body_id") } : {}),   // optional (Change 004)
    blood_group: val("blood_group"),
    questionnaire: answers,
    willingness_locations: areas.payload(),
    privacy_notice_accepted: ui.byId("privacy_notice_accepted").checked,
    privacy_notice_version: typeof cfg.privacyNoticeVersion === "string" && cfg.privacyNoticeVersion
      ? cfg.privacyNoticeVersion : "draft-1",
    listing_consent: ui.byId("listing_consent").checked,
    contact_consent: ui.byId("contact_consent").checked
  };
  return { errors, body };
}

function updateConsentNote() {
  const both = ui.byId("listing_consent").checked && ui.byId("contact_consent").checked;
  ui.show("no-consent-note", !both);
}

function clearPins() {
  ui.byId("pin").value = "";
  ui.byId("pin_confirm").value = "";
}

async function init() {
  const reportLoadError = (err) => ui.handleError(err, { alertTarget: alertBox });

  const home = geo.bindCascade({
    district: ui.byId("district_id"),
    taluk: ui.byId("taluk_id"),
    localBody: ui.byId("local_body_id"),
    onError: reportLoadError,
    placeholders: geo.DONOR_NO_LOCAL_BODY
  });
  const wDistrict = ui.byId("w_district");
  const wTaluk = ui.byId("w_taluk");
  const wLocal = ui.byId("w_local_body");
  const wTown = ui.byId("w_town");
  geo.bindCascade({ district: wDistrict, taluk: wTaluk, localBody: wLocal, town: wTown, onError: reportLoadError,
    placeholders: geo.DONOR_NO_LOCAL_BODY });
  areas = new AreaList({ chips: ui.byId("area-chips"), empty: ui.byId("no-areas"), status: areaStatus });

  try {
    const [, , q] = await Promise.all([
      home.ready,
      geo.fillBloodGroups(ui.byId("blood_group")),
      geo.loadQuestionnaire()
    ]);
    questionnaire = q;
    ui.show("questionnaire-section", renderQuestions(ui.byId("questions"), questionnaire));
  } catch (err) {
    ui.hide("loading");
    reportLoadError(err);
    return;
  }

  ui.hide("loading");
  form.hidden = false;
  updateConsentNote();

  ui.byId("add-area").addEventListener("click", () => {
    const area = areaFromSelects(wDistrict, wTaluk, wLocal, wTown);
    if (!area) {
      areaStatus.textContent = "Choose a district and taluk first. The local body is optional.";
      return;
    }
    areas.add(area);
  });

  ui.byId("add-home-area").addEventListener("click", () => {
    const area = areaFromSelects(ui.byId("district_id"), ui.byId("taluk_id"), ui.byId("local_body_id"), null);
    if (!area) {
      areaStatus.textContent = "Choose your district and taluk under 'Where you live' first.";
      return;
    }
    areas.add(area);
  });

  ui.byId("listing_consent").addEventListener("change", updateConsentNote);
  ui.byId("contact_consent").addEventListener("change", updateConsentNote);
  ["pin_code", "pin", "pin_confirm"].forEach((id) => {
    ui.byId(id).addEventListener("input", (evt) => {
      const digits = evt.target.value.replace(/\D/g, "").slice(0, 6);
      if (digits !== evt.target.value) evt.target.value = digits;
    });
  });

  form.addEventListener("submit", onSubmit);
}

async function onSubmit(evt) {
  evt.preventDefault();
  ui.clearAlert(alertBox);
  const { errors, body } = collect();
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  ui.clearErrors(form);
  ui.setBusy(submitBtn, true, "Registering...");
  try {
    // Public route (Change 001): the response holds the profile and donor tokens.
    const res = await api.post("/donors", body);
    clearPins();
    session.clearUser();
    session.saveUserTokens({ ...res, has_donor_profile: true }, { mobile: body.mobile });
    window.location.assign("/pages/dashboard.html?registered=1");
  } catch (err) {
    clearPins();
    ui.setBusy(submitBtn, false);
    if (err && err.status === 409 && err.code === "CONFLICT") {
      ui.showAlert(alertBox, "info", err.message || "This number is already registered.", { focus: true });
      return;
    }
    ui.handleError(err, { form, alertTarget: alertBox });
  }
}
