/*
 * Shared pieces of the donor registration and profile forms (tasks 14.5, 14.7):
 * - the health questionnaire, rendered from the active questionnaire config
 * - the list of willingness areas shown as removable chips
 */

import * as ui from "./ui.js";

// ---------- Questionnaire ----------

function questionField(q, answer) {
  const name = "q_" + q.id;
  const dataField = "questionnaire.answers." + q.id;
  const required = Boolean(q.required);
  const mark = required ? ui.el("span", { class: "required-mark", "aria-hidden": "true" }, "*") : null;
  const wrap = ui.el("div", { class: "question field" });

  if (q.type === "yes_no" || q.type === "choice") {
    const options = q.type === "yes_no"
      ? [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }]
      : (q.options || []).map((o) => (typeof o === "object" ? o : { value: String(o), label: String(o) }));
    const labelId = name + "-label";
    const group = ui.el("div", { class: "choice-group", role: "radiogroup", "aria-labelledby": labelId,
      "aria-required": required ? "true" : null });
    options.forEach((o, i) => {
      const id = `${name}-${i}`;
      group.appendChild(ui.el("div", { class: "check" },
        ui.el("input", { type: "radio", id, name, value: o.value, checked: answer === o.value,
          "data-field": i === 0 ? dataField : null }),
        ui.el("label", { for: id }, o.label)));
    });
    ui.append(wrap, ui.el("p", { class: "field-label", id: labelId }, q.label, mark), group);
    return wrap;
  }

  const id = name;
  const value = answer === undefined || answer === null ? null : String(answer);
  const input = q.type === "number"
    ? ui.el("input", { type: "number", id, name, "data-field": dataField, inputmode: "decimal",
      min: q.min ?? null, max: q.max ?? null, class: "input-short", value })
    : ui.el("textarea", { id, name, "data-field": dataField, rows: "2", maxlength: String(q.max_length || 200), value });
  ui.append(wrap, ui.el("label", { for: id }, q.label, mark), input);
  return wrap;
}

/** Render the questions into `box`. Returns false when there is nothing to show. */
export function renderQuestions(box, questionnaire, answers = {}) {
  ui.clear(box);
  if (!questionnaire || !Array.isArray(questionnaire.questions) || !questionnaire.questions.length) return false;
  questionnaire.questions.forEach((q) => {
    if (q && q.id) box.appendChild(questionField(q, answers ? answers[q.id] : undefined));
  });
  return true;
}

/**
 * Read answers from `form`. Adds client-side errors to `errors` using the
 * server's field names (questionnaire.answers.<id>). Returns {version, answers}.
 */
export function collectAnswers(form, questionnaire, errors) {
  if (!questionnaire || !Array.isArray(questionnaire.questions)) return { version: 0, answers: {} };
  const answers = {};
  questionnaire.questions.forEach((q) => {
    if (!q || !q.id) return;
    const name = "q_" + q.id;
    const key = "questionnaire.answers." + q.id;
    let value = null;
    if (q.type === "yes_no" || q.type === "choice") {
      const picked = form.querySelector(`input[name="${CSS.escape(name)}"]:checked`);
      value = picked ? picked.value : null;
    } else {
      const raw = form.elements[name] ? form.elements[name].value.trim() : "";
      if (raw !== "") {
        if (q.type === "number") {
          value = Number(raw);
          if (!Number.isFinite(value)) errors[key] = "Enter a number.";
          else if ((q.min != null && value < q.min) || (q.max != null && value > q.max)) errors[key] = "The number is out of range.";
        } else {
          value = raw;
        }
      }
    }
    if (value === null && q.required) errors[key] = "This question is required.";
    if (value !== null) answers[q.id] = value;
  });
  return { version: questionnaire.version, answers };
}

// ---------- Willingness areas ----------

const optionText = (select) => (select && select.value && select.selectedOptions[0] ? select.selectedOptions[0].textContent : "");

/**
 * Build an area from cascade selects, or null when the district or taluk is missing.
 * The local body and the town are optional (Change 004); a town counts only with a local body.
 */
export function areaFromSelects(district, taluk, localBody, town = null) {
  if (!district.value || !taluk.value) return null;
  const hasLocalBody = Boolean(localBody && localBody.value);
  const parts = [hasLocalBody ? optionText(town) : "", hasLocalBody ? optionText(localBody) : "",
    optionText(taluk), optionText(district)].filter(Boolean);
  return {
    district_id: district.value,
    taluk_id: taluk.value,
    local_body_id: hasLocalBody ? localBody.value : null,
    town_id: hasLocalBody && town && town.value ? town.value : null,
    label: parts.join(", ")
  };
}

const areaKey = (a) => [a.district_id, a.taluk_id, a.local_body_id || "", a.town_id || ""].join("|");

/**
 * Removable chip list of willingness areas.
 * `chips` <ul>, `empty` element shown when the list is empty, `status` live text.
 */
export class AreaList {
  constructor({ chips, empty, status, onChange = null }) {
    this.chips = chips;
    this.empty = empty;
    this.status = status;
    this.onChange = onChange;
    this.items = [];
    this.render();
  }

  set(list) {
    this.items = (list || []).map((a) => ({
      district_id: a.district_id, taluk_id: a.taluk_id, local_body_id: a.local_body_id || null,
      town_id: a.town_id || null, label: a.label || "Area"
    }));
    this.render();
  }

  add(area) {
    if (this.items.some((a) => areaKey(a) === areaKey(area))) {
      this.status.textContent = area.label + " is already in your list.";
      return false;
    }
    this.items.push(area);
    this.render();
    this.status.textContent = "Added " + area.label + ".";
    if (this.onChange) this.onChange();
    return true;
  }

  remove(index) {
    const [area] = this.items.splice(index, 1);
    this.render();
    if (area) this.status.textContent = "Removed " + area.label + ".";
    if (this.onChange) this.onChange();
  }

  /** Request payload: no labels. */
  payload() {
    return this.items.map(({ district_id, taluk_id, local_body_id, town_id }) =>
      ({ district_id, taluk_id, local_body_id: local_body_id || null, town_id }));
  }

  render() {
    ui.clear(this.chips);
    this.items.forEach((a, index) => {
      const button = ui.el("button", { type: "button", class: "chip-remove", "aria-label": "Remove " + a.label }, "\u00d7");
      button.addEventListener("click", () => this.remove(index));
      this.chips.appendChild(ui.el("li", { class: "chip" }, a.label, button));
    });
    if (this.empty) this.empty.hidden = this.items.length > 0;
  }
}
