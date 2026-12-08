/*
 * Admin reference data (task 14.12; Req 16.3-16.6).
 *
 * GET  /admin/reference/{type}?district_id=|local_body_id=|pin_code=   (includes inactive)
 * POST /admin/reference/{type}                                          create
 * PUT  /admin/reference/{type}/{id}  {version, <parent field>, changes} update / (de)activate
 * There is no delete: items are deactivated with {active: false}.
 */

import { api, ApiError } from "../api.js";
import * as session from "../session.js";
import * as ui from "../ui.js";
import * as v from "../validation.js";
import * as geo from "../geography.js";
import { handleStaffError } from "../admin-common.js";

const $ = ui.byId;
const pageAlert = $("page-alert");
const typeForm = $("type-form");
const itemForm = $("item-form");

const LOCAL_BODY_TYPES = [["municipality", "Municipality"], ["corporation", "Corporation"], ["grama_panchayat", "Grama panchayat"]];

// Per type: which parent the list needs, the parent field sent on update, and the form fields.
const TYPES = {
  districts: { label: "district", parent: null, fields: ["id", "name_en", "name_ml", "sort"] },
  taluks: { label: "taluk", parent: "district_id", fields: ["id", "name_en", "sort"] },
  "local-bodies": { label: "local body", parent: "district_id", fields: ["id", "name_en", "type", "taluk_ids", "sort"] },
  towns: { label: "town", parent: "local_body_id", fields: ["id", "name_en", "ref_point", "sort"] },
  "pin-mappings": { label: "PIN mapping", parent: "pin_code", fields: ["district_id"] },
  "blood-groups": { label: "blood group", parent: null, fields: ["code", "label", "sort"] },
  questionnaire: { label: "questionnaire version", parent: null, fields: ["questions", "active"] }
};
const CREATE_ONLY = new Set(["id", "code", "questions", "district_id"]);

let items = [];
let listContext = null;   // {type, parentValue, districtId}
let editing = null;
let pickerCascade = null;

const type = () => $("ref_type").value;

// ---------- Parent pickers ----------

function updatePickers() {
  const t = type();
  const needsDistrict = ["taluks", "local-bodies", "towns"].includes(t);
  $("p-district-field").hidden = !needsDistrict;
  $("p-taluk-field").hidden = t !== "towns";
  $("p-local-body-field").hidden = t !== "towns";
  $("p-pin-field").hidden = t !== "pin-mappings";
  $("add-btn").textContent = "Add " + TYPES[t].label;
}

function readParent() {
  const t = type();
  const errors = {};
  let parentValue = null;
  const districtId = $("p_district").value || null;
  if (t === "taluks" || t === "local-bodies") {
    if (!districtId) errors.district_id = "Choose a district.";
    parentValue = districtId;
  } else if (t === "towns") {
    if (!$("p_local_body").value) errors.local_body_id = "Choose a district, taluk and local body.";
    parentValue = $("p_local_body").value || null;
  } else if (t === "pin-mappings") {
    const pin = $("p_pin").value.trim();
    const e = v.pinCode(pin);
    if (e) errors.pin_code = e;
    parentValue = pin;
  }
  return { errors, parentValue, districtId };
}

// ---------- List ----------

function nameOf(i) {
  return i.name_en || i.label || (Array.isArray(i.questions) ? `${i.questions.length} questions` : "") || i.id;
}

function detailsOf(t, i) {
  if (t === "districts") return i.name_ml ? `Malayalam: ${i.name_ml}` : "";
  if (t === "local-bodies") return [i.type, i.taluk_ids && `Taluks: ${i.taluk_ids.join(", ")}`].filter(Boolean).join(". ");
  if (t === "towns") {
    const p = i.ref_point;
    return p ? `Reference point ${Number(p.lat).toFixed(5)}, ${Number(p.lng).toFixed(5)} (${p.verified ? "verified" : "not verified"})` : "No reference point";
  }
  if (t === "pin-mappings") return `PIN ${i.parent} to district ${i.id}`;
  if (t === "questionnaire") return (i.questions || []).map((q) => q.id).join(", ");
  return i.sort !== undefined ? `Sort order ${i.sort}` : "";
}

