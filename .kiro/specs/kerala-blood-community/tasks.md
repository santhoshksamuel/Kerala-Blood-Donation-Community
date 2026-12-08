# Implementation Plan — Kerala Blood Donation Community Website (Phase 1)

**Status:** Stage 3 approved by the project owner. Stage 4 in progress.
**Inputs:** `requirements.md` (approved), `design.md` (approved).

## How to use this plan

- Tasks are grouped into the 17 areas you specified. Group numbers are for organisation. Tasks are executed in the order given in **Execution order** below, because some groups depend on later-numbered groups (for example, audit logging and the OTP core are needed by authentication).
- One task at a time. After each task I report the files created or modified, what was implemented and any deviation from the design, then wait for your confirmation.
- "Verified by" lists the checks run for that task. During Stage 4 these are limited to syntax checks (`python -m py_compile`), `sam validate` for template tasks, and small scripted checks. Full functional and integration testing happens in group 16 during Stage 5.
- No AWS resources are created and nothing is deployed in Stage 4. `sam validate` and `sam build` run locally only.
- References: `Req n.m` = requirements.md; `§n` = design.md.

### Execution order

1. Group 1 (1.1–1.6) — infrastructure foundation
2. Group 3 (3.1–3.8) — common utilities
3. Group 2 (2.1–2.10) — DynamoDB tables, repositories, seed data
4. Group 13 (13.1) — audit write service
5. Group 7 (7.1–7.3) — WhatsApp adapters, rate limiter, OTP core
6. Group 4 (4.1–4.5) — authentication and RBAC
7. Group 5 (5.1–5.6) — reference reads, donor registration and profile
8. Group 6 (6.1–6.2) — willingness locations
9. Group 7 (7.4–7.5) — seeker verification
10. Group 9 (9.1–9.2) — donations and suppression
11. Group 8 (8.1–8.5) — donor search
12. Group 10 (10.1–10.3) — blood centres
13. Group 13 (13.2) — audit queries
14. Group 11 (11.1–11.4, then 11.6, then 11.5) — administrator functions
15. Group 12 (12.1–12.4) — super administrator functions
16. Group 14 (14.1–14.13) — frontend
17. Group 15 (15.1–15.2) — API and frontend integration
18. Group 17 (17.1–17.3) — monitoring, deployer policy, frontend build script (Stage 4)
19. Group 16 (16.1–16.8) — testing (Stage 5)
20. Group 17 (17.4–17.5) — deployment documentation and final review (Stage 6)

### Task format

Each task lists: **ID and title**, **Description**, **Depends on**, **Files**, **Outcome**, **Acceptance criteria**, and the requirements it serves.

---

## 1. AWS Infrastructure Foundation

- [x] 1.1 Project skeleton
  - **Description:** Create the directory layout from design §3, a root `README.md` (purpose, layout, links to spec), `.gitignore` (`.aws-sam/`, `__pycache__/`, `.env*`, `samconfig.local.toml` local overrides, `frontend/js/config.js`), and an empty `backend/requirements.txt` with a comment explaining there are no third-party runtime dependencies.
  - **Depends on:** —
  - **Files:** `README.md`, `.gitignore`, `backend/requirements.txt`, `backend/{functions,services,services/whatsapp,repositories,utils}/__init__.py`, empty folders with `.gitkeep` where needed.
  - **Outcome:** Repository structure matches the approved layout.
  - **Acceptance criteria:** All design §3 folders exist; Python packages import with `backend/` as the code root (`PYTHONPATH=backend python -c "import utils, services, repositories, functions"`); no credentials or config values committed.
  - **Implementation note:** `backend/` is the Lambda code root, so modules import as top-level packages (`from utils import ...`), matching how Lambda loads `CodeUri: backend/`. There is no `backend/__init__.py`. The acceptance check was adjusted from `import backend.utils` accordingly.
  - _Requirements: 22.4_

- [x] 1.2 SAM template base: parameters, rules, KMS keys
  - **Description:** Create `infrastructure/template.yaml` with `Transform: AWS::Serverless-2016-10-31`, parameters from design §8.1, the `ap-south-1`-only rule, the rule blocking `OtpProviderMode=test` in `prod`, `Globals` (runtime `python3.13` after confirming it is a supported Lambda runtime, `arm64`, timeout, memory, env vars), and three KMS keys (`data`, `secrets`, `web`) with rotation and scoped key policies.
  - **Depends on:** 1.1
  - **Files:** `infrastructure/template.yaml`
  - **Outcome:** A valid base template with region enforcement and encryption keys.
  - **Acceptance criteria:** `sam validate --lint` passes; template contains no hardcoded account IDs, ARNs outside `${AWS::...}` substitutions, or secrets; region rule rejects any region other than `ap-south-1`.
  - **Implementation notes:**
    - `python3.13` confirmed as a supported Lambda runtime (AWS Lambda runtimes page; deprecation 30 Jun 2029). Kept as designed.
    - Only `EnvName` and `OtpProviderMode` are defined now. The other design §8.1 parameters are added by the tasks that use them (1.5, 1.6, 2.1), so the template never has unused parameters.
    - All three KMS keys have `DeletionPolicy: Retain`, so data and backups stay readable if the stack is deleted.
    - The `WebKey` statement for CloudFront is deferred to 1.5, where the distribution exists.
    - `cfn-lint` accepts `Ref AWS::Region` inside `Rules`. Whether CloudFormation enforces it at deploy time still has to be confirmed, with a read-only `aws cloudformation validate-template` call or at Stage 6.
  - _Requirements: 21.2, 21.12, 22.4_

- [x] 1.3 Secrets Manager secrets
  - **Description:** Add the secrets from design §7.7. `jwt-keys` and `peppers` use `GenerateSecretString` (structured JSON). `whatsapp-provider` is an empty placeholder. `test-otp` is created only when `EnvName != prod` (condition). All use the `secrets` KMS key.
  - **Depends on:** 1.2
  - **Files:** `infrastructure/template.yaml`
  - **Outcome:** Secrets are defined with generated values and no plaintext in the template.
  - **Acceptance criteria:** `sam validate --lint` passes; no secret value appears in the template; `test-otp` has a condition that excludes `prod`.
  - **Implementation notes (design §7.1 and §7.7 updated to match):**
    - `peppers` is split into `otp-pepper` and `mobile-pepper`, because `GenerateSecretString` generates one value per secret, so there are 5 secrets instead of 4. `mobile-pepper` is retained on stack deletion.
    - `jwt-keys` uses a flat JSON format (`current_kid`, `current_key`, `previous_*`) for the same reason.
    - The test OTP is generated randomly at deployment, not fixed in source.
    - Rotation is a manual runbook procedure (docs/DEPLOYMENT.md, Stage 6). No rotation Lambda is added.
    - For task 2.2: search page tokens must not expose `LastEvaluatedKey`, because it contains donor IDs (Req 8.8). They will be stored server-side on the seeker session, so no extra signing secret is needed.
  - _Requirements: 10.3, 11.1, 21.3_

- [x] 1.4 Environment parameter files
  - **Description:** Create per-environment SAM configuration with `region = "ap-south-1"`, stack names `kbdc-dev` / `kbdc-prod`, `confirm_changeset = true` and parameter overrides. These are configuration only; no deploy command is run.
  - **Depends on:** 1.2
  - **Files:** `infrastructure/parameters/dev.toml`, `infrastructure/parameters/prod.toml`
  - **Outcome:** Parameterised configuration per environment.
  - **Acceptance criteria:** Both files contain only parameters defined in the template; prod uses `OtpProviderMode=disabled` by default; region is `ap-south-1` everywhere.
  - **Implementation note:** `sam deploy` cannot read JSON parameter files, so the planned `dev.json` / `prod.json` + `samconfig.toml` became one SAM config file per environment, used with `sam <command> --config-file parameters/<env>.toml` from `infrastructure/`. Parameter values live in one place only. Each task that adds a template parameter also adds it to both files.
  - _Requirements: 21.12, 22.4_

- [x] 1.5 Frontend hosting: S3, OAC, CloudFront, security headers
  - **Description:** Add the web bucket (block public access, SSE-KMS with `web` key, versioning), Origin Access Control, bucket policy limited to the distribution, response headers policy (HSTS, CSP using the API domain, nosniff, frame DENY, referrer policy, permissions policy), and the distribution (default certificate, redirect-to-https, default root `index.html`, `PriceClass_200`). Output the CloudFront URL and bucket name.
  - **Depends on:** 1.2
  - **Files:** `infrastructure/template.yaml`
  - **Outcome:** Static hosting defined per design §8.2.
  - **Acceptance criteria:** `sam validate --lint` passes; bucket has no public access path; KMS key policy allows the CloudFront service principal for this distribution only; CSP has no `unsafe-inline`.
  - **Implementation notes:**
    - The bucket has an explicit name, `kbdc-<env>-web-<account-id>`, and the CloudFront origin domain is built with `!Sub`. This avoids a dependency cycle: bucket → WebKey, WebKey policy → distribution, distribution → bucket.
    - Added beyond the design: a bucket-policy deny for non-TLS requests, `BucketOwnerEnforced` (ACLs disabled), a lifecycle rule expiring old object versions after 30 days, and HTTP/2+3 with IPv6.
    - CSP `connect-src` temporarily allows `https://*.execute-api.ap-south-1.amazonaws.com`. Task 1.6 must narrow it to this stack's REST API.
    - CloudFront access logging is not enabled. It needs a logging bucket that the design did not include.
  - _Requirements: 20.1, 21.1, 21.2, 21.5, 21.11_

- [x] 1.6 API Gateway and WAF skeleton
  - **Description:** Add the REST API (REGIONAL) with stage, access log group (KMS, retention, no bodies), stage throttling, gateway responses (4xx/5xx with CORS and the standard error envelope), and the regional WAF web ACL with managed rule groups and rate-based rules from design §8.2, associated with the stage. Also narrow the CloudFront CSP `connect-src` from the 1.5 wildcard to this stack's API domain.
  - **Depends on:** 1.2
  - **Files:** `infrastructure/template.yaml`, `infrastructure/parameters/dev.toml`, `infrastructure/parameters/prod.toml`
  - **Outcome:** API entry point with throttling, logging and WAF, ready for routes.
  - **Acceptance criteria:** `sam validate --lint` passes; WAF scope is `REGIONAL`; no resource targets `us-east-1`; access log format excludes request bodies and query strings.
  - **Implementation notes:**
    - **Authorizers move to 4.1.** SAM authorizer definitions need the authorizer function ARNs, and those functions are created in 4.1.
    - **No routes yet.** API Gateway refuses to deploy a REST API with no methods, so this stack is not deployable until the first route task (4.5). Nothing is deployed in Stage 4 anyway.
    - **AllowedOrigin parameter.** CORS uses an `AllowedOrigin` parameter, defaulting to `https://not-configured.invalid`. It can't reference the CloudFront domain directly, because that creates a cycle: distribution → headers policy (CSP names the API) → API (CORS names the distribution). The first deploy uses the placeholder; a second deploy sets it to the `WebsiteUrl` output. The value is also passed to Lambda as `ALLOWED_ORIGIN`.
    - **Account-level logging role.** Added `ApiGatewayCloudWatchRole` and `AWS::ApiGateway::Account`, which API Gateway needs to write access logs. This is an account- and region-wide setting.
    - **Access log contents.** Logs record request ID, time, method, route template, status, latency, integration status, WAF status and authorizer error. They don't record source IP, path IDs, query strings or bodies. Execution logging and data trace are off.
    - **WAF.** IP reputation, common rule set and known bad inputs (all AWS managed), an OTP-path rate limit (`/otp` in the path), and a global per-IP rate limit. Rate-limit blocks return 429 with the standard JSON envelope. WAF request logging is not enabled; the design didn't include it.
    - **New parameters**, also in both toml files: `AllowedOrigin`, `LogRetentionDays` (dev 14, prod 90), `ApiThrottleRate`/`ApiThrottleBurst` (dev 10/20, prod 50/100), `WafOtpRateLimit` (100), `WafGlobalRateLimit` (2000). The method-level OTP throttles (`OtpThrottleRate`/`Burst`) are added with the OTP routes in 4.5 and 7.5.
  - _Requirements: 11.7, 21.7, 21.8, 21.12_

## 2. DynamoDB Schema and Access Layer

- [x] 2.1 DynamoDB table definitions
  - **Description:** Add the eight tables from design §5.3 with keys, GSIs and projections, on-demand billing, SSE with the `data` key, PITR, TTL on `security`, and deletion protection conditional on `prod`. Pass table names to functions as environment variables via `Globals`.
  - **Depends on:** 1.2
  - **Files:** `infrastructure/template.yaml`
  - **Outcome:** All tables and indexes defined.
  - **Acceptance criteria:** `sam validate --lint` passes; every GSI in design §5.3 is present with the listed key attributes; audit table has no TTL.
  - **Implementation notes:**
    - **Admin index projection.** The `donors.by-district` projection is `full_name`, `blood_group`, `availability`, `account_status`, `suppression_until`, `taluk_id` and `local_body_id`. Address, mobile, coordinates and questionnaire are deliberately excluded.
    - **`account_status` on donor records.** It is stored on donor items as the copy described in design §6.4.
    - **Generic keys.** The reference and security tables use `pk` / `sk` attribute names, as design §5.3 describes.
    - **Table names to Lambda.** All functions receive all eight table names as `TABLE_<NAME>` environment variables. Actual access is limited per function by IAM (design §8.5).
    - **Conditions.** `IsProd` was added, and `IsNotProd` now derives from it.
    - **Deletion protection.** Prod tables keep the default `DeletionPolicy`; deletion protection blocks accidental deletion and replacement. Dev tables can be deleted with the stack.
  - _Requirements: 21.2, 22.3, 22.5_

- [x] 2.2 Repository base
  - **Description:** Shared DynamoDB access: lazily created `boto3` client, table name lookup from env, type conversion, signed opaque pagination tokens (HMAC over `LastEvaluatedKey`), `transact_write` helper, and mapping of `ConditionalCheckFailedException` / `TransactionCanceledException` to `AppError` types.
  - **Depends on:** 3.1, 3.3, 3.6
  - **Files:** `backend/repositories/base.py`
  - **Outcome:** One consistent way for repositories to talk to DynamoDB.
  - **Acceptance criteria:** Module compiles; pagination tokens are rejected if tampered with; no table names hardcoded.
  - **Implementation notes:**
    - **Low-level client.** Uses the DynamoDB client with a built-in type converter instead of the `boto3` resource, so the same code runs locally (no `boto3` installed) and in Lambda.
    - **Number conversion.** Floats are stored as exact decimal strings. Integral numbers return as `int`, others as `float`. Empty sets, NaN and infinity are rejected.
    - **Error mapping.** A failed condition raises `ConditionFailed`, a subclass of `Conflict` (409), with per-item cancellation reasons for transactions. Repositories catch it and translate where needed, for example OTP "already used" becomes `OTP_INVALID`. A transaction conflict maps to `Conflict`, throttling to `ServiceUnavailable`, and anything else to `InternalError`. Only the error code is logged, never the DynamoDB message.
    - **Batch reads.** `batch_get` de-duplicates keys, reads in chunks of 100 with strongly consistent reads by default, and retries unprocessed keys with backoff five times.
    - **Query on GSIs.** `query` leaves out `ConsistentRead` on GSIs, which don't support it. `query_all` follows pages up to a cap.
    - **Page tokens** are bound to a query context string and a caller-supplied key of at least 32 bytes. Search does not use them; the search position is stored server-side on the seeker session (Req 8.8).
    - **Open item.** The design names no key for admin page tokens. I propose adding a `kbdc/<env>/page-token-key` secret in the first task that needs it (11.1), readable by the admin and super-admin functions only. This is to be confirmed then.
  - _Requirements: 21.9_

- [x] 2.3 Users repository
  - **Description:** Get by ID, find by `mobile_hash`, create account with mobile guard item in one transaction, update status/role with `token_version` increment, list staff (GSI).
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/users_repository.py`
  - **Outcome:** Account data access for AP-01 to AP-03.
  - **Acceptance criteria:** Creating a second account for the same mobile raises `CONFLICT`; no method logs the mobile number.
  - **Implementation notes:**
    - **Mobile lookup (deviation, design §5.4 AP-01 updated).** Lookups by mobile read the guard item `MOBILE#<mobile_hash>` with a strongly consistent read instead of querying the `by-mobile` GSI. A GSI is eventually consistent, so a just-created account could be missed and a second one attempted. The guard stores only `owner_user_id`, not the mobile number.
    - **Guard isolation.** Guard items can never be read or updated as accounts.
    - **Token invalidation.** `set_status`, `set_role` and `increment_token_version` each bump `token_version`. `set_role` adds or removes `staff_role`, so the sparse staff index stays correct.
    - **Helpers for later tasks:** `count_active_super_admins` (last-super-admin protection, 12.1), `status_update_op` and `create_account_ops` (transaction building blocks for 5.5 and 4.3).
    - **Missing accounts.** Updating an account that doesn't exist raises `NotFound` and creates nothing.
    - **Test fake.** A reusable in-memory DynamoDB fake, supporting conditions, updates, queries, GSIs and transactions, was written for these checks. It lives outside the repo for now; group 16 can move it into `tests/`.
  - _Requirements: 1, 2.7, 3.7, 18_

- [x] 2.4 Donors and donor-locations repositories
  - **Description:** Donor get/put/update with optimistic `version`; admin GSI queries; batch consistent get (chunked to 100). Locations: query by donor; replace set and update donor in one transaction; GSI queries for area (`begins_with`) and geo cells.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/donors_repository.py`, `backend/repositories/donor_locations_repository.py`
  - **Outcome:** Data access for AP-04 to AP-09.
  - **Acceptance criteria:** Version mismatch raises `CONFLICT`; location replacement uses a single `TransactWriteItems` call.
  - **Implementation notes:**
    - **Admin index keys.** `admin_district_key` and `admin_name_key` are maintained by the repository whenever `district_id` or `full_name` is written. They, `donor_id`, `version` and `created_at` can't be set by callers.
    - **Stale versions.** A stale version raises `Conflict` ("changed elsewhere, reload"); a missing donor raises `NotFound`. A failed update writes nothing.
    - **Atomic replace.** `replace_locations` combines deletes, puts and the donor's versioned update, plus optional profile fields (such as a blood-group change) and extra operations (such as an audit event), in one transaction. Concurrent replacements can't both succeed.
    - **Building blocks for 5.3:** `create_op` / `put_ops` let profile creation write the donor and its locations in one transaction.
    - **Input checks.** `location_key` rejects `#` in identifiers, so key segments can't be forged. Writes reject locations that belong to another donor and duplicate locations.
  - _Requirements: 4, 6.6, 8.12_

- [x] 2.5 Donations repository
  - **Description:** Query donor donations newest first; put donation and update donor `suppression_until` in one transaction; update/void donation in one transaction with donor update.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/donations_repository.py`
  - **Outcome:** Data access for AP-10 and donation writes.
  - **Acceptance criteria:** Donation and donor suppression are never written separately.
  - **Implementation notes:**
    - **Versioned donor update.** Every write also performs a versioned donor update in the same transaction, so two donations recorded at the same moment can't leave the wrong suppression date. One fails with `Conflict`, and the service (9.1/9.2) retries it.
    - **Date corrections.** Because the sort key contains the date, a date correction deletes the old item and writes the new one, with the same `donation_id`, in the same transaction.
    - **Voiding.** Voiding keeps the record with `status = voided`. The caller passes the recalculated suppression date, or `None` to remove it.
    - **Error messages.** A duplicate donation gets "This donation is already recorded." A missing donation gets `NotFound`. A stale profile version gets "changed elsewhere".
    - **No separate write path.** A static check confirms the module has no single-item write calls, so a donation can never be written without the donor update.
  - _Requirements: 12, 13_

- [x] 2.6 Security repository
  - **Description:** OTP challenge put (overwrite) and conditional updates (attempt increment, mark used, lock); seeker session create/get/revoke and conditional reveal-set update; refresh token put/get/delete; rate-limit counter increment with condition and TTL.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/security_repository.py`
  - **Outcome:** Data access for AP-11 to AP-14.
  - **Acceptance criteria:** "Mark used" succeeds only when `status = pending`; no method accepts or stores a plaintext OTP.
  - **Implementation notes:**
    - **Deterministic expiry.** All times are epoch seconds supplied by the caller. Expiry is enforced in every condition (`expires_at > :now`), not left to TTL.
    - **Attempt counting.** `record_attempt` counts the attempt before the OTP is compared, and only for the current, pending, unexpired challenge below its limit. Failed or parallel guesses therefore can't exceed `max_attempts`.
    - **Single use.** `mark_used` also requires the matching `challenge_id` and an unexpired challenge.
    - **Hash-only inputs.** `otp_hash`, `mobile_hash` and `token_hash` must be 64-character lower-case hex. A 6-digit OTP or raw phone number passed by mistake is rejected. A check confirmed no function has a parameter named `otp`, `code` or `pin`.
    - **Refresh rotation.** Rotation marks the old token `rotated`, keeping it until expiry so reuse can be detected, and writes the new token in one transaction.
    - **Revealed contacts.** `add_revealed` is optimistic: it succeeds only if the revealed set is still the size the caller read, and the session is active.
    - **Search position (deviation from design §6.2).** `set_search_state` stores the search position on the session instead of in a client page token, so donor IDs never reach the browser. Design §9.2's `page_token` becomes an opaque reference to this state, implemented in 8.2.
    - **Rate limits.** Counters never exceed `limit`. When blocked, they return `retry_after` in seconds. Subjects must already be hashes; IPs are hashed by the rate limiter (7.2).
    - **Test fake fix.** The in-memory fake had a bug with `if_not_exists`; it was fixed, and the 2.3–2.5 checks still pass.
  - _Requirements: 11_

- [x] 2.7 Centres repository
  - **Description:** Get/create/update with version; query `by-status-area` with optional prefix; query all verified.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/centres_repository.py`
  - **Outcome:** Data access for AP-15 to AP-17.
  - **Acceptance criteria:** Status changes update `status_area_key` in the same write.
  - **Implementation notes:**
    - **Derived index keys.** `status_area_key` and `area_sort` are always recomputed by the repository from the stored item plus the changes. Callers can't set them.
    - **Defaults and statuses.** New centres default to `pending`. The statuses are `pending`, `verified`, `rejected` and `revoked`.
    - **Area filters.** These must be hierarchical: a taluk filter requires a district, and a local-body filter requires both.
    - **Writes.** Writes run as transactions so the centre service (10.3) can add an audit event in the same write. A stale version raises `Conflict`, and a missing centre raises `NotFound`.
    - **Required fields.** Area and status fields can't be removed.
  - _Requirements: 14, 15_

- [x] 2.8 Reference repository
  - **Description:** Query by item type and parent; get single item; put/update reference items; get/put platform settings and questionnaire versions.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/reference_repository.py`
  - **Outcome:** Data access for AP-18, AP-19.
  - **Acceptance criteria:** No delete method exists for reference items (deactivate only).
  - **Implementation notes:**
    - **Types and lookups.** Types are `district`, `taluk`, `local_body`, `town`, `pin_mapping`, `blood_group` and `questionnaire`; the parent is required where the key needs it. Local bodies are filtered by `taluk_ids` (design §5.3).
    - **Deactivation.** Public lists hide items with `active = false`. `get_item` still returns them, so existing donors and centres keep resolving their references.
    - **Cache.** There's a 5-minute per-container cache, cleared on writes in the same container. Callers get copies, so they can't change the cache.
    - **Questionnaire.** The active questionnaire is the highest-numbered version with `active = true`.
    - **Settings.** Platform settings are stored as `values` on `SETTINGS/platform`, with a `version` and `updated_by`. Importing this module registers `load_settings` with `utils.config.get_settings` (task 3.3). `save_settings` uses optimistic locking and clears the settings cache.
    - **Extra writes.** Writes accept `extra_ops`, so the admin services (11.4, 12.2) can audit changes in the same transaction.
    - **No deletes.** A static check confirms there is no delete function or delete call in the module.
  - _Requirements: 16, 18.4_

