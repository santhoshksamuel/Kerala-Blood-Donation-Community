/*
 * Public blood centre directory (task 14.9; Req 14, 20.2; BRD wireframe 10.5).
 *
 * GET /centres?district_id=&taluk_id=&local_body_id=&radius_km=&origin_town_id=
 * Only verified centres are returned by the API. Each card has a Call link
 * (tel:) and, when configured, a Directions link opened safely in a new tab.
 *
 * Change 002: when the chosen area has no centre the API widens to the taluk
 * or district and sends a notice, shown above the results. Cards show
 * ownership, type, NACO support, the source note and "Phone not listed".
 */

import { api } from "../api.js";
import * as ui from "../ui.js";
import * as geo from "../geography.js";

ui.initPage();

const $ = ui.byId;
const form = $("filter-form");
const pageAlert = $("page-alert");

const NOTICES = {
  RADIUS_FALLBACK_AREA: "Distance search is not available for this town yet, so centres are shown by area instead.",
  RADIUS_DISABLED: "Distance search is switched off at the moment, so centres are shown by area instead."
};

// Labels for the Change 002 centre fields.
const OWNERSHIP = { government: "Government", private: "Private", co_operative: "Co-operative", defence: "Defence" };
const CATEGORY = { BB: "Blood bank", BCSU: "Blood centre with component separation" };

function labels(c) {
  const badges = [];
  if (OWNERSHIP[c.ownership]) badges.push(ui.el("span", { class: "badge badge-neutral" }, OWNERSHIP[c.ownership]));
  if (CATEGORY[c.category]) badges.push(ui.el("span", { class: "badge badge-neutral" }, CATEGORY[c.category]));
  if (c.naco_supported === true) badges.push(ui.el("span", { class: "badge badge-info" }, "NACO supported"));
  if (c.authorisation_status === "verified") badges.push(ui.el("span", { class: "badge badge-success" }, "Verified"));
  return badges.length ? ui.el("p", { class: "cluster text-small mt-4 mb-0" }, ...badges) : null;
}

function card(c) {
  const actions = ui.el("div", { class: "card-actions" });
  if (c.phone) {
    const call = ui.phoneLink(c.phone, "Call " + c.phone);
    if (call.tagName === "A") {
      call.className = "btn";
      call.setAttribute("aria-label", `Call ${c.name} on ${c.phone}`);
    }
    actions.appendChild(call);
  } else {
    actions.appendChild(ui.el("p", { class: "text-muted mb-0" }, "Phone not listed"));
  }
  const directions = ui.externalLink(c.directions_url, "Directions");
  if (directions) {
    directions.className = "btn btn-secondary";
    directions.setAttribute("aria-label", `Directions to ${c.name} (opens in a new tab)`);
    actions.appendChild(directions);
  }
  return ui.el("li", { class: "card" },
    ui.el("h3", { class: "card-title" }, c.name || "Blood centre"),
    ui.el("p", { class: "card-meta" }, c.address || ""),
    c.distance ? ui.el("p", { class: "text-small mb-0" }, ui.el("span", { class: "badge badge-info" }, String(c.distance))) : null,
    labels(c),
    c.category_note ? ui.el("p", { class: "text-small mt-4 mb-0" }, String(c.category_note)) : null,
    c.source_note ? ui.el("p", { class: "text-small text-muted mt-4 mb-0" }, String(c.source_note)) : null,
    actions);
}

function render(data) {
  const list = $("results");
  ui.clear(list);
  ui.clear($("notices"));
  // Radius notices arrive as codes; widening notices (Change 002) as finished sentences.
  (data.notices || []).forEach((notice) => {
    const text = NOTICES[notice] || (/\s/.test(String(notice)) ? String(notice) : null);
    if (text) $("notices").appendChild(ui.el("div", { class: "alert alert-info", role: "status" }, ui.el("p", {}, text)));
  });
  const results = Array.isArray(data.results) ? data.results : [];
  results.forEach((c) => list.appendChild(card(c)));
  ui.show("results-empty", results.length === 0);
  ui.setText("results-empty", results.length ? "" : (data.message || "No verified blood centres were found for this area."));
  ui.setText("results-count", results.length ? `${results.length} centre${results.length === 1 ? "" : "s"}` : "");
}

function readQuery() {
  const errors = {};
  const query = {
    district_id: $("district_id").value || null,
    taluk_id: $("taluk_id").value || null,
    local_body_id: $("local_body_id").value || null
  };
  const picked = form.querySelector('input[name="km"]:checked');
  const km = picked ? picked.value : "";
  if (km) {
    const town = $("town_id").value;
    if (!town || !query.local_body_id) errors.town_id = "Choose the taluk, local body and town to search around.";
    query.radius_km = km;
    query.origin_town_id = town || null;
  }
  return { errors, query };
}

async function load(query = {}) {
  ui.clearAlert(pageAlert);
  ui.show("loading");
  const button = $("filter-btn");
  ui.setBusy(button, true, "Loading...");
  try {
    const data = await api.get("/centres", { query });
    render(data);
  } catch (err) {
    ui.clear($("results"));
    ui.handleError(err, { form, alertTarget: pageAlert });
  } finally {
    ui.hide("loading");
    ui.setBusy(button, false);
  }
}

form.addEventListener("submit", (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  const { errors, query } = readQuery();
  if (Object.keys(errors).length) {
    ui.showFieldErrors(form, errors);
    return;
  }
  load(query);
});

let cascade = null;
$("reset-btn").addEventListener("click", async () => {
  ui.clearErrors(form);
  $("km-any").checked = true;
  if (cascade) await cascade.setValues({});
  load();
});

cascade = geo.bindCascade({
  district: $("district_id"), taluk: $("taluk_id"), localBody: $("local_body_id"), town: $("town_id"),
  onError: (err) => ui.handleError(err, { alertTarget: pageAlert }),
  placeholders: { district: "All districts", taluk: "Any taluk", localBody: "Any local body", town: "Choose a town" }
});
load();