function renderList() {
  const t = listContext.type;
  const body = ui.clear($("list-body"));
  items.forEach((i) => {
    const active = i.active !== false;
    const actions = ui.el("div", { class: "cluster" });
    if (t !== "pin-mappings" && t !== "questionnaire") {
      const edit = ui.el("button", { type: "button", class: "btn btn-secondary" }, "Edit");
      edit.addEventListener("click", () => openForm(i));
      actions.appendChild(edit);
    }
    const toggle = ui.el("button", { type: "button", class: "btn btn-link" }, active ? "Deactivate" : "Activate");
    toggle.addEventListener("click", () => setActive(i, !active));
    actions.appendChild(toggle);
    body.appendChild(ui.el("tr", {},
      ui.el("td", {}, ui.el("code", {}, String(i.id))),
      ui.el("td", {}, nameOf(i)),
      ui.el("td", {}, detailsOf(t, i)),
      ui.el("td", {}, ui.el("span", { class: active ? "badge badge-success" : "badge badge-neutral" }, active ? "Active" : "Inactive")),
      ui.el("td", {}, actions)));
  });
  ui.show("list-empty", items.length === 0);
  ui.show("list-wrap", items.length > 0);
  if (!items.length) ui.setText("list-empty", "No items yet for this selection.");
}

async function loadList() {
  const t = listContext.type;
  const query = TYPES[t].parent ? { [TYPES[t].parent]: listContext.parentValue } : {};
  ui.setBusy($("show-btn"), true, "Loading...");
  try {
    const data = await api.get("/admin/reference/" + t, { query, auth: "user" });
    items = Array.isArray(data.items) ? data.items : [];
    ui.setText("list-title", $("ref_type").selectedOptions[0].textContent);
    renderList();
  } catch (err) {
    handleStaffError(err, { form: typeForm, alertTarget: pageAlert });
  } finally {
    ui.setBusy($("show-btn"), false);
  }
}

typeForm.addEventListener("submit", (evt) => {
  evt.preventDefault();
  ui.clearErrors(typeForm);
  ui.clearAlert(pageAlert);
  const { errors, parentValue, districtId } = readParent();
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(typeForm, errors);
    return;
  }
  itemForm.hidden = true;
  listContext = { type: type(), parentValue, districtId };
  loadList();
});

$("ref_type").addEventListener("change", () => {
  updatePickers();
  itemForm.hidden = true;
});

// ---------- Item form ----------

function textField(name, label, { value = "", required = false, hint = null, maxlength = 150, inputmode = null } = {}) {
  const id = "f_" + name;
  return ui.el("div", { class: "field" },
    ui.el("label", { for: id }, label, required ? ui.el("span", { class: "required-mark", "aria-hidden": "true" }, "*") : null),
    hint ? ui.el("span", { class: "hint" }, hint) : null,
    ui.el("input", { type: "text", id, name, maxlength: String(maxlength), value: value === null || value === undefined ? "" : String(value), inputmode }));
}

