/*
 * Super admin: platform settings (task 14.13; Req 18.4; design 7.8).
 *
 * GET /admin/settings  -> {settings, bounds: {key: {type, default, min?, max?, max_items?}}, version, updated_at, updated_by}
 * PUT /admin/settings  -> changed keys + version; the server checks the hard bounds
 * The form is built from `bounds`, so a new setting added on the server
 * appears here (under "Other") without a frontend change.
 */

import { api, ApiError } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import { handleStaffError } from "../admin-common.js";

const $ = ui.byId;
const form = $("settings-form");
const pageAlert = $("page-alert");

// The OTP, seeker-session and contact-reveal settings were removed by Change 001.
const LABELS = {
  custom_radius_min_km: ["Smallest custom search distance", "km"],
  custom_radius_max_km: ["Largest custom search distance", "km"],
  max_willingness_locations: ["Willingness areas per donor", "areas"],
  radius_search_enabled: ["Distance (radius) search is switched on", null],
  allow_residence_coordinates: ["Residence coordinates may be used (AD-002)", null],
  audit_store_source_ip: ["Store the source IP address in audit events (AD-013)", null],
  directions_allowed_hosts: ["Allowed websites for centre directions links", null]
};
const GROUPS = [
  ["Donor search", ["radius_search_enabled", "custom_radius_min_km", "custom_radius_max_km", "allow_residence_coordinates"]],
  ["Donors and centres", ["max_willingness_locations", "directions_allowed_hosts"]],
  ["Privacy", ["audit_store_source_ip"]]
];
const HOST_RE = /^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

let state = null;   // last GET/PUT response

const idFor = (key) => "s_" + key;

function settingField(key, spec, value) {
  const [label, unit] = LABELS[key] || [key.replace(/_/g, " "), null];
  const id = idFor(key);
  if (spec.type === "bool") {
    return ui.el("div", { class: "check" },
      ui.el("input", { type: "checkbox", id, name: key, checked: Boolean(value) }),
      ui.el("label", { for: id }, label, ui.el("span", { class: "text-muted text-small" }, ` (default: ${spec.default ? "on" : "off"})`)));
  }
  if (spec.type === "hosts") {
    return ui.el("div", { class: "field" },
      ui.el("label", { for: id }, label),
      ui.el("span", { class: "hint", id: id + "-hint" }, `One host name per line, at most ${spec.max_items}. Links must use https:// on one of these.`),
      ui.el("textarea", { id, name: key, rows: "5", "aria-describedby": id + "-hint", value: (value || []).join("\n") }));
  }
  const hint = `Allowed ${spec.min} to ${spec.max}${unit ? " " + unit : ""}. Default ${spec.default}.`;
  return ui.el("div", { class: "field" },
    ui.el("label", { for: id }, label),
    ui.el("span", { class: "hint", id: id + "-hint" }, hint),
    ui.el("input", { type: "number", id, name: key, class: "input-short", min: String(spec.min), max: String(spec.max), step: "1",
      inputmode: "numeric", value: String(value), "aria-describedby": id + "-hint" }));
}

function render(data) {
  state = data;
  const box = ui.clear($("groups"));
  const used = new Set();
  const groups = GROUPS.map(([title, keys]) => [title, keys.filter((k) => data.bounds[k])]);
  const other = Object.keys(data.bounds).filter((k) => !GROUPS.some(([, keys]) => keys.includes(k)));
  if (other.length) groups.push(["Other", other]);
  groups.forEach(([title, keys]) => {
    if (!keys.length) return;
    const fs = ui.el("fieldset", {}, ui.el("legend", {}, title));
    keys.forEach((k) => {
      used.add(k);
      fs.appendChild(settingField(k, data.bounds[k], data.settings[k]));
    });
    box.appendChild(fs);
  });
  const when = data.updated_at ? `Last changed ${ui.formatDateTime(data.updated_at)}` : "Using default values (never changed)";
  ui.setText("last-updated", when + (data.updated_by ? ` by ${data.updated_by}.` : "."));
  ui.show("last-updated");
  form.hidden = false;
}

function collect() {
  const errors = {};
  const changes = {};
  Object.entries(state.bounds).forEach(([key, spec]) => {
    const el = $(idFor(key));
    if (!el) return;
    let value;
    if (spec.type === "bool") value = el.checked;
    else if (spec.type === "hosts") {
      value = el.value.split(/\s+/).map((h) => h.trim().toLowerCase()).filter(Boolean);
      const bad = value.find((h) => !HOST_RE.test(h));
      if (bad) errors[key] = `"${bad}" is not a valid host name.`;
      else if (value.length > spec.max_items) errors[key] = `Enter at most ${spec.max_items} hosts.`;
      value = Array.from(new Set(value));
    } else {
      const raw = el.value.trim();
      value = Number(raw);
      if (raw === "" || !Number.isInteger(value)) errors[key] = "Enter a whole number.";
      else if (value < spec.min || value > spec.max) errors[key] = `Enter a value from ${spec.min} to ${spec.max}.`;
    }
    if (JSON.stringify(value) !== JSON.stringify(state.settings[key])) changes[key] = value;
  });
  const min = changes.custom_radius_min_km ?? state.settings.custom_radius_min_km;
  const max = changes.custom_radius_max_km ?? state.settings.custom_radius_max_km;
  if (!errors.custom_radius_min_km && !errors.custom_radius_max_km && min > max) {
    errors.custom_radius_min_km = "The smallest distance cannot be larger than the largest.";
  }
  return { errors, changes };
}

async function load() {
  try {
    render(await api.get("/admin/settings", { auth: "user" }));
  } catch (err) {
    handleStaffError(err, { alertTarget: pageAlert });
  } finally {
    ui.hide("loading");
  }
}

form.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  ui.clearErrors(form);
  ui.clearAlert(pageAlert);
  const { errors, changes } = collect();
  if (Object.keys(errors).length) {
    ui.showFieldErrors(form, errors);
    return;
  }
  const keys = Object.keys(changes);
  if (!keys.length) {
    ui.showAlert(pageAlert, "info", "There are no changes to save.");
    return;
  }
  const list = keys.map((k) => `${(LABELS[k] || [k])[0]}: ${JSON.stringify(state.settings[k])} -> ${JSON.stringify(changes[k])}`).join("; ");
  const ok = await ui.confirmDialog(`Save ${keys.length} change${keys.length === 1 ? "" : "s"}? ${list}`, { confirmLabel: "Save settings" });
  if (!ok) return;

  const body = { ...changes };
  if (state.version !== null && state.version !== undefined) body.version = state.version;
  const button = $("save-btn");
  ui.setBusy(button, true, "Saving...");
  try {
    render(await api.put("/admin/settings", body, { auth: "user" }));
    ui.showAlert(pageAlert, "success", "Settings saved. All parts of the service use them within about a minute.", { focus: true });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      const box = ui.showAlert(pageAlert, "error", "Another super administrator changed the settings. Reload to see the current values, then make your change again.",
        { title: "Settings have changed", focus: true });
      const reload = ui.el("button", { type: "button", class: "btn btn-secondary mt-4" }, "Reload settings");
      reload.addEventListener("click", () => { ui.clearAlert(pageAlert); load(); });
      if (box) box.appendChild(reload);
    } else {
      handleStaffError(err, { form, alertTarget: pageAlert });
    }
  } finally {
    ui.setBusy(button, false);
  }
});

$("reset-btn").addEventListener("click", () => {
  if (state) {
    ui.clearErrors(form);
    render(state);
  }
});

if (session.requireStaff({ superAdmin: true })) {
  ui.initPage();
  load();
}
