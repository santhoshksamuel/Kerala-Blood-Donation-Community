/*
 * Client-side checks that mirror the server rules (design 5.7) for quick
 * feedback. The server stays authoritative; these never replace its checks.
 *
 * Each check returns an error message string, or null when the value is valid.
 */

const MOBILE_RE = /^(?:\+91|91|0)?([6-9]\d{9})$/;
// Latin letters (incl. accented), Malayalam block, ZWNJ/ZWJ, space . ' -
const NAME_RE = /^[A-Za-z\u00C0-\u024F\u0D00-\u0D7F\u200C\u200D .'\-]+$/;
const LETTER_RE = /[A-Za-z\u00C0-\u024F\u0D00-\u0D7F]/;
const PIN_RE = /^[1-9][0-9]{5}$/;
// Donor PIN (Change 001): 4 to 6 digits, mirrors backend/utils/pin.py.
const DONOR_PIN_RE = /^\d{4,6}$/;
const WEAK_PINS = new Set(["1234", "12345", "123456", "4321", "54321", "654321"]);
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;

export const REQUIRED_MESSAGE = "This field is required.";
export const STANDARD_RADII_KM = Object.freeze([20, 30, 50, 100]);

function str(value) {
  return typeof value === "string" ? value.trim() : "";
}

/** "+91XXXXXXXXXX" for a valid Indian mobile number, otherwise null. */
export function normaliseMobile(value) {
  const compact = str(value).replace(/[\s-]/g, "");
  const match = MOBILE_RE.exec(compact);
  return match ? "+91" + match[1] : null;
}

export function mobile(value) {
  if (!str(value)) return REQUIRED_MESSAGE;
  return normaliseMobile(value) ? null : "Enter a 10-digit Indian mobile number.";
}

export function fullName(value) {
  const v = str(value);
  if (!v) return REQUIRED_MESSAGE;
  if (v.length < 2 || v.length > 100) return "Enter between 2 and 100 characters.";
  if (!NAME_RE.test(v)) return "Use letters, spaces, full stops, apostrophes or hyphens only.";
  if (!LETTER_RE.test(v)) return "Enter a name.";
  return null;
}

export function address(value) {
  const v = str(value).replace(CONTROL_RE, "");
  if (!v) return REQUIRED_MESSAGE;
  if (v.length < 5 || v.length > 300) return "Enter between 5 and 300 characters.";
  return null;
}

export function pinCode(value) {
  const v = str(value);
  if (!v) return REQUIRED_MESSAGE;
  return PIN_RE.test(v) ? null : "Enter a 6-digit PIN code.";
}

/** A new donor PIN: 4-6 digits, not one repeated digit, not 1234 and the like. */
export function newPin(value) {
  const v = typeof value === "string" ? value : "";
  if (!v) return REQUIRED_MESSAGE;
  if (!DONOR_PIN_RE.test(v)) return "Enter a PIN of 4 to 6 digits.";
  if (new Set(v).size === 1 || WEAK_PINS.has(v)) return "This PIN is too easy to guess. Do not use repeated digits or 1234.";
  return null;
}

/** A PIN typed to sign in (only the format is checked; the server decides). */
export function pin(value) {
  const v = typeof value === "string" ? value : "";
  if (!v) return REQUIRED_MESSAGE;
  return DONOR_PIN_RE.test(v) ? null : "Enter your PIN of 4 to 6 digits.";
}

export function required(value) {
  if (typeof value === "boolean") return value ? null : REQUIRED_MESSAGE;
  return str(value) ? null : REQUIRED_MESSAGE;
}

/** Free-text reason (admin actions): 3 to 300 characters. */
export function reason(value) {
  const v = str(value);
  if (!v) return REQUIRED_MESSAGE;
  if (v.length < 3 || v.length > 300) return "Enter between 3 and 300 characters.";
  return null;
}

/** Today's date in India (IST, UTC+05:30) as YYYY-MM-DD. */
export function todayIst(now = new Date()) {
  const ist = new Date(now.getTime() + (5 * 60 + 30) * 60 * 1000);
  return ist.toISOString().slice(0, 10);
}

/** A real calendar date, not after today in IST. */
export function donationDate(value, now = new Date()) {
  const v = str(value);
  if (!v) return REQUIRED_MESSAGE;
  if (!DATE_RE.test(v)) return "Enter a date as YYYY-MM-DD.";
  const parsed = new Date(v + "T00:00:00Z");
  if (Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== v) return "Enter a valid date.";
  if (v > todayIst(now)) return "The donation date cannot be in the future.";
  return null;
}

/**
 * Radius in km: one of the standard values, or a whole number within the
 * custom range from platform settings (AD-010). Pass min/max when known.
 */
export function radiusKm(value, { min = null, max = null } = {}) {
  const n = Number(value);
  if (!Number.isInteger(n) || n <= 0) return "Choose a search radius.";
  if (STANDARD_RADII_KM.includes(n)) return null;
  if (min !== null && n < min) return `Enter at least ${min} km.`;
  if (max !== null && n > max) return `Enter at most ${max} km.`;
  return null;
}

/**
 * Run several checks. `rules` maps field name -> [checkFn, value].
 * Returns {field: message} for the failures (empty object when all pass).
 */
export function collect(rules) {
  const errors = {};
  Object.entries(rules).forEach(([field, [check, value]]) => {
    const message = check(value);
    if (message) errors[field] = message;
  });
  return errors;
}

export function hasErrors(errors) {
  return Boolean(errors) && Object.keys(errors).length > 0;
}
