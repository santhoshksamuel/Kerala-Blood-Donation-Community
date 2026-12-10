/*
 * Home page controller (task 14.3, BRD wireframe 10.1).
 * Sets up the header and adjusts the "register" actions for signed-in users.
 */

import * as ui from "../ui.js";
import * as session from "../session.js";

ui.initPage();

if (new URLSearchParams(window.location.search).get("deactivated") === "1") {
  ui.showAlert("home-status", "info",
    "Your donor account has been deactivated and you have been signed out. You no longer appear in donor search.",
    { title: "Account deactivated" });
}

if (session.isSignedIn()) {
  ["register-link", "register-link-2"].forEach((id) => {
    const link = ui.byId(id);
    if (!link) return;
    if (session.hasDonorProfile()) {
      const label = link.querySelector(".action-label");
      (label || link).textContent = "Go to my dashboard";
      link.setAttribute("href", "/pages/dashboard.html");
    } else {
      // Signed in without a donor profile: go straight to the form.
      link.setAttribute("href", "/pages/register.html");
    }
  });
}
