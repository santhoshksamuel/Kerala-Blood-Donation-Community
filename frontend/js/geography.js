/*
 * Reference data loading and dependent selects (design 10.2; Req 16, 20.4).
 *
 * District -> taluk -> local body -> town. Each child select is cleared and
 * disabled until its parent has a value. Responses are cached for the page
 * load, so switching back and forth does not call the API again.
 */

import { api } from "./api.js";
import { fillSelect } from "./ui.js";

const cache = new Map();

function cached(key, loader) {
  if (!cache.has(key)) {
    const promise = loader().catch((err) => {
      cache.delete(key); // allow a retry after a failure
      throw err;
    });
    cache.set(key, promise);
  }
  return cache.get(key);
}

const items = (data) => (data && Array.isArray(data.items) ? data.items : []);

/**
 * Wording for donor forms. The local body is optional (Change 004), so the empty choice says so,
 * and a taluk without local bodies explains that the field can stay empty for now.
 */
export const DONOR_NO_LOCAL_BODY = Object.freeze({
  localBody: "Not chosen",
  localBodyNone: "None listed yet",
  localBodyNoneHint: "No local bodies are listed for this taluk yet. You can leave this empty and add it later."
});

export function loadDistricts() {
  return cached("districts", () => api.get("/reference/districts").then(items));
}

export function loadTaluks(districtId) {
  if (!districtId) return Promise.resolve([]);
  return cached("taluks:" + districtId, () =>
    api.get("/reference/taluks", { query: { district_id: districtId } }).then(items));
}

export function loadLocalBodies(districtId, talukId = null) {
  if (!districtId) return Promise.resolve([]);
  return cached(`local-bodies:${districtId}:${talukId || ""}`, () =>
    api.get("/reference/local-bodies", { query: { district_id: districtId, taluk_id: talukId } }).then(items));
}

export function loadTowns(localBodyId) {
  if (!localBodyId) return Promise.resolve([]);
  return cached("towns:" + localBodyId, () =>
    api.get("/reference/towns", { query: { local_body_id: localBodyId } }).then(items));
}

export function loadBloodGroups() {
  return cached("blood-groups", () => api.get("/reference/blood-groups").then(items));
}

export function loadQuestionnaire() {
  return cached("questionnaire", () =>
    api.get("/reference/questionnaire").then((data) => (data && data.questionnaire) || null));
}

/** Fill a blood group select with {code, label} items. */
export async function fillBloodGroups(select, { placeholder = "Select blood group", selected = null } = {}) {
  const groups = await loadBloodGroups();
  fillSelect(select, groups, { valueKey: "code", labelKey: "label", placeholder, selected });
  return groups;
}

function reset(select, placeholder) {
  if (!select) return;
  fillSelect(select, [], { placeholder });
  select.disabled = true;
}

/**
 * Connect dependent selects. Pass the <select> elements you use; `taluk`,
 * `localBody` and `town` are optional.
 *
 * Local bodies are loaded for the selected district, narrowed by taluk when
 * one is chosen (the API filters by taluk_id when given).
 *
 * Returns { ready, setValues(values), values() }:
 *   ready      Promise resolved when districts are loaded
 *   setValues  async; selects district, taluk, local body and town in order
 *              (used on edit pages)
 *   values     current {district_id, taluk_id, local_body_id, town_id}
 *
 * `onError(err)` is called when a request fails, so the page can show it.
 *
 * When the chosen taluk has no local bodies (Change 002), the local body
 * select shows `placeholders.localBodyNone`, stays disabled, and a hint with
 * `placeholders.localBodyNoneHint` appears under it.
 */
