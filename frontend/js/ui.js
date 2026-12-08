/*
 * Safe DOM helpers (design 10.2, 10.3; Req 20.3).
 *
 * All text is written with textContent / createTextNode. This module never
 * uses innerHTML, outerHTML, insertAdjacentHTML or document.write, so API
 * data cannot inject markup.
 */

import { ApiError, logout } from "./api.js";
import * as session from "./session.js";

// ---------- Element helpers ----------

export function $(selector, root = document) {
  return root.querySelector(selector);
}

export function $all(selector, root = document) {
  return Array.from(root.querySelectorAll(selector));
}

export function byId(id) {
  return document.getElementById(id);
}

const BLOCKED_ATTRS = new Set(["innerhtml", "outerhtml", "srcdoc"]);

/**
 * Create an element. `attrs` supports:
 *   class, text, dataset {..}, hidden, disabled, checked, value, selected,
 *   on {event: handler}, and any other attribute (set with setAttribute).
 * Children may be nodes, strings (added as text) or null/false (skipped).
 * Attributes starting with "on" and javascript: URLs are refused.
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === false) return;
    const lower = key.toLowerCase();
    if (BLOCKED_ATTRS.has(lower)) throw new Error("Blocked attribute: " + key);
    if (key === "class") node.className = String(value);
    else if (key === "text") node.textContent = String(value);
    else if (key === "dataset") Object.entries(value).forEach(([k, v]) => { node.dataset[k] = String(v); });
    else if (key === "on") Object.entries(value).forEach(([evt, fn]) => node.addEventListener(evt, fn));
    else if (["hidden", "disabled", "checked", "selected", "required", "readOnly"].includes(key)) node[key] = Boolean(value);
    else if (key === "value") node.value = String(value);
    else if (lower.startsWith("on")) throw new Error("Use the 'on' option for event handlers.");
    else if ((lower === "href" || lower === "src" || lower === "action") && !isSafeUrl(String(value))) {
      throw new Error("Blocked URL in " + key);
    } else node.setAttribute(key, value === true ? "" : String(value));
  });
  append(node, ...children);
  return node;
}

export function append(parent, ...children) {
  children.flat().forEach((child) => {
    if (child === null || child === undefined || child === false) return;
    parent.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  });
  return parent;
}

export function clear(node) {
  if (node) node.replaceChildren();
  return node;
}

export function setText(target, text) {
  const node = typeof target === "string" ? byId(target) : target;
  if (node) node.textContent = text === null || text === undefined ? "" : String(text);
  return node;
}

export function show(target, visible = true) {
  const node = typeof target === "string" ? byId(target) : target;
  if (node) node.hidden = !visible;
  return node;
}

export function hide(target) {
  return show(target, false);
}

/** Relative paths, https:, tel: and mailto: only. */
export function isSafeUrl(url) {
  const value = String(url).trim();
  if (/^(\/(?!\/)|\.{1,2}\/|#|\?)/.test(value) || /^[\w\-./]+(\?.*)?$/.test(value)) return true;
  return /^(https:\/\/|tel:\+?[0-9]+$|mailto:)/i.test(value);
}

/** tel: link for a phone number such as "+919876543210". */
export function phoneLink(phone, label) {
  const digits = String(phone || "").replace(/[^\d+]/g, "");
  if (!/^\+?\d{6,15}$/.test(digits)) return document.createTextNode(String(phone || ""));
  return el("a", { href: "tel:" + digits }, label || String(phone));
}

/** External link that opens in a new tab without leaking the opener. */
export function externalLink(url, label) {
  if (!/^https:\/\//i.test(String(url || ""))) return null;
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, label);
}

// ---------- Dates ----------

const DATE_FORMAT = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const DATETIME_FORMAT = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata"
});

