# Change 001 — Remove WhatsApp OTP: public contacts, donor PIN, admin password

**Status:** APPROVED by the project owner. Spec updated (task C.1). The code changes are tasks C.2–C.9 in `tasks.md`.
**Requested by:** project owner.
**Applies to:** the whole codebase. Only `dev` will be deployed for now.

## 1. Decisions (from the project owner)

| # | Decision |
|---|---|
| D1 | No WhatsApp OTP anywhere. The OTP request and verify routes are removed. |
| D2 | Anyone visiting the site can search and see the phone numbers of donors who consented to listing and contact. There is no seeker verification and no reveal limit. |
| D3 | A donor registers without verification by entering their mobile number and choosing a 4–6 digit PIN. Changing that record later needs the mobile number and the PIN. |
| D4 | Admin pages use a username and password. There is one admin account (username `admin`). The owner sets the password at deploy time. |
| D5 | Deploy to `dev` only for now. |

## 2. Risks accepted with this change

- **Public phone numbers.** Anyone, including scripts, can collect the numbers of listed donors. WAF and API rate limits slow this down, but don't stop it.
- **Unverified numbers.** Nothing proves that the person registering owns the mobile number. Someone could register a stranger's number. An admin can suspend such a record.
- **Guessable PINs.** A 4-digit PIN has 10,000 combinations. Lockout (section 4.2) limits guessing.
- **No PIN recovery without OTP.** A donor who forgets their PIN must ask an admin to set a new one. The admin has to check the person's identity outside the system.
- **Weak admin password.** The initial dev admin password is weak. It's acceptable only for dev with test data, and must be changed before any real use.
- **Legal.** Public personal data needs a reviewed privacy notice (AD-013, DPDP Act 2023) before real donors are invited.

## 3. Requirement changes

| Requirement | Change |
|---|---|
| Req 2.3 (mobile number from the verified account) | **Replaced:** the mobile number is entered on the registration form. It is still unique, with one profile per number. |
| Req 2 (new 2.10) | **Added:** registration requires a 4–6 digit PIN. Only a salted hash of the PIN is stored. |
| Req 3 (WhatsApp OTP login for donors and admins) | **Replaced:** a donor opens their record with mobile number + PIN. Admins sign in with username + password. |
| Req 8.1, 8.9, 8.10 (contacts only after seeker verification; reveal limits) | **Replaced:** contacts are public for donors who have both listing and contact consent. There are no reveal limits. Every search that shows contacts is still audited. |
| Req 10, Req 11 (WhatsApp delivery, seeker OTP) | **Withdrawn.** |
| Req 7 (consent) | **Changed:** the consent text must say that the phone number will be shown publicly. |
| Req 18 (super admin manages admins by mobile number) | **Replaced:** one admin account with full rights. The staff management page is removed. |
| Req 17 (new 17.x) | **Added:** an admin can set a new PIN for a donor. This is audited as `DONOR_PIN_RESET`. |

All other requirements stay as approved: cooldown, consent withdrawal, centres, audit, area search and security headers.

## 4. Design changes

### 4.1 API routes

| Route | Change |
|---|---|
| `POST /auth/otp`, `POST /auth/otp/verify` | Removed |
| `POST /search/otp`, `POST /search/otp/verify`, `POST /search/session/end` | Removed, together with the seeker OTP function and the seeker authorizer |
| `POST /donors` | Becomes public. The body adds `mobile` and `pin`. Returns the profile and a donor session (access and refresh tokens) |
| `POST /auth/pin` (new) | Public. Body `{mobile, pin}`. Returns a donor session. This is the "Edit my details" step |
| `POST /auth/admin` (new) | Public. Body `{username, password}`. Returns an admin session with role `super_admin` |
| `POST /donors/search` | Becomes public (no authorizer). No reveal limits. Paging state moves from the seeker session to a signed page token |
| `/donors/me/*`, `/admin/*`, `/auth/refresh`, `/auth/logout` | Unchanged. They still use the existing JWTs, the user authorizer and role checks |
| `GET/POST/PUT /admin/users` | Removed |
| `PUT /admin/donors/{id}/pin` (new) | Admin sets a new PIN for a donor |