async function buildFields(t, item) {
  const box = ui.clear($("item-fields"));
  const creating = !item;
  for (const f of TYPES[t].fields) {
    if (!creating && CREATE_ONLY.has(f)) continue;
    if (f === "id") box.appendChild(textField("id", "ID", { required: true, hint: "Lower-case letters, digits and hyphens. It cannot be changed later.", maxlength: 64 }));
    if (f === "code") box.appendChild(textField("code", "Code", { required: true, hint: "Capitals, digits or _, for example O_POS. It cannot be changed later.", maxlength: 16 }));
    if (f === "name_en") box.appendChild(textField("name_en", "Name (English)", { required: true, value: item && item.name_en }));
    if (f === "name_ml") box.appendChild(textField("name_ml", "Name (Malayalam, optional)", { value: item && item.name_ml }));
    if (f === "label") box.appendChild(textField("label", "Label", { required: true, value: item && item.label, maxlength: 20 }));
    if (f === "sort") box.appendChild(textField("sort", "Sort order (optional)", { value: item && item.sort, inputmode: "numeric", maxlength: 7 }));
    if (f === "type") {
      const select = ui.el("select", { id: "f_type", name: "type" });
      ui.fillSelect(select, LOCAL_BODY_TYPES.map(([value, label]) => ({ value, label })), { valueKey: "value", labelKey: "label", placeholder: "Select type", selected: item && item.type });
      box.appendChild(ui.el("div", { class: "field" }, ui.el("label", { for: "f_type" }, "Type", ui.el("span", { class: "required-mark", "aria-hidden": "true" }, "*")), select));
    }
    if (f === "taluk_ids") {
      const taluks = await geo.loadTaluks(listContext.districtId);
      const group = ui.el("fieldset", {}, ui.el("legend", {}, "Taluks this local body belongs to"));
      taluks.forEach((tk, n) => {
        const id = "f_taluk_" + n;
        group.appendChild(ui.el("div", { class: "check" },
          ui.el("input", { type: "checkbox", id, name: "taluk_ids", value: tk.id, checked: Boolean(item && (item.taluk_ids || []).includes(tk.id)), "data-field": n === 0 ? "taluk_ids" : null }),
          ui.el("label", { for: id }, tk.name)));
      });
      box.appendChild(group);
    }
    if (f === "ref_point") {
      const p = item && item.ref_point;
      box.appendChild(ui.el("fieldset", {},
        ui.el("legend", {}, "Reference point (optional)"),
        ui.el("p", { class: "hint" }, "Used as the origin for distance search. Leave both empty for none."),
        ui.el("div", { class: "field-row" },
          ui.el("div", { class: "field" }, ui.el("label", { for: "f_lat" }, "Latitude"),
            ui.el("input", { type: "number", id: "f_lat", name: "lat", "data-field": "ref_point.lat", step: "0.000001", value: p ? p.lat : null })),
          ui.el("div", { class: "field" }, ui.el("label", { for: "f_lng" }, "Longitude"),
            ui.el("input", { type: "number", id: "f_lng", name: "lng", "data-field": "ref_point.lng", step: "0.000001", value: p ? p.lng : null }))),
        ui.el("div", { class: "check" },
          ui.el("input", { type: "checkbox", id: "f_verified", name: "verified", checked: Boolean(p && p.verified) }),
          ui.el("label", { for: "f_verified" }, "I have verified this point (it will be used for distance search)"))));
    }
    if (f === "district_id") {
      const select = ui.el("select", { id: "f_district_id", name: "district_id" });
      ui.fillSelect(select, await geo.loadDistricts(), { placeholder: "Select district" });
      box.appendChild(ui.el("div", { class: "field" },
        ui.el("label", { for: "f_district_id" }, `District for PIN ${listContext.parentValue}`, ui.el("span", { class: "required-mark", "aria-hidden": "true" }, "*")), select));
    }
    if (f === "questions") {
      box.appendChild(ui.el("div", { class: "field" },
        ui.el("label", { for: "f_questions" }, "Questions (JSON)", ui.el("span", { class: "required-mark", "aria-hidden": "true" }, "*")),
        ui.el("span", { class: "hint" }, 'A list such as [{"id": "q1", "label": "Are you feeling well today?", "type": "yes_no", "required": true}]. Types: yes_no, choice (with options [{"value", "label"}]), text, number. Questions cannot be changed after saving.'),
        ui.el("textarea", { id: "f_questions", name: "questions", rows: "10", class: "text-small" })));
    }
    if (f === "active") {
      box.appendChild(ui.el("div", { class: "check" },
        ui.el("input", { type: "checkbox", id: "f_active", name: "active" }),
        ui.el("label", { for: "f_active" }, "Make this version active now (the highest active version is used)")));
    }
  }
}