- [x] 2.9 Audit repository
  - **Description:** Append event with `attribute_not_exists` condition; query by target, by day (GSI) and by actor (GSI) with category filter and pagination.
  - **Depends on:** 2.2
  - **Files:** `backend/repositories/audit_repository.py`
  - **Outcome:** Data access for AP-20.
  - **Acceptance criteria:** No update or delete method exists.
  - **Implementation notes:**
    - **Writes.** `append` raises on any failure, so contact disclosure can fail closed (A-16). `append_op` adds the event to another write's transaction.
    - **Validation.** Events are checked for required fields, known category and outcome, a `TYPE#id` target, a `YYYY-MM-DD` day, and an `event_sk` ending in the `audit_id`.
    - **Queries.** All queries return newest first. Categories can be filtered, which is how the admin view excludes `admin_mgmt` and `settings` (A-14, enforced in 13.2).
    - **Reserved words.** `day` and `target` are always aliased in expressions, because DynamoDB reserves a long list of words. The local fake doesn't check reserved words.
    - **No updates or deletes.** A static check confirms there are no update, delete or transaction-write calls.
  - _Requirements: 19.4_

- [x] 2.10 Development seed data script
  - **Description:** `scripts/seed_data.py --env dev` writes the standard eight blood groups, a small representative Kerala geography sample (a few districts, taluks, local bodies and towns, clearly labelled as sample data pending AD-003), default platform settings (design §7.8), a placeholder questionnaire version with **no medical questions** (structure only, pending AD-008), and a few test donor profiles using reserved test numbers. Refuses to run against `prod`. Creates no admin accounts (that is 12.4).
  - **Depends on:** 2.3, 2.4, 2.8
  - **Files:** `scripts/seed_data.py`, `scripts/seed/geography_sample.json`, `scripts/seed/test_donors.json`
  - **Outcome:** Repeatable dev seeding.
  - **Acceptance criteria:** Script exits with an error if `--env prod`; script is idempotent; seed files contain no real personal data and no credentials.
  - **Implementation notes:**
    - **What it seeds.** 8 blood groups, 3 sample districts (Thiruvananthapuram, Ernakulam, Kozhikode), 6 taluks, 6 local bodies, 3 towns, 4 PIN mappings, default settings, questionnaire v1 with no questions, and 4 test donors. The donors cover a searchable donor, a donor without contact consent, another blood group, and an unavailable donor. Every geography item is flagged `sample: true`.
    - **No coordinates.** Town reference points and coordinates are not seeded, because no coordinate source is approved yet (AD-001, OD-09).
    - **Dry run.** `--dry-run` prints the plan without AWS calls or `boto3`. A real run needs `pip install boto3` and dev credentials, and reads `kbdc/dev/mobile-pepper` from Secrets Manager. The region is fixed to `ap-south-1`.
    - **Test numbers.** The donors use the placeholder numbers `+9190000000NN`. Dev OTP mode `test` sends no messages, so these numbers are never contacted. Output masks the numbers.
    - **Location items.** These are built with the design §5.3 key layout inside the script for now. Task 6.1 moves that into `willingness_service`, and the script then calls it.
    - **Not run against AWS.** The script ran only as a dry run and against the in-memory fake.
  - _Requirements: 5.1, 16.7, Stage 4 seed data rules_

## 3. Backend Common Utilities

- [x] 3.1 Errors and HTTP responses
  - **Description:** `AppError` hierarchy with codes from design §4.4; response builder with JSON body, CORS headers and request ID; top-level handler wrapper that converts exceptions to the error envelope without stack traces.
  - **Depends on:** 1.1
  - **Files:** `backend/utils/errors.py`, `backend/utils/http.py`
  - **Outcome:** Consistent error handling for all handlers.
  - **Acceptance criteria:** Unknown exceptions return `INTERNAL_ERROR` with no exception text in the body.
  - **Implementation notes:**
    - `http.py` also has `parse_json_body`. It requires a JSON object, handles base64 bodies, and rejects bodies over 64 KB.
    - Unhandled exceptions are logged with type and stack locations (file:line:function) but no exception message, because messages can contain request data.
    - Responses add `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
    - CORS uses the fixed `ALLOWED_ORIGIN`; the request's `Origin` is never echoed back.
    - Until 3.2 adds the JSON logger, the `extra` log fields appear only with a formatter that includes them.
  - _Requirements: 2.5, 21.9_

- [x] 3.2 Privacy-conscious logging
  - **Description:** JSON logger with request ID; mobile masking; deny-list removal of `otp`, `token`, `authorization`, `refresh_token`, `address`, `lat`, `lng`; helper to emit CloudWatch Embedded Metric Format metrics.
  - **Depends on:** 1.1
  - **Files:** `backend/utils/logging.py`, `backend/utils/http.py` (now uses this logger and binds the request ID)
  - **Outcome:** Logs safe by default.
  - **Acceptance criteria:** A log call containing an `otp` key or a full mobile number produces output without the OTP and with the masked number.
  - **Implementation notes:**
    - **Removed keys.** The deny-list also covers secrets, peppers, JWT key fields, coordinates (`coords`, `residence_coords`, `ref_point`, `latitude`, `longitude`), raw `body`, `headers` and cookies, and any key ending in `token`.
    - **Phone fields.** Keys such as `mobile` and `phone` are always masked, whatever their format.
    - **Mobile masking.** Masking handles `+91`/`91`/`0` prefixes and the `98765 43210` grouping, and leaves PIN codes and dates alone.
    - **Exceptions.** Only the exception type is logged, never the message or traceback text.
    - **Request ID.** Stored in a `contextvars` variable. Code running in worker threads, such as the parallel geo-cell queries in 8.3, must bind it explicitly.
    - **Duplicate output.** The `kbdc` logger doesn't propagate to the Lambda root handler, so logs aren't printed twice.
  - _Requirements: 11.2, 19.3, 21.8_

- [x] 3.3 Configuration and secrets cache
  - **Description:** Typed access to environment variables; Secrets Manager reads with a 5-minute in-memory cache; platform settings read with 60-second cache and defaults/bounds from design §7.8.
  - **Depends on:** 3.1
  - **Files:** `backend/utils/config.py`
  - **Outcome:** One place for configuration.
  - **Acceptance criteria:** Missing required env var raises a clear startup error; secret values are never logged.
  - **Implementation notes:**
    - **Environment variable conventions.** Secrets are referenced through env vars holding the secret ARN, for example `SECRET_JWT_KEYS`, wired in the template by the function tasks. Tables use `TABLE_<NAME>` (task 2.1).
    - **Settings loading.** Stored settings are loaded through `register_settings_loader`, which the reference repository (2.8) registers, so `utils` doesn't depend on the data layer.
    - **Bad stored values.** A stored value outside its bounds is ignored in favour of the default. If settings can't be read at all, defaults are used, so OTP, reveal and radius limits are always enforced.
    - **Update validation.** `validate_settings_update` is shared with the settings service (12.2). It rejects unknown keys, booleans passed as numbers, `custom_radius_min_km` above the max, and host names that include a scheme.
    - **Four settings added**, needed by tasks 7.2, 11.3 and 13.1 (design §7.8 updated): `otp_per_ip_hour` (20), `verify_per_ip_hour` (50), `allow_residence_coordinates` (false, AD-002) and `audit_store_source_ip` (false, AD-013).
    - **Secret read failures** return 503 `SERVICE_UNAVAILABLE`. Only the env var name and error type are logged.
  - _Requirements: 21.3_

- [x] 3.4 Input validation
  - **Description:** Validators and schema helper from design §5.7: required/type/length/regex/enum, unknown-field rejection, Indian mobile normalisation to E.164, PIN, names, addresses, ISO dates, coordinates in the Kerala bounding box, HTTPS URL with host allow-list. Returns field → message maps.
  - **Depends on:** 3.1
  - **Files:** `backend/utils/validation.py`
  - **Outcome:** Reusable validation for every API.
  - **Acceptance criteria:** `9876543210`, `+919876543210`, `09876543210` normalise to `+919876543210`; `5876543210` is rejected; unknown body fields are rejected.
  - **Implementation notes:**
    - **Error reporting.** `validate(data, schema, partial=...)` reports every error at once. Nested paths look like `willingness_locations[1].taluk_id`. `partial=True` is for PUT updates.
    - **Mobile formats.** Besides the three acceptance formats, mobile numbers also accept `919876543210` and spaced or hyphenated forms.
    - **Text cleanup.** Text is NFC-normalised. Control characters, including newlines, become spaces, and whitespace is collapsed.
    - **Names.** Latin letters, including accented ones, are allowed, plus the Malayalam block and the ZWJ/ZWNJ joiners used in Malayalam spelling.
    - **Extra validators added for later tasks:** `indian_phone` (centre landlines with STD code, 10.3), `ref_id` (reference-data IDs), `uuid_str` (lower-case canonical), and `otp_code` (6 digits).
    - **HTTPS URLs.** Rejected: other schemes, user info, ports other than 443, whitespace or control characters, and hosts outside the allow-list, including look-alike suffixes such as `maps.google.com.evil.example`.
    - **Reference-data checks** (does the area exist? is it in the right hierarchy?) stay in `reference_service` (5.1).
  - _Requirements: 2.4, 2.5, 21.6_

- [x] 3.5 IST date utilities
  - **Description:** `today_ist()`, `parse_iso_date()`, `add_calendar_months(date, n)` with month-end clamping; `zoneinfo` with fixed +05:30 fallback.
  - **Depends on:** 1.1
  - **Files:** `backend/utils/dates.py`
  - **Outcome:** Correct calendar-month arithmetic in IST.
  - **Acceptance criteria:** 2026-11-30 + 3 → 2027-02-28; 2027-11-30 + 3 → 2028-02-29; 2026-03-31 + 3 → 2026-06-30; 2026-01-15 + 3 → 2026-04-15; no 90-day arithmetic anywhere.
  - **Implementation notes:**
    - **Additional helpers** for later tasks: `now_utc`, `utc_timestamp` (ISO with `Z`), `epoch_seconds` (TTL and JWT), `to_ist` / `ist_date`, which reject naive datetimes, and `format_iso_date`.
    - **Type checks.** `add_calendar_months` rejects datetimes and non-integer month counts.
    - **Time zone.** The local Windows Python has no IANA tz database, so the checks ran on the fixed +05:30 fallback. Lambda uses `zoneinfo`. Both give identical results, because IST has no daylight saving time.
  - _Requirements: 13.1–13.3_

- [x] 3.6 Crypto helpers
  - **Description:** OTP generation (`secrets.randbelow`), HMAC-SHA256 helpers for OTP hashes and mobile hashes, SHA-256 for refresh token storage, constant-time comparison, opaque token generation.
  - **Depends on:** 1.1
  - **Files:** `backend/utils/crypto.py`
  - **Outcome:** Single implementation of security primitives.
  - **Acceptance criteria:** OTPs are always 6 digits, zero-padded; comparisons use `hmac.compare_digest`; `random` module is not used.
  - **Implementation notes:**
    - **Short keys refused.** HMAC keys under 32 bytes are rejected, which protects against a misconfigured secret.
    - **E.164 only.** `mobile_hash` accepts E.164 numbers only, so hashes are always computed on the normalised form.
    - **IDs.** `new_uuid()` was added for record IDs.
    - **For task 8.1.** The per-session result shuffle (design §6.5) will order results by `HMAC(session_id, donor_id)` rather than `random.Random`. That keeps the backend free of the `random` module, and the order stays stable within a session.
  - _Requirements: 11.1, 11.9_

- [x] 3.7 Geo utilities
  - **Description:** Geohash encode; cells of precision 3/4 covering a circle's bounding box; haversine distance; display rounding to 5 km bands ("under 5 km", "about N km").
  - **Depends on:** 1.1
  - **Files:** `backend/utils/geo.py`
  - **Outcome:** Geospatial building blocks per design §5.5.
  - **Acceptance criteria:** Known geohash test vectors match; haversine Kochi–Thiruvananthapuram is about 170–176 km (great-circle; corrected from "195–205 km", which is road distance); a point inside the radius always lies in one of the returned cells.
  - **Implementation notes:**
    - **Bounding box** (design §5.5 updated). The box uses 110.574 km per degree of latitude, the smallest real value, instead of 111.32, plus a 1% margin. The longitude width is taken at the edge furthest from the equator, so the box never undercuts the circle.
    - **Cell counts measured from Kochi:**

      | Radius | Precision | Cells |
      |---|---|---|
      | 20 km | 4 | 6 |
      | 30 km | 4 | 10 |
      | 50 km | 4 | 28 |
      | 100 km | 3 | 4 |
      | 150 km | 3 | 9 |

    - **Cell limit.** `covering_cells` refuses more than 200 cells.
    - **Coverage check.** 14,000 random points inside the circle (5 origins × 7 radii, including edge points) were all found in a returned cell.
    - **Extra helper.** `geohash_bounds` (decode) was added for checks and admin tooling.
  - _Requirements: 9.4, 9.6_

- [x] 3.8 JWT utilities
  - **Description:** HS256 encode/decode with `kid`; strict validation of `alg`, signature, `iss`, `aud`, `typ`, `exp`, `nbf`, `iat` with 30 s skew; current/previous key support.
  - **Depends on:** 3.6
  - **Files:** `backend/utils/jwt.py`
  - **Outcome:** Token handling with no third-party library.
  - **Acceptance criteria:** Tokens with `alg=none`, wrong audience, wrong type, expired, future `nbf`, or tampered payload are rejected; a token signed with the previous key is accepted.
  - **Implementation notes:**
    - **Additional rejections:**
      - any `alg` other than exactly `HS256`;
      - a header `typ` other than `JWT`, and `crit` headers;
      - unknown `kid`;
      - duplicate JSON keys, which block claim-smuggling such as a second `typ`;
      - non-integer or boolean time claims;
      - a missing `jti`;
      - list-valued `aud`;
      - tokens over 2048 characters.
    - **Error reporting.** `TokenError` subclasses `Unauthenticated` (401). Its `reason` is for logs only.
    - **Issuing.** `issue()` always sets `iss`, `aud`, `typ`, `iat`, `nbf`, `exp` and a random `jti`, and refuses to let callers override them.
    - **Keys.** `SigningKeys.from_secret` reads the flat jwt-keys secret (task 1.3) and refuses keys under 32 characters.
    - **Header parsing.** `bearer_token()` parses the `Authorization` header.
  - _Requirements: 3.4, 3.5_

## 4. Authentication and RBAC

- [x] 4.1 Lambda authorizers
  - **Description:** `user_handler` and `seeker_handler` validate the bearer token with `utils/jwt.py` and return an IAM policy with context (`user_id`, `role`, `tv` or `session_id`). Create both authorizer functions and add the `UserAuthorizer` / `SeekerAuthorizer` definitions to `KbdcApi` `Auth.Authorizers` (moved here from 1.6). Caching disabled; IAM read access to `jwt-keys` only.
  - **Depends on:** 1.6, 3.8, 3.3
  - **Files:** `backend/functions/authorizer.py`, `infrastructure/template.yaml`
  - **Outcome:** Token validation at API Gateway.
  - **Acceptance criteria:** Invalid tokens produce `Unauthorized`; seeker tokens are rejected by the user authorizer and vice versa; `sam validate --lint` passes.
  - **Implementation notes:**
    - **Token claims.** Issuer `kbdc-<env>`. User tokens: audience `kbdc-api`, type `access`, claims `sub`/`role`/`tv`. Seeker tokens: audience `kbdc-seeker`, type `seeker`, claim `sid`. Token issuing in 4.3 and 7.4 must use these.
    - **Policy.** The policy allows only the exact `methodArn` called. Context is `{user_id, role, tv}` or `{session_id}`.
    - **Logging.** Denials log a reason code only, never the token or claims.
    - **Template.** Two functions (`kbdc-<env>-user-authorizer`, `kbdc-<env>-seeker-authorizer`), each with its own KMS-encrypted log group. Each may only read the `jwt-keys` secret and decrypt through Secrets Manager (`kms:ViaService`); neither has DynamoDB access.
    - **API wiring.** `KbdcApi` `Auth.Authorizers` defines both as TOKEN authorizers on the `Authorization` header, with result caching off (`ReauthorizeEvery: 0`). A header validation expression rejects non-`Bearer x.y.z` values before Lambda is invoked. There's no default authorizer, so each route names its authorizer explicitly.
  - _Requirements: 1.2, 1.4, 3.5_

- [x] 4.2 RBAC decorator
  - **Description:** `require_role(*roles)` reads authorizer context, loads the user record, checks `account_status`, `token_version` and stored role; returns 401/403; audits denied `/admin/*` calls.
  - **Depends on:** 2.3, 3.1, 13.1
  - **Files:** `backend/utils/rbac.py`
  - **Outcome:** Backend role enforcement for every protected handler.
  - **Acceptance criteria:** Role values in the request body or headers are ignored; a suspended user or stale `tv` gets 401; a donor calling an admin route gets 403 and an `ACCESS_DENIED` audit event.
  - **Implementation notes:**
    - **Usage.** `@api_handler` goes outermost, then `@require_role(...)`. The handler receives `caller` (`user_id`, stored `role`, `account`).
    - **Role match.** The token's role must also equal the stored role, so a token can't claim a role the account doesn't have.
    - **Denial audit.** `/admin` denials, including inactive and stale-token cases, are audited as `ACCESS_DENIED` (category `security`, target `ROUTE#<METHOD>:<route template>`). If writing that audit fails, the error is logged and the 403/401 still returned, never a 500.
    - **Seeker sessions.** `seeker_session_id(event)` reads the seeker session ID from the authorizer context only. Session revocation and expiry are checked in the seeker service (7.4).
    - **Context values.** Authorizer context values arrive as strings, and `tv` is parsed strictly.
  - _Requirements: 1.2, 1.5, 1.6, 3.7_

- [x] 4.3 Login OTP request and verify
  - **Description:** `auth_service.request_login_otp` and `verify_login_otp` using the OTP core (7.3). On success, find or create the account (role `donor`, guard item), issue access and refresh tokens with role-based lifetimes, and audit `LOGIN_SUCCEEDED`. Generic responses to avoid enumeration.
  - **Depends on:** 2.3, 2.6, 3.8, 7.3, 13.1
  - **Files:** `backend/services/auth_service.py`
  - **Outcome:** WhatsApp OTP login and account creation.
  - **Acceptance criteria:** A new number creates exactly one account; a suspended account cannot log in; response for a non-existent number is the same as for an existing one.
  - **Implementation notes:**
    - **Token lifetimes** (design §7.1): donor access 15 min, refresh 7 days; admin and super admin access 10 min, refresh 8 h. These are constants, not platform settings.
    - **Account creation.** A new account and its `ACCOUNT_CREATED` audit event are written in one transaction. If two logins for the same new number race, both resolve to the one account.
    - **Inactive accounts.** Suspended and deactivated accounts get 401 "This account cannot sign in. Please contact support." and a `LOGIN_REFUSED` audit event. Whether a deactivated donor can reactivate by logging in again isn't specified (Req 4.6, OD-12); it's refused until decided.
    - **Login response.** Returns `access_token`, `refresh_token`, `expires_in`, `role` and `has_donor_profile`. `issue_tokens` is shared with 4.4 refresh.
    - **Token compatibility.** The issued access tokens were checked against the user authorizer (4.1) and accepted with the correct context.
  - _Requirements: 2.1, 3.1–3.4, 3.7, 10.7_

- [x] 4.4 Token refresh and logout
  - **Description:** Refresh with rotation and reuse detection; logout deletes the refresh token and increments `token_version`.
  - **Depends on:** 4.3
  - **Files:** `backend/services/auth_service.py`
  - **Outcome:** Session lifecycle per design §7.4.
  - **Acceptance criteria:** A used refresh token cannot be used again; reuse revokes all user tokens; after logout, a previously issued access token fails the RBAC check.
  - **Implementation notes:**
    - **Refresh checks.** `refresh(token)` refuses tokens that are unknown, expired, malformed, from an older `token_version` (issued before a logout or status change), or belong to a suspended or deactivated account. All refusals use the message "Your session has ended. Please sign in again."
    - **Reuse detection.** Reusing an already-rotated token bumps the user's `token_version`, revoking every session including the legitimate newer one, and audits `REFRESH_TOKEN_REUSED`. If a concurrent refresh loses the rotation race, it's refused without revoking.
    - **Logout.** `logout(user_id, role, token)` deletes the presented refresh token only if it belongs to the caller, then bumps `token_version` (logout everywhere, OD-21) and audits `LOGOUT` with the caller's role.
    - **Sliding expiry.** Each refresh issues a new refresh token with a full lifetime: 7 days for donors, 8 hours for staff. There is no absolute maximum session length; none was specified.
    - **Refactor.** `_make_tokens` is shared by login and refresh. The 4.3 checks were re-run and pass.
  - _Requirements: 3.6_

- [x] 4.5 Auth handler and routes
  - **Description:** Handler for `POST /auth/otp`, `/auth/otp/verify`, `/auth/refresh`, `/auth/logout`; request models; method throttling for OTP routes; function IAM role per design §8.5.
  - **Depends on:** 4.1, 4.2, 4.4
  - **Files:** `backend/functions/auth_handler.py`, `infrastructure/template.yaml`, `infrastructure/parameters/{dev,prod}.toml`
  - **Outcome:** Auth API available in the template.
  - **Acceptance criteria:** `sam validate --lint` passes; IAM grants only the actions in design §8.5; OTP routes have the stricter throttling.
  - **Implementation notes:**
    - **Routes and responses.** `POST /auth/otp` returns 202, `/auth/otp/verify` 200, `/auth/refresh` 200 (all public), and `/auth/logout` 204 (`UserAuthorizer` + `require_role`). Unknown routes or methods return 404.
    - **Request models.** `OtpRequest`, `OtpVerifyRequest`, `RefreshRequest` and `LogoutRequest` validate bodies at API Gateway (`additionalProperties: false`, lengths). Lambda validates again.
    - **Throttling.** The OTP request route defaults to 5 rps / burst 10 and the verify route to 10 / 20 (dev: 2/5 and 5/10). New parameters `OtpThrottleRate`/`Burst` and `OtpVerifyThrottleRate`/`Burst` were added to both toml files.
    - **IAM.**
      - users: Get/Put/Update.
      - donors: Get.
      - security: Get/Put/Update/Delete.
      - reference: Get/Query (settings).
      - audit: Put only.
      - Data key: Decrypt/Encrypt/GenerateDataKey*/DescribeKey only via DynamoDB, which customer-managed table encryption requires (design §8.5 left KMS implicit).
      - Secrets: read only the jwt-keys, otp-pepper, mobile-pepper and whatsapp-provider secrets, plus test-otp outside prod.
    - **Settings loader (applies to every handler).** Each handler imports `repositories.reference_repository` so stored platform settings are loaded; otherwise defaults apply.
    - **Deployable stack.** With routes present, the stack is now structurally deployable (the 1.6 limitation is resolved). Nothing is deployed.
  - _Requirements: 3, 11.7, 21.4_

## 5. Donor Registration and Profile

- [x] 5.1 Reference service (reads and validation)
  - **Description:** Cached reads of districts, taluks, local bodies, towns, blood groups and the active questionnaire; validation helpers for area hierarchy, blood group and questionnaire answers.
  - **Depends on:** 2.8
  - **Files:** `backend/services/reference_service.py`
  - **Outcome:** Shared reference validation for donors, centres and search.
  - **Acceptance criteria:** A taluk from another district is rejected; an inactive blood group is rejected; answers to unknown question IDs are rejected.
  - **Implementation notes:**
    - **Public reads.** These return only active values and display fields (`id`/`name`, plus `type` for local bodies; `code`/`label` for blood groups).
    - **`validate_area`.** Checks district → taluk → local body (linked via `taluk_ids`) → town, and returns names for labels. `field_prefix` gives paths like `willingness_locations[1].taluk_id`. `allow_inactive=True` lets an existing record keep a value that was later deactivated (A-12).
    - **`area_label`.** Builds the most-specific-first label, for example "Kakkanad, Thrikkakara Municipality, Kanayannur, Ernakulam".
    - **`validate_pin_for_district`.** A PIN mapped to other districts is rejected. Unmapped PINs are accepted, because the PIN source is still open (AD-003).
    - **Questionnaire question types (design detail).** Questions are typed `yes_no`, `choice`, `text` or `number`, with `required`, `options`, `max_length` or `min`/`max`. No questions are defined in code (AD-008). Answers must target the active version; a stale version asks the user to reload. Checked using the real seed data plus a non-medical test structure.
  - _Requirements: 2.4, 5.2, 16.2, 16.4_