/** "2026-10-01" -> "1 Oct 2026". Calendar dates are formatted without a time zone shift. */
export function formatDate(isoDate) {
  if (!isoDate || !/^\d{4}-\d{2}-\d{2}$/.test(String(isoDate))) return isoDate ? String(isoDate) : "";
  const d = new Date(isoDate + "T00:00:00Z");
  return Number.isNaN(d.getTime()) ? String(isoDate) : DATE_FORMAT.format(d);
}

/** ISO-8601 UTC timestamp -> local IST date and time. */
export function formatDateTime(isoTimestamp) {
  const d = new Date(isoTimestamp);
  return Number.isNaN(d.getTime()) ? String(isoTimestamp || "") : DATETIME_FORMAT.format(d) + " IST";
}

// ---------- Live region and alerts ----------

function liveRegion() {
  let region = byId("kbdc-live-region");
  if (!region) {
    region = el("div", { id: "kbdc-live-region", class: "visually-hidden", "aria-live": "polite", "aria-atomic": "true" });
    document.body.appendChild(region);
  }
  return region;
}

/** Announce a short message to screen readers. */
export function announce(message) {
  const region = liveRegion();
  region.textContent = "";
  // A short delay makes repeated identical messages announce again.
  window.setTimeout(() => { region.textContent = String(message || ""); }, 50);
}

/**
 * Replace the contents of `container` with an alert.
 * type: "info" | "success" | "warning" | "error". Errors use role="alert".
 */
export function showAlert(container, type, message, { title = null, focus = false } = {}) {
  const target = typeof container === "string" ? byId(container) : container;
  if (!target) return null;
  const box = el("div", {
    class: "alert alert-" + type,
    role: type === "error" || type === "warning" ? "alert" : "status",
    tabindex: focus ? "-1" : null
  },
  title ? el("p", { class: "alert-title" }, title) : null,
  el("p", {}, message));
  clear(target).appendChild(box);
  target.hidden = false;
  if (focus) box.focus();
  return box;
}

export function clearAlert(container) {
  const target = typeof container === "string" ? byId(container) : container;
  if (target) {
    clear(target);
    target.hidden = true;
  }
}

/** Show a loading line inside `container`. */
export function showLoading(container, message = "Loading...") {
  const target = typeof container === "string" ? byId(container) : container;
  if (!target) return;
  clear(target).appendChild(el("p", { class: "loading", role: "status" }, message));
  target.hidden = false;
}

// ---------- Busy buttons ----------

/** Disable a button while a request runs, and restore it afterwards. */
export function setBusy(button, busy, busyLabel = "Please wait...") {
  if (!button) return;
  if (busy) {
    if (!button.dataset.label) button.dataset.label = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.textContent = busyLabel;
  } else {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (button.dataset.label) {
      button.textContent = button.dataset.label;
      delete button.dataset.label;
    }
  }
}

// ---------- Form errors ----------

function fieldControl(form, name) {
  return (
    form.querySelector(`[data-field="${CSS.escape(name)}"]`) ||
    form.querySelector(`[name="${CSS.escape(name)}"]`) ||
    form.querySelector(`#${CSS.escape(name)}`)
  );
}

function errorNodeFor(control) {
  if (!control.id) control.id = "f-" + Math.random().toString(36).slice(2, 10);
  const id = control.id + "-error";
  let node = byId(id);
  if (!node) {
    node = el("span", { id, class: "field-error" });
    // Place after the field group's last control, or after the control itself.
    const group = control.closest(".question") || control.closest(".field") ||
      control.closest(".check") || control.closest("fieldset");
    (group || control.parentNode).appendChild(node);
  }
  return node;
}

