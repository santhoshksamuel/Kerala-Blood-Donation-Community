/*
 * Administrator sign-in (Change 001; design 14.4, 14.8; Req 3 Change 001 block).
 *
 * Username + password -> POST /auth/admin -> tokens -> admin home.
 * The password is read from the input only at submit time, sent once, and
 * the input is cleared afterwards. It is never written to any storage.
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";

ui.initPage();

const form = ui.byId("admin-form");
const usernameInput = ui.byId("username");
const passwordInput = ui.byId("password");
const submitBtn = ui.byId("signin-btn");
const alertBox = ui.byId("login-alert");

const next = session.safeNextPath(null);

function destination() {
  const adminPath = next && (next.startsWith("/pages/admin/") || next.startsWith("/pages/super/"));
  return adminPath ? next : "/pages/admin/index.html";
}

if (session.isSignedIn() && session.isStaff()) {
  window.location.replace(destination());
}

form.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  ui.clearAlert(alertBox);
  const username = usernameInput.value.trim();
  const password = passwordInput.value;
  const errors = {};
  if (!username) errors.username = "Enter the username.";
  if (!password) errors.password = "Enter the password.";
  if (Object.keys(errors).length) {
    ui.showFieldErrors(form, errors);
    return;
  }
  ui.setBusy(submitBtn, true, "Signing in...");
  try {
    const tokens = await api.post("/auth/admin", { username, password });
    passwordInput.value = "";
    session.clearUser();  // never mix an earlier donor session with the admin one
    session.saveUserTokens(tokens);
    ui.announce("Signed in.");
    window.location.assign(destination());
  } catch (err) {
    passwordInput.value = "";
    const titles = { 401: "Could not sign in", 429: "Please wait", 503: "Admin sign-in is not set up" };
    if (err && titles[err.status]) {
      ui.showAlert(alertBox, "error", err.message, { title: titles[err.status], focus: true });
    } else {
      ui.handleError(err, { form, alertTarget: alertBox });
    }
    ui.setBusy(submitBtn, false);
  }
});