- [x] 5.2 Public reference endpoints
  - **Description:** Handler and routes for `GET /reference/districts`, `/taluks`, `/local-bodies`, `/towns`, `/blood-groups`, `/questionnaire`; only active values; IAM read-only on the reference table.
  - **Depends on:** 5.1, 1.6
  - **Files:** `backend/functions/reference_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Public reference API.
  - **Acceptance criteria:** Routes have no authorizer; inactive values are not returned; `sam validate --lint` passes.
  - **Implementation notes:**
    - **Responses.** List routes return `{"items": [...]}`. `/questionnaire` returns `{"questionnaire": {version, questions} | null}`.
    - **Query parameters.** `district_id` (taluks, local bodies), optional `taluk_id`, and `local_body_id` (towns) are validated in Lambda. A missing or malformed value returns a 400 field error. They are also declared as API Gateway request parameters.
    - **Browser caching.** Responses carry `Cache-Control: public, max-age=300`, since this is public, non-personal data. Combined with the 5-minute Lambda cache, a deactivated value can take up to about 10 minutes to disappear from users' screens.
    - **IAM.** `kbdc-<env>-reference` may only GetItem/Query the reference table and decrypt via DynamoDB. It has no secrets and no other tables.
  - _Requirements: 16.1, 16.2_

- [x] 5.3 Create donor profile
  - **Description:** `donor_service.create_profile`: validates all fields, mobile from the account, privacy notice acceptance, consents (unticked by default allowed), questionnaire; writes donor and willingness items (via 6.1) in one transaction; audits `DONOR_CREATED`.
  - **Depends on:** 2.4, 5.1, 6.1, 13.1
  - **Files:** `backend/services/donor_service.py`
  - **Outcome:** `POST /donors` business logic.
  - **Acceptance criteria:** Duplicate profile → `CONFLICT`; mobile in body is rejected as unknown field; field errors returned per field; no coordinates accepted from donor.
  - **Implementation notes:**
    - **Privacy notice field (design §9.2 updated).** The body requires `privacy_notice_accepted: true` in addition to `privacy_notice_version`, so acceptance is explicit.
    - **Combined errors.** Area, blood group, PIN/district, questionnaire, willingness and privacy errors are collected and returned together. Shape errors (unknown or missing fields, formats) are reported first, before the reference checks.
    - **Stored consents.** Each consent is stored as `{granted, at, notice_version}`. `privacy_notice` stores `{version, accepted_at}`.
    - **Single transaction.** The profile, willingness items and the `DONOR_CREATED` audit event are written together. The audit holds blood group, district, consent flags and notice version; no name, address or mobile.
    - **Shared helpers.** This module also provides `profile_view` (the `GET /donors/me` shape, reused by 5.4; adds `not_listed_reasons` for the dashboard, design §9.2 updated) and `is_searchable` (design §6.4). **Task 8.1 must import `is_searchable` from here rather than re-implement it.**
  - _Requirements: 2, 7.1, 7.2, 7.7_

- [x] 5.4 Read and update own profile, consent and availability
  - **Description:** `get_own_profile` (profile, locations, donations, `searchable`, `hidden_until`); `update_own_profile` with partial updates, optimistic locking, residence-coordinate reset on address/area change, consent events with notice version, blood group change re-indexing locations; audits sensitive changes and consent changes.
  - **Depends on:** 5.3, 6.1
  - **Files:** `backend/services/donor_service.py`
  - **Outcome:** `GET /donors/me` and `PUT /donors/me` logic.
  - **Acceptance criteria:** Consent withdrawal makes `searchable=false` immediately; address change clears `residence_coords.verified`; blood group change updates every location item in the same transaction.
  - **Implementation notes:**
    - **Request body.** `PUT /donors/me` requires `version` plus at least one of: `full_name`, `address`, `pin_code`, `district_id`, `taluk_id`, `local_body_id`, `blood_group`, `questionnaire`, `availability`, `listing_consent`, `contact_consent`, and optionally `privacy_notice_version`.
    - **Rejected fields.** `mobile` is rejected, because changing it isn't supported in Phase 1 (OD-05). `donor_id`, `role` and `residence_coords` are also rejected.
    - **Area and PIN.** Changing any area field re-validates the whole district → taluk → local body combination, and the PIN against the new district.
    - **Consent.** A consent change is stored as `{granted, at, notice_version}`. The notice version comes from the body, or from the accepted notice on file. Each change, including a re-grant, is audited as its own `CONSENT_CHANGED` event.
    - **Coordinates.** An address, PIN or area change keeps any residence coordinates but marks them `verified: false` with `unverified_at`.
    - **Audit.** `DONOR_UPDATED` lists the changed field names, with old/new values only for blood group and availability. It never records the name, address or mobile.
    - **Writes.** Nothing changed means nothing is written and the current profile is returned. A blood-group change goes through `replace_locations`, so every location is re-keyed in the same transaction as the profile and audit events.
    - **Ownership.** The profile is always the caller's own (`user_id` from the token). A `donor_id` in the body is rejected as an unknown field, and the other donor's profile was verified untouched.
  - _Requirements: 4.1–4.5, 4.7, 7.3–7.6_

- [x] 5.5 Deactivate own account
  - **Description:** `POST /donors/me/deactivate`: sets account status (user record and donor copy) to `deactivated`, increments `token_version`, invalidates refresh tokens, audits.
  - **Depends on:** 5.4, 4.4
  - **Files:** `backend/services/donor_service.py`
  - **Outcome:** Donor self-deactivation.
  - **Acceptance criteria:** Deactivated donor is excluded from search and cannot use existing tokens; profile data is retained.
  - **Implementation notes:**
    - **Confirmation.** The body requires `{"confirm": true}`; any other value or extra field is rejected and changes nothing. It backs up the frontend's confirmation step (14.7).
    - **Single transaction.** The account status change with `token_version` bump, the donor record's `account_status` copy, and the `ACCOUNT_DEACTIVATED` audit event are written together.
    - **Refresh tokens (deviation).** They are invalidated, not deleted. There's no index of refresh tokens per user, and the `token_version` bump already makes every one of them fail `refresh()`. Remaining records expire by TTL.
    - **Data kept.** Profile, locations and donation history are retained. Reactivation is not offered; see the open question in 4.3 (OD-12).
  - _Requirements: 4.6, 4.9, 4.10_

- [x] 5.6 Donor handler and routes
  - **Description:** Handler for `POST /donors`, `GET/PUT /donors/me`, `POST /donors/me/deactivate` (willingness and donation routes are added in 6.2 and 9.1); request models; IAM per design §8.5.
  - **Depends on:** 5.5, 4.2
  - **Files:** `backend/functions/donor_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Donor profile API in the template.
  - **Acceptance criteria:** All routes use the user authorizer and `require_role`; donor ID never read from the request; `sam validate --lint` passes.
  - **Implementation notes:**
    - **Roles.** All three roles may use these routes, because administrators may hold their own donor profile (design §7.3).
    - **Request models.** `DonorCreateRequest`, `DonorUpdateRequest` and `DeactivateRequest` reject extra properties, including inside each willingness location. The create model has no mobile or coordinate fields.
    - **IAM (design §8.5 updated).** The function needs no secrets, because the mobile number comes from the account record. It has no access to the security or centres tables, and donations are read-only (Query) until 9.1 adds Put.
    - **Ownership.** Path, query and body donor IDs are never used; the caller's own profile is always the one returned or changed.
  - _Requirements: 1.2, 4.8_

## 6. Donor Willingness Locations

- [x] 6.1 Willingness validation and index items
  - **Description:** `willingness_service`: validate each location against reference data, reject duplicates, enforce `max_willingness_locations`, require at least one; build index items (`location_key`, `bg_district`, `area_sort`, `area_label`, and geo keys only when verified coordinates exist).
  - **Depends on:** 5.1, 3.7
  - **Files:** `backend/services/willingness_service.py`, `scripts/seed_data.py` (switch its location-item builder to this service)
  - **Outcome:** Correct search index items from donor input.
  - **Acceptance criteria:** Duplicate or over-limit lists rejected; items without verified coordinates have no geo keys.
  - **Implementation notes:**
    - **Order change.** Done before 5.3, because 5.3 depends on it, to keep one task at a time.
    - **Validation.** `validate_locations` checks each item's shape and reference data independently, so every problem across the list is reported in one response. It returns entries with `area_label`.
    - **Coordinates and geo keys.** `build_items` keeps admin-verified coordinates (`lat`, `lng`, `coords_source`, `coords_verified_by`, `coords_verified_at`) on unchanged locations. Geo keys are written only when `coords_verified_at` is present; coordinates without verification produce no geo keys.
    - **Helpers for later tasks.** `rekey_for_blood_group` (blood-group change, 5.4) and `with_verified_coordinates` / `without_coordinates` (admin coordinates, 11.3).
    - **Seed script.** `scripts/seed_data.py` now uses `validate_locations` and `build_items`; its own builder was removed, and the 2.10 checks were re-run and pass.
  - _Requirements: 6.1–6.5, 9.3_

- [x] 6.2 Replace willingness locations endpoint
  - **Description:** `PUT /donors/me/willingness-locations`: atomic replace via 2.4, preserving admin-verified coordinates for unchanged locations; audit `WILLINGNESS_UPDATED`; add route and model.
  - **Depends on:** 6.1, 5.6
  - **Files:** `backend/services/willingness_service.py`, `backend/functions/donor_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Donors can manage willingness locations.
  - **Acceptance criteria:** Replacement happens in one transaction; version mismatch → 409; `sam validate --lint` passes.
  - _Requirements: 6.6, 6.7_
  - **Implementation notes:** `willingness_service.view()` and `replace_for_donor()`; body `{version, locations}` → `{willingness_locations, version}`. One `TransactWriteItems` deletes removed items, puts the new set, bumps the profile version (condition) and appends `WILLINGNESS_UPDATED` (details: `count`, `added`, `removed` only). Route added to `donor_handler.py`; `WillingnessReplaceRequest` model (closed, 1–20 items, no coordinates) and `ReplaceWillingness` event (UserAuthorizer, ValidateBody) added to the template. No IAM change needed (Query/Put/Delete on donor-locations, Update on donors already granted). Checks: `sam validate --lint` dev and prod pass; 6.2 check 28/28; regressions 6.1, 5.3–5.6 and parameter check pass (5.6 check updated to expect five donor routes).

## 7. WhatsApp OTP Integration

- [x] 7.1 WhatsApp provider adapters
  - **Description:** `OtpSender` interface; `disabled` (raises service unavailable); `test_mode` (non-prod only, sends nothing, works only for allow-listed numbers with the OTP from the `test-otp` secret); factory reading `OTP_PROVIDER_MODE` and refusing `test` in prod. `whatsapp` mode returns "not configured" until AD-004 is decided.
  - **Depends on:** 3.1, 3.3
  - **Files:** `backend/services/whatsapp/{base,disabled,test_mode,factory}.py`
  - **Outcome:** Pluggable delivery with no invented provider details.
  - **Acceptance criteria:** No provider URL, template name or credential in code; `test` mode in prod raises at startup; no OTP in any log or exception.
  - **Implementation notes:**
    - **Interface.** `OtpSender` has `send_otp(mobile_e164, otp, purpose) -> provider_ref` and `fixed_otp(mobile)`. Only test mode returns a fixed OTP. The OTP core (7.3) must use `fixed_otp` when it returns a value.
    - **Test mode.** Only numbers listed in `allowed_numbers` in the `kbdc/<env>/test-otp` secret work, and they use that secret's random `otp`. Every other number gets "service unavailable", the same as a failed delivery. An operator adds test numbers to the secret; none are pre-filled. Test mode is referenced through the `SECRET_TEST_OTP` env var, which is wired in 4.5/7.5.
    - **Not-configured mode.** `whatsapp` mode returns "not configured" (logged reason `provider_not_configured`) until AD-004 is decided. Nothing pretends to succeed.
    - **Code scans.** No URLs, provider hosts, template names, tokens or keys, and no SMS/email fallback code.
  - _Requirements: 10.1–10.4_

- [x] 7.2 Rate limiter
  - **Description:** Fixed-window counters per scope (`otp_mobile_hour`, `otp_mobile_day`, `otp_ip_hour`, `verify_ip_hour`, `reveal_mobile_day`) using 2.6, with limits from settings; returns `retry_after_seconds`.
  - **Depends on:** 2.6, 3.3
  - **Files:** `backend/services/rate_limiter.py`, `backend/repositories/security_repository.py` (added `amount` to `increment_counter`, and `get_counter`)
  - **Outcome:** Application-level throttling.
  - **Acceptance criteria:** Exceeding a limit raises `RATE_LIMITED` with retry time; counters expire via TTL.
  - **Implementation notes:**
    - **Per-purpose limits.** Per-mobile OTP limits are kept separately for `login` and `seeker` (design §7.5).
    - **Order of checks.** The IP limit is checked first, so one source can't spread requests over many numbers.
    - **IP privacy.** Source IPs are never stored. The subject is `HMAC(otp_pepper, "ip:" + ip)`, because a plain hash of an IPv4 address can be reversed by trying all 2^32 values. The pepper comes from `SECRET_OTP_PEPPER`.
    - **Contact reveals.** `consume_reveals(mobile_hash, n)` counts n contacts at once and refuses, counting nothing, if the daily limit would be exceeded. `remaining_reveals` lets search (8.4) cap its results instead of failing.
    - **Repository change.** `increment_counter` now takes `amount`. It still never exceeds `limit`, because the condition is `count <= limit - amount`. The 2.6 checks were re-run and pass.
    - **Monitoring.** Blocked requests are logged with their scope and emit the `RateLimited` metric.
  - _Requirements: 11.6, 11.7, 8.9_

- [x] 7.3 OTP core service
  - **Description:** `otp_service.issue(purpose, mobile, ip)` and `verify(purpose, mobile, otp, ip)`: resend interval, rate limits, generation, HMAC hashing with challenge ID, overwrite of previous challenge, provider call, attempt counting, lock at max attempts, single-use mark, expiry check in code, metrics.
  - **Depends on:** 7.1, 7.2, 3.6
  - **Files:** `backend/services/otp_service.py`
  - **Outcome:** Shared OTP lifecycle for login and seeker flows.
  - **Acceptance criteria:** Expired, used, locked and wrong OTPs all return `OTP_INVALID`; a new issue invalidates the previous OTP; plaintext OTP is not stored or logged.
  - **Implementation notes:**
    - **Issue flow.** Order: resend-interval check, rate limits, generate (or use the test-mode fixed OTP), store the hash, deliver.
    - **Delivery failure.** If delivery fails, the new challenge is locked, so it can't be used and doesn't trigger the resend wait. `OtpDeliveryFailure` is emitted and the error returned. There is no fallback channel.
    - **Verify flow.** The attempt is counted before comparison, so guesses can't exceed `max_attempts`. Hashes are compared in constant time. Reaching the limit locks the challenge. Success marks the challenge used, so a second use, including a concurrent one, fails.
    - **One error message.** Every failure (wrong, expired, used, locked, replaced, unknown number or malformed code) raises `OtpInvalid` with the same message.
    - **No enumeration.** The `issue` response is identical for any valid number and never includes the OTP.
    - **Invalid mobile.** An invalid mobile raises `VALIDATION_ERROR` on the `mobile` field.
    - **Secrets.** Pepper env vars are `SECRET_OTP_PEPPER` and `SECRET_MOBILE_PEPPER`, wired in the template with the functions (4.5, 7.5).
    - **Metrics.** `OtpRequested`, `OtpVerified`, `OtpFailed` and `OtpDeliveryFailure`, each with a `Purpose` dimension.
  - _Requirements: 11.1–11.9, 11.12_

- [x] 7.4 Seeker verification service
  - **Description:** `seeker_service`: request and verify seeker OTP (purpose `seeker`), create session item with expiry from settings, issue seeker JWT bound to `session_id`, end session; audit `SEEKER_VERIFIED`.
  - **Depends on:** 7.3, 3.8, 13.1
  - **Files:** `backend/services/seeker_service.py`
  - **Outcome:** Verified seeker sessions.
  - **Acceptance criteria:** Seeker token has `aud=kbdc-seeker`, `typ=seeker`; revoked or expired sessions are rejected by `load_active_session`.
  - _Requirements: 10.5, 10.6, 11.10_
  - **Implementation notes:** `request_otp`, `verify_otp` → `{seeker_token, expires_in, contacts_remaining}`, `load_active_session(session_id, now=)` (consistent read; revoked, expired, unknown or malformed → `Unauthenticated`), `end_session` (sets `revoked`, idempotent), `contacts_remaining(session, now=)` = min(`reveal_per_session` − revealed, daily mobile allowance). Token and stored session share one lifetime from `seeker_session_minutes`; token claim is `sid` only. Session stores `challenge_id` (binding to the verification record, Req 11.10) and the mobile hash, never the number. `SEEKER_VERIFIED` audited (category `security`, actor = session ID, role `seeker`, target `SEEKER#<sid>`). Ending a session is not audited (not required by the task). Checks: 7.4 check 26/26; regressions 7.3, 4.1, 4.3, 4.4 pass.

- [x] 7.5 Seeker OTP handler and routes
  - **Description:** Handler for `POST /search/otp`, `/search/otp/verify` (public) and `/search/session/end` (seeker authorizer); models; method throttling; IAM per design §8.5.
  - **Depends on:** 7.4, 4.1
  - **Files:** `backend/functions/seeker_otp_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Seeker verification API.
  - **Acceptance criteria:** OTP routes have stricter throttling; `sam validate --lint` passes.
  - _Requirements: 10, 11.7_
  - **Implementation notes:** `seeker_otp_handler.py` (imports `repositories.reference_repository`); OTP routes reuse the `OtpRequest` / `OtpVerifyRequest` models; `/search/session/end` has no body, uses `SeekerAuthorizer`, takes the session ID from the authorizer context only and returns 204. Method throttling for `/~1search~1otp` and `/~1search~1otp~1verify` uses the same OTP parameters as login. `SeekerOtpFunction` IAM: security Get/Put/Update, reference Get/Query (settings), audit Put, DataKey via DynamoDB, five secrets (test-otp non-prod only); no users/donors access. Design §8.5 rows for `auth` and `seeker-otp` updated to list the settings read. Checks: `sam validate --lint` dev and prod pass; 7.5 check 25/25; regressions 7.4, 4.1, 4.5, 5.2, 5.6, 6.2 and parameter check pass (4.5 check's fixed model count replaced by a per-model check).

## 8. Donor Search

- [x] 8.1 Searchable filter and result shaping
  - **Description:** Use `donor_service.is_searchable()` (design §6.4, implemented in 5.3); result shaping to name, phone, area, match type, distance band only; ranking tiers and per-session seeded shuffle per design §6.5; de-duplication per donor.
  - **Depends on:** 3.5, 3.7
  - **Files:** `backend/services/search_service.py`
  - **Outcome:** Single source of truth for who appears and what is shown.
  - **Acceptance criteria:** Donors missing either consent, unavailable, inactive, or with `today_ist < suppression_until` are excluded; a donor with `suppression_until == today` is included; output contains no ID, address, PIN or coordinates.
  - _Requirements: 8.4, 8.6–8.8, 13.4, BR-001, BR-003_
  - **Implementation notes:** `search_service`: `AreaCriteria`, `Candidate`, `area_tier` (town > local_body > taluk > district; first mismatch stops; a location with no town is a local-body match), `best_matches` (one candidate per donor: best tier, then shortest distance; radius beats area), `searchable_only` (calls `donor_service.is_searchable`), `rank` (radius by distance, then tiers, shuffled within a tier by `HMAC(sha256(session_id), donor_id)`), `shape` / `shape_results` → `{name, phone, area, match: radius|area, distance}`; distance band only for radius matches. **Open (needed by 8.2):** the donors table has no phone number and design §8.5 gives `search` no users-table access, so `shape_results` takes a `phones` map from the caller; the source is to be decided by the user. Check: 8.1 check 33/33.

- [x] 8.2 Area search
  - **Description:** Query `by-area` with the most specific prefix the seeker provided; batch-load profiles with consistent reads; apply filter and ranking; paginate with signed page token bound to the session.
  - **Depends on:** 8.1, 2.4
  - **Files:** `backend/services/search_service.py`
  - **Outcome:** Blood group + district/taluk/local body/town search.
  - **Acceptance criteria:** District is required when no radius is given; empty results return a clear message without hinting at hidden donors; exact blood group match only.
  - _Requirements: 8.2, 8.3, 8.5, 8.11, 8.12_
  - **Implementation notes:** `area_search(session, body, now=, today=)` → `{results, notices, next_page_token, message?}` plus internal `_shown_donor_ids` for 8.4 (the handler must strip it). `validate_area_criteria` checks a partial hierarchy (district required; local body needs taluk; town needs local body). **Deviation:** queries the whole `<blood_group>#<district>` partition instead of the most specific prefix, so broader matches follow specific ones (Req 8.6, BR-005); capped at 2,000 items with `RESULTS_TRUNCATED`. Area IDs come from `bg_district` / `area_sort` because the `by-area` GSI projects only keys, `area_label`, `lat`, `lng` (the check strips items to that projection). Paging: ranked list (compact form) stored in `search_state` on the session; `page_token` is a random value checked in constant time against the stored state and a criteria fingerprint; page size 10. Profiles are read with consistent BatchGet per page, so changes between pages apply (Req 8.12). Phone comes from the donor profile. **Decision B (user, after 8.1):** `mobile` is copied from the account onto the donor profile at creation (`donor_service.create_profile`, `seed_data.py`) and cannot be changed by updates (`donors_repository._IMMUTABLE`); design §5.3 T2 updated. Checks: 8.2 check 36/36 (repeated runs); 8.1, 2.4, 2.10, 5.3 (assertion updated for decision B), 5.4–5.6, 6.2, 9.1, 9.2 pass.

- [x] 8.3 Radius search with area fallback
  - **Description:** Validate radius (fixed options or custom within settings); resolve origin from a verified town `ref_point`; if `radius_search_enabled` is off or origin unverified, fall back to area search with notice; otherwise query geo cells in parallel, haversine filter, sort by distance, then append area matches for donors without coordinates; candidate cap and `RESULTS_TRUNCATED` notice.
  - **Depends on:** 8.2, 3.7
  - **Files:** `backend/services/search_service.py`
  - **Outcome:** Radius search per design §5.5.
  - **Acceptance criteria:** No distance shown for area matches; raw coordinates in the request are rejected; custom radius outside bounds → 400; fallback notice present when applicable.
  - _Requirements: 9.1–9.7, 9.9_
  - **Implementation notes:** `search(session, body, now=, today=)` now serves both modes (`area_search` kept as an alias). `radius = {km, origin_town_id}` (closed object). `validate_radius_km`: 20/30/50/100 or `custom_radius_min_km`..`custom_radius_max_km`. `verified_origin`: town `ref_point` must be `verified` and inside the Kerala box (8–13 N, 74.5–77.5 E). `RADIUS_DISABLED` when the setting is off; `RADIUS_FALLBACK_AREA` when the origin is unverified, missing or outside Kerala; both fall back to area search with the origin town as the area. Radius: `covering_cells` → parallel `query_geo_cell` (8 workers, request ID bound in each worker) → haversine ≤ R → radius tier by distance; area matches appended only for locations without verified coordinates (Req 9.5); geo candidates capped at 2,000 with `RESULTS_TRUNCATED`. Paging fingerprint includes the radius. **Deviation:** a radius request must also carry `district_id`, `taluk_id` and `local_body_id` of the origin town (towns are stored under their local body), and `town_id` must be absent or equal to the origin; Req 8.2 allows a radius search without a district. Checks: 8.3 check 30/30 (GSI projections simulated); 8.1 and 8.2 pass.

- [x] 8.4 Contact-reveal limits and disclosure audit
  - **Description:** Cap results to remaining reveals; write `CONTACT_DISCLOSED` audit event before returning; then conditionally add donor IDs to the session's revealed set and increment the per-mobile daily counter; fail closed if the audit write fails.
  - **Depends on:** 8.2, 7.2, 13.1
  - **Files:** `backend/services/search_service.py`
  - **Outcome:** Limited, audited disclosure.
  - **Acceptance criteria:** Re-showing an already revealed donor does not consume allowance; limit reached → 429; audit failure → no contacts returned.
  - _Requirements: 8.9, 8.10, 19.6_
  - **Implementation notes:** Allowance = `seeker_service.contacts_remaining(session)` (min of session and daily allowance). `next_page` shows already-revealed donors freely and new donors only while allowance lasts, stopping *before* the blocked donor so a later page resumes there; a page that would show nothing because of the limit → 429. For a page with results: `CONTACT_DISCLOSED` (category `contact`, actor = session, details `donor_ids`, `new_donor_ids`, `count`, search criteria) is written first and an audit failure returns an error with nothing revealed, counted or paged; then `record_reveals` counts new donors against the mobile's daily limit and adds them to the session's revealed set (conditional on its size; on a lost race re-read and retry once; over the limit → 429). Paging state is saved only after this. Response gains `contacts_remaining`. Trade-off: if the revealed-set update loses a race beyond the limit, the daily count already taken is kept (errs towards using allowance, never towards over-disclosure). Re-shows are audited again. Checks: 8.4 check 18/18 with default limits; 8.2 and 8.3 checks now run with raised limits and one mobile hash per session; 8.1–8.3 pass.

