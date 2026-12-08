/*
 * fetch wrapper for the KBDC API (design 9, 10.2).
 *
 * - Sends and receives JSON.
 * - Adds the user bearer token for auth: "user" (search is public since Change 001).
 * - Turns the error envelope {"error": {code, message, fields}, "request_id"}
 *   into an ApiError.
 * - On a 401 with a user token, refreshes once (POST /auth/refresh) and retries.
 *
 * Use api.get / api.post / api.put with a literal path so the contract check
 * (task 15.2) can match calls against template routes.
 */

import * as session from "./session.js";

const DEFAULT_TIMEOUT_MS = 20000;

export class ApiError extends Error {
  constructor({ status = 0, code = "UNKNOWN_ERROR", message, fields = null, retryAfterSeconds = null, requestId = null } = {}) {
    super(message || "Something went wrong. Please try again.");
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields && typeof fields === "object" ? fields : null;
    this.retryAfterSeconds = Number.isFinite(retryAfterSeconds) ? retryAfterSeconds : null;
    this.requestId = requestId;
  }
}

const FALLBACK_MESSAGES = {
  0: "Could not reach the service. Check your connection and try again.",
  400: "Some details are not valid. Check the form and try again.",
  401: "Your session has ended. Sign in again to continue.",
  403: "You do not have permission to do this.",
  404: "The requested item was not found.",
  409: "This change conflicts with the current state. Reload and try again.",
  429: "Too many requests. Please wait and try again.",
  503: "This service is temporarily unavailable. Please try again later."
};

function baseUrl() {
  const cfg = window.KBDC_CONFIG;
  const url = cfg && typeof cfg.apiBaseUrl === "string" ? cfg.apiBaseUrl.trim() : "";
  if (!/^https:\/\/[^\s/]+/.test(url) || url.includes("REPLACE_WITH")) {
    throw new ApiError({
      status: 0,
      code: "CONFIG_MISSING",
      message: "The site is not configured yet. Please try again later."
    });
  }
  return url.replace(/\/+$/, "");
}

function buildUrl(path, query) {
  if (typeof path !== "string" || !path.startsWith("/")) {
    throw new ApiError({ code: "BAD_PATH", message: "Invalid request." });
  }
  const url = new URL(baseUrl() + path);
  if (query) {
    Object.entries(query).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== "") {
        url.searchParams.set(key, String(value));
      }
    });
  }
  return url.toString();
}

async function parseBody(response) {
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (_err) {
    return null;
  }
}

function toApiError(status, body) {
  const err = body && typeof body === "object" && body.error && typeof body.error === "object" ? body.error : {};
  return new ApiError({
    status,
    code: typeof err.code === "string" ? err.code : "HTTP_" + status,
    message: typeof err.message === "string" && err.message ? err.message : FALLBACK_MESSAGES[status] || FALLBACK_MESSAGES[0],
    fields: err.fields || null,
    retryAfterSeconds: Number(err.retry_after_seconds),
    requestId: body && typeof body.request_id === "string" ? body.request_id : null
  });
}

async function send(method, url, { body, token, timeoutMs }) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = "Bearer " + token;

  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs || DEFAULT_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "omit",
      cache: token ? "no-store" : "default",
      redirect: "error",
      signal: controller.signal
    });
  } catch (_err) {
    throw new ApiError({ status: 0, code: "NETWORK_ERROR", message: FALLBACK_MESSAGES[0] });
  } finally {
    window.clearTimeout(timer);
  }
  const data = await parseBody(response);
  if (!response.ok) throw toApiError(response.status, data);
  return data;
}

// One refresh at a time, shared by concurrent callers.
let refreshInFlight = null;

async function refreshTokens() {
  const refreshToken = session.getRefreshToken();
  if (!refreshToken) return false;
  if (!refreshInFlight) {
    refreshInFlight = send("POST", buildUrl("/auth/refresh"), { body: { refresh_token: refreshToken } })
      .then((data) => {
        session.saveUserTokens(data);
        return true;
      })
      .catch(() => {
        session.clearUser();
        return false;
      })
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
}

/**
 * Make an API request.
 * @param {string} method  GET | POST | PUT | DELETE
 * @param {string} path    path starting with "/", for example "/donors/me"
 * @param {object} [options]
 * @param {object} [options.body]   JSON body
 * @param {object} [options.query]  query parameters (empty values are skipped)
 * @param {"user"|"none"} [options.auth="none"]
 */
export async function request(method, path, { body, query, auth = "none", timeoutMs } = {}) {
  const url = buildUrl(path, query);

  if (auth === "user") {
    let token = session.getAccessToken();
    if (!token && (await refreshTokens())) token = session.getAccessToken();
    if (!token) {
      session.clearUser();
      throw new ApiError({ status: 401, code: "UNAUTHENTICATED", message: FALLBACK_MESSAGES[401] });
    }
    try {
      return await send(method, url, { body, token, timeoutMs });
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 401) throw err;
      // One automatic refresh and retry (design 10.2).
      if (await refreshTokens()) {
        const fresh = session.getAccessToken();
        if (fresh) return send(method, url, { body, token: fresh, timeoutMs });
      }
      session.clearUser();
      throw err;
    }
  }

  return send(method, url, { body, timeoutMs });
}

export const api = Object.freeze({
  get: (path, options) => request("GET", path, options),
  post: (path, body, options) => request("POST", path, { ...(options || {}), body }),
  put: (path, body, options) => request("PUT", path, { ...(options || {}), body }),
  // DELETE with a JSON body (Change 003: DELETE /admin/donors/{id} needs a reason and confirmation).
  delete: (path, body, options) => request("DELETE", path, { ...(options || {}), body })
});

/**
 * Sign out: revoke the refresh token on the server (best effort), then clear
 * local tokens and go to the home page.
 */
export async function logout() {
  const refreshToken = session.getRefreshToken();
  try {
    if (refreshToken) {
      await api.post("/auth/logout", { refresh_token: refreshToken }, { auth: "user" });
    }
  } catch (_err) {
    // Local sign-out still happens; the refresh token expires on its own.
  } finally {
    session.clearUser();
    window.location.assign("/index.html");
  }
}