function addDescribedBy(control, id) {
  const ids = (control.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
  if (!ids.includes(id)) ids.push(id);
  control.setAttribute("aria-describedby", ids.join(" "));
}

function removeDescribedBy(control, id) {
  const ids = (control.getAttribute("aria-describedby") || "").split(/\s+/).filter((x) => x && x !== id);
  if (ids.length) control.setAttribute("aria-describedby", ids.join(" "));
  else control.removeAttribute("aria-describedby");
}

function summaryNode(form) {
  let node = form.querySelector(".error-summary");
  if (!node) {
    node = el("div", { class: "error-summary", role: "alert", tabindex: "-1", hidden: true });
    form.insertBefore(node, form.firstChild);
  }
  return node;
}

/** Remove all field errors and the summary from a form. */
export function clearErrors(form) {
  if (!form) return;
  $all("[aria-invalid='true']", form).forEach((control) => {
    control.removeAttribute("aria-invalid");
    if (control.id) removeDescribedBy(control, control.id + "-error");
  });
  $all(".field-error", form).forEach((node) => { node.textContent = ""; });
  const summary = form.querySelector(".error-summary");
  if (summary) {
    clear(summary);
    summary.hidden = true;
  }
}

function labelFor(form, control, name) {
  if (control && control.id) {
    const label = form.querySelector(`label[for="${CSS.escape(control.id)}"]`);
    if (label) return label.textContent.replace(/\s*\*\s*$/, "").trim();
  }
  if (control) {
    const legend = control.closest("fieldset") && control.closest("fieldset").querySelector("legend");
    if (legend) return legend.textContent.trim();
  }
  return name.replace(/[_.[\]]+/g, " ").trim();
}

/**
 * Show errors next to fields and in a summary at the top of the form.
 * `fields` maps field name -> message (server `error.fields` or client checks).
 * Nested server names such as "willingness_locations[0].district_id" fall back
 * to their top-level field, then to the summary only.
 */
export function showFieldErrors(form, fields, { summaryTitle = "Please correct the following:" } = {}) {
  if (!form) return;
  clearErrors(form);
  const entries = Object.entries(fields || {});
  if (!entries.length) return;
  const summary = summaryNode(form);
  const list = el("ul");
  let firstControl = null;

  entries.forEach(([name, message]) => {
    const top = name.split(/[.[]/)[0];
    const control = fieldControl(form, name) || (top !== name ? fieldControl(form, top) : null);
    if (control) {
      const node = errorNodeFor(control);
      node.textContent = node.textContent ? node.textContent + " " + message : String(message);
      control.setAttribute("aria-invalid", "true");
      addDescribedBy(control, node.id);
      if (!firstControl) firstControl = control;
      const link = el("a", { href: "#" + control.id }, `${labelFor(form, control, name)}: ${message}`);
      link.addEventListener("click", (evt) => {
        evt.preventDefault();
        control.focus();
      });
      list.appendChild(el("li", {}, link));
    } else {
      list.appendChild(el("li", {}, `${labelFor(form, null, name)}: ${message}`));
    }
  });

  clear(summary);
  append(summary, el("p", { class: "alert-title" }, summaryTitle), list);
  summary.hidden = false;
  summary.focus();
}

/**
 * Standard error handling for a request.
 * - Field errors go next to the fields when a form is given.
 * - Other errors are shown in `alertTarget` (id or element).
 * - 401 sends the user to login when `redirectOn401` is true.
 */
export function handleError(err, { form = null, alertTarget = null, redirectOn401 = false } = {}) {
  const apiErr = err instanceof ApiError ? err : new ApiError({ message: "Something went wrong. Please try again." });
  if (apiErr.status === 401 && redirectOn401) {
    session.redirectToLogin();
    return apiErr;
  }
  if (form && apiErr.fields && Object.keys(apiErr.fields).length) {
    showFieldErrors(form, apiErr.fields);
    if (alertTarget) clearAlert(alertTarget);
    return apiErr;
  }
  let message = apiErr.message;
  if (apiErr.status === 429 && apiErr.retryAfterSeconds) {
    message += ` You can try again in about ${Math.ceil(apiErr.retryAfterSeconds / 60)} minute(s).`;
  }
  if (alertTarget) showAlert(alertTarget, "error", message, { focus: true });
  else announce(message);
  return apiErr;
}

// ---------- Confirmation dialog ----------

/**
 * Ask for confirmation with a native <dialog>. Resolves true when confirmed.
 * Falls back to window.confirm where <dialog> is unsupported.
 */
export function confirmDialog(message, { confirmLabel = "Confirm", cancelLabel = "Cancel", danger = false } = {}) {
  if (typeof HTMLDialogElement !== "function") return Promise.resolve(window.confirm(message));
  return new Promise((resolve) => {
    const text = el("p", { id: "kbdc-confirm-text" }, message);
    const ok = el("button", { type: "button", class: danger ? "btn btn-danger" : "btn" }, confirmLabel);
    const cancel = el("button", { type: "button", class: "btn btn-secondary" }, cancelLabel);
    const dialog = el("dialog", { class: "modal", "aria-labelledby": "kbdc-confirm-text" },
      text, el("div", { class: "form-actions" }, ok, cancel));
    const finish = (value) => {
      dialog.close();
      dialog.remove();
      resolve(value);
    };
    ok.addEventListener("click", () => finish(true));
    cancel.addEventListener("click", () => finish(false));
    dialog.addEventListener("cancel", (evt) => {
      evt.preventDefault();
      finish(false);
    });
    document.body.appendChild(dialog);
    dialog.showModal();
    cancel.focus();
  });
}

// ---------- Select helpers ----------

/**
 * Replace the options of a <select>.
 * items: array of objects; valueKey/labelKey pick the properties.
 */
export function fillSelect(select, items, { valueKey = "id", labelKey = "name", placeholder = "Select", selected = null } = {}) {
  if (!select) return;
  const options = [el("option", { value: "" }, placeholder)];
  (items || []).forEach((item) => {
    const value = String(item[valueKey]);
    options.push(el("option", { value, selected: selected !== null && String(selected) === value }, String(item[labelKey])));
  });
  select.replaceChildren(...options);
}

// ---------- Page chrome ----------

/**
 * Wire up the header on every page:
 * - mobile nav toggle (button.nav-toggle controls nav.site-nav)
 * - show/hide links by session: [data-auth="signed-in" | "signed-out"],
 *   [data-role="staff" | "super_admin" | "donor"]
 * - [data-action="logout"] buttons
 * Role-based hiding is for display only; the backend enforces access.
 */
export function initPage({ onLogout = logout } = {}) {
  const toggle = $(".nav-toggle");
  const nav = $(".site-nav");
  if (toggle && nav) {
    if (!nav.id) nav.id = "site-nav";
    toggle.setAttribute("aria-controls", nav.id);
    toggle.setAttribute("aria-expanded", "false");
    nav.dataset.collapsed = "true";
    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
      nav.dataset.collapsed = String(open);
    });
  }

  const signedIn = session.isSignedIn();
  $all("[data-auth]").forEach((node) => {
    node.hidden = node.dataset.auth === "signed-in" ? !signedIn : signedIn;
  });
  const role = session.getRole();
  $all("[data-role]").forEach((node) => {
    const need = node.dataset.role;
    let allowed = false;
    if (need === "staff") allowed = session.isStaff();
    else if (need === "super_admin") allowed = role === "super_admin";
    else if (need === "donor") allowed = signedIn && session.hasDonorProfile();
    node.hidden = !(signedIn && allowed);
  });

  $all("[data-action='logout']").forEach((button) => {
    button.addEventListener("click", async () => {
      setBusy(button, true, "Signing out...");
      if (onLogout) await onLogout();
    });
  });

  // Mark the current page link.
  const here = window.location.pathname.replace(/\/$/, "/index.html");
  $all(".site-nav a[href]").forEach((link) => {
    const target = new URL(link.getAttribute("href"), window.location.href).pathname;
    if (target === here) link.setAttribute("aria-current", "page");
  });
}