- [x] 8.5 Search handler and route
  - **Description:** Handler for `POST /donors/search` with the seeker authorizer; loads and checks the session; request model; IAM per design §8.5; 512 MB memory.
  - **Depends on:** 8.3, 8.4, 7.5
  - **Files:** `backend/functions/search_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Search API.
  - **Acceptance criteria:** No user token accepted; no session → 401; `sam validate --lint` passes.
  - _Requirements: 8.1, BR-008_
  - **Implementation notes:** `search_handler.py` (imports `repositories.reference_repository`): session ID from the seeker authorizer context, `seeker_service.load_active_session` (consistent read; revoked/expired/unknown → 401), `search_service.search`, internal `_shown_donor_ids` stripped. Template: `SearchRequest` model (closed at top level and in `radius`; no coordinates; district checked in Lambda), `SearchFunction` (512 MB, own log group, `SeekerAuthorizer`, ValidateBody). IAM: donors `BatchGetItem`; `Query` on `by-area`, `by-geo3`, `by-geo4` only; security `GetItem`/`UpdateItem`; reference read; audit `PutItem`; DataKey via DynamoDB; no secrets, no users/donations/centres. Checks: `sam validate --lint` dev and prod pass; 8.5 check 24/24; regressions 4.5, 5.6, 7.5, 8.4 and parameter check pass.

## 9. Donation Records and Cooldown

- [x] 9.1 Donor self-reported donation
  - **Description:** `donation_service.record(donor_id, date, source="donor", actor)`: validate date (not future IST), compute suppression with `add_calendar_months`, transaction with donor `suppression_until`, audit `DONATION_RECORDED`; add `POST /donors/me/donations` route and model.
  - **Depends on:** 2.5, 3.5, 5.6, 13.1
  - **Files:** `backend/services/donation_service.py`, `backend/functions/donor_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Donors can report donations; suppression applies immediately (A-07).
  - **Acceptance criteria:** Future date → 400; `suppression_until` equals donation date + 3 calendar months; latest end date wins when several donations exist.
  - _Requirements: 12.1, 12.3–12.5, 12.7, 13.1–13.6_
  - **Implementation notes:** `donation_service`: `suppression_end`, `latest_suppression` (non-voided only; reused by 9.2), `record(donor_id, date, source=, actor_id=, actor_role=, today=, now=)`, `report_own(account, body)`. One transaction writes the donation, the donor's `suppression_until` (versioned) and `DONATION_RECORDED` (category `donation`); a version race is retried once with fresh data. No lower date bound (OD-13 default). Response `{donation_id, donation_date, suppression_until}` (design §9 plus the date). Added: a second non-voided donation on the same date is refused with 409, to stop double submissions. Template: `DonationReportRequest` model (closed, date pattern), `ReportDonation` event (UserAuthorizer, ValidateBody), `DonorFunction` donations IAM now Query + PutItem (no Update/Delete, A-06). Checks: `sam validate --lint` dev and prod pass; 9.1 check 27/27; regressions 2.5, 5.3–5.6, 6.2, 4.5, 7.5 and parameter check pass (5.6 check updated for the sixth route and the donations PutItem).

- [x] 9.2 Admin record, correct and void donations (service)
  - **Description:** Admin record (source `admin`), correct date (recalculate), void; recompute donor `suppression_until` across non-voided donations; audit with old/new values. Routes are added in 11.6.
  - **Depends on:** 9.1
  - **Files:** `backend/services/donation_service.py`
  - **Outcome:** Admin donation management logic.
  - **Acceptance criteria:** Correcting a donation recalculates suppression; voiding the only donation clears suppression; donors cannot call these functions (enforced in 11.6 routes).
  - _Requirements: 12.2, 12.6, 13.8_
  - **Implementation notes:** `admin_record(account, donor_id, body)` (body `{donation_date}`, source `admin`) and `admin_update(account, donor_id, donation_id, body)` with body `{"action": "correct", "donation_date", "reason"}` or `{"action": "void", "reason"}`; both return the donation view. One transaction replaces the donation (same ID; date change deletes and re-puts because the date is in the sort key), sets or removes the donor's `suppression_until` (latest over non-voided, versioned) and writes `DONATION_CORRECTED` / `DONATION_VOIDED` with old/new date, end date, status, donor end date and reason. Voided records are kept and cannot be changed (409); correcting onto another donation's date is 409; same date or a future date is 400. Version race retried once. Both functions also refuse non-admin callers (`Forbidden`) as a second layer behind the 11.6 routes. `reason` (3–300 chars) is required for corrections and voids: an addition so each change has a recorded justification (user to confirm). `record()` gained `not_found_message` so admins see "Donor not found." Checks: 9.2 check 36/36; regressions 9.1, 2.5, 5.6 pass.

## 10. Blood Centre Directory

- [x] 10.1 Public centre directory service
  - **Description:** `centre_service.list_public`: verified centres only; area filter by prefix; optional radius with verified origin and centre coordinates; fallback notice; 60-second cache of verified centres.
  - **Depends on:** 2.7, 3.7, 5.1
  - **Files:** `backend/services/centre_service.py`
  - **Outcome:** Directory logic per design §5.6.
  - **Acceptance criteria:** Non-verified centres never returned; no distance for centres without verified coordinates.
  - _Requirements: 14.1–14.4, 14.7, BR-010_
  - **Implementation notes:** `centre_service.list_public(query, now=)` → `{results, notices, message?}`; each result `centre_id, name, address, phone, authorisation_status, directions_url, distance`. All verified centres read once (`list_all_verified`, max 5,000) and cached 60 s per container; status re-checked on read; area filter (district → taluk → local body) applied in memory instead of a key-prefix query, since the cached list already holds every verified centre. Radius reuses `search_service` (`validate_radius_km`, `verified_origin`, `validate_area_criteria`, `RADIUS_DISABLED` / `RADIUS_FALLBACK_AREA`): verified-coordinate centres within R by distance, then centres without verified coordinates in the selected area with no distance. As in 8.3, a radius query must include the origin's district, taluk and local body. Query keys are closed (unknown parameters → 400). Check: 10.1 check 32/32.

- [x] 10.2 Centres handler and route
  - **Description:** `GET /centres` (public); query parameter validation; IAM read-only on centres and reference tables.
  - **Depends on:** 10.1, 1.6
  - **Files:** `backend/functions/centre_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Public directory API.
  - **Acceptance criteria:** `sam validate --lint` passes; response contains name, address, phone, status, directions URL.
  - _Requirements: 14.2, 14.8_
  - **Implementation notes:** `centre_handler.py` (imports `repositories.reference_repository`): public `GET /centres`; empty query values mean "not selected"; repeated parameters → 400; other validation in `centre_service` (unknown parameters → 400); `Cache-Control: public, max-age=60`, matching the server-side cache. Template: `CentresFunction` with its own log group, public `ListCentres` event with the five query parameters declared optional. IAM: centres `Query` on the `by-status-area` index only, reference `GetItem`/`Query`, KMS `Decrypt`/`DescribeKey` via DynamoDB; no writes, no other tables, no secrets. Design §8.5 `centres` row updated (T7 GetItem added for settings and the origin town). Checks: `sam validate --lint` dev and prod pass; 10.2 check 18/18; 10.1, 4.5, 8.5 and parameter check pass.

- [x] 10.3 Centre management service
  - **Description:** Create/update centres with validation (geography, PIN, phone, directions URL allow-list, optional admin coordinates); verify/de-verify recording `verified_by`, `verified_at`, evidence; audit each change. Routes in 11.5.
  - **Depends on:** 10.1, 13.1
  - **Files:** `backend/services/centre_service.py`
  - **Outcome:** Admin centre logic.
  - **Acceptance criteria:** Non-HTTPS or non-allow-listed directions URL rejected; verification without evidence reference rejected.
  - _Requirements: 14.6, 15_
  - **Implementation notes:** `centre_service.create_centre(account, body)`, `update_centre(account, centre_id, body)` (body includes `version`), `get_for_admin`, `admin_view` (index keys hidden). New centres are always `pending`. Status transitions: pending → verified/rejected; verified → revoked; rejected or revoked → pending/verified. Moving to `verified` needs `evidence_reference` in the same request; the server sets `verified_by`/`verified_at` (clients cannot) and removes them when a centre leaves `verified`. Validation: name, address, PIN (and PIN-to-district mapping), phone (normalised to +91), area hierarchy (re-checked when any area field or the PIN changes), directions URL (HTTPS, host from `directions_allowed_hosts`, no credentials or custom port), optional admin `coords` within Kerala stored as verified with who/when (`null` removes). Versioned updates; no-op updates write nothing. Audit in the same transaction: `CENTRE_CREATED`, `CENTRE_UPDATED` (changed field names only), `CENTRE_STATUS_CHANGED` (old/new, evidence reference). Non-admin callers get `Forbidden` as a second layer behind the 11.5 routes. A revoked centre can stay in the public directory for up to about 2 minutes (60 s server cache + 60 s browser cache). Check: 10.3 check 40/40; 10.1, 10.2, 2.7 pass.

## 11. Administrator Functionality

- [x] 11.1 Admin donor search and view
  - **Description:** Find donors by district/name prefix or by mobile; full record view audited as `DONOR_VIEWED`.
  - **Depends on:** 2.3, 2.4, 13.1
  - **Files:** `backend/services/admin_service.py`
  - **Outcome:** Admin donor lookup.
  - **Acceptance criteria:** Every full-record view produces an audit event; list view does not include address.
  - _Requirements: 17.1, 17.6_
  - **Implementation notes:** `admin_service.search_donors(account, params)` → `{donors, next_page_token}`: either `district_id` (+ optional case-insensitive `name_prefix`) from the `by-district` index, 25 per page, signed page tokens bound to query and admin (13.2 helpers, `page-token-key` secret); or `mobile` (any accepted format, exact match via the mobile hash). List rows: `donor_id, full_name, blood_group, availability, account_status, district_id, taluk_id, local_body_id, hidden_until` (no address, mobile, PIN, questionnaire, consents, coordinates). `view_donor(account, donor_id)`: profile (via `donor_service.profile_view`), account status/role, willingness locations with coordinates and verifier, donations, residence coordinates, privacy notice; `DONOR_VIEWED` is written before anything is returned (fail closed). **Addition:** mobile lookups are audited as `DONOR_SEARCHED` (`{mode, found}`, no number), because they reveal whether a number is registered; district lists are not audited. Both functions refuse non-admin roles (`Forbidden`). Check: 11.1 check 24/24.

- [x] 11.2 Admin donor correction and moderation
  - **Description:** Correct profile fields (same validation as donors); suspend/reinstate with reason (updates user and donor copy, increments `token_version`); consent fields rejected; audit.
  - **Depends on:** 11.1, 5.4
  - **Files:** `backend/services/admin_service.py`
  - **Outcome:** Donor moderation.
  - **Acceptance criteria:** Suspended donor leaves search immediately; attempts to change consent → 400.
  - _Requirements: 17.2, 17.3, 4.9_
  - **Implementation notes:** `donor_service.apply_profile_update(...)` extracted from `update_own_profile` (behaviour unchanged; 5.3–5.6 and 6.2 checks pass) so admins use exactly the donor validation. `admin_service.correct_donor(account, donor_id, body)` → `{donor_id, version, fields}`: name, address, PIN, area, blood group (re-keys the search index), questionnaire; `version` and `reason` (3–300) required; audit `DONOR_CORRECTED` with field names and reason. Rejected with 400: `listing_consent`, `contact_consent` (A-13), and also `availability` and `privacy_notice_version`, which are the donor's own choices (addition); `mobile` is unknown → 400. `set_donor_status(account, donor_id, {status, reason, version})`: `suspended` from `active`, `active` from `suspended` only (a deactivated account is not reinstated here, OD-12); one transaction updates the account (token version bumped), the donor `account_status` copy and writes `DONOR_SUSPENDED`/`DONOR_REINSTATED` (old, new, reason). Only donor-role accounts can be moderated here; nobody can change their own status. Refresh tokens are invalidated through the token version (recorded deviation from 4.4). Checks: 11.2 check 34/34; 11.1, 5.3–5.6, 6.2 pass.

- [x] 11.3 Verified coordinates management
  - **Description:** Set or clear verified coordinates on a willingness location (or residence only if AD-002 permits, controlled by a setting); recompute geo keys; record source, admin and timestamp; audit.
  - **Depends on:** 11.1, 6.1
  - **Files:** `backend/services/admin_service.py`
  - **Outcome:** Manual coordinate verification process (AD-001).
  - **Acceptance criteria:** Coordinates outside Kerala bounding box rejected; clearing removes geo keys.
  - _Requirements: 9.8, 17.2_
  - **Implementation notes:** `admin_service.set_coordinates(account, donor_id, body)` with `{version, target: "location" | "residence", location_key?, coordinates: {lat, lng} | null, source?}`. Coordinates must be inside the Kerala box (lat 8–13, lng 74.5–77.5); `source` (3–100 chars, how they were verified; pending AD-001) is required when setting and refused when clearing. Location: `willingness_service.with_verified_coordinates` / `without_coordinates` (geo3/geo4 keys recomputed or removed; source, admin and timestamp recorded); the location put, a donor version bump and the audit event are one transaction. Residence coordinates only while the `allow_residence_coordinates` setting is on (AD-002), otherwise 403. Audit `COORDINATES_SET` / `COORDINATES_CLEARED` with target, location key and source, never the coordinates. Verified coordinates survive the donor's location edits (6.2) and are re-keyed on a blood-group correction (11.2). Checks: 11.3 check 26/26; 11.1, 11.2, 6.1 pass.

- [x] 11.4 Reference data administration
  - **Description:** Create/update/deactivate districts, taluks, local bodies, towns (including verified `ref_point`), PIN mappings, blood groups and questionnaire versions; hierarchy checks; no hard delete; audit.
  - **Depends on:** 5.1, 13.1
  - **Files:** `backend/services/reference_service.py`
  - **Outcome:** Admin-maintained reference data.
  - **Acceptance criteria:** Deactivated values disappear from public lists but existing donors keep their references; reference cache refreshes within 5 minutes.
  - _Requirements: 16.3–16.6_
  - **Implementation notes:** `reference_service.admin_list(account, type, params)` (includes inactive items; parent field required for child types), `admin_create(account, type, body)`, `admin_update(account, type, id, body)` (body carries `version` and, for child types, the parent field: `district_id` for taluks/local bodies, `local_body_id` for towns, `pin_code` for PIN mappings). Types are the URL slugs `districts`, `taluks`, `local-bodies`, `towns`, `pin-mappings`, `blood-groups`, `questionnaire`. Hierarchy: new/moved children need an active parent; local-body `taluk_ids` must be active taluks of the same district (re-checked on change); towns need an active local body in the stated district. Towns may carry `ref_point {lat, lng, verified}` inside the Kerala box; a verified point records `verified_by`/`verified_at`; `null` clears it. Blood-group codes `[A-Z][A-Z0-9_]{0,15}`. Questionnaire: create assigns the next `v<n>` (inactive unless `active: true`), question IDs unique, choice questions need options; questions cannot be edited afterwards, only `active` (highest active version is in use). No delete: `active: false`; existing donors keep inactive references (validators use `allow_inactive`). Versioned updates; no-op updates write nothing. Audit `REFERENCE_CREATED` / `REFERENCE_UPDATED` (category `reference`, target `REFERENCE#<type>:<parent>:<id>`, field names and active flag only). Cache: writer's container cleared at once, others within 5 minutes (repository), browsers within a further 5 minutes. Checks: 11.4 check 43/43; 5.1, 5.2, 2.8, 2.10, 5.3 pass.

- [x] 11.5 Admin centre endpoints
  - **Description:** Route wiring for `GET /admin/centres`, `POST /admin/centres`, `PUT /admin/centres/{id}` calling 10.3.
  - **Depends on:** 10.3, 11.6
  - **Files:** `backend/functions/admin_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Centre management API.
  - **Acceptance criteria:** Admin and super admin only; `sam validate --lint` passes.
  - _Requirements: 15.1, 15.2_
  - **Implementation notes:** Routes in `admin_handler.py`: `GET /admin/centres` → new `centre_service.list_for_admin` (`status` default `pending`, optional district → taluk → local body, 50 per page, signed page tokens bound to query and admin), `POST /admin/centres` → `create_centre` (201, always pending), `PUT /admin/centres/{id}` → `update_centre` (edit, verify with evidence, revoke). All use `UserAuthorizer` + `require_role("admin", "super_admin")`; donor attempts → 403 + `ACCESS_DENIED`. Template: models `AdminCentreCreateRequest` (closed; no status or verifier fields) and `AdminCentreUpdateRequest` (closed; no `verified_by`/`verified_at`); `AdminFunction` IAM adds centres Get/Put/Update and Query on `by-status-area` (no delete). Checks: `sam validate --lint` dev and prod pass; 11.5 check 26/26; 11.6 (route count and centres-IAM assertions updated), 10.1–10.3, 4.5 and parameter check pass.

- [x] 11.6 Admin handler, routes and audit view
  - **Description:** `admin_handler` routing for `/admin/donors*` (incl. donations from 9.2 and coordinates), `/admin/reference*`, `GET /admin/audit` (13.2); request models; IAM per design §8.5.
  - **Depends on:** 11.1–11.4, 9.2, 13.2, 4.2
  - **Files:** `backend/functions/admin_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Admin API.
  - **Acceptance criteria:** Every route uses `require_role("admin", "super_admin")`; donor role → 403 + audit; `sam validate --lint` passes.
  - _Requirements: 1.2, 1.5, 17_
  - **Implementation notes:** `admin_handler.py` (imports `repositories.reference_repository`) with 10 routes: `GET /admin/donors`, `GET|PUT /admin/donors/{id}` (PUT routes to `set_donor_status` when the body has `account_status`, which must then stand alone, otherwise to `correct_donor`), `PUT /admin/donors/{id}/coordinates`, `POST /admin/donors/{id}/donations`, `PUT /admin/donors/{id}/donations/{donationId}`, `GET|POST /admin/reference/{type}`, `PUT /admin/reference/{type}/{id}`, `GET /admin/audit`. Every route: `UserAuthorizer` + `require_role("admin", "super_admin")`; donors get 403 and `ACCESS_DENIED` is audited by `utils.rbac`; repeated query parameters → 400. Template: `PageTokenKeySecret` (`kbdc/<env>/page-token-key`, generated, secrets KMS key), models `AdminDonorUpdateRequest` (no consent/availability/notice fields), `AdminCoordinatesRequest`, `AdminDonationUpdateRequest`, `AdminReferenceRequest` (open by design; per-type schema in Lambda), `DonationReportRequest` reused; `AdminFunction` with own log group, secrets mobile-pepper + page-token-key, IAM: users Get/Update, donors Get/Update + `by-district` Query, locations and donations Query/Put/Delete, reference Get/Query/Put/Update, audit Put + Query (table, `by-day`, `by-actor`), DataKey via DynamoDB; no centres (11.5) or security table. **Additions:** `GET /admin/reference/{type}` (lists inactive items for reactivation). **Design updated:** §8.5 admin row; §9 coordinates body aligned with 11.3 (`coordinates` object or null + `version`). Checks: `sam validate --lint` dev and prod pass; 11.6 check 37/37; 11.1–11.4, 13.2, 9.2, 8.5, 10.2 and parameter check pass; 4.5 check now exempts the open reference model.

## 12. Super Administrator Functionality

- [x] 12.1 Administrator management service
  - **Description:** Grant admin by mobile (creates account if none), revoke, suspend, reinstate, promote/demote super admin; block changes that would leave no active super admin; increment `token_version`; audit in category `admin_mgmt`.
  - **Depends on:** 2.3, 13.1
  - **Files:** `backend/services/super_admin_service.py`
  - **Outcome:** Admin lifecycle management.
  - **Acceptance criteria:** Demoting the last super admin → 409; admins cannot call these functions (enforced in 12.3).
  - _Requirements: 18.1–18.3, 18.6_
  - **Implementation notes:** `super_admin_service.list_staff`, `grant_admin(account, {mobile, role: "admin"})` (creates an admin account with mobile guard if none exists; otherwise only an active donor account can be granted), `change_staff(account, user_id, {action})` with `revoke` (→ donor, `staff_role` removed), `suspend`, `reinstate`, `promote_super_admin`, `demote`. Each change is one transaction: conditional account update (current role and status must match what was read), `token_version` bumped, the donor profile's `account_status` copy when the person also has a donor profile, and an `admin_mgmt` audit event (`ADMIN_GRANTED`, `ADMIN_REVOKED`, `ADMIN_SUSPENDED`, `ADMIN_REINSTATED`, `SUPER_ADMIN_PROMOTED`, `SUPER_ADMIN_DEMOTED`) with old/new role and status, never the mobile. Revoking, suspending or demoting the last active super admin → 409; nobody can change their own account (403); non-super callers → 403. Staff listing shows masked mobiles (`+91******1234`). Known limit: two super admins changing each other at the same instant could both pass the last-super check (recoverable with the 12.4 bootstrap script). Check: 12.1 check 34/34.

- [x] 12.2 Platform settings service
  - **Description:** Read and partially update settings with hard bounds from design §7.8; audit old/new values in category `settings`.
  - **Depends on:** 2.8, 3.3, 13.1
  - **Files:** `backend/services/settings_service.py`
  - **Outcome:** Configurable limits.
  - **Acceptance criteria:** Out-of-bound values rejected; unknown keys rejected.
  - _Requirements: 18.4, 18.6_
  - **Implementation notes:** `settings_service.get_platform_settings(account)` → `{settings (fresh, not cached), bounds (type/default/min/max per key), version, updated_at, updated_by}`; `update_platform_settings(account, body)`: partial map of keys plus optional `version` (must match, else 409). Validation by `utils.config.validate_settings_update` (hard bounds, types, host-list rules, `custom_radius_min_km ≤ custom_radius_max_km`); unknown keys and out-of-bound values → 400 with field errors. Only changed keys count; the full effective settings are stored (`reference_repository.save_settings`, versioned) with `SETTINGS_UPDATED` (category `settings`, target `SETTINGS#platform`, `{changes: {key: {old, new}}}`) in the same transaction; no-op updates write nothing. Other containers pick up changes within 60 s. Super admin only (`Forbidden` otherwise). Checks: 12.2 check 26/26; 3.3 and 2.8 pass.

- [x] 12.3 Super admin handler and routes
  - **Description:** `/admin/users*` and `/admin/settings` with `require_role("super_admin")`; models; IAM per design §8.5.
  - **Depends on:** 12.1, 12.2, 4.2
  - **Files:** `backend/functions/super_admin_handler.py`, `infrastructure/template.yaml`
  - **Outcome:** Super admin API.
  - **Acceptance criteria:** Admin role → 403; `sam validate --lint` passes.
  - _Requirements: 18.2_
  - **Implementation notes:** `super_admin_handler.py` (imports `repositories.reference_repository`): `GET|POST /admin/users`, `PUT /admin/users/{id}`, `GET|PUT /admin/settings`, each `UserAuthorizer` + `require_role("super_admin")`; admins and donors → 403 with `ACCESS_DENIED` audited. Template: models `GrantAdminRequest`, `ChangeStaffRequest`, `SettingsUpdateRequest` (closed; keys must match `utils.config.SETTINGS_SCHEMA`, checked by the 12.3 check; bounds in Lambda); `SuperAdminFunction` with own log group, secret mobile-pepper only; IAM: users Get/Put/Update + Query on `by-staff-role`, donors Get/Update (status copy), reference Get/Put/Update (settings item), audit Put, DataKey via DynamoDB; no other tables, no audit query, no delete. Design §8.5 super-admin row updated (T2 added for the donor status copy; T8 Query not needed). Checks: `sam validate --lint` dev and prod pass; 12.3 check 24/24; 4.5, 11.5, 11.6 and parameter check pass.

