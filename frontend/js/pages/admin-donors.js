/*
 * Admin donor search (task 14.10; Req 17.1).
 *
 * GET /admin/donors?district_id=&name_prefix=&page_token=   or   ?mobile=
 * The two modes are exclusive (the API rejects a mix). "Load more" repeats
 * the same query with the signed page_token.
 */

import { api } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { handleStaffError, nameMap, statusBadge } from "../admin-common.js";

const $ = ui.byId;
const form = $("search-form");
const pageAlert = $("page-alert");

let lastQuery = null;
let nextToken = null;
let count = 0;
let districtNames = new Map();
let groupLabels = new Map();

function mode() {
  return form.querySelector('input[name="mode"]:checked').value;
}

function row(d) {
  const link = ui.el("a", { href: "/pages/admin/donor.html?id=" + encodeURIComponent(d.donor_id) }, d.full_name || d.donor_id);
  return ui.el("tr", {},
    ui.el("td", {}, link),
    ui.el("td", {}, groupLabels.get(String(d.blood_group)) || String(d.blood_group || "")),
    ui.el("td", {}, districtNames.get(String(d.district_id)) || String(d.district_id || "")),
    ui.el("td", {}, statusBadge(d.account_status)),
    ui.el("td", {}, d.availability === "available" ? "Available" : "Unavailable"),
    ui.el("td", {}, d.hidden_until ? ui.formatDate(d.hidden_until) : "-"));
}

function render(data, append) {
  const body = $("results-body");
  if (!append) {
    ui.clear(body);
    count = 0;
  }
  const donors = Array.isArray(data.donors) ? data.donors : [];
  donors.forEach((d) => body.appendChild(row(d)));
  count += donors.length;
  nextToken = data.next_page_token || null;
  $("results").hidden = false;
  ui.show("results-empty", count === 0);
  ui.show("results-wrap", count > 0);
  ui.setText("results-count", count ? `${count} donor${count === 1 ? "" : "s"} shown.` : "");
  $("more-btn").hidden = !nextToken;
}

async function run(append) {
  ui.clearAlert(pageAlert);
  const button = append ? $("more-btn") : $("search-btn");
  ui.setBusy(button, true, "Searching...");
  try {
    const query = append ? { ...lastQuery, page_token: nextToken } : lastQuery;
    const data = await api.get("/admin/donors", { query, auth: "user" });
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
  if (mode() === "mobile") {
    const error = v.mobile($("mobile").value);
    if (error) {
      ui.showFieldErrors(form, { mobile: error });
      return;
    }
    lastQuery = { mobile: v.normaliseMobile($("mobile").value) };
  } else {
    if (!$("district_id").value) {
      ui.showFieldErrors(form, { district_id: "Choose a district." });
      return;
    }
    lastQuery = { district_id: $("district_id").value, name_prefix: $("name_prefix").value.trim() || null };
  }
  run(false);
});

$("more-btn").addEventListener("click", () => {
  if (lastQuery && nextToken) run(true);
});

form.querySelectorAll('input[name="mode"]').forEach((radio) => radio.addEventListener("change", () => {
  const byMobile = mode() === "mobile";
  $("district-fields").hidden = byMobile;
  $("mobile-fields").hidden = !byMobile;
  ui.clearErrors(form);
}));

async function init() {
  // Coming back from a permanent deletion (Change 003): confirm it once, then tidy the URL.
  if (new URLSearchParams(window.location.search).get("deleted") === "1") {
    ui.showAlert(pageAlert, "success", "The donor was deleted permanently.", { focus: true });
    window.history.replaceState(null, "", window.location.pathname);
  }
  try {
    const [districts, groups] = await Promise.all([geo.loadDistricts(), geo.loadBloodGroups()]);
    districtNames = nameMap(districts);
    groupLabels = nameMap(groups, "code", "label");
    ui.fillSelect($("district_id"), districts, { placeholder: "Select district" });
  } catch (err) {
    handleStaffError(err, { alertTarget: pageAlert });
  }
}

if (session.requireStaff()) {
  ui.initPage();
  init();
}
