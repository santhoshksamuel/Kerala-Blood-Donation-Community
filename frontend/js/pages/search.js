/*
 * Public donor search (task 14.8, Change 001; Req 8, 9.5-9.7, 20.5; design 14.5;
 * BRD wireframe 10.3).
 *
 * - No verification: POST /donors/search with the criteria, no token.
 * - "Show more" repeats the same criteria with the server's signed page_token
 *   (valid for one hour).
 * - Distances come from the server as approximate bands and are labelled so.
 */

import { api, ApiError } from "../api.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";

ui.initPage();

const $ = ui.byId;
const pageAlert = $("page-alert");
const searchForm = $("search-form");
const searchBtn = $("search-btn");

const NOTICES = {
  RADIUS_FALLBACK_AREA: "Distance search is not available for this town yet, so donors are shown by area instead.",
  RADIUS_DISABLED: "Distance search is switched off at the moment, so donors are shown by area instead.",
  RESULTS_TRUNCATED: "Many donors match. Narrow your search (taluk, local body or town) to see the closest matches."
};

let lastCriteria = null;     // body of the last search, reused with page_token
let nextPageToken = null;
let shownCount = 0;

// ---------- Criteria ----------

function readCriteria() {
  const errors = {};
  const val = (id) => $(id).value || null;
  const body = {
    blood_group: val("blood_group"),
    district_id: val("district_id"),
    taluk_id: val("taluk_id"),
    local_body_id: val("local_body_id"),
    town_id: val("town_id")
  };
  if (!body.blood_group) errors.blood_group = "Choose a blood group.";
  if (!body.district_id) errors.district_id = "Choose a district.";

  if ($("use_radius").checked) {
    if (!body.town_id || !body.local_body_id) {
      errors.town_id = "Choose the taluk, local body and town to search around.";
    }
    const picked = searchForm.querySelector('input[name="km"]:checked');
    let km = picked ? picked.value : "20";
    if (km === "custom") {
      km = $("custom_km").value.trim();
      const message = v.radiusKm(km);
      if (message) errors.custom_km = message;
    }
    body.radius = { km: Number(km), origin_town_id: body.town_id };
  }
  return { errors, body };
}

// ---------- Results ----------

function renderNotices(data) {
  const box = $("notices");
  ui.clear(box);
  (data.notices || []).forEach((code) => {
    if (NOTICES[code]) {
      box.appendChild(ui.el("div", { class: "alert alert-info", role: "status" }, ui.el("p", {}, NOTICES[code])));
    }
  });
}

function appendResults(results) {
  const body = $("results-body");
  results.forEach((r) => {
    body.appendChild(ui.el("tr", {},
      ui.el("td", {}, r.name || ""),
      ui.el("td", {}, ui.phoneLink(r.phone)),
      ui.el("td", {}, r.area || ""),
      ui.el("td", {}, r.match === "radius" && r.distance ? String(r.distance) : "Area match")));
  });
  shownCount += results.length;
}

function renderPage(data, { append }) {
  if (!append) {
    ui.clear($("results-body"));
    shownCount = 0;
    renderNotices(data);
  }
  appendResults(Array.isArray(data.results) ? data.results : []);
  nextPageToken = data.next_page_token || null;

  const empty = shownCount === 0;
  ui.show("results-empty", empty);
  if (empty) ui.setText("results-empty", data.message || "No matching donors were found. Try a wider area or another distance.");
  ui.show("results-wrap", !empty);
  ui.setText("results-count", empty ? "" : `Showing ${shownCount} donor${shownCount === 1 ? "" : "s"}.`);
  $("more-btn").hidden = !nextPageToken;
  $("results").hidden = false;
}

async function runSearch({ append = false } = {}) {
  ui.clearAlert(pageAlert);
  const button = append ? $("more-btn") : searchBtn;
  const body = append ? { ...lastCriteria, page_token: nextPageToken } : lastCriteria;
  ui.setBusy(button, true, append ? "Loading..." : "Searching...");
  try {
    const data = await api.post("/donors/search", body);
    renderPage(data, { append });
    if (!append) $("results-title").focus();
    ui.announce(`${shownCount} donors shown.`);
  } catch (err) {
    if (append && err instanceof ApiError && err.status === 400 && err.fields && err.fields.page_token) {
      // The page token expired (one hour): start the search again.
      $("more-btn").hidden = true;
      ui.showAlert(pageAlert, "info", "These results have expired. Search again to see more donors.", { focus: true });
    } else if (err instanceof ApiError && err.status === 429) {
      ui.showAlert(pageAlert, "warning", err.message, { title: "Too many searches", focus: true });
    } else {
      ui.handleError(err, { form: append ? null : searchForm, alertTarget: pageAlert });
    }
  } finally {
    ui.setBusy(button, false);
  }
}

searchForm.addEventListener("submit", (evt) => {
  evt.preventDefault();
  ui.clearErrors(searchForm);
  const { errors, body } = readCriteria();
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(searchForm, errors);
    return;
  }
  lastCriteria = body;
  runSearch();
});

$("more-btn").addEventListener("click", () => {
  if (lastCriteria && nextPageToken) runSearch({ append: true });
});

// Radius controls
$("use_radius").addEventListener("change", () => {
  $("radius-options").hidden = !$("use_radius").checked;
});
searchForm.querySelectorAll('input[name="km"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    $("custom-km-field").hidden = !$("km-custom").checked;
  });
});

// ---------- Init ----------

async function init() {
  const report = (err) => ui.handleError(err, { alertTarget: pageAlert });
  const cascade = geo.bindCascade({
    district: $("district_id"), taluk: $("taluk_id"), localBody: $("local_body_id"), town: $("town_id"),
    onError: report, placeholders: { taluk: "Any taluk", localBody: "Any local body", town: "Any town / area" }
  });
  try {
    await Promise.all([cascade.ready, geo.fillBloodGroups($("blood_group"))]);
  } catch (_err) {
    return; // already reported
  }
  $("results-title").setAttribute("tabindex", "-1");
}

init();