Opening a record with the PIN creates a short session, using the existing 15-minute donor token, so all the existing donor pages keep working. To the user this is "enter mobile and PIN to edit". There is no separate login account.

### 4.2 PIN and password storage, lockout

- **PIN hash:** PBKDF2-HMAC-SHA256 with 210,000 iterations, a random salt per donor, and the existing mobile pepper. It's stored on the account item in the users table and never logged or returned.
- **PIN lockout:** 5 wrong PINs for one number within 15 minutes lock that number for 15 minutes. There's also a per-IP limit of 30 attempts per hour. Both reuse the existing `rate_limiter`.
- **Admin password:** a new Secrets Manager secret, `kbdc/<env>/admin-credentials`, holds `{username, salt, hash, iterations}`. The secret contains no plain password.
- **Admin lockout:** 5 wrong passwords within 15 minutes lock admin login for 15 minutes. There's also a per-IP limit.
- **Admin account:** a users-table item with role `super_admin`, created by an updated bootstrap script. Token version, logout and suspension work as before.
- **Audit:** `PIN_LOGIN_FAILED`, `ADMIN_LOGIN_FAILED`, `ADMIN_LOGIN_SUCCEEDED` and `DONOR_PIN_RESET` are new events. Mobile numbers stay hashed in the audit log.

### 4.3 Abuse limits that remain

- WAF per-IP rate rules. The OTP-path rule moves to `/auth/pin`, `/auth/admin` and `POST /donors`.
- API Gateway method throttling.
- Application rate limits on PIN, admin login and registration (per IP).

### 4.4 Frontend

| Page | Change |
|---|---|
| Login | Becomes **Edit my details**: mobile + PIN |
| Register | Public. Adds mobile, PIN and confirm-PIN fields. The consent text says the number will be public |
| Search | No WhatsApp step. Results show straight away |
| Admin | New admin sign-in page (username + password). The administrators page is removed; the settings page stays |
| Home and information pages | Wording about WhatsApp verification is removed |

### 4.5 Infrastructure and scripts

- The template drops the seeker OTP function, the seeker authorizer, the OTP routes, the `test-otp` and `whatsapp-provider` secrets and the `OtpProviderMode` parameter. It adds the `admin-credentials` secret, updates the routes and moves the WAF rule.
- `scripts/set_admin_password.py` (new): asks for the password without echoing it, stores the hash in the secret, and creates the admin account.
- `scripts/deploy.ps1`: replaces the `testotp` and `bootstrap` steps with `adminpw`.
- `seed_data.py`: test donors get a known dev-only PIN so they can be edited.
- `docs/DEPLOYMENT.md`: updated to match.

## 5. Tasks

| Task | Content |
|---|---|
| C.1 | Update `requirements.md`, `design.md` and `tasks.md` with sections 3–4 |
| C.2 | Backend: PIN hashing, public registration, `POST /auth/pin`, lockout |
| C.3 | Backend: public search with signed page tokens; remove the seeker session code |
| C.4 | Backend: admin password login, the secret and the admin account; PIN reset route; remove staff management |
| C.5 | Template: routes, functions, secrets, parameters, WAF |
| C.6 | Frontend: register, edit-my-details, search, admin sign-in, navigation and wording |
| C.7 | Tests: replace the OTP helpers and rewrite the affected tests (16.2, 16.4 and parts of 16.3 and 16.5); run the full suite |
| C.8 | Scripts and docs: `set_admin_password.py`, `deploy.ps1`, seed PINs, `DEPLOYMENT.md` |
| C.9 | Redeploy `dev` (you run `deploy.ps1`); check by hand |

I'll do them one at a time, as before, reporting after each.

## 6. Open points (defaults used unless you say otherwise)

- **Prod:** the same code would apply to prod. Prod stays undeployed, and this change should be reviewed again before prod.
- **Existing dev data:** the account made for 9876543210 and the forced super admin for your number become unused. Seeded donors get the dev PIN.
- **The OTP code:** it is deleted, not kept switched off. If WhatsApp is needed later, it would be added back from git history.
