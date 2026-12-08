/*
 * Token storage and session helpers (design 10.2, Req 20.7).
 *
 * Tokens live in sessionStorage only, so they are cleared when the tab closes.
 * They are never written to localStorage or cookies. PINs and passwords are
 * never stored. Search needs no session since Change 001.
 *
 * Role values here are for display decisions only. The backend enforces access.
 */

const USER_KEY = "kbdc.user";
const EXPIRY_MARGIN_MS = 30 * 1000;

export const LOGIN_PAGE = "/pages/login.html";
export const ADMIN_LOGIN_PAGE = "/pages/admin/login.html";
export const STAFF_ROLES = Object.freeze(["admin", "super_admin"]);

function read(key) {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw);
    return value && typeof value === "object" ? value : null;
  } catch (_err) {
    // Corrupt or unavailable storage: treat as signed out.
    return null;
  }
}

function write(key, value) {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch (_err) {
    // Storage can be blocked (private mode, quota). The session then lasts
    // only for this page view, which is acceptable.
  }
}

function remove(key) {
  try {
    window.sessionStorage.removeItem(key);
  } catch (_err) {
    /* ignore */
  }
}

function expiresAt(seconds) {
  const s = Number(seconds);
  return Date.now() + (Number.isFinite(s) && s > 0 ? s : 0) * 1000;
}

// ---------- User session (login) ----------

/**
 * Store tokens from POST /auth/pin, POST /auth/admin, POST /donors
 * (registration) or POST /auth/refresh. Only the fields the frontend needs
 * are kept.
 */
export function saveUserTokens(response, { mobile = null } = {}) {
  if (!response || typeof response.access_token !== "string") return;
  const previous = read(USER_KEY) || {};
  write(USER_KEY, {
    // The donor's number (display only). Kept with the tokens in
    // sessionStorage and cleared with them.
    mobile: typeof mobile === "string" ? mobile : previous.mobile || null,
    access_token: response.access_token,
    refresh_token: typeof response.refresh_token === "string" ? response.refresh_token : previous.refresh_token || null,
    expires_at: expiresAt(response.expires_in),
    role: typeof response.role === "string" ? response.role : previous.role || "donor",
    has_donor_profile: typeof response.has_donor_profile === "boolean"
      ? response.has_donor_profile
      : Boolean(previous.has_donor_profile)
  });
}

export function getUser() {
  return read(USER_KEY);
}

export function isSignedIn() {
  const user = read(USER_KEY);
  return Boolean(user && (user.access_token || user.refresh_token));
}

/** Access token if present and not about to expire, otherwise null. */
export function getAccessToken() {
  const user = read(USER_KEY);
  if (!user || !user.access_token) return null;
  if (Number(user.expires_at) - EXPIRY_MARGIN_MS <= Date.now()) return null;
  return user.access_token;
}

export function getRefreshToken() {
  const user = read(USER_KEY);
  return user && user.refresh_token ? user.refresh_token : null;
}

/**
 * The signed-in user's ID (the access token's `sub` claim), for display
 * decisions only (for example hiding actions on one's own row). The token is
 * not verified here; the backend enforces every rule.
 */
export function getUserId() {
  const user = read(USER_KEY);
  const token = user && user.access_token;
  if (typeof token !== "string") return null;
  try {
    const part = token.split(".")[1];
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(part.length / 4) * 4, "="));
    const claims = JSON.parse(json);
    return typeof claims.sub === "string" ? claims.sub : null;
  } catch (_err) {
    return null;
  }
}

export function getMobile() {
  const user = read(USER_KEY);
  return user && typeof user.mobile === "string" ? user.mobile : null;
}

export function getRole() {
  const user = read(USER_KEY);
  return user && user.role ? user.role : null;
}

export function isStaff() {
  return STAFF_ROLES.includes(getRole());
}

export function isSuperAdmin() {
  return getRole() === "super_admin";
}

export function hasDonorProfile() {
  const user = read(USER_KEY);
  return Boolean(user && user.has_donor_profile);
}

export function setHasDonorProfile(value) {
  const user = read(USER_KEY);
  if (!user) return;
  user.has_donor_profile = Boolean(value);
  write(USER_KEY, user);
}

export function clearUser() {
  remove(USER_KEY);
}

// ---------- Navigation helpers ----------

/**
 * Return a same-site path from the ?next= parameter, or the fallback.
 * Only absolute paths on this site are accepted (blocks open redirects).
 */
export function safeNextPath(fallback) {
  const next = new URLSearchParams(window.location.search).get("next");
  if (next && /^\/(?![\/\\])[\w\-./?=&%]*$/.test(next)) return next;
  return fallback;
}

function onStaffPage() {
  const path = window.location.pathname;
  return path.startsWith("/pages/admin/") || path.startsWith("/pages/super/");
}

/**
 * Send the browser to the right sign-in page (admin pages: admin sign-in;
 * everything else: "Edit my details"), remembering where to come back to.
 */
export function redirectToLogin() {
  const here = window.location.pathname + window.location.search;
  const page = onStaffPage() ? ADMIN_LOGIN_PAGE : LOGIN_PAGE;
  window.location.assign(page + "?next=" + encodeURIComponent(here));
}

/** Page guard: redirect to login unless signed in. Returns true when allowed. */
export function requireUser() {
  if (isSignedIn()) return true;
  redirectToLogin();
  return false;
}

/**
 * Page guard for admin pages (Req 17). Display only: the backend still checks
 * the role on every call. Non-staff users are sent to the dashboard.
 */
export function requireStaff({ superAdmin = false } = {}) {
  if (!requireUser()) return false;
  const allowed = superAdmin ? isSuperAdmin() : isStaff();
  if (!allowed) {
    window.location.assign(superAdmin ? "/pages/admin/index.html" : "/pages/dashboard.html");
    return false;
  }
  return true;
}

/** Where to go after sign-in, based on role and profile (Req 3, task 14.4). */
export function homePathForUser() {
  if (isStaff()) return "/pages/admin/index.html";
  return hasDonorProfile() ? "/pages/dashboard.html" : "/pages/register.html";
}
