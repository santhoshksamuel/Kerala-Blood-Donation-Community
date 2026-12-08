/*
 * Admin landing page (task 14.10; Req 17, 20.1).
 * Staff only. Role-based links are for display; the backend enforces access.
 */

import * as session from "../session.js";
import * as ui from "../ui.js";

if (session.requireStaff()) {
  ui.initPage();
  ui.setText("role-line", session.isSuperAdmin()
    ? "You are signed in as a super administrator."
    : "You are signed in as an administrator.");
}
