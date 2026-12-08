/*
 * "Edit my details" page (Change 001; design 14.3, 14.8; Req 3 Change 001 block).
 *
 * Mobile number + PIN -> POST /auth/pin -> tokens -> dashboard.
 * The PIN is read from the input only at submit time, sent once, and the
 * input is cleared afterwards. It is never written to any storage.
 * Wrong PIN and unknown number get the same message from the server.
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";

ui.initPage();

const form = ui.byId("pin-form");
const mobileInput = ui.byId("mobile");
const pinInput = ui.byId("pin");
const submitBtn = ui.byId("signin-btn");
const alertBox = ui.byId("login-alert");

const next = session.safeNextPath(null);

function destination() {
  if (session.isStaff()) return "/pages/admin/index.html";
  if (!session.hasDonorProfile()) return "/pages/register.html";
  return next && next !== "/pages/register.html" ? next : "/pages/dashboard.html";
}

// Already signed in: skip the form.
if (session.isSignedIn()) {
  window.location.replace(destination());
}

pinInput.addEventListener("input", () => {
  const digits = pinInput.value.replace(/\D/g, "").slice(0, 6);
  if (digits !== pinInput.value) pinInput.value = digits;
});

form.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  ui.clearAlert(alertBox);
  const errors = v.collect({ mobile: [v.mobile, mobileInput.value], pin: [v.pin, pinInput.value] });
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(form, errors);
    return;
  }
  const mobile = v.normaliseMobile(mobileInput.value);
  const pin = pinInput.value;
  ui.setBusy(submitBtn, true, "Checking...");
  try {
    const tokens = await api.post("/auth/pin", { mobile, pin });
    pinInput.value = "";
    session.saveUserTokens(tokens, { mobile });
    ui.announce("Signed in.");
    window.location.assign(destination());
  } catch (err) {
    pinInput.value = "";
    if (err && err.status === 401) {
      ui.showAlert(alertBox, "error", err.message || "Mobile number or PIN is incorrect.",
        { title: "Could not open your details", focus: true });
    } else if (err && err.status === 429) {
      ui.showAlert(alertBox, "error", err.message || "Too many attempts. Please try again later.",
        { title: "Please wait", focus: true });
    } else {
      ui.handleError(err, { form, alertTarget: alertBox });
    }
    ui.setBusy(submitBtn, false);
  }
});