- [x] 12.4 Super admin bootstrap script
  - **Description:** `scripts/bootstrap_super_admin.py --env --mobile [--force]` per design §7.10, using the operator's AWS credentials; writes account + guard item + audit event; documented in README.
  - **Depends on:** 2.3, 2.9, 3.6
  - **Files:** `scripts/bootstrap_super_admin.py`, `README.md`
  - **Outcome:** Secure first-admin setup with no default credentials.
  - **Acceptance criteria:** Refuses when an active super admin exists (unless `--force`, which is audited); never prints secrets; region fixed to `ap-south-1`.
  - _Requirements: 18.5_
  - **Implementation notes:** `scripts/bootstrap_super_admin.py --env dev|prod --mobile <number> [--force] [--dry-run]`; `run()` takes an injectable DynamoDB client and pepper reader (tests). Dry run makes no AWS calls. One transaction: new account (`super_admin`, mobile guard) or upgrade of an existing one (role + `staff_role`, `token_version` bumped, conditional on the role/status read), the donor profile's status copy when reactivating, and `SUPER_ADMIN_BOOTSTRAPPED` (actor `system:bootstrap`, role `system`, category `admin_mgmt`; details `forced`, `account_created`, previous role/status, active super admins before). Refuses (exit 3) when an active super admin exists unless `--force`; **addition:** reactivating a suspended or deactivated account also needs `--force`. Already an active super admin → no change. Output shows only a masked mobile and the user ID; the pepper is never printed. Region fixed to `ap-south-1` for both boto3 clients. README section "First super administrator (bootstrap)" added with usage and required permissions. Check: 12.4 check 15/15.

## 13. Audit Logging

- [x] 13.1 Audit write service
  - **Description:** `audit_service.record(actor, action, category, target, outcome, details, request_id)`: sanitises `details` (drops phone, address, coordinates, OTP, tokens), sets `day` in IST, writes via 2.9; raises on failure so callers can fail closed.
  - **Depends on:** 2.9, 3.2, 3.5
  - **Files:** `backend/services/audit_service.py`
  - **Outcome:** One audit entry point.
  - **Acceptance criteria:** Passing an `otp` or `phone` key in details does not store it; source IP stored only if the setting is enabled (default off).
  - **Implementation notes:**
    - **Atomic audit.** `record_op` builds the same event as a transaction operation, so a change and its audit event can be written atomically (used by 5.x, 9.x, 10.3, 11.x, 12.x).
    - **What is removed from details.** Mobile and phone keys, address, full name and coordinates are removed entirely, not masked, along with OTPs, tokens and secrets (logging deny-list). Mobile numbers inside text are masked. Details over 8 KB are replaced with a list of their keys.
    - **Request ID and time.** The request ID defaults to the one bound by `api_handler`. The event carries a UTC timestamp and an IST `day`.
    - **Actor roles.** Allowed values are `donor`, `admin`, `super_admin`, `seeker`, `system` and `anonymous`. The target type must be upper-case, for example `DONOR`.
  - _Requirements: 19.1–19.4, 11.2_

- [x] 13.2 Audit query service
  - **Description:** Query by target, day or actor with category filter and pagination; admins cannot see `admin_mgmt` and `settings` categories; super admins see all.
  - **Depends on:** 13.1
  - **Files:** `backend/services/audit_service.py`
  - **Outcome:** Role-scoped audit view.
  - **Acceptance criteria:** Admin requesting `admin_mgmt` → empty/403 per design; results paginate with signed tokens.
  - _Requirements: 17.5, 19.5_
  - **Implementation notes:** `audit_service.query_events(account, params)` → `{events, next_page_token}`; exactly one of `target` (`TYPE#id`), `day`, `actor`; optional `category`, `limit` (1–100, default 50); unknown parameters → 400. Admins: every category except `admin_mgmt`/`settings`; requesting one of those → **403** (chosen over an empty result); without a category the DynamoDB filter is limited to the allowed ones. Super admins: all. Non-staff → 403. Events show `audit_id, timestamp, actor_id, actor_role, action, category, target, outcome, details` (no request ID or source IP). Page token = base64url payload (DynamoDB position, query fingerprint incl. role and limit, user ID, 1-hour expiry) + HMAC-SHA256; tampered, expired, other-user or other-query tokens → 400. **Addition:** new secret `kbdc/<env>/page-token-key` (env `SECRET_PAGE_TOKEN_KEY`, JSON `{"key"}`), recorded in design §7.7; the CloudFormation resource is to be added with the admin function in task 11.6. A page can hold fewer than `limit` events because DynamoDB applies the limit before the category filter. Checks: 13.2 check 31/31; 13.1, 2.9, 8.4 pass.

## 14. Frontend Development

- [x] 14.1 Base styles
  - **Description:** Mobile-first CSS: variables, typography, layout grid, header/footer, buttons, forms, cards, tables, chips, alerts, focus styles; breakpoints 768/1024 px; WCAG AA contrast.
  - **Depends on:** 1.1
  - **Files:** `frontend/css/{base,layout,components,forms}.css`, `frontend/assets/logo.svg`
  - **Outcome:** Shared look and feel.
  - **Acceptance criteria:** No CSS framework; no inline styles needed by pages.
  - **Implementation notes:** Load order on every page: base, layout, components, forms. Colour variables measured for WCAG AA (text 4.5:1, UI borders/focus 3:1). Utility classes (`.text-muted`, `.mt-4`, `.visually-hidden`, `[hidden]` rule) cover spacing and toggling so pages need no inline styles. Mobile nav collapses via `data-collapsed="true"` on `.site-nav` (14.2 `ui.js` toggles it). No `@import` or external URLs.
  - _Requirements: 20.1, 20.3_

- [x] 14.2 Shared JavaScript modules
  - **Description:** `config.js` template, `api.js`, `session.js`, `ui.js`, `validation.js`, `geography.js` per design §10.2.
  - **Depends on:** 14.1
  - **Files:** `frontend/js/{config.example.js,api.js,session.js,ui.js,validation.js,geography.js}`
  - **Outcome:** Reusable browser code.
  - **Acceptance criteria:** No `innerHTML` with API data; tokens only in `sessionStorage`; no external scripts.
  - **Implementation notes:** ES modules (`<script type="module">`) for all modules; `config.js` stays a classic script loaded first. Modules need HTTP (not `file://`) for local testing. `api.get/post/put(path, ...)` with literal paths, options `{auth: 'user'|'seeker'|'none', query}`; one shared refresh on 401; seeker 401 clears only the seeker session; placeholder or non-HTTPS `apiBaseUrl` is refused. `ui.el` blocks `on*` attributes, `innerHTML` and unsafe URLs; `ui.initPage()` wires the mobile nav, `data-auth` / `data-role` visibility and `data-action="logout"`. `session.safeNextPath` accepts same-site paths only. `geography.bindCascade` waits for a taluk before listing local bodies when a taluk select exists.
  - _Requirements: 20.3, 20.4, 20.7_

- [x] 14.3 Home and static information pages
  - **Description:** Home per wireframe §10.1; placeholder pages for How it works, Donor guidance, Privacy, Contact, marked as pending content.
  - **Depends on:** 14.2
  - **Files:** `frontend/index.html`, `frontend/pages/{how-it-works,donor-guidance,privacy,contact}.html`, `frontend/js/pages/home.js`
  - **Outcome:** Entry pages.
  - **Acceptance criteria:** Matches wireframe content; placeholder text clearly marked.
  - **Implementation notes:** At the user's request the home page was expanded beyond the wireframe: hero, fact cards, why-donate cards, quotes (verifiable attributions; unattributed lines labelled as slogans), how-it-works steps, eligibility (NBTC guidance), red-cell compatibility table, myths and facts, closing call to action, BR-013 disclaimer. Wireframe content (three actions, four footer links) is kept. No invented statistics. Extra files: `css/home.css` (home and information pages), `assets/hero.svg`, `js/pages/static.js`. Information pages carry a dashed 'Draft content' notice naming OD-16 / AD-013; no invented contact details or legal text. Medical facts need review before launch.
  - _Requirements: 20.2, 20.6_

- [x] 14.4 Login page
  - **Description:** Mobile → send WhatsApp OTP → enter code → verify; resend countdown; route to registration, dashboard or admin dashboard by role/profile; service-unavailable message.
  - **Depends on:** 14.2, 4.5
  - **Files:** `frontend/pages/login.html`, `frontend/js/pages/login.js`
  - **Outcome:** Donor and admin login UI.
  - **Acceptance criteria:** OTP never stored in browser storage; `autocomplete="one-time-code"` used.
  - **Implementation notes:** Two-step form (mobile, then code). Mobile normalised client-side and kept in memory only; the code input is cleared after every verify attempt. Resend button disabled for `resend_after_seconds` with a live countdown; a 429 on resend restarts the countdown from `retry_after_seconds`. 503 shows a 'service temporarily unavailable' alert. Routing after login: staff to `?next=` or the admin dashboard; donors without a profile to registration; donors with a profile to `?next=` or the dashboard (`next=register` goes to the dashboard). Already signed-in visitors are redirected straight away. Verified in headless Chrome with a stubbed API (30 checks plus 4 routing cases).
  - _Requirements: 3, 20.1_

- [x] 14.5 Registration page
  - **Description:** Form per wireframe §10.2: read-only mobile, dependent selects, blood group, questionnaire rendered from config, willingness chips, two separate unticked consents, privacy notice acceptance, field-level errors.
  - **Depends on:** 14.4, 5.6
  - **Files:** `frontend/pages/register.html`, `frontend/js/pages/register.js`
  - **Outcome:** Donor registration UI.
  - **Acceptance criteria:** Server field errors shown next to fields; consents not pre-ticked.
  - **Implementation notes:** Questionnaire rendered from `GET /reference/questionnaire` (`yes_no`/`choice` as radios, `number` with min/max, `text` as textarea); with no active questionnaire the section is hidden and `{version: 0, answers: {}}` is sent. Willingness areas are added as chips from a separate cascade (optional town), with duplicate check and an "add the local body where I live" shortcut; the server limit (`max_willingness_locations`) is enforced by the API. Nested server errors (`willingness_locations[i].x`, `questionnaire.answers.q`) map to the area picker and the question. Two separate unticked consent boxes plus a required privacy notice box; a note explains that both consents are needed to appear in search. 409 (already registered) goes to the dashboard. **Deviations:** (1) `privacy_notice_version` comes from a new public `config.js` key `privacyNoticeVersion` (default `draft-1`) because no API provides it (AD-013); (2) the verified mobile is now kept in the `sessionStorage` session at login (`session.getMobile()`) so it can be shown read-only, since tokens do not carry it. Verified in headless Chrome with a stubbed API (49 checks plus 4 redirect cases).
  - _Requirements: 2, 7.1, 20.2, 20.3_

- [x] 14.6 Donor dashboard
  - **Description:** Per wireframe §10.4: blood group, listing status with reason, willingness areas, donation history with hidden-until dates, Report a Donation form, links to profile and centres, logout.
  - **Depends on:** 14.5, 9.1
  - **Files:** `frontend/pages/dashboard.html`, `frontend/js/pages/dashboard.js`
  - **Outcome:** Donor home screen.
  - **Acceptance criteria:** Future dates blocked in the date picker; status reflects server `searchable`/`hidden_until`.
  - **Implementation notes:** Status comes only from the server: `searchable` gives "Active"; only `recent_donation` with `hidden_until` gives "Hidden until <date>"; otherwise "Not listed" with one line per `not_listed_reasons` code, and the reasons a donor can fix (availability, consents) link to the profile page. History is sorted newest first; voided entries show "Cancelled / Not applied". Date picker `max` is today in IST and the same check runs on submit (lower bound pending OD-13). A confirmation dialog is shown before reporting; after success the profile is reloaded and the new hidden-until date is shown. A 409 (same date) is shown next to the date field. A 404 from `GET /donors/me` sends the user to registration. Verified in headless Chrome with a stubbed API (36 checks plus 2 redirect cases).
  - _Requirements: 13.7, 20.2_

- [x] 14.7 Profile management page
  - **Description:** Edit profile fields, availability, consent toggles, willingness locations (add/remove), deactivate with confirmation.
  - **Depends on:** 14.6, 6.2
  - **Files:** `frontend/pages/profile.html`, `frontend/js/pages/profile.js`
  - **Outcome:** Donor self-service.
  - **Acceptance criteria:** Version conflict shows a reload prompt; deactivation requires explicit confirmation.
  - **Implementation notes:** Five sections, each saved separately: availability and consent, personal details and questionnaire use `PUT /donors/me` with only the changed fields plus `version`; areas use `PUT /donors/me/willingness-locations`; deactivation uses `POST /donors/me/deactivate {confirm: true}`. Saving re-renders only that section and keeps the latest `version`, so unsaved edits elsewhere are kept. A 409 shows a "Reload page" prompt. A blood group change asks for confirmation. Area changes show an unsaved notice and a leave-page warning; an empty list is refused. If the active questionnaire version differs from the saved one, old answers are not prefilled and a notice asks the donor to answer again. Deactivation needs the checkbox and a second confirmation dialog, then clears the local session and shows a notice on the home page (`?deactivated=1`). Shared questionnaire and area-chip code moved to the new `js/donor-forms.js`, used by registration and profile. Verified in headless Chrome with a stubbed API (38 checks plus 2 redirect cases; registration re-run after the refactor, 49/49).
  - _Requirements: 4, 6, 7_

- [x] 14.8 Donor search and WhatsApp OTP page
  - **Description:** Per wireframe §10.3: criteria form, radius options, OTP panel, results table (name, `tel:` phone, area, distance or "area match"), notices, contacts remaining, End session, BR-013 disclaimer.
  - **Depends on:** 14.2, 8.5
  - **Files:** `frontend/pages/search.html`, `frontend/js/pages/search.js`
  - **Outcome:** Seeker UI.
  - **Acceptance criteria:** No results shown before verification; distances labelled approximate; fallback notice shown.
  - **Implementation notes:** Pressing Search without a seeker session opens the WhatsApp OTP panel; no `/donors/search` call is made until `/search/otp/verify` succeeds, and the search then runs automatically. The code is read at submit time only and the input is cleared after every attempt. Radius search needs district, taluk, local body and town (task 8.3 rule) and sends `radius: {km, origin_town_id}`; "Other" sends a custom km checked by the server against `custom_radius_min_km`–`custom_radius_max_km`. "Show more donors" repeats the same criteria with `page_token` and appends rows. The distance column is headed "Approx. distance" and shows the server's band, or "Area match". Notices map `RADIUS_FALLBACK_AREA`, `RADIUS_DISABLED` and `RESULTS_TRUNCATED` to plain messages; the server `message` is shown when nothing matches. The session bar shows contacts remaining and the session end time (IST). A 401 drops the seeker token and reopens the OTP panel; a 429 shows "Contact limit reached". End session calls `/search/session/end`, then clears the token and the results. Verified in headless Chrome with a stubbed API (45 checks).
  - _Requirements: 8, 9.5–9.7, 10, 20.5_

- [x] 14.9 Blood centre directory page
  - **Description:** Per wireframe §10.5: area filters, radius options, centre cards with Call (`tel:`) and Directions (`rel="noopener noreferrer"`), verified-only note.
  - **Depends on:** 14.2, 10.2
  - **Files:** `frontend/pages/centres.html`, `frontend/js/pages/centres.js`
  - **Outcome:** Public directory UI.
  - **Acceptance criteria:** Links work only where configured; "Only verified/authorised centres are shown." present.
  - **Implementation notes:** Public page, no token. All verified centres load on open; district, taluk and local body filters are optional. Distance options (20/30/50/100 km) need a town and send `radius_km` + `origin_town_id`; `RADIUS_FALLBACK_AREA` and `RADIUS_DISABLED` show plain notices. Cards show name, address, a distance badge when present, a Call button (`tel:` only for valid numbers) and a Directions button only when `directions_url` is `https://`, with `target="_blank" rel="noopener noreferrer"`. Added a `.card-list` style in `components.css`. Verified in headless Chrome with a stubbed API (15 checks).
  - _Requirements: 14, 20.2_

- [x] 14.10 Admin dashboard and donor pages
  - **Description:** Admin landing page; donor search; donor detail with correction, suspend/reinstate, coordinates and donation record/correct/void.
  - **Depends on:** 14.2, 11.6
  - **Files:** `frontend/pages/admin/{index,donors,donor}.html`, `frontend/js/pages/admin-{index,donors,donor}.js`
  - **Outcome:** Admin donor management UI.
  - **Acceptance criteria:** Pages redirect to login without a staff token; backend 403 shown as a clear message.
  - **Implementation notes:** Admin pages use their own header (admin links; super admin links hidden unless the role is `super_admin`). `session.requireStaff()` sends signed-out users to login and non-staff to the dashboard. New `js/admin-common.js` holds the status badge and `handleStaffError` (403 becomes a "Not allowed" alert that keeps any specific server message). Donor search: district with optional name prefix, or mobile alone (exclusive, as the API requires), with "Load more" using the signed `page_token`. Donor record: summary (consents shown read-only), suspend (with confirmation) or reinstate with a required reason, no status controls for a donor-deactivated account, correction of changed fields only with a required reason (no consent or availability inputs), coordinates per willingness location plus residence (Kerala bounds and source checked; Clear sends `coordinates: null` without a source; the server's 403 for residence is shown), and donations (record, correct date, void with confirmation). After every change, and after a 409, the record is reloaded from the server, which writes another `DONOR_VIEWED` audit event. Verified in headless Chrome with a stubbed API (50 checks plus 2 redirect cases).
  - _Requirements: 17, 20.1_

- [x] 14.11 Admin centres page
  - **Description:** List by status, create/edit form, verify with evidence reference.
  - **Depends on:** 14.10, 11.5
  - **Files:** `frontend/pages/admin/centres.html`, `frontend/js/pages/admin-centres.js`
  - **Outcome:** Centre management UI.
  - **Acceptance criteria:** Verification requires evidence field; server validation errors displayed per field.
  - **Implementation notes:** List by status (pending by default; changing the status reloads) with an optional district/taluk/local body filter and "Load more" (signed `page_token`). One form for add and edit. Add sends only filled optional fields, and new centres start pending. Edit sends only changed fields plus `version`: phone is compared by digits, and an emptied directions link or coordinates are sent as `null`. The status drop-down offers only the allowed next statuses (mirrors `centre_service.TRANSITIONS`); choosing Verified shows a required evidence reference field, and Revoke asks for confirmation. A 409 shows a message and reloads the list. There is no single-centre GET route, so the edit form is filled from the list row. Verified in headless Chrome with a stubbed API (26 checks).
  - _Requirements: 15_

- [x] 14.12 Admin reference and audit pages
  - **Description:** Reference data management (by type, activate/deactivate, town reference points); audit viewer with filters.
  - **Depends on:** 14.10, 11.6
  - **Files:** `frontend/pages/admin/{reference,audit}.html`, `frontend/js/pages/admin-{reference,audit}.js`
  - **Outcome:** Reference and audit UI.
  - **Acceptance criteria:** No delete buttons for reference data; audit view paginates.
  - **Implementation notes:** Reference page: choose a type; the parent pickers follow the API (district for taluks and local bodies; district, taluk and local body for towns; PIN code for PIN mappings). The list includes inactive items with Activate/Deactivate (deactivation is confirmed) and has no delete. The add/edit form is built per type: IDs and codes only on create; local bodies pick taluks from checkboxes; towns have an optional reference point (Kerala bounds) with a "verified" box; PIN mappings and questionnaire versions can only be added and (de)activated. New questionnaire questions are entered as JSON, which the server validates. Updates send changed fields + `version` + the parent field. The parent pickers use the public lists, so children of an inactive parent cannot be browsed here until the parent is reactivated. Audit page: by day (defaults to today IST), target (`TYPE#id`) or actor (exactly one), with optional category (admins are not offered `admin_mgmt`/`settings`) and page size; "Next page" uses `next_page_token`; long details wrap in the table and are cut at 300 characters. `?target=` / `?actor=` pre-fill and run the search, and the donor record page links to its audit history. Added a `.cell-wrap` table style. Verified in headless Chrome with a stubbed API (47 checks; donor page re-run 8/8).
  - _Requirements: 16.3, 17.5_

- [x] 14.13 Super admin pages
  - **Description:** Administrator list and actions (grant, revoke, suspend, reinstate, promote, demote); platform settings form with bounds shown.
  - **Depends on:** 14.10, 12.3
  - **Files:** `frontend/pages/super/{admins,settings}.html`, `frontend/js/pages/super-{admins,settings}.js`
  - **Outcome:** Super admin UI.
  - **Acceptance criteria:** Links hidden for non-super-admins; backend 403 handled.
  - **Implementation notes:** Both pages use `session.requireStaff({superAdmin: true})`, which sends admins to the admin home; super admin links in every admin header are hidden unless the role is `super_admin`. Administrators page: staff list with masked mobiles; the actions offered depend on role and status (admin: promote, suspend, revoke; super admin: demote, suspend, revoke; suspended: reinstate, revoke); every action is confirmed; the user's own row shows "This is you" with no actions, using the new display-only `session.getUserId()` (reads the access token's `sub`); 409 (last super admin) and the server's `action` field message are shown; grant by mobile (normalised, confirmed; a 409 "already an administrator" is shown next to the field). Settings page: built from the API's `bounds` (int as number with min/max and the default in the hint, bool as checkbox, hosts as one per line), grouped by topic, with unknown keys under "Other". It sends only changed keys plus `version` (omitted when none is stored), checks bounds, host names and custom radius min ≤ max in the browser, confirms with a list of old → new values, and on 409 offers "Reload settings". Verified in headless Chrome with a stubbed API (34 checks plus 2 redirect cases; shared modules re-run 104/104).
  - _Requirements: 18_

## 15. API and Frontend Integration

- [x] 15.1 Frontend config generation
  - **Description:** `scripts/build_frontend.py --env`: reads stack outputs (API URL, CloudFront URL) with AWS CLI/boto3 read-only calls, writes `frontend/js/config.js`, and produces a `dist/` copy ready for upload. Works offline with `--api-url` for local use.
  - **Depends on:** 14.2
  - **Files:** `scripts/build_frontend.py`
  - **Outcome:** Frontend points to the right API without hardcoding.
  - **Acceptance criteria:** No upload performed by the script; generated config contains only public URLs.
  - **Implementation notes:** Three sources of URLs: `aws cloudformation describe-stacks` (read-only, list arguments, no shell; stack name and region taken from `parameters/<env>.toml`, region must be ap-south-1), `--stack-outputs-file` (saved describe-stacks JSON, for CI or review) or `--api-url` (offline, no AWS call). A stack in a failed or rollback state, or one without `ApiBaseUrl`, stops the build. The API URL must be `https://<10-char id>.execute-api.ap-south-1.amazonaws.com/<stage>` (`--allow-non-aws-api-url` for a local https stub) and the site URL `https://<id>.cloudfront.net`. `config.js` contains only `environment`, `apiBaseUrl`, `privacyNoticeVersion` (`--privacy-notice-version`, default `draft-1`, AD-013) and `siteUrl`, JSON-encoded inside `Object.freeze`. `dist/<env>/` is rebuilt from scratch (deletion is limited to folders inside `<repo>/dist`), excluding `config.example.js` and `.gitkeep`. Nothing is uploaded. Verified by a 33-check script (AWS CLI mode tested with a fake `subprocess.run`; no AWS call was made).
  - _Requirements: 22.4_

- [x] 15.2 Frontend–API contract check
  - **Description:** A small script that lists every `api.*` call path/method in `frontend/js` and every route in `template.yaml`, and reports mismatches. Fix any mismatches found.
  - **Depends on:** 14.13, 15.1
  - **Files:** `scripts/check_api_contract.py`
  - **Outcome:** Frontend and API routes agree.
  - **Acceptance criteria:** Script reports zero mismatches.
  - **Implementation notes:** Reads `api.get/post/put(...)`, `request("METHOD", ...)` and `send("METHOD", buildUrl(...))` calls; works out paths from string and template literals, `+` concatenation and `const` aliases (other expressions become a `{p}` segment, which may fill a route parameter but never a fixed segment); reads `auth: "user" | "seeker"` (default none). Template routes come from the `Type: Api` events (indentation scan, because SAM tags such as `!Ref` block plain YAML loading), with `UserAuthorizer` mapped to user, `SeekerAuthorizer` to seeker and no `Auth` to none. Mismatches (exit 1): no route for the method and path, method not allowed, auth mode different, or path not worked out. Routes no page calls are listed for information. Result: 43 calls, 39 routes, 0 mismatches; every route is used by the frontend. No frontend fixes were needed; one bug in the script itself (const alias resolution) was found and fixed during the first run. Verified by a 20-check script, including deliberately broken copies (wrong path, wrong method, wrong or missing auth, unresolvable path, renamed template route).
  - _Requirements: 20, 22.4_