export function bindCascade({
  district,
  taluk = null,
  localBody = null,
  town = null,
  onError = null,
  onChange = null,
  placeholders = {}
}) {
  const ph = {
    district: "Select district",
    taluk: "Select taluk",
    localBody: "Select local body",
    town: "Any town / area",
    // Change 002: some taluks have no local bodies yet (part B of the change).
    localBodyNone: "None listed yet",
    localBodyNoneHint: "No local bodies are listed for this taluk yet.",
    ...placeholders
  };

  // Explanation shown under the local body select when the taluk has none.
  let noneHint = null;
  if (localBody) {
    noneHint = document.createElement("span");
    noneHint.className = "hint";
    noneHint.id = (localBody.id || "local-body") + "-none-hint";
    noneHint.setAttribute("role", "status");
    noneHint.hidden = true;
    localBody.insertAdjacentElement("afterend", noneHint);
  }
  function showNoneHint(show) {
    if (!noneHint) return;
    noneHint.textContent = show ? ph.localBodyNoneHint : "";
    noneHint.hidden = !show;
    const described = (localBody.getAttribute("aria-describedby") || "").split(" ").filter((x) => x && x !== noneHint.id);
    if (show) described.push(noneHint.id);
    if (described.length) localBody.setAttribute("aria-describedby", described.join(" "));
    else localBody.removeAttribute("aria-describedby");
  }
  const report = (err) => {
    if (onError) onError(err);
  };
  const changed = () => {
    if (onChange) onChange(values());
  };

  reset(taluk, ph.taluk);
  reset(localBody, ph.localBody);
  reset(town, ph.town);

  async function populateTaluks(selected = null) {
    reset(taluk, ph.taluk);
    if (!taluk || !district.value) return;
    const list = await loadTaluks(district.value);
    fillSelect(taluk, list, { placeholder: ph.taluk, selected });
    taluk.disabled = false;
  }

  async function populateLocalBodies(selected = null) {
    reset(localBody, ph.localBody);
    showNoneHint(false);
    if (!localBody || !district.value) return;
    // When a taluk select exists, wait for a taluk before listing local bodies.
    if (taluk && !taluk.value) return;
    const list = await loadLocalBodies(district.value, taluk ? taluk.value : null);
    if (!list.length) {
      fillSelect(localBody, [], { placeholder: ph.localBodyNone });
      localBody.disabled = true;
      showNoneHint(true);
      return;
    }
    fillSelect(localBody, list, { placeholder: ph.localBody, selected });
    localBody.disabled = false;
  }

  async function populateTowns(selected = null) {
    reset(town, ph.town);
    if (!town || !localBody || !localBody.value) return;
    const list = await loadTowns(localBody.value);
    fillSelect(town, list, { placeholder: ph.town, selected });
    town.disabled = false;
  }

  district.addEventListener("change", () => {
    reset(localBody, ph.localBody);
    showNoneHint(false);
    reset(town, ph.town);
    (taluk ? populateTaluks() : populateLocalBodies()).catch(report).finally(changed);
  });
  if (taluk) {
    taluk.addEventListener("change", () => {
      reset(town, ph.town);
      populateLocalBodies().catch(report).finally(changed);
    });
  }
  if (localBody) {
    localBody.addEventListener("change", () => {
      populateTowns().catch(report).finally(changed);
    });
  }
  if (town) town.addEventListener("change", changed);

  const ready = loadDistricts()
    .then((list) => {
      fillSelect(district, list, { placeholder: ph.district });
      district.disabled = false;
    })
    .catch((err) => {
      report(err);
      throw err;
    });

  function values() {
    return {
      district_id: district.value || null,
      taluk_id: taluk ? taluk.value || null : null,
      local_body_id: localBody ? localBody.value || null : null,
      town_id: town ? town.value || null : null
    };
  }

  async function setValues({ district_id = null, taluk_id = null, local_body_id = null, town_id = null } = {}) {
    await ready;
    district.value = district_id || "";
    try {
      if (taluk) await populateTaluks(taluk_id);
      await populateLocalBodies(local_body_id);
      await populateTowns(town_id);
    } catch (err) {
      report(err);
    }
    changed();
  }

  return { ready, setValues, values };
}
