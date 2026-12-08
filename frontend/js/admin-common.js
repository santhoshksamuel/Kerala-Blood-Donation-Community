/*
 * Small helpers shared by the admin and super admin pages (tasks 14.10-14.13).
 */

import { ApiError } from "./api.js";
import * as ui from "./ui.js";

export const STATUS_LABELS = Object.freeze({
  active: ["Active", "badge-success"],
  suspended: ["Suspended", "badge-error"],
  deactivated: ["Deactivated", "badge-neutral"],
  revoked: ["Revoked", "badge-neutral"]
});

export function statusBadge(status) {
  const [label, cls] = STATUS_LABELS[status] || [String(status || "Unknown"), "badge-neutral"];
  return ui.el("span", { class: "badge " + cls }, label);
}

/**
 * Error handling for staff pages: a 403 gets a clear permission message
 * (Req 17 / task 14.10 acceptance), 401 goes to login, field errors go to
 * the form, everything else to the alert box.
 */
export function handleStaffError(err, { form = null, alertTarget }) {
  if (err instanceof ApiError && err.status === 403) {
    ui.showAlert(alertTarget, "error",
      err.message && err.message !== "You do not have permission to do this."
        ? err.message
        : "Your account does not have permission for this action. If you think this is wrong, contact a super administrator.",
      { title: "Not allowed", focus: true });
    return err;
  }
  return ui.handleError(err, { form, alertTarget, redirectOn401: true });
}

/** Map of id -> name from a reference list. */
export function nameMap(items, key = "id", label = "name") {
  const map = new Map();
  (items || []).forEach((i) => map.set(String(i[key]), String(i[label])));
  return map;
}