## 16. Basic Functional and Integration Testing (Stage 5)

- [x] 16.1 Test fakes and helpers
  - **Description:** In-memory fakes for repositories and the OTP sender; fixed clock helper for IST dates; event builders for API Gateway requests.
  - **Depends on:** Stage 4 complete
  - **Files:** `tests/functional/fakes.py`, `tests/functional/helpers.py`
  - **Outcome:** Tests run without AWS.
  - **Acceptance criteria:** `python -m unittest discover tests/functional` runs.
  - **Implementation notes:** The fakes sit at the AWS boundary rather than the repository layer, so the real repositories, services and handlers run: `FakeDynamo` (tables and indexes from `SCHEMAS`, condition and update expressions used by the repositories, `fail_next` for error paths), `FakeSecrets` and `CaptureSender` (records OTP messages in memory, never sends; `last_otp` reads them for the test). `ApiClient` builds API Gateway proxy events from the 39 routes in `template.yaml` and runs the real user and seeker authorizers first (unknown route gives 403, authorizer deny gives `GATEWAY_401`). API Gateway request models are not emulated, so body-schema checks are those done in Lambda. `FixedClock` freezes `time.time` and every `now_utc` import, with `advance`, `set` and `today_ist`. `WorldTestCase` resets env vars, fakes and caches per test, seeds reference data, questionnaire and settings through the `seed_data` functions, and captures stdout and logs per test (`KBDC_TEST_LOGS=1` shows them). An extra file, `tests/functional/test_harness.py`, checks the harness itself. Result: `python -m unittest discover -v tests/functional` ran 14 tests, all OK, with no AWS access.
  - _Requirements: Stage 5_

- [x] 16.2 Authentication and authorisation tests
  - **Description:** Valid/invalid login, logout, expired JWT, tampered JWT, unauthorised access, role-based access.
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_auth_rbac.py`
  - **Outcome:** Results table rows for the auth area.
  - **Acceptance criteria:** All listed cases executed with real results reported.
  - **Implementation notes:** 48 tests in five classes, run through the 16.1 harness (real handlers, authorizers and services; fake AWS). Results of `python -m unittest discover -v tests/functional` (62 tests including the 14 harness tests): all OK.

    | Area | Tests | Result | Cases |
    |---|---|---|---|
    | Login | 11 | Pass | valid login creates one donor account; same response for known and unknown numbers; wrong, malformed, expired, replayed and replaced OTPs refused; lock after 5 attempts; 60 s resend interval and 5 per hour limit; suspended donor's tokens revoked and login refused (`LOGIN_REFUSED`); no OTP, token or mobile number in logs or audit; refresh token stored only hashed |
    | Refresh and logout | 9 | Pass | rotation; reuse of a rotated token revokes every session (`REFRESH_TOKEN_REUSED`); donor 7-day and admin 8-hour refresh expiry; unknown or malformed refresh token; logout ends this and every other session of the user, not other users; logout needs a token |
    | Access tokens | 13 | Pass | donor 15 min and admin 10 min expiry with the 30 s skew; tampered payload and signature; `alg` none/HS512/RS256; another key; wrong issuer, audience, type, role, missing `tv`/`sub`; previous key accepted after rotation and refused once removed; signed token for an unknown account (401) or claiming a higher role (403, audited); missing authorizer context (401); Bearer scheme required |
    | Unauthorised access | 6 | Pass | all 27 protected routes return 401 without a token (no audit writes); garbage tokens; public routes open; seeker and user tokens not interchangeable; ended and expired seeker sessions refused; role or user ID in query, headers or body ignored |
    | Roles | 9 | Pass | donor gets 403 on all 18 `/admin` routes, each audited as `ACCESS_DENIED`; admin can use staff and donor routes but gets 403 (audited) on the 5 super-admin routes; super admin access; grant, revoke, suspend, promote and demote take effect at once on existing tokens; super admin cannot change own account; admin cannot manage staff |

    Not covered here: the "last active super administrator" 409 check cannot be reached through the API (the caller is always a second active super administrator); the rule exists in `super_admin_service` but no test exercises it. WAF and API Gateway throttling are not emulated.
  - _Requirements: 1, 3_

- [x] 16.3 Donor tests
  - **Description:** Registration, profile view/update, willingness management, consent withdrawal.
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_donor.py`
  - **Outcome:** Results for donor area.
  - **Acceptance criteria:** As 16.2.
  - **Implementation notes:** 41 tests in four classes. Search visibility is checked through the real seeker search endpoint. Results of `python -m unittest discover -v tests/functional` (103 tests in total): all OK. No backend changes were needed.

    | Area | Tests | Result | Cases |
    |---|---|---|---|
    | Registration | 17 | Pass | successful registration (mobile from the verified account, consents and notice version stored, `DONOR_CREATED` without name or mobile, donor appears in search); `mobile` and coordinates in the body rejected; all field errors in one response; missing or non-object body; privacy notice must be accepted; district/taluk/local-body hierarchy; PIN must match a mapped district, unmapped PIN accepted; unknown blood group; one profile per account (409); both consents refused or unavailable at registration means not listed; willingness rules (empty, over 5, duplicate, town outside local body, missing fields, with item paths); town-level location; Malayalam names, control characters collapsed, `<script>` refused; questionnaire version, unknown and required questions, yes/no answers (new version created through the admin API); staff may hold a donor profile |
    | Profile view and update | 10 | Pass | own profile only (404 before creation, no donor-ID route for donors); partial update bumps version and audits field names only; stale version 409; unknown field, empty update, missing version, multiple field errors; unchanged values write nothing; area and PIN consistency on update; blood-group change re-keys search index items; address change marks verified residence coordinates unverified; availability on/off controls search; update without profile 404 |
    | Willingness locations | 6 | Pass | replace moves the donor between areas in search (`WILLINGNESS_UPDATED` counts); several locations give one result per donor; invalid lists refused with nothing changed; limit follows `max_willingness_locations`; stale version 409, no profile 404; administrator-verified coordinates kept on an unchanged location |
    | Consent and deactivation | 8 | Pass | withdrawing listing or contact consent removes the donor from search and writes `CONSENT_CHANGED`; consent given again with a new timestamp and notice version; both withdrawn in one update (two events); administrator cannot change consent (A-13); deactivation needs `confirm: true`; deactivation revokes tokens, removes the donor from search, keeps profile and locations, audits `ACCOUNT_DEACTIVATED` and refuses a new login (OD-12); deactivation without profile 404 |

    Test setup shortcuts: verified residence and location coordinates are written straight into the fake tables, because the coordinate API belongs to the admin area (16.7).
  - _Requirements: 2, 4, 6, 7_

- [x] 16.4 Seeker tests
  - **Description:** Blood group search, area search, OTP request, valid/invalid/expired OTP, replay prevention, contact visibility only after verification and consent.
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_seeker.py`
  - **Outcome:** Results for seeker area.
  - **Acceptance criteria:** As 16.2.
  - **Implementation notes:** 28 tests in four classes. Results of `python -m unittest discover -v tests/functional` (131 tests in total): all OK. No backend changes were needed.

    | Area | Tests | Result | Cases |
    |---|---|---|---|
    | Seeker OTP | 9 | Pass | valid code starts a 15-minute session with 10 contacts allowed, token carries only the session ID (no mobile), `SEEKER_VERIFIED` audited, no user account created; generic request response without the code; wrong, malformed and another number's codes refused; expired (after 300 s); replay refused; lock after 5 wrong codes; login and seeker codes not interchangeable; resend interval 429 and bad mobile 400; no OTP, seeker mobile or token in logs or audit |
    | Blood group and area search | 7 | Pass | exact blood group only; unknown blood group and inconsistent area selections refused (district required, taluk before local body, local body before town, town in local body, raw coordinates rejected); tiers ordered town, local body, taluk, district, with other districts excluded; donor with several locations shown once under the best match; order stable within a session; no-results message with nothing audited; paging (10 + 2), reused, made-up and mismatched page tokens refused |
    | Radius search | 4 | Pass | radius disabled falls back to area (`RADIUS_DISABLED`); origin town without verified point falls back (`RADIUS_FALLBACK_AREA`); verified locations within the radius first by distance with a distance band, then area matches without coordinates and without distance; radius below 5 or above 150 km refused, custom 35 km accepted, local body required, extra fields in `radius` refused |
    | Contact visibility | 8 | Pass | no session token, no contacts (401, nothing audited); only name, phone, area, match and distance returned (no donor ID, address, PIN, blood group code, questionnaire or consent); donors without listing or contact consent, unavailable or suspended are left out silently; consent withdrawal applies to the next page; every disclosure audited as `CONTACT_DISCLOSED` with donor IDs and newly revealed IDs; nothing disclosed when the audit write fails (500); per-session limit (429 when used up, already-shown donors free) and per-mobile daily limit across sessions, separate per mobile, reset the next day |

    Test setup shortcuts: the town reference point and donor location coordinates for radius search are written straight into the fake tables (the coordinate APIs are tested in 16.7), and one consent withdrawal between pages is written to the fake table directly.
  - _Requirements: 8, 10, 11_

- [x] 16.5 Donation tests
  - **Description:** Donation recording, three-calendar-month suppression (incl. month-end cases), suppressed exclusion, eligibility after end date.
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_donation.py`
  - **Outcome:** Results for donation area.
  - **Acceptance criteria:** As 16.2.
  - **Implementation notes:** 25 tests in four classes. Search visibility is checked through the real seeker search, with the fixed clock moved to IST moments. Results of `python -m unittest discover -v tests/functional` (156 tests in total): all OK. No backend changes were needed.

    | Area | Tests | Result | Cases |
    |---|---|---|---|
    | Cooldown rule | 3 | Pass | 13 date cases: ordinary dates, 31st into 30-day months, 30 Nov to 28 Feb and to 29 Feb (leap year), 29 Feb start, across the year end; not a fixed number of days; latest end date ignores voided donations |
    | Donor reporting | 10 | Pass | report hides the donor (`hidden_until`, `recent_donation`, history on the dashboard, `DONATION_RECORDED`); future date refused by the IST calendar at 00:30 IST and 23:50 IST; malformed and impossible dates and extra fields refused; same date twice 409; no profile 404; an old donation with a past end date does not hide the donor; the latest end date wins whatever the order of reports; donors cannot edit, delete or void donations; staff reporting their own donation are audited with their role |
    | Cooldown boundaries in search | 7 | Pass | hidden at 23:59 IST the day before the end date and listed at 00:00 IST on the end date, for 1 Jun to 1 Sep, 31 Aug to 30 Nov, 30 Nov 2027 to 29 Feb 2028, 30 Nov 2026 to 28 Feb 2027 and 31 Dec to 31 Mar; listed again later without any action; cooldown combines with other exclusions (still hidden when unavailable) |
    | Administrator recording and corrections | 5 | Pass | admin records a donation (source `admin`, audited, future date refused, unknown donor 404); correction recalculates the end dates and audits old and new values with the reason; voiding the only donation clears the cooldown, a voided donation cannot be changed (409) and its date can be reported again; voiding one of several keeps the latest remaining end date; invalid corrections refused (missing or unneeded date, same date, future, missing or short reason, unknown action, clash with another donation 409, unknown donation 404) |

    Open decision OD-13 (earliest allowed donation date) is not tested because no lower bound exists yet.
  - _Requirements: 12, 13_