async function openForm(item) {
  if (!listContext || listContext.type !== type()) {
    // Make sure the parent is chosen and the list matches the selected type.
    typeForm.requestSubmit();
    await new Promise((r) => setTimeout(r, 0));
    if (!listContext || listContext.type !== type()) return;
  }
  editing = item || null;
  const t = listContext.type;
  ui.clearErrors(itemForm);
  ui.clearAlert($("item-alert"));
  ui.setText("item-title", item ? `Edit ${TYPES[t].label} ${item.id}` : `Add ${TYPES[t].label}`);
  await buildFields(t, item);
  itemForm.hidden = false;
  const first = itemForm.querySelector("input, select, textarea");
  if (first) first.focus();
}

function collect(t) {
  const errors = {};
  const body = {};
  const get = (id) => ($(id) ? $(id).value.trim() : "");
  const creating = !editing;
  if (creating && TYPES[t].fields.includes("id")) {
    if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(get("f_id"))) errors.id = "Use lower-case letters, digits and hyphens.";
    body.id = get("f_id");
  }
  if (creating && t === "blood-groups") {
    if (!/^[A-Z][A-Z0-9_]{0,15}$/.test(get("f_code"))) errors.code = "Use capitals, digits or _, for example O_POS.";
    body.code = get("f_code");
  }
  if ($("f_name_en")) {
    if (get("f_name_en").length < 2) errors.name_en = "Enter at least 2 characters.";
    body.name_en = get("f_name_en");
  }
  if ($("f_name_ml")) body.name_ml = get("f_name_ml") || null;
  if ($("f_label")) {
    if (!get("f_label")) errors.label = v.REQUIRED_MESSAGE;
    body.label = get("f_label");
  }
  if ($("f_sort") && get("f_sort") !== "") {
    const n = Number(get("f_sort"));
    if (!Number.isInteger(n) || n < 0) errors.sort = "Enter a whole number.";
    body.sort = n;
  }
  if ($("f_type")) {
    if (!get("f_type")) errors.type = v.REQUIRED_MESSAGE;
    body.type = get("f_type");
  }
  if (t === "local-bodies") {
    body.taluk_ids = Array.from(itemForm.querySelectorAll('input[name="taluk_ids"]:checked')).map((c) => c.value);
    if (!body.taluk_ids.length) errors.taluk_ids = "Choose at least one taluk.";
  }
  if ($("f_lat")) {
    const lat = get("f_lat"), lng = get("f_lng");
    if (lat || lng) {
      const la = Number(lat), lo = Number(lng);
      if (!lat || !(la >= 8 && la <= 13)) errors["ref_point.lat"] = "Enter a latitude between 8.0 and 13.0.";
      if (!lng || !(lo >= 74.5 && lo <= 77.5)) errors["ref_point.lng"] = "Enter a longitude between 74.5 and 77.5.";
      body.ref_point = { lat: la, lng: lo, verified: $("f_verified").checked };
    } else {
      body.ref_point = null;
    }
  }
  if ($("f_district_id")) {
    if (!get("f_district_id")) errors.district_id = v.REQUIRED_MESSAGE;
    body.district_id = get("f_district_id");
  }
  if ($("f_questions")) {
    try {
      const parsed = JSON.parse(get("f_questions") || "null");
      if (!Array.isArray(parsed) || !parsed.length) throw new Error("empty");
      body.questions = parsed;
    } catch (_err) {
      errors.questions = "Enter a JSON list of questions.";
    }
  }
  if ($("f_active")) body.active = $("f_active").checked;
  return { errors, body };
}

