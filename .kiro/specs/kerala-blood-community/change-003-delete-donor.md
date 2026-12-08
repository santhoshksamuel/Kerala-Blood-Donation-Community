# Change 003 — Administrator permanently deletes a donor

**Status:** DONE. Approved by the project owner (option "c", after C.9); tasks E.1–E.5 complete; deployed to `dev` and checked by the owner.
**Requested by:** project owner ("admin unable to remove the user registered").
**Applies to:** backend, API, admin frontend. Deploy to `dev` only for now.

Change 002 (Kerala geography and KSACS centres) is on hold until a local-body list is available. It uses the "002" number when it resumes.

## 1. Decisions (from the project owner)

| # | Decision |
|---|---|
| D1 | The administrator can permanently delete a donor record. Suspend stays as it is. |
| D2 | Deletion needs a reason and a typed confirmation (`DELETE`). |
| D3 | After deletion the same mobile number can register again as a new donor. |

Rejected alternatives: (a) keep Suspend only; (b) an admin "Deactivate" that keeps the record.

## 2. Risks accepted with this change

- **Irreversible.** A deleted donor cannot be restored by the application. Point-in-time recovery could restore a whole table to a new table, but that is a manual recovery operation, not an undo.
- **Backups keep data for 35 days.** DynamoDB point-in-time recovery cannot erase single records. The deleted data leaves the recovery window after 35 days.
- **Audit history is kept.** Audit events are append-only (Req 19.4). Earlier events about the donor stay, and some contain changed field values (for example `{"blood_group": {"old": "O_POS", "new": "B_NEG"}}`). They never contain the mobile number, PIN or address text.
- **Legal.** Requirement 4.10 deferred hard deletion until the legal and privacy review (AD-013). The owner has approved it now; AD-013 can still change the rules before real donors use the site.
- **One administrator.** Only one admin account exists, so there is no second-person check. The typed confirmation and the audit entry are the controls.

## 3. Requirement changes

| Requirement | Change |
|---|---|
| Req 4.10 (no hard deletion until the policy is approved) | **Replaced:** an administrator can permanently delete a donor (Req 17.9). Donor self-deletion is still not offered; a donor can deactivate (Req 4.6). AD-013 may still change the rules. |
| Req 17 (new 17.9) | **Added:** permanent deletion by the administrator, with a reason, audited as `DONOR_DELETED`. |
| Req 19.4 (audit append-only) | **Unchanged.** Deletion does not remove or edit audit events. |

## 4. Design

### 4.1 Route

`DELETE /admin/donors/{id}` — admin token, role `super_admin`.

Body:

```json
{ "reason": "Test registration", "confirm": "DELETE" }
```

| Result | Status |
|---|---|
| Deleted | `200 {"donor_id": "<id>", "deleted": true}` |
| `confirm` is not exactly `DELETE`, or the reason is not 3–300 characters | `400` with field errors |
| The ID is the caller's own account, or the account is not a donor (role is not `donor`) | `403` |
| No donor with this ID (including one deleted already) | `404` |

API Gateway sends DELETE bodies to Lambda unchanged; the CORS configuration must allow the `DELETE` method.

### 4.2 What is deleted, in order

| Step | Items | Why this order |
|---|---|---|
| 1 | All willingness locations (`kbdc-<env>-donor-locations`, PK `donor_id`) | The donor leaves search at once |
| 2 | All donations (`kbdc-<env>-donations`, PK `donor_id`), in transactions of at most 90 deletes | History second |
| 3 | One transaction: the donor profile (`donors`), the account (`users`, condition `role = donor`), the mobile guard item (`users`, `MOBILE#<hash>`, condition `owner_user_id = <id>`), and the `DONOR_DELETED` audit event | Account, number and audit together, so the audit entry exists exactly when the account is gone |

If a step fails, the request returns an error and nothing later runs. Calling DELETE again continues: steps 1–2 delete whatever is left, and step 3 runs once. Step 1 and 2 deletes use no conditions, so a repeated call does not fail on items already removed.

Not touched: audit events (append-only), centres and reference data (not linked to donors), and rate-limit and lockout counters in `kbdc-<env>-security` (they expire on their own within their window).

### 4.3 Sessions

- **Refresh tokens:** `auth_service.refresh` already refuses when the account no longer exists, so the donor cannot get new access tokens.
- **Access tokens:** stop working at once. `utils.rbac` reads the account on every protected request and returns 401 when it no longer exists (confirmed in E.2). The frontend then clears the session.

### 4.4 Audit event

`DONOR_DELETED`, category `donor`, actor = the admin, target `DONOR#<donor_id>` (the same target as the donor's other admin events, so the audit view shows them together), details:

```json
{ "reason": "Test registration", "locations_deleted": 2, "donations_deleted": 1 }
```

No name, mobile number, PIN or address is written.

### 4.5 Frontend

A new card at the end of the admin donor page, "Delete donor permanently":

- Warning text: the record, PIN, areas and donation history are erased; this cannot be undone; the same number can register again.
- Reason (required, 3–300 characters) and a "Type DELETE to confirm" box. The button is disabled until the box matches exactly.
- A confirmation dialog (`ui.confirmDialog`, danger style).
- On success, go to the donor list with the message "The donor was deleted." On 404, show "This donor no longer exists."

### 4.6 Infrastructure

- New method `DELETE /admin/donors/{id}` on the admin function, behind the user authorizer.
- CORS allow-methods gains `DELETE`.
- The admin function's IAM role gains `dynamodb:DeleteItem` on `kbdc-<env>-users`, `kbdc-<env>-donors`, `kbdc-<env>-donor-locations` and `kbdc-<env>-donations`, if it does not have it yet.
- No new table, secret or alarm. The alarm count stays at 20.

## 5. Testing

Functional tests (no AWS):

- Deletes the profile, account, guard, locations and donations; writes one `DONOR_DELETED` event without personal data.
- The donor disappears from public search, PIN sign-in fails, and the same mobile number can register again.
- Refresh with the old refresh token fails; `GET /donors/me` with the old access token returns 404.
- Refused: wrong or missing `DELETE`, a short reason, a non-admin token, the admin's own account, an unknown ID, a second delete (404).
- Retry after a simulated failure between step 2 and step 3 completes the deletion.
- The API contract check includes the new route.

## 6. Tasks

E.1 spec (this document) · E.2 backend and route · E.3 frontend · E.4 tests · E.5 docs and the owner's dev redeploy.
