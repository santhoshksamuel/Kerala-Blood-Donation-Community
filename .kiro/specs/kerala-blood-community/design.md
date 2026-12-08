# Design Document — Kerala Blood Donation Community Website (Phase 1)

> **Change 001 (approved):** WhatsApp OTP removed; public contacts; donor PIN; admin username and password. See **§14**, which overrides earlier sections where they conflict.

**Status:** Stage 2 approved by the project owner. OD-18 to OD-25 resolved.
**Inputs:** `requirements.md` (Stage 1 approved; conflicts C-01 to C-05 resolved), BRD-001 v1.0.
**Region:** All AWS resources in `ap-south-1` (Asia Pacific, Mumbai), confirmed by the project owner. No resource is created in any other region, including `us-east-1`. As a result, the design has no CloudFront-scoped WAF and no ACM certificate, since both would have to be created in `us-east-1`. CloudFront is a global AWS service. Its distribution is defined and managed in the `ap-south-1` stack, and its origin bucket is in `ap-south-1`, but it serves content from AWS edge locations.

Items marked **[Proposed]** are design choices that need your confirmation. Items marked **[Pending AD-xxx/OD-xx]** depend on an open business decision. They are built as configuration, so the decision can be applied without code changes.

---

## 1. Overview

The system is a static website served by CloudFront from a private S3 bucket. The browser calls an API Gateway REST API. Python Lambda functions handle business logic and store data in DynamoDB. Every API checks authentication and roles in the backend. Donors and administrators log in with a WhatsApp OTP, and Lambda issues JWTs. Seekers verify their mobile number with a separate WhatsApp OTP and receive a short-lived seeker session token. Contact details are only returned when a seeker presents that token.

### 1.1 Key design decisions

| ID | Decision | Reason |
|---|---|---|
| DD-01 | Backend-managed WhatsApp OTP login; Lambda issues HS256 JWTs (C-02). | WhatsApp is not a built-in Cognito channel. No extra service is needed. HS256 is available in the Python standard library (`hmac`, `hashlib`), so the JWT code has no third-party dependency. |
| DD-02 | Several purpose-specific DynamoDB tables instead of a single table. | Each table maps to one module, IAM can be scoped per table, and the design stays readable for maintainers. |
| DD-03 | Donor radius search uses geohash cells (precision 3 and 4) on willingness-location index items, then an exact haversine check in Lambda. | DynamoDB has no radius query (C-01). |
| DD-04 | Centre radius search loads all verified centres in one partition and filters with haversine in Lambda. | Kerala has hundreds of centres, not millions. A single query is simpler than a geohash index. Limitation in §5.6. |
| DD-05 | No VPC (C-03). Lambda reaches DynamoDB, Secrets Manager and KMS over AWS endpoints with IAM authorisation, and reaches the WhatsApp provider over HTTPS. | DynamoDB has no network endpoint to isolate. |
| DD-06 | Default `*.cloudfront.net` domain (C-04). | No Route 53 or ACM needed. |
| DD-07 | AWS WAF is attached to the API Gateway stage only, not to CloudFront. | WAF web ACLs for CloudFront must be created in `us-east-1`, which the single-region rule forbids. The static site holds no data; the API is where abuse matters. |
| DD-08 | No third-party Python packages. `boto3` comes from the Lambda runtime. | Fewer dependencies to patch and audit. |
| DD-09 | One SAM template with environment parameters (`dev`, `prod`). | Simple to review and deploy. |

### 1.2 Runtime versions

- Lambda runtime: `python3.13`, architecture `arm64` **[Proposed]**. Task 1 will confirm this is still a supported runtime at implementation time and use the newest supported Python 3.x if it differs.
- Browser support: current versions of Chrome, Edge, Firefox and Safari (desktop and mobile) **[Proposed]**.

---

## 2. Architecture

### 2.1 Component diagram

```mermaid
flowchart LR
  subgraph Browser
    UI[HTML / CSS / Vanilla JS]
  end

  subgraph AWS["AWS ap-south-1"]
    CF[CloudFront<br/>default domain, HTTPS,<br/>security headers]
    S3[(S3 bucket<br/>private, SSE-KMS)]
    WAF[AWS WAF<br/>regional web ACL]
    APIGW[API Gateway REST<br/>regional, throttling,<br/>request validation]
    AUTHZ[Lambda authorizers<br/>user JWT / seeker JWT]

    subgraph Lambdas[Python Lambda functions]
      FAUTH[auth]
      FDON[donor]
      FOTP[seeker-otp]
      FSRCH[search]
      FCEN[centres]
      FREF[reference]
      FADM[admin]
      FSUP[super-admin]
    end

    DDB[(DynamoDB tables<br/>KMS CMK, PITR)]
    SM[Secrets Manager]
    KMS[KMS CMK]
    CW[CloudWatch<br/>logs, metrics, alarms]
  end

  WA[WhatsApp Business Platform<br/>or approved BSP<br/>Pending AD-004]

  UI -->|HTTPS| CF --> S3
  UI -->|HTTPS + JWT| WAF --> APIGW
  APIGW --> AUTHZ
  APIGW --> Lambdas
  Lambdas --> DDB
  Lambdas --> SM
  AUTHZ --> SM
  SM --- KMS
  DDB --- KMS
  Lambdas --> CW
  FAUTH -->|HTTPS| WA
  FOTP -->|HTTPS| WA
```

### 2.2 Request paths

1. **Static content:** Browser → CloudFront (HTTPS only, HTTP redirected) → S3 through Origin Access Control. The bucket blocks all public access.
2. **API:** Browser → API Gateway (regional endpoint with WAF) → Lambda authorizer (protected routes) → handler Lambda → DynamoDB / Secrets Manager.
3. **OTP delivery:** auth or seeker-otp Lambda → WhatsApp provider adapter → provider HTTPS API.

The browser calls API Gateway directly on its `execute-api` domain, as the architecture requires. CORS allows only the CloudFront origin.

### 2.3 Environments

| Parameter | dev | prod |
|---|---|---|
| `EnvName` | `dev` | `prod` |
| OTP provider mode | `test` or `disabled` | `whatsapp` (after AD-004); otherwise `disabled` |
| DynamoDB deletion protection | off | on |
| Log retention | 14 days | 90 days **[Proposed; Pending AD-013]** |
| API throttling | low | per §8.6 |

Resource names follow `kbdc-<env>-<name>`.

---

## 3. Project Layout

The layout follows the structure you supplied.

```
.kiro/specs/kerala-blood-community/   requirements.md, design.md, tasks.md
frontend/
  index.html
  pages/            register.html, login.html, dashboard.html, profile.html,
                    search.html, centres.html, privacy.html, how-it-works.html,
                    donor-guidance.html, contact.html,
                    admin/ (index, donors, donor, centres, reference, audit),
                    super/ (admins, settings)
  css/              base.css, layout.css, components.css, forms.css
  js/               config.js, api.js, session.js, validation.js, geography.js,
                    ui.js, pages/<page>.js
  assets/           logo and icons
backend/
  functions/        handlers (one module per Lambda)
  services/         business logic per module
  repositories/     DynamoDB access per table
  utils/            shared helpers (validation, jwt, crypto, dates, geo, http, logging, rbac, config)
  requirements.txt  empty except comment (no third-party runtime dependencies)
infrastructure/
  template.yaml     SAM template
  parameters/       dev.json, prod.json
  policies/         deployer IAM policy document (for Stage 6)
scripts/
  seed_data.py               development reference + test data
  bootstrap_super_admin.py   first super administrator (operator-run)
tests/
  functional/   integration/
docs/
  DEPLOYMENT.md (Stage 6)
```

---

## 4. Backend Design

### 4.1 Lambda functions

Each function has its own IAM role (§8.5). All functions share the `backend/` code package. Least privilege comes from IAM, so a function that imports a repository it has no permission for cannot use it.

| Function | Handler module | Routes | Auth |
|---|---|---|---|
| `user-authorizer` | `functions/authorizer.py:user_handler` | — | Validates user access JWTs |
| `seeker-authorizer` | `functions/authorizer.py:seeker_handler` | — | Validates seeker session JWTs |
| `auth` | `functions/auth_handler.py` | `/auth/*` | Public (OTP) / user |
| `donor` | `functions/donor_handler.py` | `/donors`, `/donors/me*` | User (donor) |
| `seeker-otp` | `functions/seeker_otp_handler.py` | `/search/otp`, `/search/otp/verify` | Public, rate-limited |
| `search` | `functions/search_handler.py` | `/donors/search` | Seeker session |
| `centres` | `functions/centre_handler.py` | `GET /centres` | Public |
| `reference` | `functions/reference_handler.py` | `GET /reference/*` | Public |
| `admin` | `functions/admin_handler.py` | `/admin/donors*`, `/admin/centres*`, `/admin/reference*`, `/admin/audit` | User (admin, super_admin) |
| `super-admin` | `functions/super_admin_handler.py` | `/admin/users*`, `/admin/settings` | User (super_admin) |

Memory 256 MB and timeout 10 s per function **[Proposed]**. The search function gets 512 MB, because it filters candidates in memory.

### 4.2 Module structure

```mermaid
flowchart TB
  H[functions/*_handler.py<br/>parse event, route, call service, format response]
  S[services/*<br/>business rules, RBAC checks, audit calls]
  R[repositories/*<br/>DynamoDB reads/writes, key building]
  U[utils/*<br/>validation, jwt, crypto, dates, geo, http, logging, rbac, config]
  H --> S --> R
  H --> U
  S --> U
  R --> U
```

| Module | Files | Responsibility |
|---|---|---|
| Authentication and authorisation | `services/auth_service.py`, `utils/jwt.py`, `utils/rbac.py`, `functions/authorizer.py` | OTP login, token issue/refresh/logout, JWT validation, role checks |
| OTP | `services/otp_service.py`, `services/whatsapp/` | OTP generation, hashing, verification, throttling; provider adapters |
| Donor management | `services/donor_service.py` | Profile create/read/update, availability, deactivation, consent |
| Willingness locations | `services/willingness_service.py` | Validation, atomic replace, index items |
| Seeker verification | `services/seeker_service.py` | Seeker OTP flow, seeker session issue, reveal limits |
| Donor search | `services/search_service.py` | Area and radius search, searchability filter, result shaping |
| Donation management | `services/donation_service.py` | Donation record/correct, suppression calculation |
| Blood centres | `services/centre_service.py` | Directory queries, centre CRUD, verification |
| Geography reference | `services/reference_service.py` | Reference reads and admin maintenance, hierarchy validation |
| Administration | `services/admin_service.py` | Donor moderation, coordinates, admin donor views |
| Super administration | `services/super_admin_service.py`, `services/settings_service.py` | Admin role management, platform settings |
| Audit | `services/audit_service.py` | Append-only audit writes and admin queries |
| Shared utilities | `utils/validation.py`, `utils/crypto.py`, `utils/dates.py`, `utils/geo.py`, `utils/http.py`, `utils/logging.py`, `utils/config.py`, `utils/errors.py` | See §4.3 |

### 4.3 Shared utilities