/** Create body: add the parent field(s). Update body: changed fields + version + parent. */
function finalBody(t, body) {
  const ctx = listContext;
  if (!editing) {
    if (t === "taluks" || t === "local-bodies") body.district_id = ctx.parentValue;
    if (t === "towns") { body.district_id = ctx.districtId; body.local_body_id = ctx.parentValue; }
    if (t === "pin-mappings") body.pin_code = ctx.parentValue;
    if (body.ref_point === null) delete body.ref_point;
    if (body.name_ml === null) delete body.name_ml;
    return body;
  }
  const changes = {};
  Object.entries(body).forEach(([k, value]) => {
    const old = editing[k];
    const same = k === "ref_point"
      ? JSON.stringify(value ? [value.lat, value.lng, value.verified] : null) ===
        JSON.stringify(old ? [Number(old.lat), Number(old.lng), Boolean(old.verified)] : null)
      : JSON.stringify(value === undefined ? null : value) === JSON.stringify(old === undefined ? null : old);
    if (!same) changes[k] = value;
  });
  if (!Object.keys(changes).length) return null;
  return withParent(t, { ...changes, version: editing.version });
}

function withParent(t, body) {
  const field = TYPES[t].parent;
  if (field) body[field] = listContext.parentValue;
  return body;
}

itemForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const t = listContext.type;
  ui.clearErrors(itemForm);
  const alertTarget = $("item-alert");
  ui.clearAlert(alertTarget);
  const { errors, body } = collect(t);
  if (v.hasErrors(errors)) {
    ui.showFieldErrors(itemForm, errors);
    return;
  }
  const payload = finalBody(t, body);
  if (!payload) {
    ui.showAlert(alertTarget, "info", "There are no changes to save.");
    return;
  }
  const button = $("save-btn");
  ui.setBusy(button, true, "Saving...");
  try {
    if (editing) await api.put(`/admin/reference/${t}/${encodeURIComponent(editing.id)}`, payload, { auth: "user" });
    else await api.post("/admin/reference/" + t, payload, { auth: "user" });
    itemForm.hidden = true;
    editing = null;
    await loadList();
    ui.showAlert(pageAlert, "success", "Saved. Public lists update within about 10 minutes (caches).", { focus: true });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      ui.showAlert(alertTarget, "error", err.message, { focus: true });
      await loadList();
    } else {
      handleStaffError(err, { form: itemForm, alertTarget });
    }
  } finally {
    ui.setBusy(button, false);
  }
});

async function setActive(item, active) {
  const t = listContext.type;
  if (!active) {
    const ok = await ui.confirmDialog(`Deactivate ${nameOf(item)}? It will no longer be offered for new selections. Existing records keep it.`,
      { confirmLabel: "Deactivate", danger: true });
    if (!ok) return;
  }
  try {
    await api.put(`/admin/reference/${t}/${encodeURIComponent(item.id)}`, withParent(t, { active, version: item.version }), { auth: "user" });
    await loadList();
    ui.showAlert(pageAlert, "success", `${nameOf(item)} is now ${active ? "active" : "inactive"}.`, { focus: true });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      ui.showAlert(pageAlert, "error", err.message, { focus: true });
      await loadList();
    } else {
      handleStaffError(err, { alertTarget: pageAlert });
    }
  }
}

$("add-btn").addEventListener("click", () => openForm(null));
$("cancel-btn").addEventListener("click", () => { itemForm.hidden = true; editing = null; });

async function init() {
  pickerCascade = geo.bindCascade({
    district: $("p_district"), taluk: $("p_taluk"), localBody: $("p_local_body"),
    onError: (err) => handleStaffError(err, { alertTarget: pageAlert })
  });
  updatePickers();
  try {
    await pickerCascade.ready;
  } catch (_err) {
    /* reported */
  }
}

if (session.requireStaff()) {
  ui.initPage();
  init();
}