- [ ] 16.6 Blood centre tests — **SKIPPED at the user's request (not executed)**
  - **Description:** Listing, area search, verified-only, contact and directions links.
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_centres.py` (not created)
  - **Outcome:** Results for centre area.
  - **Acceptance criteria:** As 16.2.
  - **Status note:** Skipped by the user's decision. No centre-area tests were written or run, so public listing, area search, verified-only filtering and contact/directions links have no functional test results. The 14.9 and 14.11 page checks and the 15.2 contract check still cover the frontend side.
  - _Requirements: 14, 15_

- [ ] 16.7 Administration and audit tests — **SKIPPED at the user's request (not executed)**
  - **Description:** Admin and super admin permissions, donor and centre management, audit event generation (and absence of OTP/phone in audit).
  - **Depends on:** 16.1
  - **Files:** `tests/functional/test_admin.py` (not created)
  - **Outcome:** Results for admin area.
  - **Acceptance criteria:** As 16.2.
  - **Status note:** Skipped by the user's decision. Partly covered elsewhere: role checks and `ACCESS_DENIED` auditing for every `/admin` route, staff grant/revoke/suspend/promote/demote (16.2); donor suspension (16.2, 16.4); admin cannot change consent (16.3); admin donation recording, correction and voiding (16.5); no OTP, token or mobile number in logs or audit for login and seeker flows (16.2, 16.4). Not tested: admin donor search and record view (including the `?mobile=` lookup), donor correction, the coordinates API (16.3 and 16.4 wrote coordinates directly into the fake tables instead), centre management, reference data management beyond creating a questionnaire, the audit log viewer, platform settings updates through the API, and a full sweep of every audit event for phone numbers.
  - _Requirements: 17, 18, 19_

- [ ] 16.8 Integration test script — **SKIPPED at the user's request (not written, not executed)**
  - **Description:** Script calling a deployed `dev` stack: frontend → API Gateway, API Gateway → Lambda, Lambda → DynamoDB, OTP in test mode. Runs only if you approve a `dev` deployment; otherwise reported as not executed.
  - **Depends on:** 16.2–16.7
  - **Files:** `tests/integration/test_api_dev.py`, `tests/integration/README.md` (not created)
  - **Outcome:** Integration results or a clear "not executed" record.
  - **Acceptance criteria:** No result claimed without execution; script refuses `prod`.
  - **Status note:** Skipped by the user's decision. There are no integration results: nothing has been run against AWS, so the wiring between CloudFront, API Gateway, Lambda, DynamoDB, KMS and Secrets Manager is untested. `docs/DEPLOYMENT.md` (17.4) lists manual verification steps for after a `dev` deployment instead.
  - _Requirements: Stage 5 integration_

## 17. Deployment Preparation

- [x] 17.1 CloudWatch alarms and metrics (Stage 4)
  - **Description:** Add alarms from design §8.7 with no actions (OD-18); confirm EMF metric names used in code.
  - **Depends on:** all function tasks
  - **Files:** `infrastructure/template.yaml`
  - **Outcome:** Monitoring defined.
  - **Acceptance criteria:** `sam validate --lint` passes; no SNS resources.
  - **Implementation notes:** 21 `AWS::CloudWatch::Alarm` resources with no actions (OD-18): Lambda errors per function (10), API 5XX rate, OTP delivery failures, WAF blocked-request spike (threshold 300 per 5 min, [Proposed]) and DynamoDB read+write throttle events per table (8, metric math). Metric check: `ContactsDisclosed` (count of newly revealed contacts) and `SearchFallbackToArea` (`Reason` = `radius_disabled` / `no_verified_origin`) were listed in design 8.7 but not emitted, so they were added in `search_service`. `emit_metric` now also publishes an `[Environment]`-only dimension set whenever extra dimensions are given, so the `OtpDeliveryFailure` alarm can watch all purposes and providers. Design 8.7 updated. Extra files: `backend/utils/logging.py`, `backend/services/search_service.py`. `sam validate --lint` passes for dev and prod. Check 171 passed 22/22; the earlier checks for logging (32, updated for the new dimension sets), OTP (73, 74), search (81–84) and centres (101) all still pass.
  - _Requirements: 22.6_

- [x] 17.2 Deployer IAM policy document (Stage 4)
  - **Description:** Least-privilege policy for the person or role that runs `sam deploy` in `ap-south-1`, with a region condition.
  - **Depends on:** 17.1
  - **Files:** `infrastructure/policies/deployer-policy.json`
  - **Outcome:** Documented deployment permissions.
  - **Acceptance criteria:** Policy includes an `aws:RequestedRegion = ap-south-1` condition where the service supports it.
  - **Implementation notes:** **Deviation:** two files, `deployer-policy.json` and `deployer-policy-2.json`, plus `policies/README.md`, because the full policy (about 9,000 characters) is over the 6,144-character limit for one customer managed policy. Both files start with an explicit Deny on every action except `iam:*`, `cloudfront:*` and `sts:*` when `aws:RequestedRegion` is not `ap-south-1` (those three are global services called through us-east-1, so they are scoped by resource instead). Allow statements are scoped to `kbdc-dev`/`kbdc-prod` stacks, `kbdc-<env>-*` names, `kbdc/<env>/*` secrets, the SAM artifact bucket and the SAM transform. `iam:PassRole` is limited to lambda and apigateway, attaching managed policies is limited to the two the template uses, and KMS data-key use must come through DynamoDB, Secrets Manager or S3 in ap-south-1. Not included: secret reads, DynamoDB data access, IAM users or keys, and SNS. Not tested against AWS; the README gives the read-only Access Analyzer validation command. Verified by a 25-check script, including a cross-check that every resource type in the template has matching permissions.
  - _Requirements: 21.4, 21.12_

- [x] 17.3 Template and build check (Stage 4)
  - **Description:** Run `sam validate --lint` and `sam build` locally; fix issues. No deploy.
  - **Depends on:** 17.1
  - **Files:** as needed
  - **Outcome:** Buildable application.
  - **Acceptance criteria:** Both commands succeed; output reported.
  - **Implementation notes:** `sam validate --lint` passes for `parameters/dev.toml` and `parameters/prod.toml` ("valid SAM Template", exit 0). `sam build --config-file parameters/dev.toml` first failed: "Binary validation failed for python ... runtime: python3.13" (the machine had Python 3.15 and 3.12 only, and Docker is not used, per the user). Fixed without code changes: Python 3.13.18 installed with `uv python install 3.13` and put first on PATH for the build process only. Second run: "Build Succeeded", artifacts in `infrastructure/.aws-sam/build` (gitignored), 10 functions; every `Handler` resolves to a file in its package, with no `.pyc` files (AuthFunction package 365 KiB). No third-party dependencies (`backend/requirements.txt` is comments only). No deploy. Requirement for whoever builds: a `python3.13` interpreter on PATH (to be documented in 17.4).
  - _Requirements: 22.4_

- [ ] 17.4 Deployment documentation (Stage 6)
  - **Description:** `docs/DEPLOYMENT.md` with prerequisites, permissions, region, SAM build/deploy commands, parameters, secrets setup (including WhatsApp provider once AD-004 decided), bootstrap, seed (dev), frontend build and S3 sync, CloudFront invalidation, verification steps, rollback.
  - **Depends on:** 17.3, Stage 5 approval
  - **Files:** `docs/DEPLOYMENT.md`
  - **Outcome:** Complete deployment guide.
  - **Acceptance criteria:** Every command targets `ap-south-1`; no commands executed against AWS.
  - _Requirements: Stage 6_

- [x] 17.5 Final deployment review (Stage 6)
  - **Description:** Infrastructure summary, services, estimated configuration, secrets and integrations, outstanding dependencies, pre-deployment checklist.
  - **Depends on:** 17.4
  - **Files:** `docs/DEPLOYMENT.md` (review section)
  - **Outcome:** Ready-for-approval deployment package.
  - **Acceptance criteria:** Lists every open AD/OD item that affects production.
  - **Implementation notes:** `docs/DEPLOYMENT.md` section 13: infrastructure summary per service with its configuration; cost drivers (fixed monthly items vs usage) without figures, because no pricing was checked; integrations (WhatsApp not implemented, no fallback, no notifications, default domain); every open AD/OD item from requirements and design with its effect on prod and whether it blocks the launch (AD-004, AD-003, AD-013, OD-16 and the medical content review block it); resolved items listed; pre-deployment checklists for every deployment, the first dev deployment and prod. **Added at the user's request:** `scripts/deploy.ps1` (section 14), which the user runs from their own terminal. Steps: checks, build, deploy, origin, testotp, seed, bootstrap, frontend, verify. It fixes the region to `ap-south-1`, shows the account and asks before every AWS-changing step (typing `prod` for prod), runs dry runs before seeding, bootstrap and the S3 sync, refuses `-Yes`, seeding, test-OTP and the `draft-1` privacy notice for prod, sets `AllowedOrigin` from `WebsiteUrl` (with a `.bak` backup, now in `.gitignore`) and redeploys, and runs read-only smoke checks. Tested locally without AWS on Windows PowerShell 5.1: parse check, dry runs for dev and prod, input checks, the `AllowedOrigin` rewrite on a copy, the secret JSON shape, and a real run of the `checks` step (156 tests OK, 0 contract mismatches, both templates valid). The AWS-calling steps have not been run.
  - _Requirements: Stage 6_

---

## Requirement coverage

| Requirement | Tasks |
|---|---|
| 1 Roles/RBAC | 4.1, 4.2, 11.6, 12.3, 16.2 |
| 2 Registration | 3.4, 5.3, 14.5, 16.3 |
| 3 Authentication | 3.8, 4.1–4.5, 14.4, 16.2 |
| 4 Profile/status | 5.4, 5.5, 11.2, 14.7, 16.3 |
| 5 Questionnaire | 2.10, 5.1, 11.4, 14.5 |
| 6 Willingness | 6.1, 6.2, 14.7, 16.3 |
| 7 Consent | 5.3, 5.4, 14.5, 14.7, 16.3 |
| 8 Search | 8.1–8.5, 14.8, 16.4 |
| 9 Radius | 3.7, 8.3, 10.1, 11.3 |
| 10 WhatsApp OTP | 7.1, 7.4, 7.5, 14.8, 16.4 |
| 11 OTP controls | 2.6, 3.6, 7.2, 7.3, 16.4 |
| 12 Donations | 9.1, 9.2, 14.6, 16.5 |
| 13 Suppression | 3.5, 8.1, 9.1, 9.2, 16.5 |
| 14 Centre directory | 10.1, 10.2, 14.9, 16.6 |
| 15 Centre management | 10.3, 11.5, 14.11, 16.6 |
| 16 Reference data | 2.8, 2.10, 5.1, 5.2, 11.4, 14.12 |
| 17 Admin | 11.1–11.6, 14.10–14.12, 16.7 |
| 18 Super admin | 12.1–12.4, 14.13, 16.7 |
| 19 Audit | 2.9, 13.1, 13.2, 8.4, 16.7 |
| 20 Frontend | 14.1–14.13, 15.2 |
| 21 Security | 1.2–1.6, 3.2, 3.4, 4.x, 17.2 |
| 22 NFR | 2.1, 17.1, 17.3 |
| 23 Exclusions | No task implements an excluded feature |

**Total:** 92 tasks: 82 in Stage 4 (including 17.1–17.3), 8 in Stage 5 (group 16), 2 in Stage 6 (17.4–17.5).

**Change 001** adds tasks C.1–C.9 (below). They replace the OTP parts of groups 4, 7, 8, 12, 14 and 16. Rows 10, 11 and 18 above now map to C.2–C.4, C.6 and C.7.

---

## C. Change 001: remove WhatsApp OTP, public contacts, donor PIN, admin password

Spec: the Change 001 blocks in `requirements.md`, design **§14**, and `change-001-no-otp.md`. As before, one task at a time with a report after each. Only `dev` is deployed.

- [x] C.1 Update the spec documents
  - **Description:** Change 001 blocks in `requirements.md` (Req 2, 3, 7, 8, 10, 11, 17, 18 and the open decisions), design §14 with pointers in §6.1, §6.2, §7.1, §7.3, §7.5, §7.6, §7.10 and §9.1, and these tasks.
  - **Files:** `requirements.md`, `design.md`, `tasks.md`, `change-001-no-otp.md`
  - **Acceptance criteria:** Every decision D1–D5 and every accepted risk is traceable to a requirement or design section.
  - **Implementation notes:** Done. The admin password is never written into the spec, code or configuration; it is set with `set_admin_password.py` (C.4).

- [x] C.2 Backend: public registration, PIN and lockout
  - **Description:** `utils/pin.py` (PBKDF2, rules, constant-time verify); public `POST /donors` with `mobile` and `pin`, per-IP limit, single transaction with account, guard, profile and audit (§14.3); `POST /auth/pin` with lockout, generic errors, timing-equal path for unknown numbers; `PUT /admin/donors/{id}/pin`.
  - **Files:** `backend/utils/pin.py`, `backend/services/auth_service.py`, `backend/services/donor_service.py`, `backend/services/admin_service.py`, `backend/functions/auth_handler.py`, `backend/functions/donor_handler.py`, `backend/functions/admin_handler.py`, `backend/services/rate_limiter.py`
  - **Acceptance criteria:** No PIN in logs, audit, responses or records (only the hash); 5 failures in 15 minutes lock the number; unknown number and wrong PIN give the same response.
  - _Requirements: 2 (C001, 2.10, 2.11), 3 (C001 1–3, 7), 17.8_
  - **Implementation notes:**
    - New `utils/pin.py` (PBKDF2-HMAC-SHA256, 210,000 iterations, 16-byte salt + mobile pepper, rules 4–6 digits, no single repeated digit, no 1234/12345/123456 or reverse; constant-time verify; `dummy_verify` for unknown numbers) and `services/identity.py` (`mobile_hash_for`, `mobile_pepper`, `normalise`, moved out of `otp_service`, which now delegates until C.3).
    - `rate_limiter`: IP hash now uses the mobile pepper (the OTP pepper secret goes in C.5); new `check_register` (10/h per IP, counts invalid attempts too), `check_pin_attempt` (30/h per IP, then lockout at 5 failures per number) and `record_pin_failure`. The lockout uses a fixed 15-minute window, so a lock lasts until the window ends (up to 15 minutes).
    - `users_repository`: `pin_fields` on new accounts, `set_pin_op`.
    - `donor_service.register_public` replaces the signed-in `create_profile` (removed): one transaction with account, guard, `ACCOUNT_CREATED`, profile, locations, `DONOR_CREATED`; 409 points to Edit my details; returns profile + tokens.
    - `auth_service.pin_login` and `POST /auth/pin`; `admin_service.reset_pin` and `PUT /admin/donors/{id}/pin`.
  - **Checked with:** a temporary 18-test script on the 16.1 harness with the new routes added (the template routes change in C.5). All 18 pass, including no PIN in tables, audit or logs, lockout and unlock, per-IP limits, equal responses and equal timing (23 ms vs 23 ms) for wrong PIN and unknown number, and PIN reset ending sessions.
  - **Known breakage until C.7:** the existing suite now has 77 of 156 failing, all because the old helpers register donors through the signed-in `POST /donors` without `mobile` and `pin`. C.7 rewrites them.
  - **For C.5:** the donor function's role needs `mobile-pepper` and `jwt-keys` read, T1 `PutItem`, T5 (`security`) read/write for rate limits and refresh tokens; the `DonorCreateRequest` model must allow `mobile` and `pin`; new routes `POST /auth/pin` (auth function) and `PUT /admin/donors/{id}/pin` (admin function, model with `pin` and `reason`).

- [x] C.3 Backend: public search
  - **Description:** Remove the seeker session code and reveal limits; signed, stateless page tokens with seed and expiry; `CONTACT_DISCLOSED` with actor `anonymous`, still fail-closed (§14.5). Delete `otp_service`, `seeker_service`, `services/whatsapp/`, the seeker OTP handler and the seeker authorizer; remove the OTP and reveal settings.
  - **Files:** `backend/services/search_service.py`, `backend/functions/search_handler.py`, `backend/utils/config.py`, removed modules
  - **Acceptance criteria:** Search works without a token; tampered, expired or mismatched page tokens are refused; nothing imports the removed modules.
  - _Requirements: 8 (C001), 10 and 11 (withdrawn)_
  - **Implementation notes:**
    - **Deleted:** `services/otp_service.py`, `services/seeker_service.py`, `services/whatsapp/` (5 files), `functions/seeker_otp_handler.py`; the seeker authorizer (`authorizer.seeker_handler`), `rbac.seeker_session_id`, the OTP login in `auth_handler`/`auth_service`, 14 OTP-challenge and seeker-session functions in `security_repository`, `crypto.generate_otp`/`otp_hash`, `errors.OtpInvalid`, `validation.otp_code`, `config.otp_provider_mode`, the OTP and reveal limits in `rate_limiter`, and the 10 OTP/seeker/reveal settings.
    - **Search:** `search_service.search(body, now)` is public; ranking, filters and result fields unchanged. The shuffle seed is random per search; page tokens reuse `audit_service.sign_page_token` (1-hour expiry, design §14.5 corrected) and hold seed, offset and search ID. `CONTACT_DISCLOSED` per page with actor `anonymous`, target `SEARCH#<search id>`, still written before results are returned.
    - **Settings:** `validate_settings_update` now drops stored keys no longer in the schema, so the old OTP values disappear on the next settings change.
    - **Redaction:** `pin`, `pin_hash`, `pin_salt`, `new_pin`, `current_pin`, `password_hash`, `salt` and `hash` added to the log and audit deny-lists. The default 401 message is now "Please sign in to continue." (the API Gateway 401 response text changes in C.5).
    - **Test harness:** `fakes.py` and `helpers.py` no longer import the WhatsApp modules (minimum needed to load; C.7 rewrites the helpers). The `CaptureSender` fake is removed.
  - **Checked with:** a sweep that compiles every backend and script file, imports every handler and searches for references to the removed code (none left except redaction keys and one comment); 8 temporary search checks (public search, 25 results over 3 pages with no limit, stable order within a search and different order between searches, forged, made-up, mismatched and expired tokens refused, audit per page with one search ID, fail-closed, filters unchanged, removed settings and modules); and the 18 C.2 checks again (the 3 that used the OTP-based `staff()` helper now create the admin account directly). All pass.
  - **Still broken until C.7:** the old functional tests, which sign in through OTP.

- [x] C.4 Backend: administrator password sign-in
  - **Description:** `POST /auth/admin` (§14.4) with per-IP limit and global lockout; `scripts/set_admin_password.py` (getpass, secret, account item, audit); remove staff management (`/admin/users*`, grant/change functions); remove `bootstrap_super_admin.py`.
  - **Files:** `backend/services/auth_service.py`, `backend/functions/auth_handler.py`, `backend/functions/super_admin_handler.py`, `backend/services/super_admin_service.py`, `scripts/set_admin_password.py`
  - **Acceptance criteria:** No password or default credential in code or config; wrong credentials give one generic error; 5 failures lock admin sign-in for 15 minutes.
  - _Requirements: 3 (C001 4–7), 18 (C001)_
  - **Implementation notes:**
    - New `utils/passwords.py` (PBKDF2-HMAC-SHA256, 600,000 iterations, 16-byte salt; 8–128 characters, no leading or trailing space; the password is used exactly as typed; verification always does the full work).
    - `auth_service.admin_login` and `POST /auth/admin`: per-IP limit 20/h, global lockout after 5 wrong attempts in a 15-minute window, username not case-sensitive, one message for every failure ("Username or password is incorrect."), 503 "Admin sign-in is not set up yet." until the secret is set, account must be an active `super_admin`; audits `ADMIN_LOGIN_FAILED` / `ADMIN_LOGIN_SUCCEEDED`; metric `AdminLoginFailed`.
    - New `scripts/set_admin_password.py --env <env> [--username admin] [--dry-run]`: asks twice with `getpass`; one transaction creates or updates the account (role `super_admin`, no mobile; `token_version` bumped on change) and writes `ADMIN_PASSWORD_SET`; then stores `{username, user_id, salt, hash, iterations}` in `kbdc/<env>/admin-credentials`. Reruns keep the same account.
    - **Removed:** `services/super_admin_service.py`, `scripts/bootstrap_super_admin.py`, the `/admin/users*` handler routes, `users_repository.list_staff` and `count_active_super_admins`. `super_admin_handler` keeps the settings routes only.
  - **Checked with:** 12 temporary checks (script dry run, bad username, short, mismatched and padded passwords write nothing; secret holds only the hash; sign-in and admin routes; logout; equal answers for wrong username and wrong password, and equal timing (65 ms each); exact password incl. inner spaces; lockout and unlock; per-IP limit; not set up; password change ends sessions and keeps the account; suspended account refused; `/admin/users` gone; donor gets 403 on settings; no password text in tables, secret, audit, logs or script output). The 18 C.2 and 8 C.3 checks still pass.
  - **Existing dev data:** the two super-admin accounts created earlier by mobile number can no longer sign in (no OTP; PIN sign-in refuses staff). They stay in the table, unused.
  - **For C.5:** auth function: env `SECRET_ADMIN_CREDENTIALS`, `GetSecretValue` on that secret only, `POST /auth/admin` route with a request model (username ≤ 64, password ≤ 128); remove the three `/admin/users*` events and the super-admin function's now-unneeded IAM statements.

- [x] C.5 Infrastructure template
  - **Description:** Routes per §14.2 (34); remove the seeker OTP function, seeker authorizer, OTP routes, `OtpProviderMode`, `otp-pepper`, `test-otp`, `whatsapp-provider`; add `admin-credentials`; IAM changes; WAF auth rule and renamed throttle parameters; alarms per §14.7; update both parameter files.
  - **Files:** `infrastructure/template.yaml`, `infrastructure/parameters/dev.toml`, `infrastructure/parameters/prod.toml`, `infrastructure/policies/*` if needed
  - **Acceptance criteria:** `sam validate --lint` passes for dev and prod; `sam build` succeeds.
  - **Implementation notes:**
    - **Removed:** parameters `OtpProviderMode`, `OtpThrottle*`, `OtpVerifyThrottle*`, `WafOtpRateLimit`; rule `NoTestOtpInProd`; condition `IsNotProd`; env `OTP_PROVIDER_MODE`; secrets `otp-pepper`, `whatsapp-provider`, `test-otp`; the seeker authorizer and seeker OTP functions with their log groups; routes `/auth/otp`, `/auth/otp/verify`, `/search/otp`, `/search/otp/verify`, `/search/session/end`, `/admin/users` (GET, POST), `/admin/users/{id}`; models `OtpRequest`, `OtpVerifyRequest`, `GrantAdminRequest`, `ChangeStaffRequest` and the 10 OTP/reveal keys of `SettingsUpdateRequest`; alarms for the two removed functions and `otp-delivery-failure`.
    - **Added:** parameters `AuthThrottleRate`/`AuthThrottleBurst` and `WafAuthRateLimit`; secret `kbdc/<env>/admin-credentials` (placeholder `{"configured": false}`, no password; CloudFormation leaves the operator's value alone); routes `POST /auth/pin`, `POST /auth/admin` (auth function), `PUT /admin/donors/{id}/pin` (admin function); models `PinLoginRequest`, `AdminLoginRequest`, `AdminPinResetRequest`; `mobile` and `pin` (required) in `DonorCreateRequest`; method throttling on `/auth/pin`, `/auth/admin`, `POST /donors`; WAF rule `AuthPathRateLimit` (path ends with `/auth/pin`, `/auth/admin` or `/donors`); alarms `pin-login-failures` (> 50 in 5 min, proposed) and `admin-login-failures` (> 5 in 5 min).
    - **Changed:** `POST /donors` and `POST /donors/search` have no authorizer. Auth function: env `SECRET_MOBILE_PEPPER`, `SECRET_ADMIN_CREDENTIALS`, `SECRET_JWT_KEYS` and read access to those three only; users table `GetItem`/`UpdateItem` (no `PutItem`); 512 MB for PBKDF2. Donor function: env and read access for `jwt-keys` and `mobile-pepper`, users `PutItem`, security table read/write, 512 MB. Search function: page-token-key read, security table access removed. Super-admin function: users `GetItem`, settings, audit only (staff index, donors and mobile pepper access removed). Search `page_token` max length 1024. Gateway 401 message "Please sign in to continue."
    - **Parameter files:** OTP parameters replaced by `AuthThrottleRate`/`AuthThrottleBurst` (dev 2/5, prod 5/10, the old OTP request values) and `WafAuthRateLimit` (100); `AllowedOrigin` kept (dev still has the CloudFront URL).
  - **Checked with:** `sam validate --lint` for dev and prod (both valid); `sam build` for dev (succeeded, 8 functions); a script confirming 34 routes in the template, each with a matching handler route, exactly the intended public routes, no seeker authorizer, none of the removed routes, and each function's secret variables matching what its code reads. 20 alarms (was 21).
  - **Not done here:** the API contract check (`check_api_contract.py`) will report mismatches until the frontend changes in C.6; `deploy.ps1` still expects 21 alarms and the `testotp`/`bootstrap` steps (C.8). Deploying this template deletes the old OTP secrets and the two seeker functions in dev.

- [x] C.6 Frontend
  - **Description:** Edit-my-details page (mobile + PIN), public registration with PIN and public-number consent text, search without the WhatsApp step, admin sign-in page, remove the administrators page and seeker token code, update the wording on all pages (§14.8).
  - **Files:** `frontend/pages/*.html`, `frontend/pages/admin/login.html`, `frontend/js/*.js`, `frontend/js/pages/*.js`
  - **Acceptance criteria:** `scripts/check_api_contract.py` reports 0 mismatches; no page refers to WhatsApp or OTP.
  - **Implementation notes:**
    - `login.html` / `login.js` rewritten as **Edit my details**: mobile + PIN → `POST /auth/pin`; the PIN input is a password field, cleared after every attempt and never stored; 401/429 shown as clear alerts; links to registration and admin sign-in; forgotten-PIN guidance.
    - New `pages/admin/login.html` + `js/pages/admin-login.js`: username + password → `POST /auth/admin`; clears any donor session first; 401/429/503 messages. `session.redirectToLogin` now sends admin and super pages to the admin sign-in and everything else to Edit my details.
    - `register.html` / `register.js`: public (no sign-in guard); editable mobile, PIN and confirm-PIN fields; client checks mirror the server PIN rules (`validation.newPin`); `POST /donors` without a token; the returned tokens are stored so the donor lands on the dashboard; a 409 shows the server's "use Edit my details" message.
    - Consent text on registration and profile: the number is "shown publicly to anyone who searches".
    - `search.html` / `search.js`: the WhatsApp panel, session bar, End-session button and contact counter removed; `POST /donors/search` without a token; an expired page token (1 hour) shows "search again".
    - `session.js`: seeker session functions removed, `ADMIN_LOGIN_PAGE` added. `api.js`: the `seeker` auth mode removed. `validation.js`: `otp()` replaced by `pin()` and `newPin()`.
    - Admin donor page: new **Set a new PIN** form (`PUT /admin/donors/{id}/pin`, PIN + reason, confirmation dialog, inputs cleared).
    - Settings page: OTP, seeker-session and contact-limit settings removed.
    - Deleted `pages/super/admins.html` and `js/pages/super-admins.js`; the Administrators link removed from all admin pages and the admin home.
    - Wording on the home, How it works, Privacy and Contact pages: WhatsApp steps replaced (search shows donors straight away; register with mobile and PIN; listed numbers are public; PIN stored as a hash; forgotten PIN via an administrator). The "Sign in" navigation link is now "Edit my details" on every page; "Become a donor" links go straight to registration.
  - **Bug fixed (from task 14.10):** the admin donor page sent `status` instead of `account_status` when suspending or reinstating a donor, which API Gateway's request model (and the handler) would reject, so suspension from the admin page could never have worked. It now sends `account_status`. The skipped admin tests (16.7) would have caught this.
  - **Checked with:** `check_api_contract.py` (34 routes, 38 frontend calls, 0 mismatches); `node --check` on every JS file (no syntax errors); a script matching every element ID used by each page script against its HTML (all present except the reference page's form fields, which are created in code), all internal page links (none broken) and no remaining use of seeker or OTP functions; a scan for WhatsApp, OTP and seeker-verification wording (none left except CSS class names and the word "seekers" meaning people searching). **Not run:** a browser test of the new pages (the earlier browser harness was not re-run).

- [x] C.7 Tests
  - **Description:** New helpers (PIN sign-in, public registration, admin password); delete the OTP tests; rewrite `test_auth_rbac.py` and `test_seeker.py`; adjust `test_donor.py`, `test_donation.py` and `test_harness.py`; add tests for the PIN and password rules, lockout, PIN reset, and page tokens.
  - **Files:** `tests/functional/*`
  - **Acceptance criteria:** `python -m unittest discover tests/functional` runs and passes; real results reported.
  - **Implementation notes:**
    - **Harness:** `fakes.py` drops the OTP secrets and sender, adds the admin-credentials secret and `put_secret_value`. `helpers.py`: `register_donor` (public `POST /donors` with mobile + PIN), `login` (`POST /auth/pin`), `staff` (staff account created directly, since there is no staff sign-up), `set_admin_password` / `admin` (`POST /auth/admin`), `search` / `found` (public search), `next_ip` (a fresh source IP per helper call so per-IP limits do not interfere); PIN hashing uses 1,000 iterations in tests (`FAST_PIN_HASH`; one test runs the real 210,000); seeker authorizer support removed; the gateway 401 message updated.
    - **Deleted:** `test_seeker.py` (OTP and reveal-limit tests). **New:** `test_search.py`. **Rewritten:** `test_auth_rbac.py`, `test_harness.py`, `test_donor.py`; `test_donation.py` adjusted (public search, no-profile case via a staff account, the staff self-donation test replaced by a donor-role audit test).
    - The temporary C.2, C.3 and C.4 checks are now part of these files.
  - **Results** of `python -m unittest discover -v tests/functional`: **164 tests, all OK** (1.7 s).

    | File | Tests | Covers |
    |---|---|---|
    | `test_auth_rbac.py` | 59 | PIN sign-in (tokens, number formats, equal answer and equal timing for wrong PIN and unknown number, bad input, lockout after 5 and unlock, 30/h per-IP limit, suspended donors, staff cannot use PINs), PIN hashing and rules, admin sign-in and `set_admin_password.py` (dry run and bad input write nothing, only a hash stored, password change keeps the account and ends sessions, wrong credentials look the same, exact password, lockout, per-IP limit, not set up, suspended account, equal timing), refresh and logout, token checks (expiry with skew, tampering, algorithms, keys, issuer/audience/type/claims, key rotation, unknown account, higher-role claim, missing context, Bearer scheme), the 12 public and 22 protected routes, removed routes gone, identity in the request ignored, role checks on all 16 admin routes, settings super-admin only, role and status changes at once, donor suspension, PIN reset by the admin |
    | `test_donor.py` | 45 | public registration (success, PIN stored only as a hash, mobile and PIN required and checked, normalisation, no coordinates, all errors at once, privacy notice, area and PIN-code rules, blood group, one profile per number with the Edit my details message, 10/h per-IP limit incl. invalid attempts, consents, availability, willingness rules, towns, Malayalam names, questionnaire versions), profile view and update, willingness locations, consent withdrawal and re-grant, admin cannot change consent, deactivation (number stays taken, sign-in refused) |
    | `test_search.py` | 19 | public search without a token, exact blood group, validation, area tiers, one result per donor, no-results message, 25 results over 3 pages with no limit, order stable within and different between searches, forged/made-up/mismatched/expired page tokens refused, consent change applies to the next page, radius search and fallbacks, allowed fields only, filters, audit per page with one search ID, fail-closed audit, source IP not stored |
    | `test_donation.py` | 25 | unchanged cooldown, boundary and admin donation tests, using public search |
    | `test_harness.py` | 16 | route table (34 routes), clock, registration and sign-in helpers, gateway behaviour, token expiry, staff and admin helpers, public search helper, audit clock, logs, settings, fast and real PIN hashing, isolation |
  - **Not covered** (as before): the centre area (16.6), parts of the admin area (16.7), integration against AWS (16.8) and browser tests of the frontend.

- [x] C.8 Scripts and documentation
  - **Description:** `deploy.ps1` (`adminpw` step replaces `testotp` and `bootstrap`); `seed_data.py` gives test donors a dev-only PIN; `docs/DEPLOYMENT.md` and `README.md` updated.
  - **Files:** `scripts/deploy.ps1`, `scripts/seed_data.py`, `scripts/seed/test_donors.json`, `docs/DEPLOYMENT.md`, `README.md`
  - **Acceptance criteria:** Dry runs work; every AWS command targets `ap-south-1`.
  - **Done:**
    - `deploy.ps1`: steps `checks, build, deploy, origin, adminpw, seed, frontend, verify`. `adminpw` (with `-SetAdminPassword`, `-AdminUsername`, default `admin`) runs `set_admin_password.py` with a dry run first, then the hidden password prompt. `-TestNumbers`, `-SuperAdminMobile` and the OTP mode warning are removed; prod shows a public-search warning (AD-013). Verify expects 20 alarms.
    - Seed: the 4 test donors get dev PIN 2580; existing seeded donors without a PIN get it added.
    - `DEPLOYMENT.md` rewritten for Change 001 (4 secrets, 8 functions, 34 routes, 1 authorizer, 20 alarms, `AuthThrottle*`/`WafAuthRateLimit`, admin password section, new manual checks in section 10, public search and PIN risks in sections 12–13). `README.md`: admin password section replaces bootstrap.
    - **Fixed while testing:** `utils/logging.py` masked 10 digits at the end of a UUID as a mobile number (for example `...-b09323098196`), which made a test fail at random and would have corrupted IDs in logs. The regex now ignores digits next to letters. A test that sorted two same-millisecond audit events by random ID now compares without order.
  - **Verified locally:** script parses with 0 errors; dry runs for dev (default, all switches, step list), prod plan; refusals for a bad username, prod seed and the old `testotp` step; `-Steps checks` passes (164 tests OK, 0 contract mismatches, `sam validate --lint` valid for dev and prod); 5 more full test runs all OK; `seed_data.py --dry-run` plans 36 items; `set_admin_password.py --dry-run` makes no AWS calls. No AWS call was made.

- [x] C.9 Redeploy dev
  - **Description:** The owner runs `deploy.ps1` for dev and sets the admin password; then checks registration, Edit my details, public search and admin sign-in by hand.
  - **Acceptance criteria:** Verify step passes; manual checks reported by the owner.
  - **Done:** The owner ran `deploy.ps1 -Env dev -SetAdminPassword -Seed`. Read-only checks afterwards: stack `UPDATE_COMPLETE`; OTP secrets removed, `admin-credentials` set; old super-admin pages removed from the bucket; `-Steps verify` all OK (20 alarms, none in ALARM). The owner reported registration, Edit my details, public search, admin sign-in and the PIN 2580 test donor working.
  - **Follow-ups raised by the owner:** admins cannot delete a donor (by design, Req 4.10) — the owner chose permanent deletion (Change 003); all Kerala geography and the KSACS centres (Change 002, on hold until a local-body list is available).

## Change 003 — Administrator permanently deletes a donor

Spec: `change-003-delete-donor.md`, Requirement 4.10 (replaced) and 17.9, design section 15. Change 002 is on hold and keeps its number.

- [x] E.1 Spec update
  - **Description:** Change document, Requirement 4.10 replaced, Requirement 17.9 added, design section 15.
  - **Files:** `change-003-delete-donor.md`, `requirements.md`, `design.md`, `tasks.md`
  - **Acceptance criteria:** Approved by the owner before E.2 starts.

- [x] E.2 Backend and route
  - **Description:** `admin_service.delete_donor` (locations, donations in batches of at most 90, then profile + account + mobile guard + `DONOR_DELETED` in one transaction; retry-safe). `DELETE /admin/donors/{id}` in `admin_handler.py` and `template.yaml` (method, CORS `DELETE`, IAM `DeleteItem`). Donor routes return 404 when the donor record is missing.
  - **Files:** `backend/services/admin_service.py`, `backend/functions/admin_handler.py`, repositories as needed, `infrastructure/template.yaml`
  - **Acceptance criteria:** `sam validate --lint` passes for dev and prod; existing 164 tests still pass.
  - **Done:**
    - `users_repository.delete_donor_account_ops`: deletes the account only while `role = donor`, and the mobile guard only if it belongs to the account (a missing guard does not block).
    - `admin_service.delete_donor`: checks `confirm == "DELETE"` and a 3–300 character reason; refuses the caller's own account (403), non-donor accounts (403) and unknown IDs (404); deletes locations, then donations (≤90 per transaction, read until empty), then profile + account + guard + `DONOR_DELETED` in one transaction. A condition failure in the last step returns 409.
    - `admin_handler.py`: `DELETE /admin/donors/{id}`.
    - `template.yaml`: `DeleteDonor` event with request model `AdminDonorDeleteRequest`; CORS allow-methods now include `DELETE`; admin role gains `dynamodb:DeleteItem` on the users and donors tables (it already had it on donor-locations and donations).
    - Sessions end at once (rbac returns 401 for a missing account), so no donor-route change was needed; spec updated to say so. Audit target is `DONOR#<id>`, like the donor's other admin events.
    - Route-count assertions updated: 35 routes, 23 protected, 17 admin routes (the rbac tests now also check that donors and unsigned callers are refused on the new route).
  - **Verified locally:** full suite 164 OK (twice); `sam validate --lint` valid for dev and prod; contract check 0 mismatches (new route listed as not yet called by the frontend). A temporary smoke test (outside the repo) ran the whole flow: wrong confirmation 400; delete 200; account, guard, profile, location and donation removed; one audit event without personal data; gone from search; old access and refresh tokens 401; second delete 404; same number registers again; own account 403.

- [x] E.3 Frontend
  - **Description:** "Delete donor permanently" card on the admin donor page: warning, reason, typed `DELETE`, danger dialog, return to the donor list.
  - **Files:** `frontend/pages/admin/donor.html`, `frontend/js/pages/admin-donor.js`, `frontend/js/pages/admin-donors.js` (success message)
  - **Acceptance criteria:** API contract check reports 0 mismatches.
  - **Done:**
    - `api.js`: `api.delete(path, body, options)` (DELETE with a JSON body).
    - `donor.html`: last card "Delete donor permanently" with the warning (cannot be undone, signed out at once, same number can register again), a note on the audit log, 35-day backups and Suspend as the alternative, a reason field and a "Type DELETE to confirm" box. The button starts disabled.
    - `admin-donor.js`: the button is enabled only while the box says exactly `DELETE`; client checks for the reason and the word; danger confirmation dialog; on success go to `donors.html?deleted=1`; 404 shows "This donor no longer exists", 409 shows the server message, other errors use `handleStaffError`.
    - `admin-donors.js`: shows "The donor was deleted permanently." once and removes `?deleted=1` from the address bar.
  - **Verified locally:** contract check 35 routes, 39 calls, 0 mismatches; `node --check` passes for the three changed scripts; every element ID the script uses exists in the page. Not tested in a browser yet (E.5, after the dev redeploy).

- [x] E.4 Tests
  - **Description:** Functional tests listed in change-003 section 5.
  - **Files:** `tests/functional/` (new `test_admin_delete.py`, helpers as needed)
  - **Acceptance criteria:** Full suite passes.
  - **Done:** `tests/functional/test_admin_delete.py`, 13 tests, no helper changes:

    | Class | Tests | What they check |
    |---|---|---|
    | `DeleteDonorTests` | 5 | Profile, account, mobile guard, location and donation erased; another donor untouched; one `DONOR_DELETED` event with exactly `{reason, locations_deleted, donations_deleted}` and no name, number or PIN; earlier audit events kept unchanged; gone from search; old access token, refresh token and PIN sign-in all 401; the same number registers again with a new ID; admin view and mobile lookup find nothing |
    | `DeleteRefusalTests` | 5 | `delete`, `Delete`, `DELETE ME`, `yes` refused; missing or short reason and missing confirmation refused; unknown ID and second delete 404 (one audit event only); own account 403; staff account 403; nothing deleted on any refusal |
    | `DeleteRobustnessTests` | 3 | 205 donations (more than one query page) deleted with no transaction over 100 operations; a failure before the last step leaves the donor out of search, and a second call finishes the job; a missing mobile guard does not block deletion |

    Donors and unsigned callers being refused on the route stay covered by the route-wide tests in `test_auth_rbac.py`.
  - **Verified locally:** full suite 177 OK, three runs in a row; contract check 0 mismatches. Not covered: browser behaviour of the new card (checked by hand in E.5).

- [x] E.5 Docs and dev redeploy
  - **Description:** `docs/DEPLOYMENT.md` (route count, manual check for deletion, retention note). The owner redeploys dev with `deploy.ps1 -Env dev -Steps checks,build,deploy,frontend,verify` and deletes a test registration.
  - **Acceptance criteria:** Verify step passes; the owner reports the deletion working and the same number registering again.
  - **Docs done:** `DEPLOYMENT.md` status note; section 4 (177 tests, 35 routes); section 10 row 14 (manual deletion check, test donors only); section 11 rows for a mistaken deletion and a deletion stopped part-way; section 12 risk row for permanent deletion; section 13.1 (35 routes, CORS DELETE); checklist "All 14 checks". `README.md` status.
  - **Deployed:** the owner ran `deploy.ps1 -Env dev -Steps checks,build,deploy,frontend,verify`; every verify check OK (stack `UPDATE_COMPLETE`, 20 alarms, none in ALARM). Read-only checks afterwards: the CORS preflight for `DELETE /admin/donors/{id}` returns `GET,POST,PUT,DELETE,OPTIONS` for the site origin; an unsigned DELETE returns 401.
  - **Owner's manual check:** deleted a donor from the admin page with no error. The follow-up checks in DEPLOYMENT.md row 14 (gone from admin and public search, PIN refused, same number registers again) are covered by the functional tests in E.4 and were not reported separately.

## Change 002 (part A) — Kerala districts and taluks, KSACS blood centres

Spec: `change-002-kerala-geography-centres.md`, Requirements 14.9, 15.7, 16.8, design section 16. Part B (local bodies for the remaining districts) waits for a local-body list.

- [x] D.1 Spec
  - **Description:** Change document, requirement additions 14.9, 15.7, 16.8, design section 16.
  - **Files:** `change-002-kerala-geography-centres.md`, `requirements.md`, `design.md`, `tasks.md`
  - **Acceptance criteria:** Approved by the owner before D.2 starts.

- [x] D.2 Reference data and loader
  - **Description:** `scripts/seed/kerala_districts_taluks.json` from `kerala_villages.csv` (14 districts, 78 taluks, PIN mappings, existing IDs kept); `scripts/load_reference.py` (add-only, dry run, prod confirmation).
  - **Acceptance criteria:** Counts 14 / 78; dry run lists what would be added; existing tests pass.
  - **Done:**
    - `scripts/seed/kerala_districts_taluks.json` (74 KB): 14 districts south to north (`sort` 1–14, LGD codes), 78 taluks (LGD codes; IDs `<district>-<name>`, the six dev IDs kept), 1,025 PIN mappings for 1,020 PIN codes (5 border PINs map to two districts each). Display names: "Attappady" for LGD "Tribal Taluk Office Attappadi", "Sulthan Bathery" for "Sulthanbathery" (LGD name kept in `lgd_name`). Generated once with a temporary script that is not part of the repository.
    - `scripts/load_reference.py`: checks the file (14 / 78, every parent exists), adds missing districts, taluks and PIN mappings, reports existing ones as "exists" without changing them, writes one `REFERENCE_LOADED` audit event (category `reference`, actor `system:import`) when it added anything. Prod asks for `prod`; a cancelled run changes nothing, not even the process's table settings.
    - PIN mappings are safe to add: `validate_pin_for_district` still accepts PIN codes that are not mapped.
  - **Verified locally:** CLI dry run plans 1,117 items with no AWS calls. A temporary harness test (outside the repo) on top of the dev sample: first run created 1,105 and found 12 existing; `GET /reference/districts` returns 14 in order with an admin-edited name kept; Idukki has 5 taluks; Ernakulam keeps `ekm-alv`, `ekm-kny`, `ekm-koc` and gains 4; no local bodies in Idukki; one audit event; a second run created nothing and wrote no new event; prod without confirmation exits 3; registration in a sample area still works. Full suite 177 OK.

- [x] D.3 Centre data file
  - **Description:** `scripts/seed/ksacs_centres_2020.json` from the KSACS PDF, with district, taluk (PIN, then place name), PIN, ownership, category, NACO flag; review list of unmatched centres for the owner.
  - **Acceptance criteria:** 181 centres; every district and taluk exists in the D.2 file; the owner has decided every centre on the review list.
  - **Done:** `scripts/seed/ksacs_centres_2020.json` (70 KB), 181 centres with IDs `ksacs-2020-001` … `-181`, name, address, PIN, district, taluk, ownership (133 private, 41 government, 6 co-operative, 1 defence), category (107 BCSU, 74 BB; 6 with a note such as "Upgrading to a component separation unit"), NACO supported (45), how the taluk was matched, and any corrections.
    - **Taluk matching:** 114 by PIN code (one taluk in that district in `kerala_villages.csv`), 58 by the place named in the address (note kept per centre), 9 by owner review.
    - **Owner review (D.3):** the owner confirmed the PINs of 37, 70, 130, 141, 169 and gave 670103 for 55 (list: 670003). Decisions: 37 moved from Idukki to Kottayam / Kanjirappally (PIN 686513 is Mundakayam, Kanjirappally, in the village file); 55 Thalassery; 70 Punalur (Anchal village is in Punalur taluk); 130 and 141 Thiruvalla; 169 Nedumangad. PIN corrections for list typos (Thrissur PINs on Ernakulam centres): 17 → 683562 and 25 → 683542 (both confirmed by the village file), 15 → 682311 (**not confirmed by any source file**; the owner did not comment). Every correction is recorded in the centre's `corrections` field.
    - **Parsing:** the PDF text was read in layout mode; 12 rows that the layout merged (10/11, 47/48, 51/52, 56/57, 90/91, 119/120) and the name/address splits on the Idukki and Thrissur pages were corrected by hand from the PDF text. Spaced PINs ("682 030") were joined. Generator scripts were temporary and are not in the repository.
  - **Checks (all pass):** 181 unique IDs; every district and taluk exists and the taluk belongs to the district; every PIN is six digits, appears in the address and, where mapped, belongs to the centre's district; name and address lengths within the centre validation limits.

- [x] D.4 Backend
  - **Description:** Optional `local_body_id` and `phone` for centres, new fields, widening in `GET /centres`, `widened_to` and notices, source note in results.
  - **Files:** `centre_service.py`, `centres_repository.py`, `template.yaml` request models if needed
  - **Acceptance criteria:** `sam validate --lint` passes; existing tests pass.
  - **Done:**
    - `reference_service.validate_area(..., local_body_required=False)`: skips the local-body check only when none is given; a given local body must still be in the taluk. Donors keep the default (required).
    - `centres_repository`: placeholder `_` in `area_sort` for a centre without a local body; `local_body_id` may now be removed on update (district, taluk and status still cannot).
    - `centre_service`: `phone`, `local_body_id`, and new `ownership` (government, private, co_operative, defence), `category` (BB, BCSU), `category_note`, `naco_supported` are optional; `null` on update clears them. Area and PIN checks run when any area field or the PIN changes, including clearing the local body. Public results add `ownership`, `category`, `category_note`, `naco_supported`, `source_note` (from the centre's `source.note`). `GET /centres` returns `widened_to` (`taluk`, `district` or `null`) and a notice when it widens from local body to taluk or from taluk to district (area search only; radius search unchanged).
    - `template.yaml`: `AdminCentreCreateRequest` no longer requires `phone` and `local_body_id`; both models allow `null` for them and accept the four new fields. No new routes or resources.
  - **Verified locally:** a temporary harness test (outside the repo): centres with and without local body and phone created and verified; local body from another taluk and PIN from another district refused; search on an exact local body (no widening), a local body with no centre (widened to taluk, with notice), a taluk with no centre (widened to district), a district with none (no-results message); public results carry the new fields and `phone: null`; clearing phone and local body works and the index key becomes `ekm#ekm-kny#_#<id>`; audit events record the changed fields. Full suite 177 OK; contract check 0 mismatches; `sam validate --lint` valid for dev and prod.

- [x] D.5 Frontend
  - **Description:** Blood centres page (filters, widening notice, source note, labels, "Phone not listed"); registration message for areas without local bodies; admin centre form.
  - **Acceptance criteria:** API contract check 0 mismatches.
  - **Done:**
    - `geography.js` (`bindCascade`): when the chosen taluk has no local bodies, the local body select shows "None listed yet", stays disabled, and a hint (`role="status"`, linked with `aria-describedby`) appears under it. Wording is set per page through `placeholders.localBodyNone` / `localBodyNoneHint`; `DONOR_NO_LOCAL_BODY` holds the donor wording ("Local bodies for this taluk are not added yet. You can register or add this area once they are added."). This covers every form that uses the cascade.
    - `register.js`, `profile.js`: home area and willingness areas use the donor wording. Submission is still refused by the server (local body required for donors), and the existing "Choose a district, taluk and local body first" message stops adding an area.
    - `centres.js`: cards show ownership, type ("Blood bank" / "Blood centre with component separation"), "NACO supported", "Verified", the type note, the source note and "Phone not listed" when there is no phone; widening notices from the API are shown above the results (radius notices are still mapped from their codes).
    - Admin centres (`centres.html`, `admin-centres.js`): local body and phone marked optional; new fields ownership, type, type note, NACO supported; an imported centre's source note is shown in the form; empty optional fields are sent as `null` on update (cleared) and left out on create; the list shows "Not listed" for a missing phone.
  - **Verified locally:** `node --check` passes for the five changed scripts; all 32 element IDs used by `admin-centres.js` exist in the page; contract check 0 mismatches. Not tested in a browser yet (D.6, after the dev load).

- [x] D.6 Tests, importer, deploy step, docs, dev load
  - **Description:** Functional tests (change-002 section 5); `scripts/import_centres.py`; `deploy.ps1 -LoadReference`; `DEPLOYMENT.md`; the owner redeploys dev and loads the data.
  - **Acceptance criteria:** Full suite passes; the owner sees all districts and the centres on dev.
  - **Done (code, tests, docs):**
    - `scripts/import_centres.py`: imports the 181 centres as verified (`ksacs-2020-NNN`, source note, evidence "KSACS List of Blood Centers in Kerala (2020)", `verified_by` `system:import`, one `CENTRE_CREATED` audit event each); a second run adds nothing and keeps admin edits; each centre's district, taluk and PIN are checked against the reference data and a centre that fails is skipped and reported; dry run; prod needs `prod` typed.
    - `deploy.ps1`: step `reference` (switch `-LoadReference` or `-Steps ...,reference,...`): both scripts, dry runs and confirmations first. Dry runs checked.
    - `DEPLOYMENT.md`: section 8.3, status note, operator permissions, verify row 15, rows in sections 12–13, deploy examples, checklist. `README.md` status.
    - `tests/functional/test_geography_centres.py`, 17 tests: data files (14 / 78, existing IDs kept, every centre's taluk in its district, PINs match); reference loader (adds everything once, admin edit kept, second run changes nothing, audit event, prod confirmation, dry run makes no calls); importer (181 verified centres once with audit, admin edit survives a second run, centres skipped until reference data exists, public directory with imported data, widening to the district, moved centre listed in Kottayam); admin centres (optional local body and phone, area/PIN/ownership checks, clearing fields and the index key, widening local body → taluk with notice); donors (no local bodies listed and registration refused in Idukki, registration in the sample area still works).
  - **Verified locally:** full suite 194 OK (about 24 s, up from 2 s because the new tests load about 1,100 reference items); contract check 0 mismatches; `sam validate --lint` valid for dev and prod; script parses with 0 errors.
  - **First deploy attempt failed at the change set:** CloudFormation rejected `'null' values are not allowed in templates` for `ownership` and `category` in the two admin centre request models (D.4: the `enum` lists contained a bare `null`). `sam validate --lint` does not catch this. Fix: the two `enum` lists are removed from the models (type `[string, "null"]` with a length limit); `centre_service` still refuses other values (covered by the "charity" ownership test). New regression test `test_harness.RouteTableTests.test_template_has_no_bare_null`. Nothing had been changed in AWS (the failure was before execution).
  - **Deployed and loaded on dev (owner ran `deploy.ps1`):** the second deploy attempt updated the stack (`UPDATE_COMPLETE`); the reference load added 1,105 items (reference table 1,137). A first run of the data steps was interrupted with Ctrl+C because the scripts printed nothing while they worked (about 6 minutes for the reference load); both loaders now print a progress line (every 50 items / every 10 centres) and say so before they start. Nothing had been written for the centres, so the rerun (`-Steps reference,frontend,verify`) loaded all 181. Read-only checks afterwards: 181 centres in the table; `GET /reference/districts` returns the 14 districts in order; Idukki has its 5 taluks; Thodupuzha returns 4 centres with ownership, type, NACO flag, no phone and the source note; Peerumade has none, so `widened_to` is `district` with the notice and 9 centres; M.M.T. Hospital is listed under Kanjirappally (Kottayam); the site serves the new `centres.js`. Verify step all OK (20 alarms, none in ALARM).
  - **Still to do:** the owner's look at the Blood centres page in a browser (verify row 15), and part B (local bodies).
  - **Full suite after the progress change:** 195 OK.

## Change 004 — Local body (and town) optional for donors

Spec: `change-004-optional-local-body.md`, Requirements 2.4 and 6.1 (notes), design section 17. Stop-gap until the exact local-body list arrives (Change 002 part B).

- [x] F.1 Spec
  - **Description:** Change document, requirement notes, design section 17.
  - **Files:** `change-004-optional-local-body.md`, `requirements.md`, `design.md`, `tasks.md`
  - **Acceptance criteria:** Approved by the owner before F.2 starts.

- [x] F.2 Backend and request models
  - **Description:** Optional local body in `donor_service` (register, update, profile view), `willingness_service` and `donor_locations_repository` (placeholder `_`), `admin_service` (view, correct), `search_service.location_from_index`; `template.yaml` models.
  - **Acceptance criteria:** `sam validate --lint` passes; existing tests pass or are updated for the new rule.
  - **Done:**
    - `donor_locations_repository`: `NO_LOCAL_BODY = "_"`; `location_key` takes an optional local body (a town without one raises); `replace_locations` accepts `donor_remove_fields` so a profile update can remove an attribute in the same transaction.
    - `willingness_service`: `local_body_id` optional and nullable; a town without a local body gives "Choose a local body before choosing a town." (path `willingness_locations[i].town_id`); duplicates compared with the local body or none; `validate_area(..., local_body_required=False)`; index items omit `local_body_id` and use `_` in `area_sort`; the label is built from what exists ("Thodupuzha, Idukki"); `view` uses `.get`.
    - `donor_service`: `CREATE_SCHEMA` and `UPDATE_SCHEMA` accept a missing or `null` local body; registration stores `local_body_id` only when given; `profile_view` returns `local_body: null` and tolerates donors without one; `apply_profile_update` treats `null` as "clear", removes the stored attribute (including in the blood-group re-key transaction), includes it in the audit `fields`, marks residence coordinates unverified as for any area change, and returns removed fields as `null` for callers.
    - `admin_service`: the correction schema keeps `nullable` from the donor schema (an administrator can set or clear the local body); the admin view uses `.get`.
    - `search_service.location_from_index`: `_` becomes `None`. No other search change was needed: a location without a local body already matches at taluk level or wider.
    - `template.yaml`: `local_body_id` is `[string, "null"]` in `DonorCreateRequest`, `DonorUpdateRequest`, `AdminDonorUpdateRequest` and both willingness-location models (5 places) and is no longer in the `required` lists (3 places). No `enum` lists with `null`.
    - `test_geography_centres.DonorWithoutLocalBodiesTests`: the test that expected registration to be refused in Idukki now expects it to succeed.
  - **Verified locally:** a temporary end-to-end test (outside the repo, on the fake database with the loaded geography): registration without a local body and with an explicit `null` (201, profile `local_body: null`, index key `WILL#idk#idk-thodupuzha#_#-`, no `local_body_id` attribute); town without a local body 400; local body from another area 400; a donor with a local body still registers; a taluk search in Idukki finds the donors without one, and a local-body search finds the donor with one; Edit my details clears the local body (attribute removed, audit `fields: ["local_body_id"]`), sets it again, and moves to another taluk without one; replacing areas with one area with and one without a local body; a blood-group change re-keys an area without a local body; admin view, clear and move-with-local-body all 200. Full suite 195 OK; contract check 0 mismatches; `sam validate --lint` valid for dev and prod; seed dry run unchanged. Frontend still requires a local body until F.3.

- [x] F.3 Frontend
  - **Description:** Register, profile, willingness areas and admin donor forms; wording.
  - **Acceptance criteria:** API contract check 0 mismatches; `node --check` passes.
  - **Done:**
    - `donor-forms.js`: `areaFromSelects` needs only a district and taluk; the local body is `null` when not chosen and a town counts only together with a local body; the area list compares and sends `null` consistently.
    - `geography.js`: donor wording (`DONOR_NO_LOCAL_BODY`): empty choice "Not chosen"; for a taluk without local bodies "None listed yet" and the hint "No local bodies are listed for this taluk yet. You can leave this empty and add it later."
    - `register.html`, `profile.html`, `admin/donor.html`: local body labelled "(optional)" (also the willingness-area selects); the required mark and `required` attribute are gone.
    - `register.js`: no local body check; it is sent only when chosen. `profile.js`: no check; clearing it sends `null`. `admin-donor.js`: no check; clearing it sends `null`. "Add area" messages: "Choose a district and taluk first. The local body is optional."
    - Left as is: the admin Reference page, where adding a town genuinely needs a local body; the search page, where the local body was already optional.
  - **Verified locally:** `node --check` passes for the five changed scripts; contract check 0 mismatches (35 routes); no donor form or script still says a local body is required. Not tested in a browser yet (F.5, after the dev redeploy).

- [x] F.4 Tests
  - **Description:** Functional tests listed in change-004 section 5.
  - **Acceptance criteria:** Full suite passes.
  - **Done:** `tests/functional/test_optional_local_body.py`, 30 tests, no helper changes (the old tests needed no change; the one that expected registration to be refused in Idukki was updated in F.2):

    | Class | Tests | What they check |
    |---|---|---|
    | `RegistrationTests` | 6 | Registers without a local body (profile `local_body: null`, no stored attribute); a missing field and an explicit `null` are the same; a local body from another taluk refused; district and taluk still required; donors with a local body unchanged; a taluk with no local bodies at all (Idukki, loaded with the reference loader) |
    | `WillingnessAreaTests` | 5 | Keys use `_` (`WILL#ekm#ekm-kny#_#-`, `area_sort`, no `local_body_id` attribute, label "Kanayannur, Ernakulam"); a town needs a local body (error path `locations[0].town_id`); with and without a local body are different areas, two without are duplicates; replacing a list; a wrong local body refused |
    | `SearchTests` | 5 | A local-body search lists the donor with that local body first, then the donor without one; a taluk or district search finds both; a search in another local body of the taluk still finds the donor without one; the placeholder never appears in results; the key decoder (`location_from_index`, `area_tier`) with and without a local body |
    | `UpdateTests` | 7 | Clear, set, clear again (stored attribute removed, audit `fields`); clearing when already empty writes nothing; clearing marks verified residence coordinates unverified; moving to another taluk needs a matching or no local body; a wrong local body refused; clearing and changing blood group in one request; blood-group change re-keys an area without a local body and search finds it |
    | `AdminTests` | 5 | View, list row, set and clear (audited with the reason), wrong local body refused, deleting a donor without a local body |
    | `TemplateModelTests` | 2 | No `required` list in the template names `local_body_id`; the three donor models allow `null` for it |

  - **Checked that the tests can fail:** five deliberate breakages of the code, each run against the new tests and then undone (files compared byte for byte afterwards): registration requires a local body again (14 tests fail); clearing does not remove the stored value (4 fail); a town without a local body accepted (1 fails); a blood-group change keeps the old local body (1 fails); the placeholder not mapped to `None` when decoding keys (at first no test failed because search ranking is the same either way; the direct decoder test above now fails).
  - **Verified locally:** full suite 225 OK (195 + 30); contract check 0 mismatches; `sam validate --lint` valid for dev and prod.

- [ ] F.5 Docs and dev redeploy
  - **Description:** `DEPLOYMENT.md`, `README.md`; the owner redeploys dev (`-Steps checks,build,deploy,frontend,verify`) and registers a donor in Idukki without a local body.
  - **Acceptance criteria:** Verify step passes; the owner reports the registration working.
  - **Docs done:** `DEPLOYMENT.md` status note, section 4 (225 tests), section 8.3 (donors register without a local body; nobody is assigned one automatically when the list arrives), section 10 row 16 (register a test donor in Idukki / Thodupuzha with no local body, search, Edit my details, then delete it), rows in sections 12–13, checklist "All 16 checks". `README.md` status. Waiting for the owner's dev redeploy (no data load needed: `-Steps checks,build,deploy,frontend,verify`).