| Utility | Contents |
|---|---|
| `validation.py` | Schema-style validators: required, type, length, regex, enum, unknown-field rejection; Indian mobile → E.164; PIN `^[1-9][0-9]{5}$`; ISO dates; lat/lng ranges. Returns a field → message map. |
| `crypto.py` | `secrets`-based OTP generation; HMAC-SHA256 helpers; constant-time compare (`hmac.compare_digest`); opaque token generation (`secrets.token_urlsafe(32)`). |
| `jwt.py` | HS256 encode/decode with `kid` header; checks `alg`, signature, `iss`, `aud`, `exp`, `nbf`, `iat`, `typ`; clock skew 30 s. |
| `dates.py` | IST helpers: `today_ist()`, `add_calendar_months(date, n)` using `calendar.monthrange` (clamps to month end). Uses `zoneinfo("Asia/Kolkata")`, falling back to a fixed +05:30 offset if tzdata is missing (IST has no daylight saving). |
| `geo.py` | Geohash encode, cell coverage for a circle, haversine distance (km), distance rounding for display. |
| `http.py` | Response builder with JSON body, CORS headers, error envelope, request ID. |
| `logging.py` | JSON structured logger; masks mobile numbers (`+91******1234`); a deny-list removes `otp`, `token`, `authorization`, `address`, `lat`, `lng` keys. |
| `rbac.py` | `require_role(ctx, *roles)` and a decorator that also reloads the user record and checks status and token version (§7.3). |
| `config.py` | Environment variables, cached secrets (5-minute in-memory cache), cached platform settings (60 s). |
| `errors.py` | `AppError` subclasses mapped to HTTP status and error code. |

### 4.4 Error handling

