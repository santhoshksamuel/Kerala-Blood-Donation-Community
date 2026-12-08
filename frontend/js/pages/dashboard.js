/*
 * Donor dashboard (task 14.6; Req 13.7, 20.2; BRD wireframe 10.4).
 *
 * GET /donors/me: blood group, listing status (from the server's `searchable`,
 * `not_listed_reasons` and `hidden_until`), willingness areas, donation history.
 * POST /donors/me/donations: report a donation (date not in the future, IST).
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";

ui.initPage();

const alertBox = ui.byId("page-alert");
const reportForm = ui.byId("report-form");
const reportBtn = ui.byId("report-btn");
const dateInput = ui.byId("donation_date");

// Messages for the server's not_listed_reasons codes.
const REASONS = {
  account_inactive: "Your account is not active. Contact the administrators if you think this is a mistake.",
  unavailable: "You have marked yourself as unavailable.",
  no_listing_consent: "You have not given consent to be listed in search.",
  no_contact_consent: "You have not given consent to be contacted.",
  recent_donation: "You donated recently and are in your recovery period."
};
const FIXABLE = new Set(["unavailable", "no_listing_consent", "no_contact_consent"]);
const SOURCES = { donor: "You", admin: "Administrator" };

if (session.requireUser()) {
  load();
}

function renderStatus(p) {
  const badge = ui.byId("status-badge");
  const text = ui.byId("status-text");
  const list = ui.byId("status-reasons");
  ui.clear(list);
  list.hidden = true;

  if (p.searchable) {
    badge.className = "badge badge-success";
    badge.textContent = "Active";
    text.textContent = "You are listed. People searching for your blood group in your areas can find and call you.";
    return;
  }

  const reasons = Array.isArray(p.not_listed_reasons) ? p.not_listed_reasons : [];
  const onlyRecovery = reasons.length === 1 && reasons[0] === "recent_donation";
  if (onlyRecovery && p.hidden_until) {
    badge.className = "badge badge-warning";
    badge.textContent = "Hidden until " + ui.formatDate(p.hidden_until);
    text.textContent = `Thank you for donating. You will be listed again automatically on ${ui.formatDate(p.hidden_until)}.`;
    return;
  }

  badge.className = "badge badge-neutral";
  badge.textContent = "Not listed";
  text.textContent = "You do not appear in search at the moment because:";
  reasons.forEach((code) => {
    let message = REASONS[code] || "Your profile is not complete.";
    if (code === "recent_donation" && p.hidden_until) {
      message = `You donated recently. Your recovery period ends on ${ui.formatDate(p.hidden_until)}.`;
    }
    const item = ui.el("li", {}, message);
    if (FIXABLE.has(code)) {
      ui.append(item, " ", ui.el("a", { href: "/pages/profile.html" }, "Change this in your profile"));
    }
    list.appendChild(item);
  });
  list.hidden = reasons.length === 0;
}

function renderAreas(p) {
  const chips = ui.byId("area-chips");
  ui.clear(chips);
  const areas = Array.isArray(p.willingness_locations) ? p.willingness_locations : [];
  areas.forEach((a) => chips.appendChild(ui.el("li", { class: "chip" }, a.label || "Area")));
  ui.show("no-areas", areas.length === 0);
}

function renderHistory(p) {
  const body = ui.byId("history-body");
  ui.clear(body);
  const donations = (Array.isArray(p.donations) ? p.donations : [])
    .slice()
    .sort((a, b) => String(b.donation_date).localeCompare(String(a.donation_date)));
  donations.forEach((d) => {
    const voided = d.status === "voided";
    body.appendChild(ui.el("tr", {},
      ui.el("td", {}, ui.formatDate(d.donation_date)),
      ui.el("td", {}, SOURCES[d.source] || String(d.source || "")),
      ui.el("td", {}, voided ? "Not applied" : ui.formatDate(d.suppression_until)),
      ui.el("td", {}, ui.el("span", { class: voided ? "badge badge-neutral" : "badge badge-success" },
        voided ? "Cancelled" : "Recorded"))));
  });
  ui.show("history-empty", donations.length === 0);
  ui.show("history-wrap", donations.length > 0);
}

function render(p) {
  ui.setText("welcome", `Welcome, ${p.full_name}. Thank you for being a donor.`);
  ui.setText("blood-group", (p.blood_group && (p.blood_group.label || p.blood_group.code)) || "");
  renderStatus(p);
  renderAreas(p);
  renderHistory(p);
}

async function load() {
  try {
    const profile = await api.get("/donors/me", { auth: "user" });
    session.setHasDonorProfile(true);
    ui.hide("loading");
    render(profile);
    ui.show("dashboard");
    if (new URLSearchParams(window.location.search).get("registered") === "1") {
      ui.showAlert(alertBox, "success", "Your donor profile has been created.", { title: "Registration complete" });
    }
  } catch (err) {
    ui.hide("loading");
    if (err && err.status === 404) {
      // Signed in but no donor profile yet.
      session.setHasDonorProfile(false);
      window.location.replace("/pages/register.html");
      return;
    }
    ui.handleError(err, { alertTarget: alertBox, redirectOn401: true });
  }
}

// ---------- Report a donation ----------

// Block future dates in the picker (IST). Lower bound pending OD-13.
dateInput.max = v.todayIst();

reportForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  ui.clearAlert(alertBox);
  const value = dateInput.value;
  const error = v.donationDate(value);
  if (error) {
    ui.showFieldErrors(reportForm, { donation_date: error });
    return;
  }
  ui.clearErrors(reportForm);
  const ok = await ui.confirmDialog(
    `Report a donation on ${ui.formatDate(value)}? You will be hidden from search during your recovery period.`,
    { confirmLabel: "Report donation" });
  if (!ok) return;

  ui.setBusy(reportBtn, true, "Saving...");
  try {
    const result = await api.post("/donors/me/donations", { donation_date: value }, { auth: "user" });
    reportForm.reset();
    const until = result && result.suppression_until ? ui.formatDate(result.suppression_until) : null;
    await load();
    ui.showAlert(alertBox, "success",
      until ? `Donation recorded. You are hidden from search until ${until}.` : "Donation recorded.",
      { title: "Thank you for donating", focus: true });
  } catch (err) {
    if (err && err.status === 409) {
      ui.showFieldErrors(reportForm, { donation_date: err.message || "A donation on this date is already recorded." });
    } else {
      ui.handleError(err, { form: reportForm, alertTarget: alertBox, redirectOn401: true });
    }
  } finally {
    ui.setBusy(reportBtn, false);
  }
});