All errors use one envelope:

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "Some fields are invalid.", "fields": { "pin_code": "Enter a 6-digit PIN code." } }, "request_id": "..." }
```

| Code | HTTP | Use |
|---|---|---|
| `VALIDATION_ERROR` | 400 | Field validation failed; `fields` present |
| `UNAUTHENTICATED` | 401 | Missing, invalid or expired token |
| `FORBIDDEN` | 403 | Role not permitted |
| `NOT_FOUND` | 404 | Resource not found, or not visible to the caller |
| `CONFLICT` | 409 | Duplicate profile, last super admin, concurrent update |
| `RATE_LIMITED` | 429 | OTP or reveal limits; includes `retry_after_seconds` |
| `OTP_INVALID` | 400 | Wrong, expired, used or locked OTP. The message is the same for all four cases. |
| `SERVICE_UNAVAILABLE` | 503 | WhatsApp provider not configured or failing |
| `INTERNAL_ERROR` | 500 | Unexpected error; no stack trace returned |

Handlers catch `AppError` and return its envelope. Any other exception is logged with the request ID, without the request body, and returned as `INTERNAL_ERROR`.

---

## 5. Data Design (DynamoDB)

### 5.1 Common settings

- Billing mode: on-demand (`PAY_PER_REQUEST`).
- Encryption: customer-managed KMS key `kbdc-<env>-data` with automatic rotation.
- Point-in-time recovery: enabled on all tables (NFR-010).
- Deletion protection: enabled in `prod`.
- TTL attribute `ttl` (epoch seconds) on tables that hold short-lived records.
- Timestamps are stored as ISO-8601 UTC strings. Business dates (donation date, suppression end) are stored as ISO dates (`YYYY-MM-DD`) in IST.
- Mobile numbers are never used as plaintext keys. Keys use `mobile_hash = HMAC-SHA256(mobile_pepper, E.164 number)`, hex-encoded.

### 5.2 Entity relationships

```mermaid
erDiagram
  USER ||--o| DONOR : "has profile"
  DONOR ||--|{ DONOR_LOCATION : "willing in"
  DONOR ||--o{ DONATION : "records"
  DISTRICT ||--|{ TALUK : contains
  DISTRICT ||--|{ LOCAL_BODY : contains
  LOCAL_BODY ||--o{ TOWN : contains
  CENTRE }o--|| LOCAL_BODY : "located in"
  SEEKER_SESSION }o--|| OTP_CHALLENGE : "issued from"
  AUDIT_EVENT }o--o| USER : "actor"
```

`donor_id` equals `user_id`, because each account has at most one donor profile (BRD §8.3).

### 5.3 Tables

#### T1 `kbdc-<env>-users` — accounts and roles

| Attribute | Type | Notes |
|---|---|---|
| `user_id` (PK) | S | UUID v4 |
| `mobile` | S | E.164. Encrypted at rest by the table key. |
| `mobile_hash` | S | GSI key |
| `role` | S | `donor` \| `admin` \| `super_admin` |
| `staff_role` | S | Set only for `admin`/`super_admin` (sparse GSI) |
| `account_status` | S | `active` \| `suspended` \| `deactivated` |
| `token_version` | N | Incremented on logout, suspension and role change; JWTs carry it as `tv` |
| `created_at`, `updated_at` | S | |

| GSI | PK | SK | Projection | Access pattern |
|---|---|---|---|---|
| `by-mobile` | `mobile_hash` | — | KEYS_ONLY | Find account at login; prevent duplicate accounts |
| `by-staff-role` | `staff_role` | `user_id` | ALL | Super admin lists administrators |

Unique mobile numbers are enforced with a guard item in the same table, `user_id = "MOBILE#<mobile_hash>"`, written in the same transaction as the account. A GSI cannot enforce uniqueness.

#### T2 `kbdc-<env>-donors` — donor profiles

| Attribute | Type | Notes |
|---|---|---|
| `donor_id` (PK) | S | = `user_id` |
| `mobile` | S | E.164; copied from the verified account when the profile is created, never from a request body; cannot be changed by updates. The `search` function reads it from here, so it needs no access to T1. Not projected into `by-district` (user decision, task 8.1) |
| `full_name` | S | 2–100 chars |
| `address` | S | 5–300 chars; never returned to seekers |
| `pin_code` | S | 6 digits |
| `district_id`, `taluk_id`, `local_body_id` | S | Reference IDs |
| `blood_group` | S | Reference code, e.g. `O_POS` |
| `questionnaire` | M | `{version, answers: {question_id: value}}` |
| `listing_consent`, `contact_consent` | M | `{granted: bool, at: ts, notice_version: s}` |
| `availability` | S | `available` \| `unavailable` |
| `residence_coords` | M | `{lat, lng, verified: bool, source, verified_by, verified_at}`; admin-set only |
| `suppression_until` | S | Latest suppression end date (IST date) or absent |
| `admin_district_key` | S | `<district_id>` (GSI) |
| `admin_name_key` | S | `<lower(full_name)>#<donor_id>` (GSI sort) |
| `version` | N | Optimistic locking for concurrent updates |
| `created_at`, `updated_at` | S | |

| GSI | PK | SK | Projection | Access pattern |
|---|---|---|---|---|
| `by-district` | `admin_district_key` | `admin_name_key` | INCLUDE (name, blood_group, availability, status fields) | Admin donor list by district, sorted by name |

Admins look up a donor by mobile through `users.by-mobile`.

#### T3 `kbdc-<env>-donor-locations` — willingness locations and search index

One item per willingness location. This table is the donor search index.

| Attribute | Type | Notes |
|---|---|---|
| `donor_id` (PK) | S | |
| `location_key` (SK) | S | `WILL#<district_id>#<taluk_id>#<local_body_id>#<town_id or "-">` |
| `kind` | S | `WILL` (residence-based items `RES` only if AD-002 approves residence matching) |
| `bg_district` | S | `<blood_group>#<district_id>` (GSI PK) |
| `area_sort` | S | `<taluk_id>#<local_body_id>#<town_id or "-">#<donor_id>` (GSI SK) |
| `area_label` | S | Display text, e.g. "Kakkanad, Thrikkakara, Ernakulam" |
| `lat`, `lng` | N | Only when verified coordinates exist for this item **[Pending AD-001/OD-10]** |
| `geo3_key` | S | `<blood_group>#<geohash precision 3>` (sparse) |
| `geo4_key` | S | `<blood_group>#<geohash precision 4>` (sparse) |

| GSI | PK | SK | Projection | Access pattern |
|---|---|---|---|---|
| `by-area` | `bg_district` | `area_sort` | INCLUDE (`area_label`, `lat`, `lng`) | Area search: `begins_with(area_sort, "<taluk>#<lb>#")` covers district, taluk, local body and town levels with one index |
| `by-geo3` | `geo3_key` | `donor_id` | INCLUDE (`lat`, `lng`, `area_label`) | Radius search > 50 km |
| `by-geo4` | `geo4_key` | `donor_id` | INCLUDE (`lat`, `lng`, `area_label`) | Radius search ≤ 50 km |

Index items hold no name, phone, address or consent data. The search service reads those from T2 after filtering (§6.4).

**Writes:** Replacing willingness locations, or changing blood group, runs one `TransactWriteItems` call. It deletes the old items, puts the new ones and updates the donor `version`. The willingness limit (OD-06, proposed default 5) keeps this well under the 100-item transaction limit. Search therefore never sees a partial set (Req 6.6).

#### T4 `kbdc-<env>-donations`

| Attribute | Type | Notes |
|---|---|---|
| `donor_id` (PK) | S | |
| `donation_sk` (SK) | S | `<donation_date>#<donation_id>` (newest-first query with `ScanIndexForward=false`) |
| `donation_id` | S | UUID |
| `donation_date` | S | IST date |
| `source` | S | `donor` \| `admin` |
| `recorded_by` | S | user_id |
| `suppression_until` | S | `add_calendar_months(donation_date, 3)` |
| `status` | S | `recorded` \| `corrected` \| `voided` |
| `created_at`, `updated_at`, `updated_by` | S | |

Creating or correcting a donation runs one transaction. It writes the donation and sets `donors.suppression_until` to the latest end date across the donor's non-voided donations.

#### T5 `kbdc-<env>-security` — OTPs, sessions, refresh tokens, rate limits

One table, with an item type encoded in the key. All items have `ttl`.

| Item | PK (`pk`) | Key attributes | TTL |
|---|---|---|---|
| OTP challenge | `OTP#<purpose>#<mobile_hash>` | `challenge_id`, `otp_hash`, `issued_at`, `expires_at`, `attempts`, `max_attempts`, `status` (`pending`/`used`/`locked`), `provider_ref`, `last_sent_at` | `expires_at` + 24 h |
| Seeker session | `SEEKER#<session_id>` | `mobile_hash`, `challenge_id`, `expires_at`, `revealed_donor_ids` (string set), `revoked` | `expires_at` + 24 h |
| Refresh token | `REFRESH#<sha256(token)>` | `user_id`, `token_version`, `expires_at`, `role` | `expires_at` |
| Rate-limit counter | `RL#<scope>#<subject>#<window_start>` | `count` | window end + 1 h |

Purposes are `login` and `seeker`. Because the PK is per mobile and purpose, issuing a new OTP overwrites the previous challenge. That invalidates any earlier unused OTP (Req 11.8).

TTL deletion can lag by up to about 48 hours. The code therefore always checks `expires_at` and never relies on TTL to enforce expiry.

#### T6 `kbdc-<env>-centres`

| Attribute | Type | Notes |
|---|---|---|
| `centre_id` (PK) | S | UUID |
| `name`, `address`, `pin_code`, `phone` | S | Phone in E.164 (+91 with 10 digits, mobile or landline with STD code) |
| `district_id`, `taluk_id`, `local_body_id` | S | |
| `coords` | M | `{lat, lng, verified, source, verified_by, verified_at}` optional |
| `directions_url` | S | HTTPS URL on an allowed map domain |
| `authorisation_status` | S | `pending` \| `verified` \| `rejected` \| `revoked` |
| `evidence_reference` | S | Free text **[Pending AD-009]** |
| `verified_by`, `verified_at` | S | |
| `status_area_key` | S | `<authorisation_status>` (GSI PK) |
| `area_sort` | S | `<district_id>#<taluk_id>#<local_body_id>#<centre_id>` (GSI SK) |
| `created_at`, `updated_at`, `version` | S/N | |

| GSI | PK | SK | Projection | Access pattern |
|---|---|---|---|---|
| `by-status-area` | `status_area_key` | `area_sort` | ALL | Public directory: `status = verified` with optional `begins_with` on district/taluk/local body. Radius: query all `verified` and filter in Lambda. Admin: list by any status. |

#### T7 `kbdc-<env>-reference` — geography, blood groups, questionnaire, settings

| Item | PK | SK | Attributes |
|---|---|---|---|
| District | `DISTRICT` | `<district_id>` | `name_en`, `name_ml` (optional), `active`, `sort` |
| Taluk | `TALUK#<district_id>` | `<taluk_id>` | `name_en`, `active` |
| Local body | `LB#<district_id>` | `<local_body_id>` | `name_en`, `type` (`municipality`/`corporation`/`grama_panchayat`), `taluk_ids` (list), `active` |
| Town/area | `TOWN#<local_body_id>` | `<town_id>` | `name_en`, `active`, optional `ref_point` `{lat, lng, verified}` **[Pending OD-09]** |
| PIN mapping | `PIN#<pin_code>` | `<district_id>` | optional **[Pending AD-003]** |
| Blood group | `BLOOD_GROUP` | `<code>` | `label` (e.g. `O+`), `active`, `sort` |
| Questionnaire | `QUESTIONNAIRE` | `v<version>` | `questions` list, `active` **[Pending AD-008]** |
| Platform settings | `SETTINGS` | `platform` | See §7.8 |

Local bodies are keyed by district and carry the taluk IDs they relate to. In Kerala, local bodies do not always fall inside a single taluk, so a strict taluk → local body key would be wrong. The BRD says only that local bodies are "related to the relevant administrative areas". The exact hierarchy depends on the reference source (AD-003). Taluk filtering is done in Lambda on `taluk_ids`.

Reads use `Query(PK)`. Lambda caches reference data in memory for 5 minutes per container. Reference data is not deleted while donors or centres use it; it is deactivated instead (A-12).

#### T8 `kbdc-<env>-audit` — append-only audit events

| Attribute | Type | Notes |
|---|---|---|
| `target` (PK) | S | `<target_type>#<target_id>`, e.g. `DONOR#<id>`, `CENTRE#<id>`, `USER#<id>`, `SETTINGS#platform`, `SEEKER#<session_id>` |
| `event_sk` (SK) | S | `<timestamp>#<audit_id>` |
| `audit_id` | S | UUID |
| `actor_id`, `actor_role` | S | user_id or seeker session ID; role or `seeker`/`system` |
| `action` | S | e.g. `CONTACT_DISCLOSED`, `DONATION_RECORDED`, `CONSENT_CHANGED`, `CENTRE_VERIFIED`, `ADMIN_GRANTED`, `ACCESS_DENIED` |
| `category` | S | `donor` \| `donation` \| `centre` \| `reference` \| `contact` \| `admin_mgmt` \| `settings` \| `security` |
| `outcome` | S | `success` \| `denied` \| `failed` |
| `details` | M | Changed field names and non-sensitive values (for example blood group old/new). No phone, address, coordinates, OTP or tokens. Contact disclosures list donor IDs only. |
| `request_id` | S | |
| `day` | S | `YYYY-MM-DD` (IST) |
| `source_ip` | S | Stored only if AD-013 approves it; off by default |

| GSI | PK | SK | Access pattern |
|---|---|---|---|
| `by-day` | `day` | `event_sk` | Admin audit view by date, filtered by category |
| `by-actor` | `actor_id` | `event_sk` | Activity of one admin or one seeker session |

Append-only: application roles have `dynamodb:PutItem` only, with condition `attribute_not_exists(target)`. No role has `UpdateItem` or `DeleteItem` on this table. The admin read role has `Query` only. No TTL is set until AD-013 defines retention.

### 5.4 Access patterns

| # | Access pattern | Table / index | Operation |
|---|---|---|---|
| AP-01 | Find account by mobile at login | T1 guard item `MOBILE#<mobile_hash>` (`by-mobile` GSI kept for admin tooling) | GetItem, strongly consistent |
| AP-02 | Get account by user ID (token checks) | T1 | GetItem |
| AP-03 | List administrators | T1 `by-staff-role` | Query |
| AP-04 | Get own donor profile | T2 | GetItem |
| AP-05 | Admin: donors in a district by name | T2 `by-district` | Query (`begins_with` on name for search) |
| AP-06 | Get donor's willingness locations | T3 | Query(PK) |
| AP-07 | Area search by blood group + district (+ taluk / local body / town) | T3 `by-area` | Query with `begins_with` |
| AP-08 | Radius search candidates | T3 `by-geo3` / `by-geo4` | Parallel Query per covering cell |
| AP-09 | Batch-load candidate profiles for the searchable filter | T2 | BatchGetItem (consistent read) |
| AP-10 | Donor donation history | T4 | Query(PK) newest first |
| AP-11 | Get/overwrite OTP challenge | T5 | GetItem / PutItem / conditional UpdateItem |
| AP-12 | Seeker session check and reveal counting | T5 | GetItem / conditional UpdateItem |
| AP-13 | Refresh token lookup/revoke | T5 | GetItem / DeleteItem |
| AP-14 | Rate-limit increment | T5 | UpdateItem `ADD count :1` with condition `count < limit` |
| AP-15 | Public centre directory by area | T6 `by-status-area` | Query `verified` + `begins_with` |
| AP-16 | Centre radius search | T6 `by-status-area` | Query `verified` (all), haversine filter |
| AP-17 | Admin centre list by status | T6 `by-status-area` | Query |
| AP-18 | Reference lists | T7 | Query(PK) |
| AP-19 | Platform settings | T7 | GetItem |
| AP-20 | Audit by target / day / actor | T8 / `by-day` / `by-actor` | Query |

No public access pattern returns donor name, phone, address or coordinates without a seeker session. The only path to phone numbers for non-admins is AP-07/AP-08 → AP-09 inside the `search` function. Only the `search`, `donor` and `admin` roles can read T2.

### 5.5 Geospatial indexing strategy (donor radius search)

**Why:** DynamoDB can only query by key, so it cannot answer "all points within R km" directly (C-01).

**Approach:**
1. When a willingness-location item has verified coordinates, the system stores `lat`, `lng`, a precision-3 geohash (cell about 156 × 156 km) and a precision-4 geohash (cell about 39 × 19.5 km). Each is prefixed with the blood group in `geo3_key` / `geo4_key`.
2. For a radius search, the system takes the origin and radius R, then builds a bounding box. Box offsets are computed in degrees with a 1% margin: latitude ± 1.01·R/110.574, and longitude ± 1.01·R/(111.32·cos φ), where φ is the box edge furthest from the equator. These conservative constants guarantee the box is never smaller than the circle.
3. The system picks the precision: 4 for R ≤ 50 km and 3 for R > 50 km. It lists every geohash cell of that precision that intersects the box. For Kerala latitudes (8°–13° N), this is at most about 30 cells at precision 4 with R = 50 km, and at most about 9 cells at precision 3 with R = 100 km.
4. The system queries `by-geo4` / `by-geo3` once per cell, in parallel (thread pool of 8), to collect candidates.
5. The system computes the exact haversine distance (Earth radius 6371.0088 km) and keeps candidates with distance ≤ R.
6. The searchable filter (§6.4) is applied, and results are sorted by distance.

**Limitations (documented for users and operators):**
- Distance is straight-line (great-circle), not road distance. The UI labels it "approx. straight-line distance".
- Accuracy depends on how the coordinates were captured (AD-001). Without verified coordinates, there is no radius result for that donor; the donor is area-matched instead (Req 9.5).
- Custom radii larger than about 150 km would need many precision-3 cells. The custom radius maximum (AD-010) should be ≤ 150 km for this design. Kerala is about 560 km long, so a larger radius approaches a state-wide search; that case is better served by a district search.
- Cells near the 180° meridian or the poles need special handling. This is not relevant for Kerala, and the code rejects origins outside a Kerala bounding box (lat 8.0–13.0, lng 74.5–77.5) **[Proposed]**.
- With precision 3 cells, a busy blood group can return many candidates. Candidate reads are capped (default 2,000) and the response states when the cap was hit, so results may be partial.

**Where coordinates come from [Pending AD-001, AD-002, OD-09, OD-10]:**
- Donor side: an administrator sets verified coordinates on a willingness location (or on the residence, if AD-002 permits). Distances are never computed from area centroids (Req 9.6).
- Origin side: the seeker selects a town/area whose `ref_point` an administrator has marked verified. The server resolves the coordinates from the reference ID. The API does not accept raw coordinates from the browser unless OD-09 approves browser geolocation.
- Until these decisions are made, platform setting `radius_search_enabled` defaults to `false`. Radius requests then fall back to area matching with a visible notice. The code and tests are still built.

**Distance display:** Distances are rounded up to the nearest 5 km and shown as "about 15 km", or "under 5 km". This stops a seeker from finding a donor's exact location by searching from several origins **[Proposed]**.

### 5.6 Centre radius search

The system queries every `verified` centre (AP-16), then filters with haversine in Lambda. At an estimated few hundred to a few thousand centres, this is one or two DynamoDB pages and well under 100 ms. Lambda caches the result for 60 s. If verified centres ever exceed about 5,000, centres should move to the same geohash scheme as donors. Centres without verified coordinates are listed as area matches without distance when the seeker also selected an area.

### 5.7 Data validation summary

| Field | Rule |
|---|---|
| Mobile | Accepts `9876543210`, `+919876543210`, `09876543210`; normalised to `+91` + 10 digits starting 6–9 |
| Full name | 2–100 chars; letters (Latin and Malayalam), spaces, `.`, `'`, `-` |
| Address | 5–300 chars; control characters stripped |
| PIN code | `^[1-9][0-9]{5}$`; checked against PIN mapping if one exists (AD-003) |
| District/taluk/local body/town | Exist, active, and consistent (taluk in district; local body in district and linked to taluk; town in local body) |
| Blood group | Active code in `BLOOD_GROUP` |
| Questionnaire | Matches the active version: question IDs, types, allowed options, mandatory flags |
| Donation date | ISO date, not after today (IST); lower bound **[Pending OD-13]** |
| Radius | One of 20/30/50/100, or custom within `custom_radius_min_km`–`custom_radius_max_km` **[Pending AD-010]** |
| Coordinates | lat 8.0–13.0, lng 74.5–77.5 (Kerala bounding box) **[Proposed]** |
| Directions URL | `https://`; host in configured allow-list (default: `www.google.com`, `maps.google.com`, `maps.app.goo.gl`, `www.openstreetmap.org`) **[Proposed]** |
| Unknown fields | Rejected (A-17) |

API Gateway request models do first-pass checks: JSON shape, required fields, types and maximum lengths. Lambda then runs the full validation, because API Gateway models cannot check references or cross-field rules.

### 5.8 Data retention [Pending AD-013]

| Data | Proposed retention | Mechanism |
|---|---|---|
| OTP challenges | 24 h after expiry | TTL |
| Seeker sessions | 24 h after expiry | TTL |
| Refresh tokens | Until expiry | TTL + delete on logout |
| Rate-limit counters | Window + 1 h | TTL |
| Donor profiles | Kept while account exists; deactivated profiles kept until OD-12 deletion policy | — |
| Donations | Kept with profile | — |
| Audit events | Indefinite until AD-013 sets a period | — |
| CloudWatch logs | 14 days dev / 90 days prod | Log group retention |
| PITR backups | 35 days (DynamoDB maximum) | PITR |

---

## 6. Key Flows

### 6.1 Donor login and registration

> **Change 001:** replaced by §14.3 (public registration with PIN, PIN sign-in).

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as auth Lambda
  participant S as security table
  participant W as WhatsApp provider
  participant U as users table

  B->>A: POST /auth/otp {mobile}
  A->>S: rate-limit checks (mobile, IP); resend interval
  A->>A: generate 6-digit OTP; otp_hash = HMAC(pepper, challenge_id|otp)
  A->>S: put OTP#login#<mobile_hash> (overwrites earlier)
  A->>W: send template message (OTP)
  A-->>B: 202 {message: "If the number can receive WhatsApp, a code was sent", resend_after}
  B->>A: POST /auth/otp/verify {mobile, otp}
  A->>S: conditional update: status=pending, attempts<max, expires_at>now → attempts+1
  A->>A: constant-time compare hash
  A->>S: on match: conditional set status=used (single-use)
  A->>U: find by mobile_hash or create account (role donor) with guard item
  A-->>B: 200 {access_token, refresh_token, expires_in, role, has_donor_profile}
  B->>B: if no profile → registration page → POST /donors
```

Registration reuses login. Verifying an OTP for a new number creates an account with role `donor`, and the donor profile is created afterwards with `POST /donors`. The profile's mobile number always comes from the account, never from the request body (Req 2.3).

### 6.2 Seeker verification and search

> **Change 001:** seeker verification is removed; search is public. See §14.5.

```mermaid
sequenceDiagram
  participant B as Browser
  participant O as seeker-otp Lambda
  participant Q as search Lambda
  participant S as security table
  participant D as donors / donor-locations
  participant AU as audit table

  B->>O: POST /search/otp {mobile}
  O->>S: rate limits, overwrite OTP#seeker#<mobile_hash>
  O-->>B: 202 generic message
  B->>O: POST /search/otp/verify {mobile, otp}
  O->>S: verify (as 6.1), create SEEKER#<session_id>
  O-->>B: 200 {seeker_token, expires_in}
  B->>Q: POST /donors/search (Authorization: Bearer seeker_token)
  Note over Q: seeker-authorizer validated JWT
  Q->>S: load session: not revoked, not expired
  Q->>D: query index (area or geo), BatchGet donors (consistent)
  Q->>Q: searchable filter, rank, cap by remaining reveals
  Q->>AU: put CONTACT_DISCLOSED {donor_ids} (must succeed)
  Q->>S: conditional add donor_ids to revealed set (size ≤ limit)
  Q-->>B: 200 results {name, phone, area, distance?}
```

If the audit write fails, the search returns `INTERNAL_ERROR` and discloses nothing (A-16). If the conditional reveal update fails because another request used the remaining allowance, the search retries once with the updated count.

### 6.3 Donation and suppression

1. The donor or admin submits `donation_date` (IST date).
2. Validation: not in the future; lower bound pending OD-13.
3. `suppression_until = add_calendar_months(donation_date, 3)`. If the target month is shorter, the day is clamped to the month end: 30 Nov 2026 → 28 Feb 2027; 31 Mar → 30 Jun; 15 Jan → 15 Apr.
4. Transaction: put the donation and update `donors.suppression_until` to the maximum over non-voided donations. Uses the donor `version` for optimistic locking.
5. Audit `DONATION_RECORDED` or `DONATION_CORRECTED` with old/new dates.
6. Searchability check: a donor is suppressed while `today_ist < suppression_until`. On the end date itself, the donor is searchable again (A-09).

Self-reported donations take effect immediately (A-07, pending AD-006).

### 6.4 Searchable-donor filter

A single function, `is_searchable(donor, user, today_ist)`, is used for every search path:

```
user.account_status == "active"
and donor.availability == "available"
and donor.listing_consent.granted
and donor.contact_consent.granted
and (donor.suppression_until is absent or today_ist >= donor.suppression_until)
```

Profiles are read with strongly consistent reads, so consent withdrawal, deactivation and suppression take effect on the next search (Req 8.12). Account status lives in T1, so the search service also batch-reads the matching users. To avoid that second read, `donors` keeps a copy of `account_status`. The copy is updated in the same transaction as every status change. The filter uses the copy.

### 6.5 Result ranking

1. Tier 1: radius matches with verified coordinates, sorted by distance.
2. Tier 2: area matches. A town match ranks above a local-body match, which ranks above a taluk match, which ranks above a district match (Req 8.6, BR-005).
3. Within each tier of area matches, order is shuffled with a seed derived from the seeker session ID. This spreads contact requests across donors instead of always showing the same few, and the order stays stable while a seeker pages through results **[Proposed]**. The shuffle uses no donor attributes, so it is not AI or predictive ranking (Req 23).

A donor with several matching locations appears once, under the best tier.

---

## 7. Authentication, Authorisation and Security

### 7.1 Token types

> **Change 001:** the seeker session token is removed. Donor and staff tokens are unchanged (§14.6).

| Token | Format | Lifetime **[Proposed]** | Audience (`aud`) | Notes |
|---|---|---|---|---|
| Donor access | JWT HS256 | 15 min | `kbdc-api` | `typ=access`, `sub`, `role`, `tv`, `jti` |
| Staff access (admin, super_admin) | JWT HS256 | 10 min | `kbdc-api` | Same claims |
| Refresh | Opaque 256-bit random | Donor 7 days; staff 8 h | — | Stored as SHA-256 hash; rotated on each use |
| Seeker session | JWT HS256 | 15 min **[Pending AD-011]** | `kbdc-seeker` | `typ=seeker`, `sid` (session ID), no role |

Common claims: `iss = "kbdc-<env>"`, `iat`, `nbf`, `exp`, and `kid` in the header.

Signing keys live in Secrets Manager as `kbdc/<env>/jwt-keys`: `{"current_kid": "k1", "current_key": "<64 random alphanumerics, about 380 bits>", "previous_kid": "...", "previous_key": "..."}`. The flat format is used because `GenerateSecretString` can fill only one JSON key. CloudFormation generates the initial key. Rotation moves `current` to `previous` and creates a new `current`. Validators accept both keys for one access-token lifetime. The secret is encrypted with KMS key `kbdc-<env>-secrets`. Only `auth`, `seeker-otp` and the two authorizers can read it.

**Alternative considered:** KMS asymmetric signing (ES256), where the private key never leaves KMS. It is more secure against secret leakage, but it needs a KMS call per token issue and an ECDSA verifier. Python's standard library has no ECDSA verifier, so it would need the `cryptography` package. This is rejected for Phase 1 under DD-08 and can be revisited.

### 7.2 JWT validation (authorizers and `utils/jwt.py`)

1. The `Authorization` header must be `Bearer <token>`, with 3 base64url segments and a length of at most 2 KB.
2. The header must have `alg == "HS256"` (any other value, including `none`, is rejected) and a known `kid`.
3. The HMAC is recomputed and compared in constant time.
4. `iss` must match. `aud` must match the authorizer (`kbdc-api` or `kbdc-seeker`). `typ` must match. `exp > now - 30s`, and `nbf`/`iat` must not be more than 30 s in the future.
5. The authorizer returns an IAM policy for the method ARN with context `{user_id, role, tv}` or `{session_id}`. Authorizer result caching is off (TTL 0), because a cached policy covers only the first method ARN called.

### 7.3 RBAC enforcement

> **Change 001:** the checks are unchanged. Public routes are now `POST /donors`, `POST /auth/pin`, `POST /auth/admin`, `POST /auth/refresh`, `POST /donors/search`, `GET /centres`, `GET /reference/*`. There is no seeker role, and `/admin/users*` is removed (§14.2, §14.6).

There are two layers:

1. **API Gateway:** each protected method has an authorizer attached (user or seeker). Public methods are listed explicitly in §9.
2. **Lambda:** every protected handler uses `@require_role(...)`. It reads `role`, `user_id` and `tv` from the authorizer context (never from the request), then loads the user record from T1 and checks:
   - `account_status == "active"`;
   - `token_version == tv`, so logout and suspension invalidate tokens immediately;
   - the stored `role` is in the allowed set, so role changes take effect immediately.

   Failure returns 401 or 403. Denied calls to `/admin/*` are audited as `ACCESS_DENIED` (Req 1.5).

Object-level checks: `/donors/me*` always uses `user_id` from the token. No donor ID is accepted on donor routes (Req 4.8).

| Role | Allowed route groups |
|---|---|
| (public) | `POST /auth/otp`, `POST /auth/otp/verify`, `POST /auth/refresh`, `POST /search/otp`, `POST /search/otp/verify`, `GET /centres`, `GET /reference/*` |
| seeker session | `POST /donors/search` |
| donor | `/auth/logout`, `/donors`, `/donors/me*` |
| admin | donor routes (own profile, if they have one) + `/admin/donors*`, `/admin/centres*`, `/admin/reference*`, `GET /admin/audit` (categories except `admin_mgmt`, `settings`) |
| super_admin | everything admin can do + `/admin/users*`, `/admin/settings`, all audit categories |

A donor who wants to search must verify as a seeker, like anyone else (OD-04 default).

### 7.4 Logout and revocation

- `POST /auth/logout` deletes the presented refresh token and increments `token_version`. All of that user's access tokens stop working at the next request, so logout applies on all devices **[Proposed]**.
- Suspension, deactivation and role changes also increment `token_version` and delete refresh tokens.
- `POST /auth/refresh` checks the stored hash, expiry, account status and `token_version`, then rotates the refresh token. If a refresh token that has already been rotated is reused, every token for that user is revoked, because reuse suggests theft.
- Seeker sessions end at expiry. The frontend "End session" button calls `POST /search/session/end`, which sets `revoked`.

### 7.5 OTP lifecycle and abuse controls

> **Change 001:** removed. PIN and administrator password controls are in §14.3 and §14.4.

| Control | Default **[Proposed, configurable by super admin]** |
|---|---|
| OTP length | 6 digits, `secrets.randbelow(10**6)`, zero-padded |
| Storage | `HMAC-SHA256(otp_pepper, challenge_id + ":" + otp)`; plaintext discarded after the provider call |
| Expiry | 5 minutes |
| Attempts per OTP | 5; then `status=locked` |
| Single use | Conditional update `status = pending → used` |
| Resend interval | 60 s per mobile and purpose |
| Requests per mobile | 5 per hour, 10 per day per purpose |
| Requests per IP | 20 per hour (application counter) + WAF rate rule |
| Verify attempts per IP | 50 per hour |
| Seeker session | 15 min, at most 10 unique donor contacts per session, 30 per mobile per day **[Pending AD-011]** |
| Enumeration | Same 202 response for any valid number, whether registered or not |

Replay protection:
- An OTP can be used once only (conditional write).
- Seeker tokens are bound to a stored session that can be revoked.
- Refresh tokens are rotated on use, and reuse of an old one is detected.
- JWTs are short-lived and carry a `jti`.

The OTP value exists only in Lambda memory between generation and the provider call. It is never logged, put in an exception message, returned in a response, or added to a metric.

### 7.6 WhatsApp provider adapter [Pending AD-004]

> **Change 001:** removed (AD-004 withdrawn).

```
services/whatsapp/
  base.py         class OtpSender: send_otp(mobile_e164, otp, purpose) -> provider_ref
  disabled.py     raises ServiceUnavailable (default)
  test_mode.py    non-prod only; sends nothing
  factory.py      picks implementation from env OTP_PROVIDER_MODE
```

- `disabled`: every OTP request returns 503 "Verification service unavailable". This is the default until AD-004 is decided.
- `test`: allowed only when `EnvName != prod`; the CloudFormation template blocks this combination with a rule. Nothing is sent. Testers use a fixed OTP held in Secrets Manager (`kbdc/<env>/test-otp`), which works only for allow-listed test numbers. The OTP is never logged.
- The production implementation (Meta WhatsApp Cloud API or the chosen BSP) is added after AD-004. It goes in `whatsapp/<provider>.py` and reads credentials from `kbdc/<env>/whatsapp-provider`. No endpoint, template name or credential is invented before then.
- Provider failures return 503 to the user. There is no fallback to another channel (Req 10.2). Failures increment the CloudWatch metric `OtpDeliveryFailure`.

### 7.7 Secrets and keys

| Secret / key | Contents | Readers |
|---|---|---|
| `kbdc/<env>/jwt-keys` | JWT HMAC keys, flat JSON: `current_kid`, `current_key`, and after rotation `previous_kid`, `previous_key` | auth, seeker-otp, authorizers |
| `kbdc/<env>/otp-pepper` | `pepper` for OTP hashes (rotatable) | auth, seeker-otp |
| `kbdc/<env>/mobile-pepper` | `pepper` for mobile-number hashes (non-rotating; retained on stack deletion) | auth, seeker-otp, donor, admin, super-admin |
| `kbdc/<env>/whatsapp-provider` | Provider credentials (empty placeholder until AD-004) | auth, seeker-otp |
| `kbdc/<env>/test-otp` | Non-prod test OTP + allow-listed numbers (dev only) | auth, seeker-otp |
| `kbdc/<env>/page-token-key` | `{"key": ...}` HMAC key for signed admin page tokens (audit and admin lists; task 13.2). Generated at deployment; rotation only invalidates open page links. Resource added with the admin function (task 11.6) | admin, super-admin |
| KMS `kbdc-<env>-data` | DynamoDB tables, CloudWatch log groups | Lambda roles (via DynamoDB), CloudWatch Logs service |
| KMS `kbdc-<env>-secrets` | Secrets Manager | Lambdas that read secrets |
| KMS `kbdc-<env>-web` | S3 frontend bucket | CloudFront (OAC) via key policy, deployer |

Generated secrets come from CloudFormation `GenerateSecretString`, so no secret value appears in the template or in source control. The peppers are separate secrets, because each `GenerateSecretString` produces one random value and the two peppers have different rotation rules and readers. The mobile pepper must never be rotated without re-hashing, because `mobile_hash` keys depend on it. It is retained if the stack is deleted, and its rotation procedure is a runbook item. The JWT keys and OTP pepper can be rotated. The test OTP is a random 6-digit value generated at deployment, not a fixed code in source.

### 7.8 Platform settings (super admin)

Stored at `SETTINGS/platform` in T7. Each setting is validated against hard bounds in code:

| Setting | Default | Hard bounds |
|---|---|---|
| `otp_expiry_seconds` | 300 | 120–600 |
| `otp_max_attempts` | 5 | 3–10 |
| `otp_resend_seconds` | 60 | 30–300 |
| `otp_per_mobile_hour` / `_day` | 5 / 10 | 1–20 / 1–50 |
| `seeker_session_minutes` | 15 | 5–60 |
| `reveal_per_session` / `reveal_per_mobile_day` | 10 / 30 | 1–50 / 1–200 |
| `custom_radius_min_km` / `_max_km` | 5 / 150 | 1–150 |
| `max_willingness_locations` | 5 | 1–20 |
| `otp_per_ip_hour` / `verify_per_ip_hour` | 20 / 50 | 1–1000 |
| `radius_search_enabled` | false | bool |
| `allow_residence_coordinates` | false | bool (AD-002) |
| `audit_store_source_ip` | false | bool (AD-013) |
| `directions_allowed_hosts` | list in §5.7 | HTTPS hostnames |

All defaults are placeholders until AD-010, AD-011 and OD-06 are decided. Changes are audited with old and new values.

### 7.9 Privacy controls

- Seekers receive only: name, phone, matched area label, distance band (if any), and a match type. They never receive the donor ID, address, PIN, coordinates, questionnaire, donations or consent records.
- Admin views of a donor's full record are audited (`DONOR_VIEWED`).
- Logs mask mobiles and drop sensitive keys (§4.3). API Gateway access logs record method, path, status, latency and request ID, but not bodies or query strings. Lambda functions never log request bodies.
- The frontend escapes all data by setting `textContent`. `innerHTML` is never used with API data.

### 7.10 Bootstrap of the first super administrator

> **Change 001:** replaced by `scripts/set_admin_password.py` (§14.4).

`scripts/bootstrap_super_admin.py --env <env> --mobile <E.164>`:
- runs locally with the operator's AWS credentials (IAM permission to read the peppers secret and write T1 and T8);
- creates or upgrades the account to `super_admin`, with its guard item, in a transaction;
- writes audit event `SUPER_ADMIN_BOOTSTRAPPED` with actor `system:bootstrap`;
- refuses to run if an active super admin already exists, unless `--force` is given; `--force` is itself audited.

The super admin then logs in through the normal WhatsApp OTP flow. No passwords or default credentials exist.

---

## 8. Infrastructure (AWS SAM)

### 8.1 Template parameters

`EnvName` (dev|prod), `OtpProviderMode` (disabled|test|whatsapp), `AllowedOrigin` (CloudFront URL; empty on first deploy, then set), `LogRetentionDays`, `ApiThrottleRate`, `ApiThrottleBurst`, `OtpThrottleRate`, `OtpThrottleBurst`, `WafOtpRateLimit`. There is no alarm notification parameter until OD-18 is decided (§8.7).

The template adds a rule that the stack can only be created in `ap-south-1` (`Rules` → `AWS::Region` equals `ap-south-1`). A second rule blocks `OtpProviderMode = test` when `EnvName = prod`.

### 8.2 Resources

| Resource | Configuration |
|---|---|
| `AWS::KMS::Key` × 3 | data, secrets, web; rotation on; key policies scoped to account roles and services |
| `AWS::DynamoDB::Table` × 8 | §5.3; SSE with data key; PITR; TTL where listed; deletion protection in prod |
| `AWS::SecretsManager::Secret` × 4 | §7.7; KMS secrets key |
| `AWS::Serverless::Function` × 10 | §4.1; one IAM role each; log groups created explicitly with retention + KMS |
| `AWS::Serverless::Api` | REST, REGIONAL; two authorizers; request validators/models; stage throttling; method-level throttling for OTP routes; access logging; CORS for `AllowedOrigin`; X-Ray off **[Proposed]** |
| `AWS::WAFv2::WebACL` (REGIONAL) + association | AWS managed rules: Common rule set, Known bad inputs, Amazon IP reputation list; rate-based rule for `/auth/otp*` and `/search/otp*` (default 100 per 5 min per IP); global rate rule (default 2,000 per 5 min per IP) |
| `AWS::S3::Bucket` (web) | Block public access; SSE-KMS; versioning on (for rollback); bucket policy allows only the CloudFront distribution via OAC |
| `AWS::CloudFront::OriginAccessControl` | sigv4, always sign |
| `AWS::CloudFront::ResponseHeadersPolicy` | HSTS (1 year, includeSubDomains), CSP (§10.4), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: geolocation=()` |
| `AWS::CloudFront::Distribution` | Default certificate; viewer protocol `redirect-to-https`; default root `index.html`; managed CachingOptimized policy; price class `PriceClass_200` (includes India edge locations) |
| CloudWatch alarms | §8.7 |

CloudFront is a global service, but the distribution is defined in this `ap-south-1` stack and its origin bucket is in `ap-south-1`. With the default certificate, CloudFront allows TLSv1 for viewers. A minimum of TLS 1.2 requires a custom certificate, which is excluded by C-04. HSTS and modern browsers still negotiate TLS 1.2+ in practice. I'm recording this as a known limitation.

### 8.3 API Gateway request validation

Each JSON body has a model with `additionalProperties: false`, `required` fields, string `maxLength`, and enum values for radius options and blood group format. Path and query parameters are marked required where needed. Validation failures return a 400 with the standard error envelope through a gateway response mapping.

### 8.4 CORS

`Access-Control-Allow-Origin` is set to the CloudFront origin only (parameter). `Allow-Headers` is `Authorization, Content-Type`. `Allow-Methods` is `GET, POST, PUT, OPTIONS`. Credentials are not sent, because tokens use the `Authorization` header and no cookies are used. Gateway responses for 4xx/5xx also include CORS headers, so the browser can read error bodies.

### 8.5 IAM (least privilege)

| Function | DynamoDB | Other |
|---|---|---|
| user-authorizer | — | `secretsmanager:GetSecretValue` jwt-keys; `kms:Decrypt` secrets key |
| seeker-authorizer | — | same |
| auth | T1 R/W (incl. `TransactWriteItems`), T2 GetItem, T5 R/W, T7 GetItem/Query (settings), T8 PutItem | jwt-keys, otp-pepper, mobile-pepper, whatsapp-provider, test-otp |
| donor | T1 GetItem/UpdateItem, T2 Get/Put/Update, T3 Query/Put/Delete, T4 Query (Put added in 9.1), T7 Query/GetItem, T8 PutItem | none (mobile comes from the account record) |
| seeker-otp | T5 GetItem/PutItem/UpdateItem, T7 GetItem/Query (settings), T8 PutItem | jwt-keys, otp-pepper, mobile-pepper, whatsapp-provider, test-otp |
| search | T2 BatchGetItem, T3 Query (indexes), T5 GetItem/UpdateItem, T7 GetItem/Query, T8 PutItem | — |
| centres | T6 Query (`by-status-area` index only), T7 GetItem/Query (geography, origin town, settings) | — |
| reference | T7 Query/GetItem | — |
| admin | T1 GetItem/UpdateItem; T2 GetItem/UpdateItem + Query on `by-district`; T3 and T4 Query/PutItem/DeleteItem; T6 R/W (added in task 11.5); T7 GetItem/Query/PutItem/UpdateItem; T8 PutItem + Query (table, `by-day`, `by-actor`) | mobile-pepper, page-token-key |
| super-admin | T1 GetItem/PutItem/UpdateItem + Query on `by-staff-role`; T2 GetItem/UpdateItem (donor `account_status` copy); T7 GetItem/PutItem/UpdateItem (SETTINGS); T8 PutItem (the audit view is in the admin function) | mobile-pepper |

Every DynamoDB permission is limited to the specific table ARN and its `/index/*`. KMS permissions are limited to the specific keys. Logs permissions are limited to the function's own log group. No `*` resources are used except where an AWS API requires them; none of the APIs listed here do.

### 8.6 Throttling defaults [Proposed]

| Scope | Rate (rps) | Burst |
|---|---|---|
| Stage default | 50 | 100 |
| `POST /auth/otp`, `POST /search/otp` | 5 | 10 |
| `POST /auth/otp/verify`, `POST /search/otp/verify` | 10 | 20 |
| `POST /donors/search` | 20 | 40 |

These are account-wide method limits, not per user. Per-user and per-mobile limits are enforced in the application (§7.5) and by WAF (per IP).

### 8.7 Monitoring

CloudWatch alarms:
- Lambda `Errors` > 5 in 5 min (per function);
- API Gateway `5XXError` rate > 1% over 10 min;
- `OtpDeliveryFailure` ≥ 5 in 5 min;
- WAF `BlockedRequests` spike;
- DynamoDB `ThrottledRequests` > 0.

**Alarm notifications (OD-18 resolved):** no SNS. Alarms are created without actions and are monitored in the CloudWatch console in `ap-south-1`.

Custom metrics are published with CloudWatch Embedded Metric Format in logs, so no extra API calls are needed: `OtpRequested`, `OtpVerified`, `OtpFailed`, `OtpDeliveryFailure`, `ContactsDisclosed`, `SearchFallbackToArea` (also `RateLimited` and `SeekerSessionStarted`). Namespace `KBDC`. Every metric is published with the dimension set `[Environment]` and, when it has extra dimensions (for example `Purpose`, `Provider`, `Reason`), also with the full set, so one alarm per environment can watch the total.

**As implemented (task 17.1):** 21 alarms, all `TreatMissingData: notBreaching`, no actions:
- 10 × Lambda `Errors` Sum > 5 in 300 s, one per function;
- API Gateway `5XXError` Average > 0.01 over 600 s (`ApiName` + `Stage`);
- `KBDC/OtpDeliveryFailure` Sum ≥ 5 in 300 s (`Environment`);
- WAF `BlockedRequests` Sum > 300 in 300 s (`Rule = ALL`) **[Proposed threshold]**;
- 8 × DynamoDB `ReadThrottleEvents + WriteThrottleEvents` > 0 in 300 s, one per table. The table-level metrics are used because `ThrottledRequests` needs an `Operation` dimension. GSI throttling is reported under separate index dimensions and is not alarmed yet.

---

## 9. API Specification

Base URL: `https://<api-id>.execute-api.ap-south-1.amazonaws.com/<env>`. All bodies are JSON (UTF-8). Dates are `YYYY-MM-DD` (IST); timestamps are ISO-8601 UTC.

**Auth column:** `public` = no token; `user[...]` = user JWT with roles; `seeker` = seeker session JWT.

### 9.1 Endpoint list

> **Change 001:** the route list after the change is in §14.2 (34 routes). The OTP, seeker and `/admin/users` rows below no longer apply.

Endpoints listed in the BRD (§9.2) are marked ★. The rest are needed to meet the approved requirements.

| Method & path | Auth | Purpose | Req |
|---|---|---|---|
| `POST /auth/otp` | public (rate-limited) | Request login OTP via WhatsApp | 3 |
| `POST /auth/otp/verify` | public (rate-limited) | Verify OTP; issue tokens | 3 |
| `POST /auth/refresh` | public (refresh token) | Rotate tokens | 3 |
| `POST /auth/logout` | user[any] | Logout | 3.6 |
| ★ `POST /donors` | user[donor, admin, super_admin] | Create own donor profile | 2 |
| ★ `GET /donors/me` | user[any with profile] | Own profile + locations + donations | 4.1 |
| ★ `PUT /donors/me` | user[...] | Update profile, availability, consent | 4, 7 |
| ★ `PUT /donors/me/willingness-locations` | user[...] | Replace willingness locations | 6 |
| `POST /donors/me/deactivate` | user[...] | Deactivate account | 4.6 |
| ★ `POST /donors/me/donations` | user[...] | Report own donation | 12 |
| ★ `POST /search/otp` | public (rate-limited) | Request seeker OTP | 10 |
| ★ `POST /search/otp/verify` | public (rate-limited) | Verify; issue seeker token | 10 |
| `POST /search/session/end` | seeker | End seeker session | 11.10 |
| ★ `POST /donors/search` | seeker | Search donors | 8, 9 |
| ★ `GET /centres` | public | Centre directory | 14 |
| ★ `GET /reference/districts` | public | Districts | 16 |
| ★ `GET /reference/taluks?district_id=` | public | Taluks | 16 |
| ★ `GET /reference/local-bodies?district_id=&taluk_id=` | public | Local bodies | 16 |
| `GET /reference/towns?local_body_id=` | public | Towns/areas | 6.1, 16 |
| `GET /reference/blood-groups` | public | Blood groups | 16.1 |
| `GET /reference/questionnaire` | public | Active questionnaire | 5 |
| `GET /admin/donors?district_id=&name_prefix=&mobile=` | user[admin, super_admin] | Find donors | 17.1 |
| `GET /admin/donors/{id}` | user[admin, super_admin] | Full donor record (audited) | 17.1 |
| `PUT /admin/donors/{id}` | user[admin, super_admin] | Correct fields, suspend/reinstate | 17.2 |
| `PUT /admin/donors/{id}/coordinates` | user[admin, super_admin] | Set/clear verified coordinates | 9.8, 17.2 |
| ★ `POST /admin/donors/{id}/donations` | user[admin, super_admin] | Record donation | 12.2 |
| `PUT /admin/donors/{id}/donations/{donationId}` | user[admin, super_admin] | Correct/void donation | 12.6 |
| `GET /admin/centres?status=&district_id=` | user[admin, super_admin] | List centres incl. unverified | 15 |
| ★ `POST /admin/centres` | user[admin, super_admin] | Create centre | 15.1 |
| ★ `PUT /admin/centres/{id}` | user[admin, super_admin] | Update / verify centre | 15.2 |
| `POST /admin/reference/{type}` | user[admin, super_admin] | Create reference item | 16.3 |
| `PUT /admin/reference/{type}/{id}` | user[admin, super_admin] | Update / deactivate | 16.3 |
| `GET /admin/audit?target=&day=&actor=&category=` | user[admin, super_admin] | Audit view (category-limited for admin) | 17.5, 19 |
| `GET /admin/users` | user[super_admin] | List administrators | 18 |
| `POST /admin/users` | user[super_admin] | Grant admin role by mobile | 18.1 |
| `PUT /admin/users/{id}` | user[super_admin] | Revoke / suspend / reinstate admin | 18.1 |
| `GET /admin/settings` | user[super_admin] | Read settings | 18.4 |
| `PUT /admin/settings` | user[super_admin] | Update settings | 18.4 |

`{type}` is one of `districts`, `taluks`, `local-bodies`, `towns`, `blood-groups`, `pin-mappings`, `questionnaire`.

### 9.2 Request and response examples

**`POST /auth/otp`**
```json
// request
{ "mobile": "9876543210" }
// 202
{ "message": "If this number can receive WhatsApp messages, a code has been sent.", "resend_after_seconds": 60, "expires_in_seconds": 300 }
```
Errors: 400 invalid mobile; 429 `RATE_LIMITED`; 503 provider unavailable.

**`POST /auth/otp/verify`**
```json
// request
{ "mobile": "9876543210", "otp": "123456" }
// 200
{ "access_token": "...", "refresh_token": "...", "expires_in": 900, "role": "donor", "has_donor_profile": false }
```
Errors: 400 `OTP_INVALID` (same message for wrong/expired/used/locked); 429.

**`POST /auth/refresh`** `{ "refresh_token": "..." }` → 200 same shape as verify. **`POST /auth/logout`** `{ "refresh_token": "..." }` → 204.

**`POST /donors`**
```json
{
  "full_name": "Anu Thomas",
  "address": "House 12, Example Road",
  "pin_code": "682030",
  "district_id": "ekm",
  "taluk_id": "ekm-kanayannur",
  "local_body_id": "ekm-lb-thrikkakara",
  "blood_group": "O_POS",
  "questionnaire": { "version": 1, "answers": { "q1": "yes" } },
  "willingness_locations": [
    { "district_id": "ekm", "taluk_id": "ekm-kanayannur", "local_body_id": "ekm-lb-thrikkakara", "town_id": null }
  ],
  "privacy_notice_accepted": true,
  "privacy_notice_version": "2026-01",
  "listing_consent": true,
  "contact_consent": true
}
```
201 → profile (same shape as `GET /donors/me`). 409 if a profile already exists. (IDs above are illustrative; real IDs come from reference data.) `privacy_notice_accepted` must be `true` (Req 2.6). `availability` is optional and defaults to `available`.

**`GET /donors/me`** → 200
```json
{
  "full_name": "Anu Thomas", "mobile": "+919876543210", "address": "...", "pin_code": "682030",
  "district": {"id": "ekm", "name": "Ernakulam"}, "taluk": {...}, "local_body": {...},
  "blood_group": {"code": "O_POS", "label": "O+"},
  "questionnaire": {...},
  "availability": "available", "account_status": "active",
  "listing_consent": {"granted": true, "at": "..."}, "contact_consent": {"granted": true, "at": "..."},
  "coordinates_verified": false,
  "searchable": true, "not_listed_reasons": [], "hidden_until": null,
  "willingness_locations": [ {"label": "Thrikkakara, Kanayannur, Ernakulam", ...} ],
  "donations": [ {"donation_id": "...", "donation_date": "2026-10-01", "source": "donor", "suppression_until": "2027-01-01", "status": "recorded"} ]
}
```

**`PUT /donors/me`**: partial update; any subset of `full_name`, `address`, `pin_code`, `district_id`, `taluk_id`, `local_body_id`, `blood_group`, `questionnaire`, `availability`, `listing_consent`, `contact_consent`, plus `version` for optimistic locking. Returns 200 with the profile. 409 on version mismatch.

**`PUT /donors/me/willingness-locations`** `{ "locations": [ ... ], "version": 3 }` → 200 with the new list.

**`POST /donors/me/donations`** `{ "donation_date": "2026-10-01" }` → 201 `{ "donation_id": "...", "suppression_until": "2027-01-01" }`.

**`POST /search/otp`** and **`/verify`**: same request shapes as auth. Verify returns `{ "seeker_token": "...", "expires_in": 900, "contacts_remaining": 10 }`.

**`POST /donors/search`**
```json
// request
{
  "blood_group": "O_POS",
  "district_id": "ekm",
  "taluk_id": "ekm-kanayannur",
  "local_body_id": null,
  "town_id": null,
  "radius": { "km": 20, "origin_town_id": "ekm-town-kakkanad" },
  "page_token": null
}
// 200
{
  "results": [
    { "name": "Anu Thomas", "phone": "+919876543210", "area": "Thrikkakara, Kanayannur, Ernakulam",
      "match": "radius", "distance": "about 10 km" },
    { "name": "...", "phone": "...", "area": "...", "match": "area", "distance": null }
  ],
  "notices": ["RADIUS_FALLBACK_AREA"],
  "contacts_remaining": 8,
  "next_page_token": "..."
}
```
`radius` is optional; `km` is one of 20/30/50/100 or a custom value. `notices` may contain `RADIUS_FALLBACK_AREA`, `RADIUS_DISABLED`, `RESULTS_TRUNCATED`. `page_token` is an opaque, HMAC-signed token bound to the seeker session. 429 when the reveal limit is reached. 401 without a valid seeker session.

**`GET /centres?district_id=&taluk_id=&local_body_id=&radius_km=&origin_town_id=`** → 200
```json
{ "results": [ { "centre_id": "...", "name": "...", "address": "...", "phone": "+914842000000",
  "authorisation_status": "verified", "directions_url": "https://maps.google.com/...", "distance": null } ],
  "notices": [] }
```

**`PUT /admin/centres/{id}`**: any centre field; to verify, send `{ "authorisation_status": "verified", "evidence_reference": "...", "version": n }`. The server sets `verified_by` and `verified_at`.

**`PUT /admin/donors/{id}`**: `{ "account_status": "suspended", "reason": "...", "version": n }` or field corrections. Consent fields are rejected (A-13).

**`PUT /admin/donors/{id}/coordinates`**: `{ "version": n, "target": "location" | "residence", "location_key": "...", "coordinates": { "lat": 10.0, "lng": 76.3 } | null, "source": "<how verified>" }`; `null` clears; `source` is required when setting (as implemented in task 11.3). `residence` is accepted only while the `allow_residence_coordinates` setting is on (AD-002).

**`GET /admin/reference/{type}?district_id=|local_body_id=|pin_code=`**: all items of a type including inactive ones (task 11.6, for reactivation).

**`POST /admin/users`** `{ "mobile": "+91...", "role": "admin" }`. **`PUT /admin/users/{id}`** `{ "action": "revoke" | "suspend" | "reinstate" | "promote_super_admin" | "demote" }`. Demoting or suspending the last active super admin returns 409.

**`PUT /admin/settings`**: partial map of §7.8 keys → 200 with full settings.

**`GET /admin/audit`** → `{ "events": [ {audit_id, timestamp, actor_id, actor_role, action, category, target, outcome, details} ], "next_page_token": "..." }`.

---

## 10. Frontend Design

### 10.1 Pages

| Page | File | Wireframe | Notes |
|---|---|---|---|
| Home | `index.html` | §10.1 | Search Donors, Register as Donor, Find Blood Centres; footer links |
| Login | `pages/login.html` | — | Mobile → WhatsApp OTP → verify; routes to dashboard or registration |
| Donor registration | `pages/register.html` | §10.2 | Requires login token; mobile shown read-only; dependent selects; willingness chips; two separate unticked consent boxes; privacy notice link |
| Donor dashboard | `pages/dashboard.html` | §10.4 | Blood group, listing status (Active / Hidden until date / Not listed: reason), willingness areas, donation history, Report a Donation |
| Profile management | `pages/profile.html` | — | Edit fields, availability, willingness locations, consent toggles, deactivate (with confirmation) |
| Donor search + OTP | `pages/search.html` | §10.3 | Criteria form; OTP panel shown until verified; results table with name, phone (`tel:` link), area, distance or "area match"; notices; contacts remaining; End session |
| Centre directory | `pages/centres.html` | §10.5 | Area filters, radius options; cards with Call and Directions; "Only verified/authorised centres are shown." |
| Admin dashboard | `pages/admin/index.html` | — | Links to admin sections |
| Admin donors | `pages/admin/donors.html`, `donor.html` | — | Search, view (audited), correct, suspend, coordinates, donations |
| Admin centres | `pages/admin/centres.html` | — | List by status, create/edit, verify with evidence |
| Admin reference | `pages/admin/reference.html` | — | Manage geography, blood groups, questionnaire versions |
| Admin audit | `pages/admin/audit.html` | — | Filter by day/target/category |
| Super admin | `pages/super/admins.html`, `settings.html` | — | Manage admins; platform settings |
| Static info | `privacy.html`, `how-it-works.html`, `donor-guidance.html`, `contact.html` | §10.1 footer | Placeholder text until AD-013 / OD-16 |

Admin pages hide links based on the role returned at login. This is for display only; the backend enforces access (§7.3).

### 10.2 JavaScript modules

| Module | Responsibility |
|---|---|
| `config.js` | `window.KBDC_CONFIG = { apiBaseUrl }`, generated at deploy time (Stage 6) |
| `api.js` | `fetch` wrapper: JSON, auth header, error envelope → `ApiError`, one automatic token refresh on 401 |
| `session.js` | Token storage in `sessionStorage` (user tokens and seeker token kept separately); logout; role helper |
| `validation.js` | Client-side checks mirroring §5.7 for quick feedback. The server stays authoritative. |
| `geography.js` | Loads districts, then taluks and local bodies on change; caches responses per page load |
| `ui.js` | Safe DOM helpers (`textContent` only), field error rendering with `aria-describedby` and `aria-invalid`, live region for form errors, loading states |
| `pages/*.js` | Per-page controllers |

Tokens are kept in `sessionStorage`, so they are cleared when the tab closes. They are never put in `localStorage` or cookies. The trade-off is that a token in `sessionStorage` can be read by an XSS attack. Strict CSP (§10.4), no inline scripts and `textContent`-only rendering reduce that risk. The safer option is HttpOnly cookies, which would require serving the API through CloudFront on the same origin. That changes the mandated Browser → API Gateway path, so it is not used.

### 10.3 Responsive and accessible UI

- Mobile-first CSS, one breakpoint at 768 px and a second at 1024 px, using CSS Grid/Flexbox and no CSS framework.
- Minimum touch target 44 × 44 px; base font 16 px; WCAG 2.1 AA colour contrast.
- Every input has a `<label for>`. Errors appear next to the field and in a summary with `role="alert"`. All controls are keyboard-operable with visible focus.
- OTP input uses `inputmode="numeric"` and `autocomplete="one-time-code"`.
- Disclaimer from BR-013 shown on search results and on the questionnaire.

### 10.4 Content Security Policy

```
default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:;
connect-src 'self' https://<api-id>.execute-api.ap-south-1.amazonaws.com;
frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'
```
The API host is set from the template output (§8.2). There are no inline scripts or styles, and no external CDNs.

---

## 11. Testing Approach (for Stage 5)

The testing stage stays basic, as instructed:
- **Functional tests** (`tests/functional/`): Python `unittest` against services and utils, with DynamoDB access replaced by a small in-memory fake repository. This covers suppression dates, searchable filter, OTP lifecycle, JWT validation, RBAC and validation. No third-party test framework is required.
- **Integration tests** (`tests/integration/`): run against a deployed `dev` stack only if you approve deployment. They call the API with test-mode OTP. Without a dev deployment, these are documented but not executed, and results will say so.
- `sam validate` and `sam build` will be run locally. A local API run with `sam local start-api` needs Docker, so it is optional.

---

## 12. Requirement Coverage

| Requirement | Design sections |
|---|---|
| 1 Roles/RBAC | 7.3, 9.1 |
| 2 Registration | 6.1, 5.3 T1/T2, 5.7, 9.2 |
| 3 Authentication | 6.1, 7.1, 7.2, 7.4 |
| 4 Profile/status | 5.3 T2, 6.4, 9.2 |
| 5 Questionnaire | 5.3 T7, 5.7 |
| 6 Willingness | 5.3 T3, 9.2 |
| 7 Consent | 5.3 T2, 6.4 |
| 8 Search | 5.4, 6.2, 6.4, 6.5, 7.9 |
| 9 Radius | 5.5, 5.6 |
| 10 WhatsApp OTP | 7.5, 7.6 |
| 11 OTP controls | 5.3 T5, 7.5 |
| 12 Donations | 5.3 T4, 6.3 |
| 13 Suppression | 4.3 dates, 6.3, 6.4 |
| 14 Centre directory | 5.3 T6, 5.6, 10.1 |
| 15 Centre management | 5.3 T6, 9.2 |
| 16 Reference data | 5.3 T7 |
| 17 Admin | 7.3, 9.1 |
| 18 Super admin | 7.8, 7.10, 9.1 |
| 19 Audit | 5.3 T8, 6.2 |
| 20 Frontend | 10 |
| 21 Security | 7, 8.2–8.5 |
| 22 NFR | 5.1, 8.7 |
| 23 Exclusions | No component implements them |

---

## 13. Open Items for This Stage

### 13.1 New decisions raised by the design

| ID | Decision | Proposed |
|---|---|---|
| OD-18 | Alarm notifications channel. | **Resolved: no SNS; console-only alarms.** |
| OD-19 | AWS WAF on CloudFront is not possible inside `ap-south-1` (requires `us-east-1`). | **Resolved by the ap-south-1-only rule: WAF on API Gateway only (DD-07).** |
| OD-20 | CloudFront default certificate allows viewer TLS below 1.2. | **Resolved: accepted.** A custom certificate would need ACM in `us-east-1` (excluded by C-04 and the ap-south-1-only rule). |
| OD-21 | Logout invalidates all of the user's sessions on all devices. | **Resolved: accepted.** |
| OD-22 | Result shuffle within each area tier, seeded per seeker session. | **Resolved: accepted.** |
| OD-23 | Distance shown in 5 km bands. | **Resolved: accepted.** |
| OD-24 | Proposed numeric defaults in §7.5, §7.8 and §8.6 (OTP, session, reveal, radius, willingness limit, throttles). | **Resolved: accepted.** Use as placeholders until AD-010, AD-011, OD-06 are decided. |
| OD-25 | `radius_search_enabled` defaults to off until coordinate decisions (AD-001, AD-002, OD-09, OD-10) are made. | **Resolved: accepted.** |

### 13.2 Still-open business decisions from Stage 1

AD-001, AD-002, AD-003, AD-004, AD-006, AD-007, AD-008, AD-009, AD-010, AD-011, AD-013, OD-02, OD-04 to OD-13, OD-15 to OD-17. The design keeps each of these configurable or as a placeholder, so none blocks implementation. AD-004 (WhatsApp provider) blocks real OTP delivery. AD-003 (geography source) and AD-008 (questionnaire) block production content.

> **Change 001:** AD-004, AD-011, OD-04 and OD-08 are withdrawn. OD-02 now concerns the administrator password (section 14).

---

## 14. Change 001: no OTP, public contacts, donor PIN, admin password

Requirements: the **Change 001** blocks in `requirements.md`. Full record: [change-001-no-otp.md](change-001-no-otp.md).
Where this section conflicts with sections 1–13, **this section applies**.

### 14.1 What is removed

| Removed | Was in |
|---|---|
| Routes `POST /auth/otp`, `POST /auth/otp/verify`, `POST /search/otp`, `POST /search/otp/verify`, `POST /search/session/end` | §9.1 |
| Seeker OTP function, seeker authorizer, seeker JWT (`aud kbdc-seeker`), seeker sessions in T5 | §4.1, §7.1, §7.2, §6.2 |
| `services/otp_service.py`, `services/seeker_service.py`, `services/whatsapp/*`, OTP challenge and seeker items in T5 | §7.5, §7.6 |
| Contact-reveal limits (`reveal_per_session`, `reveal_per_mobile_day`) | §6.2, §7.8 |
| Settings `otp_*`, `verify_per_ip_hour`, `seeker_session_minutes`, `reveal_*` | §7.8 |
| Staff management routes `GET/POST /admin/users`, `PUT /admin/users/{id}`, `super_admin_service` grant/change functions, Super admin "Administrators" page | §9.1, §10.1 |
| Template parameter `OtpProviderMode`; secrets `otp-pepper`, `test-otp`, `whatsapp-provider` | §7.7, §8.1 |
| OTP alarms and metrics (`OtpDeliveryFailure`, `OtpRequested`, `OtpVerified`, `OtpFailed`, `SeekerSessionStarted`) and the alarms of the removed functions | §8.7 |

Bootstrap by mobile number (§7.10) is replaced by `scripts/set_admin_password.py` (§14.4).

### 14.2 Routes after the change

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /donors` | **public** (rate-limited) | Register: profile fields + `mobile` + `pin`. Returns `{profile, access_token, refresh_token, expires_in, role}` |
| `POST /auth/pin` | public (rate-limited, lockout) | `{mobile, pin}` → donor tokens + `has_donor_profile` |
| `POST /auth/admin` | public (rate-limited, lockout) | `{username, password}` → administrator tokens (role `super_admin`) |
| `POST /auth/refresh`, `POST /auth/logout` | unchanged | Unchanged |
| `POST /donors/search` | **public** | Search; contacts of searchable donors are returned |
| `GET/PUT /donors/me`, `PUT /donors/me/willingness-locations`, `POST /donors/me/deactivate`, `POST /donors/me/donations` | user[donor, …] | Unchanged |
| `PUT /admin/donors/{id}/pin` | user[admin, super_admin] | New: set a donor's PIN `{pin, reason}` |
| Other `/admin/*` except `/admin/users*` | unchanged | Unchanged |
| `GET /centres`, `GET /reference/*` | public | Unchanged |

Route count: 39 − 5 (OTP) − 3 (staff) + 2 (`/auth/pin`, `/auth/admin`) + 1 (PIN reset) = **34**.

### 14.3 Donor registration and PIN sign-in

**Registration** (`POST /donors`, `donor_service.register_public`):
1. Per-IP limit: 10 registrations per hour (`rate_limiter`, scope `register_ip`).
2. Validate all fields at once, as before (§5.7), plus:
   - `mobile`: normalised to E.164;
   - `pin`: a string of 4–6 digits. Reject a PIN of one repeated digit (`0000`, `11111`) and the sequences `1234`, `12345`, `123456`.
3. One transaction writes:
   - account item (role `donor`, `pin_hash`, `pin_salt`, `pin_iterations`, `pin_set_at`);
   - `MOBILE#<hash>` guard item;
   - donor profile, locations;
   - `ACCOUNT_CREATED` and `DONOR_CREATED`.

   An existing number gives 409: "This number is already registered. Use Edit my details."
4. Return the profile and donor tokens (§7.1 lifetimes), so the donor goes straight to the dashboard.

**PIN hash:** `PBKDF2-HMAC-SHA256(password = pin, salt = 16 random bytes ‖ mobile pepper, iterations = 210,000)`.
- The pepper is the existing `kbdc/<env>/mobile-pepper` secret, so a stolen table alone can't be brute-forced offline.
- Comparison is constant-time.
- The iteration count is stored per record, so it can be raised later.

**PIN sign-in** (`POST /auth/pin`, `auth_service.pin_login`):
1. Per-IP limit: 30 attempts per hour (scope `pin_ip`).
2. If the number has 5 or more failures in its current 15-minute window (scope `pin_fail`, keyed by mobile hash), answer 429: "Too many attempts. Try again in 15 minutes."
3. Find the account by mobile hash. An unknown number, a staff account, or an account without `pin_hash` is treated as a wrong PIN: the PBKDF2 work still runs against a dummy hash, so the timing matches.
4. On a wrong PIN: count a failure, audit `PIN_LOGIN_FAILED` (target the account, if known), and answer 401 "Mobile number or PIN is incorrect."
5. A suspended or deactivated account answers 401 with the existing "cannot sign in" message (`LOGIN_REFUSED`).
6. On success: issue tokens and audit `LOGIN_SUCCEEDED` with `{method: "pin"}`. Failures are not reset on success; they expire with the window.

**Admin PIN reset** (`PUT /admin/donors/{id}/pin`): same PIN rules, reason 3–300 characters. One transaction updates the hash, increments `token_version` (ends sessions) and audits `DONOR_PIN_RESET` `{reason}`. Staff accounts cannot be reset here.

### 14.4 Administrator sign-in

- **Secret** `kbdc/<env>/admin-credentials`. The template creates it with the placeholder `{"configured": false}`. After `set_admin_password.py` runs, it holds `{"username": "admin", "user_id": "<uuid>", "salt": "<b64>", "hash": "<b64>", "iterations": 600000}`. It never holds the plain password.
- **`scripts/set_admin_password.py --env <env> [--username admin]`:**
  - asks for the password twice with `getpass` (no echo, not in shell history); minimum length 8;
  - writes the secret;
  - creates or updates the users-table account item (`user_id`, role `super_admin`, `account_status active`, `staff_role super_admin`, no mobile), and increments `token_version` when the password changes;
  - audits `ADMIN_PASSWORD_SET` (actor `system:operator`).
- **`POST /auth/admin`** (`auth_service.admin_login`):
  1. Per-IP limit: 20 attempts per hour (`admin_ip`).
  2. Global lockout: 5 failures in 15 minutes (`admin_fail`) → 429.
  3. If the secret is not configured → 503 "Admin sign-in is not set up."
  4. Constant-time username compare and PBKDF2 verify.
  5. On failure → 401 "Username or password is incorrect" and `ADMIN_LOGIN_FAILED`.
  6. On success → load the account (it must be active), issue tokens (10-minute access, 8-hour refresh), and audit `ADMIN_LOGIN_SUCCEEDED`.
- The auth function's IAM role gains `GetSecretValue` on this secret only.
- **Known limit:** the global admin lockout means anyone can keep the administrator locked out by sending wrong passwords. The per-IP limit and WAF reduce this. It's accepted for dev. Before prod, consider OD-02 (a second factor) or IP allow-listing.

### 14.5 Public search

- `POST /donors/search` has no authorizer. Search logic, ranking tiers, consent, status and cooldown filters, and result fields (§6.4, §6.5) are unchanged.
- **No reveal limits.** `contacts_remaining` is removed from the response.
- **Paging without sessions:**
  - The first page computes the ranked list with a random 128-bit `seed`, used for the within-tier shuffle (OD-22).
  - `next_page_token` is signed with the existing admin page-token signer (`audit_service.sign_page_token`, HMAC-SHA256 with `kbdc/<env>/page-token-key`). It holds `{s: <seed>, o: <offset>, q: <search ID>}`, is bound to the criteria fingerprint and the subject `public`, and is valid for **1 hour**.
  - Later pages verify the HMAC, expiry and fingerprint, rebuild the ranked list with the same seed, and continue from the offset. The token refers to no stored state.
- **Audit:** `CONTACT_DISCLOSED` with actor `anonymous`, `target_type SEARCH`, a random `search_id` per first page (also inside the token), and details `{donor_ids, count, search}`.
  - The source IP is stored only if `audit_store_source_ip` is on (AD-013).
  - Fail-closed is kept: if the audit write fails, no contacts are returned.
- **Abuse limits:** API throttling and WAF per-IP rules only (Change 001 decision D2).

### 14.6 Tokens, roles and settings

- **Tokens:** donor and staff access tokens, refresh, rotation, logout and `token_version` are unchanged (§7.1–§7.4). The seeker token type is removed.
- **Roles:** RBAC (§7.3) is unchanged. The single administrator account has role `super_admin`. The `admin` role stays in the code for any later staff accounts, but no route creates them.
- **Settings remaining** (§7.8): `custom_radius_min_km`, `custom_radius_max_km`, `max_willingness_locations`, `radius_search_enabled`, `allow_residence_coordinates`, `audit_store_source_ip`, `directions_allowed_hosts`.
- **Lockout values:** the PIN and admin lockout numbers above are code constants, not settings.

### 14.7 Infrastructure

- **WAF:** the OTP-path rate rule is renamed `kbdc-<env>-auth-rate` and covers `/auth/pin`, `/auth/admin` and `POST /donors` (`WafOtpRateLimit` is renamed `WafAuthRateLimit`, default 100 per 5 minutes per IP).
- **Method throttling:** the throttles for these three routes reuse `OtpThrottle*`, renamed `AuthThrottle*`.
- **Alarms:**
  - Removed: the seeker-otp and seeker-authorizer function alarms, and the OTP metric alarms.
  - Added: `kbdc-<env>-pin-login-failures` (`PinLoginFailed` over 50 in 5 minutes) and `kbdc-<env>-admin-login-failures` (`AdminLoginFailed` over 5 in 5 minutes). Both without actions (OD-18).
- **Function changes:**
  - `donor` function: its IAM role gains write access to T1 (account and guard items) and read access to `mobile-pepper` for public registration.
  - `auth` function: drops OTP access, keeps T1/T5 access, and adds `admin-credentials`.

### 14.8 Frontend

| Page | Change |
|---|---|
| `login.html` | Renamed in the UI to **Edit my details**: mobile + PIN. Links to Register and to admin sign-in |
| `register.html` | Public; no prior login. Adds mobile, PIN and confirm PIN. Consent text says the number is shown publicly |
| `search.html` | No WhatsApp step; search form and results only. "End session" removed |
| `admin/login.html` (new) | Username + password |
| `super/admins.html` | Removed, with its navigation link |
| Home and information pages | WhatsApp and OTP wording replaced |

`session.js` and `api.js` are unchanged except that the seeker token handling is removed.

### 14.9 Testing

- The functional test helpers change: `login()` becomes PIN sign-in, `register_donor()` uses public registration, `staff()` uses the admin password path, and `seeker()` is removed.
- The OTP tests are deleted. New tests cover the PIN and password rules, lockout, enumeration-safe errors, PIN reset, public search paging tokens (tampered, expired, mismatched) and fail-closed audit.
- The tests from 16.2–16.5 are rewritten or kept where they still apply.

## 15. Change 003: administrator permanently deletes a donor

Approved by the project owner. Full details are in `change-003-delete-donor.md`; this section is the design summary.

- **Route:** `DELETE /admin/donors/{id}` on the admin function, admin token (`super_admin`). Body `{reason, confirm: "DELETE"}`. Returns 200 `{donor_id, deleted: true}`; 400 for a wrong confirmation or reason; 403 for the caller's own account or a non-donor account; 404 for an unknown or already deleted donor. CORS allow-methods gain `DELETE`.
- **Service:** `admin_service.delete_donor(account, donor_id, body)`.
  1. Delete every willingness location (donor leaves search first).
  2. Delete every donation, at most 90 per transaction.
  3. One transaction: delete the donor profile, the account (condition `role = donor`), the mobile guard `MOBILE#<hash>` (condition `owner_user_id = <id>`), and put the `DONOR_DELETED` audit event.
  A failed step stops the request; calling DELETE again finishes the remaining steps.
- **Untouched:** audit events (append-only, Req 19.4), centres, reference data, and the rate-limit and lockout counters in `security` (they expire with their window).
- **Sessions:** end at once. `utils.rbac` returns 401 for any token whose account no longer exists, and `auth_service.refresh` refuses a missing account.
- **Audit:** `DONOR_DELETED`, category `donor`, target `DONOR#<id>`, details `{reason, locations_deleted, donations_deleted}`; no name, mobile number, PIN or address.
- **IAM:** the admin function's role needs `dynamodb:DeleteItem` on the users, donors, donor-locations and donations tables.
- **Frontend:** a "Delete donor permanently" card at the end of `pages/admin/donor.html` with a warning, a reason, a "Type DELETE to confirm" box (button disabled until it matches), and a danger confirmation dialog. On success the page returns to the donor list.
- **Retention note:** DynamoDB point-in-time recovery keeps deleted data for up to 35 days (section 5.8). This is accepted by the owner (change-003, section 2).

## 16. Change 002 (part A): Kerala districts and taluks, KSACS centres

Proposed; full details in `change-002-kerala-geography-centres.md`.

- **Reference data:** 14 districts and 78 taluks from the owner's LGD-coded list, plus PIN mappings. Existing IDs (`tvm`, `ekm`, `kkd` and their six taluks) are kept; new districts use three-letter IDs, new taluks `<district>-<short name>` with `lgd_code`. `scripts/load_reference.py` adds missing items only.
- **Centres:** `local_body_id` and `phone` become optional (index placeholder `_` for a missing local body). New optional fields `source`, `ownership`, `category`, `category_note`, `naco_supported`. `scripts/import_centres.py` loads 181 KSACS centres as verified with IDs `ksacs-2020-NNN`, one `CENTRE_CREATED` audit event each (actor `system:import`); a second run adds nothing.
- **Taluk matching:** PIN code first (CSV villages), then place names in the address, then owner review.
- **`GET /centres`:** widens from local body to taluk to district when the chosen area has no verified centre, returns `widened_to` and a notice; results add `ownership`, `category`, `naco_supported`, `source_note`.
- **Frontend:** centre page filters, widening notice, source note, "Phone not listed"; registration explains when an area has no local bodies yet; admin centre form fields optional.
- **Not changed:** donor rules (local body still required for donors), radius search, routes, template, alarms.

## 17. Change 004: local body (and town) optional for donors

Proposed; full details in `change-004-optional-local-body.md`.

- **Data:** a donor's `local_body_id` is absent when not chosen. Willingness locations use the placeholder `_` in `location_key` (`WILL#<district>#<taluk>#_#<town or "-">`) and in `area_sort` (`<taluk>#_#-#<donor_id>`), as centres do; the item has no `local_body_id`.
- **Rules:** `reference_service.validate_area(..., local_body_required=False)` for donors; a given local body must belong to the taluk; a town needs a local body. `null` on an update clears the local body.
- **API models:** `local_body_id` not required and nullable in `DonorCreateRequest`, `DonorUpdateRequest`, `AdminDonorUpdateRequest` and both willingness-location models (no `enum` lists with `null`).
- **Search:** unchanged ranking. A location without a local body matches at `taluk` (same taluk) or `district`; `location_from_index` maps `_` to `None`; the area label is "<taluk>, <district>".
- **Frontend:** local body "(optional)" on register, profile and admin donor forms; "Add area" needs district and taluk only.
