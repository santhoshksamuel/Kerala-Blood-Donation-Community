# Requirements Document — Kerala Blood Donation Community Website (Phase 1)

**Status:** Stage 1 approved by the project owner. Conflicts C-01 to C-05 resolved.

## Introduction

This specification defines the Phase 1 requirements for the Kerala Blood Donation Community Website. The website connects willing blood donors in Kerala with people searching for donors, protects donor phone numbers behind WhatsApp OTP verification of seekers, hides donors from search for three calendar months after a recorded donation, and lists administrator-verified authorised blood collection centres.

**Source document:** `Kerala_Blood_Donation_Community_BRD_V2` (Document ID BRD-001, Version 1.0, Draft for stakeholder review, dated 22 November 2026). Located at `C:\Users\santh\OneDrive\Documents\Blood Donation Site\Kerala_Blood_Donation_Community_BRD_V2.docx` (a matching `.md` copy sits in the same folder). The BRD is the primary source of business requirements. Where this document adds detail, the addition is marked as an **Assumption (A-xx)** or linked to an **Open Decision (OD-xx / AD-xxx)**.

**Mandated technology constraints (from project instructions, not the BRD):**
- Frontend: HTML5, CSS3, Vanilla JavaScript, responsive. No frontend frameworks.
- Hosting: Amazon S3 + Amazon CloudFront over HTTPS.
- Backend: Python AWS Lambda behind Amazon API Gateway REST API.
- Database: Amazon DynamoDB with a documented geospatial indexing strategy for radius search.
- IaC: AWS SAM / CloudFormation, parameterised.
- Supporting: IAM, KMS, Secrets Manager, CloudWatch, WAF where appropriate.
- Region: `ap-south-1` (Asia Pacific, Mumbai) only.

## Conflicts Between the BRD and the Mandated Stack

All five conflicts are resolved by the project owner.

| ID | Topic | BRD position | Mandated stack | Proposed handling | Status |
|---|---|---|---|---|---|
| C-01 | Database | §8.1 recommends Aurora PostgreSQL + PostGIS for native radius queries; DynamoDB is an alternative needing geospatial cell logic (AD-012). | DynamoDB. | Use DynamoDB with a geohash cell index to select candidates plus an exact great-circle distance check in Lambda (Requirement 9.4). | **Resolved: DynamoDB accepted.** |
| C-02 | Authentication | §9 uses a Cognito User Pool for donor/admin authentication. | Cognito not included. | Either add Cognito (requires approval) or issue and validate JWTs in Lambda with keys in Secrets Manager/KMS. Both must deliver login codes via WhatsApp OTP, since SMS/email are excluded. | **Resolved: no Cognito. Backend-managed WhatsApp OTP login; Lambda issues and validates JWTs with keys in Secrets Manager (encrypted with KMS).** Resolves AD-005, OD-01, OD-03. |
| C-03 | Networking | §9 includes VPC private subnets and NAT Gateway/VPC endpoints, to isolate the Aurora database. | Not included. | With DynamoDB there is no database endpoint to isolate; propose no VPC. | **Resolved: no VPC or NAT Gateway.** |
| C-04 | Domain and TLS | §9.1 lists Route 53 (DNS) and AWS Certificate Manager (TLS). | Not included. | Needed only for a custom domain; the default `*.cloudfront.net` domain serves HTTPS without them. | **Resolved: default CloudFront domain; no Route 53 or ACM in Phase 1.** Resolves OD-14. |
| C-05 | S3 exports | §9.1 lists optional S3 controlled files/exports. | S3 used for static hosting only. | No functional requirement uses exports; omit from Phase 1. | **Resolved: omitted.** |

**Note on project layout:** The supplied project layout names `docs/BRD-001-Role-Based-Login-Application.md` as a BRD file. No file of that name exists, and the name does not match the Kerala BRD. This specification uses the Kerala BRD above.

## Glossary

| Term | Definition |
|---|---|
| System | The Kerala Blood Donation Community Website, including frontend, API and backend. |
| Donor | A registered user willing to donate blood. |
| Blood Seeker (Seeker) | A person searching for a donor. A seeker does not need a donor account. |
| Administrator (Admin) | Operations team member who manages donors, centres, reference data and moderation. |
| Super Administrator (Super Admin) | Platform owner who manages administrators and privileged platform settings. |
| Verified Seeker Session | A short-lived session issued after successful WhatsApp OTP verification of a seeker's mobile number. |
| Willingness Location | A district / taluk / local body (and town/area where supported) where a donor is willing to donate. |
| Verified Coordinates | Latitude/longitude captured through an approved manual/operational process and marked verified by an Administrator, with source and verification timestamp recorded. |
| Administrative-Area Matching | Matching by district, taluk and local body identifiers instead of distance. |
| Suppression Period | The period from a donation date until Donation Date + 3 calendar months (Asia/Kolkata), during which the donor is excluded from search. |
| Searchable Donor | A donor whose account is active, donor status is active/available, listing consent and contact-disclosure consent are both granted, and who is not within a suppression period. |
| Authorised Centre | A blood collection centre whose authorisation status has been verified by an Administrator. |
| OTP | One-time password delivered through WhatsApp. |
| BSP | WhatsApp Business Solution Provider. |
| Local body | Municipality, corporation, or grama panchayat (LSG). |
| IST | Asia/Kolkata time zone (UTC+05:30). |

---

## Requirements

> **Change 001 (approved by the project owner).** WhatsApp OTP is removed.
> Donor contacts are public for donors who consented, donors open their own
> record with mobile number + PIN, and admins sign in with a username and
> password. Requirements 2, 3, 7, 8, 10, 11, 17 and 18 are changed as stated in
> the **Change 001** block under each of them. Where a block conflicts with the
> original criteria, the block wins. Full record:
> [change-001-no-otp.md](change-001-no-otp.md). The accepted risks are listed in
> section 2 of that file.

### Requirement 1: User Roles and Role-Based Access Control

**User Story:** As the platform owner, I want each user to act only within the permissions of their role, so that donor data and platform settings are protected.

**BRD trace:** §4, NFR-003, FR-018, §12

#### Acceptance Criteria

1. THE System SHALL support the roles Donor, Blood Seeker, Administrator and Super Administrator with the permissions defined in this table:

   | Capability | Seeker (verified) | Donor | Admin | Super Admin |
   |---|---|---|---|---|
   | View public reference data and centre directory | Yes | Yes | Yes | Yes |
   | Search donors and view permitted contact details | Yes (verified session only) | Only via a Verified Seeker Session (see 1.3) | Yes, via admin tools (audited) | Yes, via admin tools (audited) |
   | Register / manage own donor profile, willingness, consent | No | Yes | — | — |
   | Report own donation | No | Yes (policy-controlled, AD-006) | — | — |
   | Manage donor records, moderate, record donations | No | No | Yes | Yes |
   | Manage centres and centre verification | No | No | Yes | Yes |
   | Manage geography and blood group reference data | No | No | Yes | Yes |
   | View audit information | No | No | Yes (relevant events) | Yes |
   | Manage administrators | No | No | No | Yes |
   | Manage privileged platform settings | No | No | No | Yes |

2. THE System SHALL enforce every permission in the backend (API Gateway authorisation and Lambda-level role checks) for every protected API. Frontend role checks SHALL be treated as display-only.
3. WHERE a Donor also acts as a Blood Seeker, THE System SHALL require a Verified Seeker Session before disclosing any other donor's contact details, as with any other seeker (BR-008). Whether an authenticated donor's own mobile verification can satisfy seeker verification is an open decision (OD-04).
4. WHEN a request is made to a protected API without valid credentials, THE System SHALL respond with HTTP 401 and SHALL NOT return protected data.
5. WHEN an authenticated user calls an API outside their role's permissions, THE System SHALL respond with HTTP 403, SHALL NOT perform the action, and SHALL record an audit event for privileged (admin/super admin) endpoints.
6. THE System SHALL derive the caller's role from verified server-side credentials only and SHALL ignore any role value supplied in the request body, query string or client-controlled headers.

### Requirement 2: Donor Registration

> **Change 001.**
> - **Criterion 1** is replaced: registration needs no prior verification. `POST /donors` is public.
> - **Criterion 3** is replaced: the mobile number is entered on the registration form, validated and normalised as in criterion 4. It is not verified.
> - **Criterion 7** applies per mobile number: one account and one donor profile per number. A duplicate gets a message pointing to "Edit my details".
> - **Added 2.10:** THE System SHALL require a PIN of 4 to 6 digits at registration, and SHALL store only a salted, slow hash of it (never the PIN itself, in any log, audit event, response or record).
> - **Added 2.11:** THE System SHALL rate-limit registration per source IP.

**User Story:** As a willing donor, I want to register with my contact, location and blood group details, so that seekers can find me when blood is needed.

**BRD trace:** §5.1, FR-001, FR-005, NFR-011

#### Acceptance Criteria

1. WHEN a person starts donor registration, THE System SHALL require them to verify their mobile number through the approved authentication flow (Requirement 3) before the donor profile is created.
2. THE System SHALL capture these donor fields: full name, mobile number, address, PIN code, district, taluk, local body, blood group, approved questionnaire responses (Requirement 5), one or more willingness locations (Requirement 6), listing consent and contact-disclosure consent (Requirement 7).
3. THE System SHALL set the profile's mobile number to the verified mobile number from the authentication step and SHALL NOT accept a different, unverified mobile number for the profile.
4. THE System SHALL validate:
   - Full name: required, trimmed, length limits defined in design.
   - Mobile number: required, valid Indian mobile number, normalised to E.164 (`+91XXXXXXXXXX`).
   - Address: required, length limits defined in design.
   - PIN code: required, six digits, first digit not zero (Indian PIN format). Whether the PIN must belong to Kerala is validated against reference data where PIN mappings exist (AD-003).
   - District, taluk, local body: required, must exist in the approved geography reference data, and the taluk must belong to the district and the local body to the selected administrative area. **(Change 004, proposed: the local body is optional. District and taluk stay required. A local body that is given must belong to the taluk.)**
   - Blood group: required, must be an active value in the administrator-maintained blood group list.
5. IF any submitted field fails validation, THEN THE System SHALL reject the request, SHALL NOT create the profile, and SHALL return field-level error messages that the frontend displays next to the relevant fields.
6. THE System SHALL require the donor to accept the privacy notice before the profile is saved. The privacy notice text is pending legal approval (AD-013).
7. IF a donor profile already exists for the verified mobile number, THEN THE System SHALL reject the duplicate registration with a clear message and SHALL NOT create a second profile (§8.3: one account may have one donor profile).
8. WHEN a profile is created, THE System SHALL record creation timestamps and an audit event.
9. THE System SHALL NOT accept latitude/longitude from the donor as Verified Coordinates. Coordinate capture and verification follow Requirement 9 and AD-001.

### Requirement 3: Authentication, Sessions and Logout

> **Change 001. This requirement is replaced by the criteria below** (original criteria 1–3, 8 and 9 no longer apply; 4–7 still apply).
> 1. THE System SHALL let a donor open their own record with their mobile number and PIN (`POST /auth/pin`), which issues the donor tokens of criterion 4.
> 2. IF the mobile number is unknown or the PIN is wrong, THEN THE System SHALL return the same generic error in both cases.
> 3. WHEN 5 wrong PINs have been entered for one mobile number within 15 minutes, THE System SHALL refuse PIN sign-in for that number for 15 minutes. THE System SHALL also limit PIN attempts per source IP.
> 4. THE System SHALL let the administrator sign in with a username and password (`POST /auth/admin`). There is one administrator account with full (super administrator) rights.
> 5. THE System SHALL store the administrator password only as a salted, slow hash in AWS Secrets Manager, set by an operator at deployment time. No password or default credential SHALL appear in code, configuration files or logs.
> 6. WHEN 5 wrong administrator passwords have been entered within 15 minutes, THE System SHALL refuse administrator sign-in for 15 minutes, and SHALL limit attempts per source IP.
> 7. THE System SHALL audit failed PIN sign-ins, failed and successful administrator sign-ins, without recording the PIN, the password or the mobile number in plain text.
> 8. THE System SHALL NOT use OTP, SMS or email for sign-in.

**User Story:** As a donor or administrator, I want to sign in securely and sign out when finished, so that only I can access my account.

**BRD trace:** §5.1 step 2, FR-002, AD-005, NFR-001, NFR-003

#### Acceptance Criteria

1. THE System SHALL authenticate donors by mobile-number verification using a backend-managed WhatsApp OTP flow, with JWTs issued and validated by Lambda (C-02 resolved; AD-005, OD-01 and OD-03 closed).
2. THE System SHALL NOT introduce password-based authentication or any additional login workflow unless approved.
3. THE System SHALL NOT use SMS or email to deliver authentication codes in Phase 1 (FR-020, §3.2).
4. WHEN a user authenticates successfully, THE System SHALL issue signed, time-limited tokens (JWT) that identify the user and role.
5. THE System SHALL validate the signature, issuer, audience, expiry and token type of every JWT presented to a protected API and SHALL reject any token that fails validation with HTTP 401.
6. WHEN a user logs out, THE System SHALL end the session, clear client-side tokens, and revoke or invalidate the session server-side so the refresh token can no longer be used.
7. IF an account status is suspended or deactivated, THEN THE System SHALL deny authentication and SHALL reject further API calls made with tokens issued before the status change, no later than the access-token lifetime defined in design.
8. THE System SHALL apply the OTP protections in Requirement 11 to any OTP used for donor or administrator authentication.
9. THE System SHALL authenticate Administrators and Super Administrators through the approved authentication flow, with stricter session lifetimes defined in design. Whether administrators need an additional factor is open decision OD-02.

### Requirement 4: Donor Profile Viewing, Updating and Account Status

**User Story:** As a donor, I want to view and update my profile, availability and account status, so that my information stays accurate.

**BRD trace:** §5.1 step 7, FR-003, §8.4, §12

#### Acceptance Criteria

1. WHEN an authenticated donor requests their profile, THE System SHALL return only that donor's own profile, including willingness locations, consent states, donor status, coordinate verification status, and donation history with suppression end dates.
2. THE System SHALL allow a donor to update full name, address, PIN code, district, taluk, local body, blood group, questionnaire responses and availability, applying the same validation as registration (Requirement 2.4).
3. THE System SHALL NOT allow a donor to change their mobile number through the profile update API without re-verifying the new number through the approved authentication flow. Whether mobile number change is supported in Phase 1 is open decision OD-05.
4. WHEN a donor changes their address, PIN code, district, taluk or local body, THE System SHALL mark any existing residential Verified Coordinates as unverified, because they may no longer match the new address.
5. THE System SHALL allow a donor to mark themselves temporarily unavailable and available again (§5.1 step 7). WHILE a donor is unavailable, THE System SHALL exclude them from search results.
6. THE System SHALL allow a donor to deactivate their account. WHEN an account is deactivated, THE System SHALL remove the donor from search results immediately (BR-011) and SHALL retain the record according to the approved retention policy (AD-013).
7. THE System SHALL record an audit event for sensitive profile changes: blood group, address/area fields, mobile number, consent, availability and account status.
8. THE System SHALL prevent a donor from modifying another donor's profile, regardless of identifiers supplied in the request.
9. THE System SHALL support the account statuses `active`, `suspended` (admin action) and `deactivated` (donor or admin action), plus donor availability `available` / `unavailable`. Only donors with account status `active` and availability `available` can be Searchable Donors.
10. ~~A full deletion / data-erasure process is required by §12 but its rules are pending legal review (AD-013, OD-12). THE System SHALL NOT implement hard deletion until the policy is approved.~~ **Replaced by Change 003 (approved by the project owner):** an administrator can permanently delete a donor (Requirement 17.9). Donors cannot delete their own record; they can deactivate it (4.6). The legal and privacy review (AD-013) may still change these rules before real donors use the site.

### Requirement 5: Donor Questionnaire

**User Story:** As a donor, I want to answer the approved donor questionnaire, so that the platform holds the information its stakeholders have approved.

**BRD trace:** FR-004, AD-008, BR-013, §14

#### Acceptance Criteria

1. THE System SHALL present only questions approved by qualified business/medical stakeholders (AD-008). The questions, mandatory fields and retention are not yet approved; implementation SHALL load the question set from configuration and SHALL NOT invent medical questions.
2. THE System SHALL validate questionnaire responses against the configured question set (type, allowed values, mandatory flags).
3. THE System SHALL NOT use questionnaire responses to make any automated clinical eligibility decision, and SHALL NOT exclude or rank donors in search based on questionnaire responses, unless separately approved.
4. THE System SHALL display a statement that the platform does not guarantee donor availability or medical eligibility and that final screening is performed by authorised medical staff (BR-013).
5. THE System SHALL NOT disclose questionnaire responses to seekers.

### Requirement 6: Donor Willingness Locations

**User Story:** As a donor, I want to choose several areas where I am willing to donate, so that seekers in those areas can find me.

**BRD trace:** §5.1 step 4, FR-006, BR-005

#### Acceptance Criteria

1. THE System SHALL allow a donor to add one or more willingness locations, each consisting of district, taluk and local body, plus town/area where supported by the reference data. **(Change 004, proposed: the local body is optional; a town can be chosen only together with a local body.)**
2. THE System SHALL require at least one willingness location for a donor profile to be complete. **(A-01)**
3. THE System SHALL validate every willingness location against approved geography reference data and the district → taluk → local body hierarchy.
4. THE System SHALL reject duplicate willingness locations for the same donor.
5. THE System SHALL limit the number of willingness locations per donor to a configurable maximum. The value is open decision OD-06.
6. WHEN a donor replaces their willingness locations (`PUT /donors/me/willingness-locations`), THE System SHALL apply the change atomically so search never sees a partially updated set.
7. WHEN willingness locations change, THE System SHALL reflect the change in search results without manual intervention.

### Requirement 7: Donor Consent Management

> **Change 001.** In **criterion 1(b)**, contact consent now means consent to the phone number being **shown publicly** to anyone who searches. The consent text SHALL say this plainly. All other criteria are unchanged.

**User Story:** As a donor, I want separate control over being listed and having my phone number shown publicly, so that I decide how I can be contacted.

**BRD trace:** §5.1 steps 5 and 7, FR-011, BR-001, BR-011, NFR-002, §12

#### Acceptance Criteria

1. THE System SHALL capture two separate, explicit consents, neither pre-selected: (a) listing consent, (b) consent to phone number disclosure to OTP-verified seekers.
2. THE System SHALL record for each consent the state, timestamp of grant/withdrawal, and the privacy notice/consent text version accepted.
3. THE System SHALL include a donor in search results only if both listing consent and contact-disclosure consent are granted (BR-001).
4. WHEN a donor withdraws either consent, THE System SHALL exclude the donor from search results for all requests processed after the withdrawal is saved (BR-011).
5. THE System SHALL allow a donor to re-grant consent. Re-granting SHALL be recorded as a new consent event.
6. THE System SHALL record an audit event for every consent change.
7. THE System SHALL allow the donor to save a profile without granting consent; such a donor is not searchable. **(A-02)**

### Requirement 8: Donor Search by Blood Group and Administrative Area

> **Change 001.**
> - **Criterion 1** is replaced: `POST /donors/search` is public. No seeker verification is needed.
> - **Criterion 9** is withdrawn: there is no per-session or per-mobile reveal limit. Abuse is limited by WAF rate rules and API throttling only.
> - **Criterion 10** is changed: every search that returns donor contacts is still audited, with the disclosed donors and the timestamp. The actor is recorded as anonymous.
> - All other criteria are unchanged.

**User Story:** As a blood seeker, I want to search for donors by blood group and area, so that I can find someone nearby who can help.

**BRD trace:** §5.2, FR-007, FR-012, BR-001, BR-002, BR-003, BR-005, BR-011, BR-012, AD-002

#### Acceptance Criteria

1. THE System SHALL require a valid Verified Seeker Session for `POST /donors/search`. Without one, THE System SHALL respond with HTTP 401 and SHALL NOT return donor data (§9.2, BR-008).
2. THE System SHALL accept search criteria: blood group (required), district, taluk, local body, town/area where supported, and optionally a radius (Requirement 9). At least a district SHALL be required when no radius search is requested. **(A-03)**
3. THE System SHALL match blood group exactly against the standard approved taxonomy (BR-002). Whether compatible blood groups are also returned is open decision OD-07; until decided, only exact matches are returned.
4. THE System SHALL return only Searchable Donors: account active, available, listing consent and contact-disclosure consent granted, and not within a suppression period on the current IST date.
5. THE System SHALL match donors primarily by their willingness locations. Matching by residential area is used only if approved under AD-002 and donor consent. Until AD-002 is decided, THE System SHALL match on willingness locations only. **(A-04)**
6. THE System SHALL order results so that donors whose willingness locations match the most specific selected area (local body/town, then taluk, then district) appear first (BR-005).
7. FOR each result, THE System SHALL return only: donor full name, phone number, matched willingness area, and approximate distance only where Requirement 9 permits. No other field SHALL be returned unless approved (FR-012).
8. THE System SHALL NOT return a donor's address, PIN code, precise coordinates, questionnaire responses, donation history, consent records or internal identifiers that allow profile lookup.
9. THE System SHALL limit the number of donor contacts revealed per Verified Seeker Session and per mobile number per time window. Limit values are open decision AD-011 / OD-08 and SHALL be configurable.
10. THE System SHALL record an audit event for every search that discloses donor contact details, identifying the verification session, the disclosed donors and the timestamp (§5.2 step 8).
11. WHEN no donors match, THE System SHALL return an empty result with a clear message and SHALL NOT reveal whether non-searchable donors exist in the area.
12. THE System SHALL apply suppression, consent and status rules at query time so results reflect changes without delay.

### Requirement 9: Radius Search and Distance Display

**User Story:** As a blood seeker, I want to search within 20, 30, 50, 100 km or a custom distance, so that I find donors I can realistically reach.

**BRD trace:** FR-008, FR-016, BR-006, BR-007, AD-001, AD-010, §1 location dependency, §15 item 4, §16

#### Acceptance Criteria

1. THE System SHALL offer radius options of 20 km, 30 km, 50 km, 100 km and a custom radius (BR-007).
2. THE System SHALL validate the custom radius against configurable minimum and maximum values. The values are open decision AD-010; IF the custom radius is outside the limits, THEN THE System SHALL reject it with a clear message.
3. THE System SHALL perform radius matching only when both the search origin and the donor (or centre) location have Verified Coordinates (BR-006).
4. THE System SHALL implement radius search in DynamoDB using a documented geospatial cell index (e.g., geohash) to select candidate records, followed by an exact great-circle distance check in the backend (conflict C-01). The design SHALL document precision, cell coverage and limitations.
5. IF the search origin or a candidate's location lacks Verified Coordinates, THEN THE System SHALL use administrative-area matching for that search or record, and SHALL label such results as area matches with no distance shown.
6. THE System SHALL display distance only for results matched by verified coordinates, shown as an approximate rounded value labelled approximate. Rounding precision SHALL be set in design so that a donor's precise location cannot be inferred. THE System SHALL NOT display a distance computed from unverified coordinates or from area centroids.
7. THE System SHALL clearly tell the seeker when a radius search fell back to area matching (§15 item 4).
8. THE System SHALL accept Verified Coordinates only through the approved manual/operational process (AD-001), set by an Administrator, recording coordinate source, verifying admin and verification timestamp. Automated address/PIN geocoding SHALL NOT be implemented (FR-021).
9. How a seeker's search origin coordinates are obtained (e.g., reference coordinates for a selected area/town, or browser geolocation) is open decision AD-001 / OD-09. The System SHALL NOT use any origin source that is not approved.
10. Whether willingness locations carry their own coordinates for radius matching, or only the residential location does, is open decision AD-001 / AD-002 / OD-10. Precise residential coordinates SHALL NOT be exposed in any case.
11. IF radius search is not mandatory at Phase 1 launch, THEN radius capability may be delivered in Phase 1B per BRD §16. The phasing choice is open decision OD-11.

### Requirement 10: WhatsApp OTP Seeker Verification

> **Change 001. This requirement is withdrawn.** There is no seeker verification and no WhatsApp integration.

**User Story:** As a blood seeker, I want to verify my mobile number through a WhatsApp OTP, so that I can see the contact details of donors who agreed to share them.

**BRD trace:** §5.2 steps 3–5, FR-009, BR-008, AD-004, §9.1 WhatsApp note

#### Acceptance Criteria

1. WHEN a seeker submits a mobile number to `POST /search/otp`, THE System SHALL validate and normalise the number, generate an OTP using a cryptographically secure random generator, and request delivery through the WhatsApp Business Platform (Meta direct) or an approved BSP.
2. THE System SHALL NOT send OTPs by SMS, email or any channel other than WhatsApp, and SHALL NOT silently fall back to another channel if WhatsApp delivery fails.
3. THE WhatsApp provider is open decision AD-004. THE System SHALL implement the provider integration behind an interface so the selected provider can be plugged in, SHALL read provider credentials only from AWS Secrets Manager, and SHALL NOT include invented credentials, endpoints or templates.
4. WHILE no WhatsApp provider is configured, THE System SHALL fail OTP requests with a clear "verification service unavailable" error and SHALL NOT pretend delivery succeeded. A non-production test mode that does not send real messages may exist only in non-production environments and SHALL NOT log the OTP.
5. WHEN a seeker submits a correct, unexpired, unused OTP to `POST /search/otp/verify`, THE System SHALL mark the OTP consumed and issue a Verified Seeker Session token bound to that verification record.
6. THE Verified Seeker Session SHALL be short-lived. The exact duration is open decision AD-011 / OD-08 and SHALL be configurable.
7. THE System SHALL respond to OTP requests with the same generic message whether or not the number is a registered donor, to prevent enumeration.
8. THE System SHALL record the provider message reference (where returned) and minimal abuse metadata (§8.2) without storing the OTP value.
9. Prior to production use, WhatsApp template approval, opt-in requirements, provider terms, cost and limits SHALL be confirmed (AD-004, §12). This is a dependency, not an implementation task.

### Requirement 11: OTP Security Controls

> **Change 001. This requirement is withdrawn** because no OTPs exist. Guessing protection for PINs and the administrator password is in Requirement 3 (Change 001 criteria 3 and 6).

**User Story:** As the platform owner, I want OTPs protected against guessing, reuse and abuse, so that donor contact details cannot be harvested.

**BRD trace:** FR-010, BR-009, NFR-012, FR-019, §8.4, §12

#### Acceptance Criteria

1. THE System SHALL store only a keyed hash of each OTP (e.g., HMAC with a secret held in Secrets Manager/KMS), never the plaintext value.
2. THE System SHALL NOT write plaintext OTP values to logs, audit events, error messages, metrics, API responses or database records.
3. THE System SHALL expire each OTP after a short configurable period (value set in design). IF an expired OTP is submitted, THEN THE System SHALL reject it.
4. THE System SHALL make each OTP single-use. IF a consumed OTP is submitted again, THEN THE System SHALL reject it (replay protection).
5. THE System SHALL limit failed verification attempts per OTP. WHEN the limit is reached, THE System SHALL invalidate that OTP and require a new request.
6. THE System SHALL enforce a minimum interval between resend requests for the same mobile number and a maximum number of OTP requests per mobile number per time window.
7. THE System SHALL rate-limit OTP request and verify endpoints per source IP and per mobile number, at both API Gateway throttling and application level, and SHALL apply AWS WAF rate-based rules where appropriate.
8. WHEN a new OTP is issued for a mobile number, THE System SHALL invalidate any earlier unused OTP for that number.
9. THE System SHALL compare OTP hashes using a constant-time comparison.
10. THE System SHALL bind a Verified Seeker Session token to its verification record and SHALL reject expired, tampered or revoked session tokens.
11. THE System SHALL expire OTP and verification records automatically after the retention period defined under AD-013 (e.g., using DynamoDB TTL).
12. Exact limit values (expiry, attempts, resend interval, windows) SHALL be configurable and finalised in design. **(A-05)**

### Requirement 12: Donation Recording

**User Story:** As a donor, I want to report a completed donation, and as an administrator, I want to record donations under the agreed process, so that the donor is correctly rested before being contacted again.

**BRD trace:** §5.3, FR-013, AD-006, §14

#### Acceptance Criteria

1. THE System SHALL allow an authenticated donor to report their own completed donation via `POST /donors/me/donations`, subject to the policy decided under AD-006.
2. THE System SHALL allow an Administrator or Super Administrator to record a donation for a donor via `POST /admin/donors/{id}/donations`.
3. FOR each donation, THE System SHALL store: donation date, source (`donor` or `admin`), recorded-by actor identifier, created timestamp, suppression end date, and audit metadata.
4. THE System SHALL reject a donation date in the future (IST). A minimum allowed past date is open decision AD-007 / OD-13.
5. THE System SHALL record an audit event for every donation creation or correction.
6. THE System SHALL allow Administrators to correct a donation record, with the correction audited and the original values preserved in the audit trail. Donors cannot edit or delete donation records after submission; corrections are made by an Administrator. **(A-06)**
7. Whether a self-reported donation suppresses immediately or requires admin/centre confirmation is open decision AD-006. Until decided, a self-reported donation SHALL take effect immediately, because suppressing too early is safer than contacting a donor who has just donated. **(A-07)**

### Requirement 13: Three-Calendar-Month Suppression

**User Story:** As a donor, I want to be hidden from search for three calendar months after I donate, so that I am not contacted while I recover.

**BRD trace:** §5.3, FR-014, BR-003, BR-004, BR-012, AD-007

#### Acceptance Criteria

1. WHEN a donation is recorded, THE System SHALL calculate `Suppression End = Donation Date + 3 calendar months` using the Asia/Kolkata calendar.
2. THE System SHALL NOT calculate suppression as a fixed 90-day period.
3. IF the resulting month has no matching day (e.g., 30 November → 28/29 February; 31 March → 30 June), THEN THE System SHALL use the last day of the resulting month. **(A-08)**
4. WHILE the current IST date is before the suppression end date, THE System SHALL exclude the donor from search results. FROM the suppression end date onward, the donor is searchable again if otherwise a Searchable Donor. Whether the end date itself is inclusive in suppression is to be confirmed (OD-13). **(A-09)**
5. WHERE a donor has more than one donation record, THE System SHALL use the latest suppression end date.
6. THE System SHALL retain the donor profile during suppression and SHALL NOT delete or deactivate it (BR-012).
7. THE System SHALL show the donor their donation history and "hidden until" date on the dashboard (§10.4).
8. WHEN a donation record is corrected, THE System SHALL recalculate the suppression end date.
9. Confirmation of calendar months versus 90 days is listed in AD-007. These requirements implement calendar months as directed by BRD §5.3 and the project instructions.

### Requirement 14: Blood Centre Directory

**User Story:** As a donor or member of the public, I want to find authorised blood collection centres near me, with their phone number and directions, so that I can donate safely.

**BRD trace:** §5.4, FR-015, FR-016, FR-017, BR-010, AD-009

#### Acceptance Criteria

1. THE System SHALL provide `GET /centres` to list centres, filterable by district, taluk and local body, and by radius (20/30/50/100 km and custom) where Verified Coordinates exist for the centre and search origin.
2. THE System SHALL show for each centre: name, address, phone number, authorisation/verification status and a directions link where configured.
3. THE System SHALL label a centre as authorised only if an Administrator has verified its authorisation status (BR-010).
4. THE public directory SHALL list only verified authorised centres (§10.5: "Only verified/authorised centres are shown"). Unverified centres are visible only to Administrators. **(A-10)**
5. THE System SHALL render the phone number as a callable link (`tel:`) and the directions link as a link to the configured directions URL, opened safely (`rel="noopener noreferrer"`).
6. THE System SHALL validate directions URLs on save (HTTPS, allowed map provider domains defined in design) to prevent unsafe links.
7. WHEN radius search falls back to area matching for centres, THE System SHALL show the fallback clearly and SHALL NOT show distances.
8. Centre directory access is public unless decided otherwise (§9.2 "Public or authenticated per policy"). **(A-11)**

9. **(Change 002, proposed)** WHEN no verified centre exists in the chosen local body, THE System SHALL show the centres of the chosen taluk, and WHEN none exists there, the centres of the chosen district, and SHALL say which area is shown. THE System SHALL show a centre's source note (for example "Source: KSACS 2020; details may be out of date"), its ownership and type where known, and "Phone not listed" when it has no phone number.

### Requirement 15: Blood Centre Management and Verification

**User Story:** As an administrator, I want to create, update and verify blood centres with evidence, so that only legitimate centres are presented as authorised.

**BRD trace:** §5.4, §8.2, FR-015, FR-018, BR-010, AD-009, §14

#### Acceptance Criteria

1. THE System SHALL allow Administrators to create centres (`POST /admin/centres`) with name, address, PIN code, district, taluk, local body, phone, optional Verified Coordinates, directions URL and authorisation evidence/reference.
2. THE System SHALL allow Administrators to update centres and change authorisation status (`PUT /admin/centres/{id}`).
3. WHEN a centre is verified, THE System SHALL record the verifying Administrator, verification timestamp and evidence/reference.
4. THE System SHALL validate centre fields with the same geography and PIN rules as donor profiles, and phone numbers in a valid Indian format.
5. THE System SHALL record an audit event for centre creation, update, verification and de-verification.
6. The evidence required and the administrator responsible for centre verification are open decision AD-009.
7. **(Change 002, proposed)** A centre's local body and phone number SHALL be optional. THE System SHALL allow centres to be imported from an owner-approved list (the KSACS 2020 list) as verified, with the list recorded as their source and evidence, and SHALL audit each imported centre as `CENTRE_CREATED`.

### Requirement 16: Geography and Blood Group Reference Data

**User Story:** As an administrator, I want to maintain Kerala geography and blood group reference data, so that forms and search use consistent, approved values.

**BRD trace:** FR-005, FR-018, BR-002, AD-003, §8.2, §8.3

#### Acceptance Criteria

1. THE System SHALL provide public read APIs: `GET /reference/districts`, `GET /reference/taluks` (filterable by district), `GET /reference/local-bodies` (filterable by district/taluk). Blood group values SHALL also be readable by the frontend.
2. THE System SHALL return only active reference values through public APIs.
3. THE System SHALL allow Administrators to create, update and deactivate districts, taluks, local bodies, towns/areas, optional PIN mappings and blood group values.
4. THE System SHALL preserve the hierarchy: taluks belong to districts; local bodies are related to their administrative areas.
5. THE System SHALL NOT hard-delete a reference value that is referenced by donors or centres; it SHALL be deactivated instead. **(A-12)**
6. THE System SHALL record an audit event for reference data changes.
7. Seed data for development SHALL contain the standard blood groups (A+, A−, B+, B−, AB+, AB−, O+, O−) and a representative Kerala geography sample. The authoritative production geography source and owner are open decision AD-003; whether additional blood group values (e.g., rare phenotypes) are needed is open decision OD-07.
8. **(Change 002, proposed; AD-003 partly resolved)** THE System SHALL hold all 14 districts and 78 taluks of Kerala, loaded from the LGD-coded list provided by the owner, with PIN-code mappings. Loading SHALL add missing values and SHALL NOT overwrite values already stored. Local bodies for the districts without them remain open (Change 002 part B).

### Requirement 17: Administrator Functions

> **Change 001.** **Added 17.8:** THE System SHALL let the administrator set a new PIN for a donor who has forgotten theirs, with a reason. The administrator checks the person's identity outside the system. THE System SHALL end the donor's existing sessions and SHALL audit the reset as `DONOR_PIN_RESET` without the PIN.

**User Story:** As an administrator, I want to manage and moderate donor records and record donations, so that the directory stays trustworthy.

**BRD trace:** §4, FR-018, §14 (fake/stale profiles)

#### Acceptance Criteria

1. THE System SHALL allow Administrators to search and view donor records, including full details needed for operations.
2. THE System SHALL allow Administrators to correct donor records, suspend and reinstate donor accounts (moderation), and set or clear Verified Coordinates under the approved process (AD-001).
3. THE System SHALL NOT allow Administrators to grant consent on a donor's behalf. **(A-13)**
4. THE System SHALL allow Administrators to record and correct donations (Requirement 12).
5. THE System SHALL allow Administrators to view audit events relevant to donors, centres, donations and reference data. Viewing audit events about administrator management is limited to Super Administrators. **(A-14)**
6. THE System SHALL record an audit event for every administrator action that reads full donor contact details or modifies any record.
7. "Reports" are listed as an admin permission in BRD §4, but no report is specified. Report contents are open decision OD-15 and will not be built until defined.
8. (Change 001, see the note above.)
9. **(Change 003)** THE System SHALL let the administrator permanently delete a donor, with a reason of 3–300 characters and the typed confirmation `DELETE`. THE System SHALL erase the donor profile, account, PIN hash, mobile-number link, willingness locations and donation records, SHALL remove the donor from search immediately, and SHALL then allow the same mobile number to register again. THE System SHALL record `DONOR_DELETED` with the administrator, time, reason and donor ID, and without name, mobile number, PIN or address. THE System SHALL NOT delete or change existing audit events. THE System SHALL refuse to delete the administrator's own account or any account that is not a donor.

### Requirement 18: Super Administrator Functions

> **Change 001.**
> - **Criteria 1–3** are withdrawn: there is one administrator account, and no page to grant, revoke or suspend administrators.
> - **Criterion 4** applies without the OTP, seeker-session and contact-reveal settings, which no longer exist.
> - **Criterion 5** is met by the operator setting the administrator password at deployment time (Requirement 3, Change 001 criterion 5).
> - **Criterion 6** still applies to platform setting changes.

**User Story:** As the platform owner, I want to manage administrators and privileged settings, so that I control who can operate the platform.

**BRD trace:** §4, FR-018

#### Acceptance Criteria

1. THE System SHALL allow Super Administrators to grant the Administrator role to a user identified by verified mobile number, revoke it, and suspend administrator access.
2. THE System SHALL prevent Administrators from creating, modifying or removing Administrators or Super Administrators.
3. THE System SHALL prevent removal or demotion of the last active Super Administrator.
4. THE System SHALL allow Super Administrators to manage privileged platform settings: OTP limits, seeker session duration, contact-reveal limits, custom radius limits and maximum willingness locations, within safe bounds validated by the backend. **(A-15)**
5. THE System SHALL bootstrap the first Super Administrator through a documented, secure, out-of-band process (e.g., a one-off deployment-time script run by an operator with AWS permissions), with no default or hardcoded credentials.
6. THE System SHALL record an audit event for every administrator role change and platform setting change.

### Requirement 19: Audit Logging

**User Story:** As the platform owner, I want sensitive access and changes recorded, so that misuse can be detected and investigated.

**BRD trace:** §3.1, FR-019, NFR-007, §8.2, §12

#### Acceptance Criteria

1. THE System SHALL record audit events for at least: donor contact disclosure, donation creation/correction, administrator role changes, platform setting changes, centre creation/update/verification, sensitive profile changes, consent changes, account status changes, reference data changes, and denied access to privileged endpoints.
2. EACH audit event SHALL contain: audit ID, actor (user ID or verification session ID) and role, action, target type and ID, timestamp (UTC, displayed in IST), outcome, and minimal request metadata (request ID; source IP only if approved under AD-013).
3. THE System SHALL NOT store plaintext OTPs, tokens, secrets or full donor contact details in audit events. Disclosed donors SHALL be referenced by donor ID.
4. THE System SHALL make audit events append-only through the application. No application role SHALL be able to modify or delete audit events.
5. THE System SHALL retain audit events for the period defined under AD-013.
6. IF writing an audit event for a contact disclosure fails, THEN THE System SHALL NOT disclose the contact details. **(A-16)**

### Requirement 20: Frontend and Usability

**User Story:** As any user, I want a clear, responsive website that works on my phone and desktop, so that I can complete tasks quickly in an emergency.

**BRD trace:** §10 wireframes, NFR-008, §3.1

#### Acceptance Criteria

1. THE System SHALL provide responsive pages built with HTML5, CSS3 and Vanilla JavaScript only: Home, Donor Registration, Login/Authentication, Donor Dashboard, Donor Profile Management (including willingness areas and consent), Donor Search, WhatsApp OTP Verification, Blood Centre Directory, Administrator Dashboard and Super Administrator functions.
2. THE pages SHALL follow the BRD low-fidelity wireframes (§10.1–10.5) for layout and content.
3. THE System SHALL display clear field labels and accessible validation messages (labels bound to inputs, errors announced to assistive technology, keyboard operable).
4. THE frontend SHALL populate taluk and local body selects dependent on the selected district/taluk from the reference APIs.
5. THE frontend SHALL show the donor search results only after OTP verification and SHALL show the area-fallback notice and "approximate" distance labelling per Requirement 9.
6. THE frontend SHALL show links to "How it works", "Donor guidance", "Privacy" and "Contact" (§10.1). Content for these pages is pending business/legal input (AD-013, OD-16).
7. THE frontend SHALL NOT store OTPs, and SHALL keep tokens in the least persistent storage practical, as defined in design.

### Requirement 21: Security and Privacy

**User Story:** As a donor, I want my personal information handled securely, so that my phone number and address are not misused.

**BRD trace:** §8.4, §12, NFR-001, NFR-002, NFR-003, NFR-012

#### Acceptance Criteria

1. THE System SHALL serve all browser and API traffic over HTTPS/TLS only (NFR-001); HTTP SHALL redirect to HTTPS or be refused.
2. THE System SHALL encrypt all data at rest using AWS KMS (DynamoDB tables, S3 buckets, CloudWatch log groups, secrets).
3. THE System SHALL store WhatsApp provider credentials and OTP/token signing secrets in AWS Secrets Manager, never in code, templates, environment files committed to source control, or logs. Rotation SHALL be supported (§12).
4. THE System SHALL grant each Lambda function only the IAM permissions it needs (least privilege).
5. THE System SHALL keep the S3 frontend bucket private and accessible only through CloudFront.
6. THE System SHALL validate all API inputs at API Gateway and in Lambda (type, length, format, allowed values) and SHALL reject unknown fields. **(A-17)**
7. THE System SHALL apply API Gateway throttling to all endpoints and stricter limits to public OTP endpoints.
8. THE System SHALL keep logs privacy-conscious: no OTPs, tokens, secrets, full addresses or coordinates; mobile numbers masked.
9. THE System SHALL return consistent error responses that do not leak stack traces, internal identifiers or existence of records.
10. THE System SHALL collect only information needed for donor discovery and operation (§12).
11. THE System SHALL set browser security headers via CloudFront (HSTS, Content-Security-Policy, X-Content-Type-Options, frame protection, Referrer-Policy).
12. THE System SHALL deploy all AWS resources in `ap-south-1` only. Note: WhatsApp message delivery involves the provider's infrastructure outside AWS; data residency implications are part of the legal review (AD-013).
13. The BRD's database-isolation controls (§12 "Keep the database private; no public database endpoint", VPC/NAT in §9) apply to Aurora. With DynamoDB, access SHALL be restricted by IAM to the application's Lambda roles only. No VPC or NAT Gateway is used (C-03 resolved).

### Requirement 22: Non-Functional Requirements

**User Story:** As the platform owner, I want the platform to be fast, available, maintainable and recoverable, so that it can be relied on.

**BRD trace:** NFR-004 to NFR-006, NFR-009, NFR-010

#### Acceptance Criteria

1. THE System SHALL target p95 API latency under 3 seconds at the agreed Phase 1 load (NFR-004). The load figure is open decision OD-17; the target will be noted, not performance-tested, in this project's basic testing stage.
2. THE availability target and support window SHALL be agreed before launch (NFR-005, OD-17).
3. THE System SHALL use serverless, horizontally scaling services (Lambda, API Gateway, DynamoDB on-demand or autoscaling) (NFR-006).
4. THE System SHALL keep frontend, backend and infrastructure code separated, defined with AWS SAM/CloudFormation, and document the APIs (NFR-009).
5. THE System SHALL enable DynamoDB point-in-time recovery. Backup retention and recovery objectives (RPO/RTO) are open decision OD-17 (NFR-010).
6. THE System SHALL emit CloudWatch logs and metrics, with alarms for Lambda errors, API 5xx rates and OTP delivery failures.

### Requirement 23: Phase 1 Exclusions

**User Story:** As the platform owner, I want Phase 1 to stay within the approved scope, so that delivery is predictable.

**BRD trace:** §3.2, FR-020, FR-021, FR-022, §15 item 13

#### Acceptance Criteria

1. THE System SHALL NOT implement: automated address/PIN geocoding; SMS or email notifications or OTP; notification delivery-status dashboard; native mobile apps; live blood inventory; blood-unit reservation; appointment booking; medical diagnosis; automated clinical eligibility decisions; payments; fundraising; advertising; chat or social feed; rollout outside Kerala; AI ranking, AI-based or predictive donor matching.

---

## Traceability Matrix

### Functional Requirements (BRD §6)

| BRD ID | BRD requirement | Priority | Covered by |
|---|---|---|---|
| FR-001 | Donor registration | Must | Req 2 |
| FR-002 | Donor authentication | Must | Req 3 |
| FR-003 | Profile management | Must | Req 4 |
| FR-004 | Questionnaire | Must | Req 5 |
| FR-005 | Blood group | Must | Req 2.4, Req 16 |
| FR-006 | Willingness areas | Must | Req 6 |
| FR-007 | Donor search | Must | Req 8 |
| FR-008 | Radius filters | Must, coordinate-dependent | Req 9 |
| FR-009 | WhatsApp OTP | Must | Req 10 |
| FR-010 | OTP controls | Must | Req 11 |
| FR-011 | Donor consent | Must | Req 7, Req 8.4 |
| FR-012 | Contact display | Must | Req 8.7, 8.8 |
| FR-013 | Donation record | Must | Req 12 |
| FR-014 | Three-month suppression | Must | Req 13 |
| FR-015 | Centre directory | Must | Req 14, Req 15 |
| FR-016 | Centre discovery | Must | Req 14.1, Req 9 |
| FR-017 | Centre contact/directions | Must | Req 14.5, 14.6 |
| FR-018 | Administration | Must | Req 1, 15, 16, 17, 18 |
| FR-019 | Audit | Must | Req 19, Req 11.2 |
| FR-020 | SMS/email | Later | Req 23 (excluded), Req 3.3, Req 10.2 |
| FR-021 | Automated geocoding | Later | Req 23 (excluded), Req 9.8 |
| FR-022 | Notification delivery dashboard | Later | Req 23 (excluded) |

### Business Rules (BRD §7)

| BRD ID | Rule | Covered by |
|---|---|---|
| BR-001 | Only active, consenting donors appear | Req 7.3, Req 8.4 |
| BR-002 | Standard blood group taxonomy | Req 8.3, Req 16 |
| BR-003 | Suppress donors with donation in preceding 3 calendar months | Req 13.4, Req 8.4 |
| BR-004 | Suppression end = donation date + 3 calendar months, Asia/Kolkata | Req 13.1–13.3 |
| BR-005 | Prioritise willingness locations; residence only per consent/policy | Req 8.5, 8.6 |
| BR-006 | Radius requires valid coordinates; else area fallback | Req 9.3, 9.5 |
| BR-007 | 20/30/50/100/custom radius; custom limits agreed | Req 9.1, 9.2 |
| BR-008 | OTP mandatory before phone disclosure | Req 8.1, Req 10, Req 1.3 |
| BR-009 | OTP short-lived, single-use, rate-limited, replay/brute-force protected | Req 11 |
| BR-010 | Only admin-verified centres called authorised | Req 14.3, Req 15.3 |
| BR-011 | Opt-out/deactivation removes from search | Req 4.6, Req 7.4 |
| BR-012 | Cooldown does not delete profile | Req 13.6 |
| BR-013 | No guarantee of availability/eligibility | Req 5.3, 5.4 |

### Non-Functional Requirements (BRD §11)

| BRD ID | Covered by |
|---|---|
| NFR-001 | Req 21.1 |
| NFR-002 | Req 7, Req 8 |
| NFR-003 | Req 1 |
| NFR-004 | Req 22.1 |
| NFR-005 | Req 22.2 |
| NFR-006 | Req 22.3 |
| NFR-007 | Req 19 |
| NFR-008 | Req 20 |
| NFR-009 | Req 22.4 |
| NFR-010 | Req 22.5 |
| NFR-011 | Req 2.4, Req 12.4, Req 16 |
| NFR-012 | Req 8.9, Req 11 |

### Phase 1 Acceptance Criteria (BRD §15)

| # | Criterion | Covered by |
|---|---|---|
| 1 | Register, authenticate, create/update profile | Req 2, 3, 4 |
| 2 | Multiple willingness locations from approved geography | Req 6, 16 |
| 3 | Blood group + area search | Req 8 |
| 4 | Radius where verified coordinates; area fallback shown | Req 9 |
| 5 | WhatsApp OTP before phone display | Req 8.1, 10 |
| 6 | OTP expiry, single-use, rate limits | Req 11 |
| 7 | Non-consenting donors excluded | Req 7, 8.4 |
| 8 | Donation creates 3-calendar-month suppression | Req 13 |
| 9 | Suppressed excluded until end, eligible afterward | Req 13.4 |
| 10 | Only verified centres labelled authorised | Req 14.3, 15 |
| 11 | Centre contact/directions work | Req 14.5 |
| 12 | RBAC, audit, privacy controls | Req 1, 19, 21 |
| 13 | No SMS/email or automated geocoding | Req 23 |

---

## Assumptions

These are working assumptions added where the BRD is silent. Each needs confirmation; none overrides the BRD.

| ID | Assumption |
|---|---|
| A-01 | A donor profile needs at least one willingness location to be complete. |
| A-02 | A donor can save a profile without consent; they are simply not searchable. |
| A-03 | A donor search without radius requires at least a district. |
| A-04 | Until AD-002 is decided, matching uses willingness locations only (BRD recommendation). |
| A-05 | OTP expiry, attempt limits, resend interval and windows are configurable, with defaults proposed in design. |
| A-06 | Donors cannot edit/delete submitted donation records; admins correct them with audit. |
| A-07 | Until AD-006 is decided, self-reported donations suppress immediately. |
| A-08 | Month-end overflow uses the last day of the target month (e.g., 30 Nov → 28/29 Feb). |
| A-09 | The donor becomes searchable on the suppression end date itself. |
| A-10 | The public directory shows only verified centres; unverified centres are admin-only. |
| A-11 | The centre directory is public. |
| A-12 | Referenced reference data is deactivated, not deleted. |
| A-13 | Administrators cannot grant consent on a donor's behalf. |
| A-14 | Admins see operational audit events; admin-management audit events are Super Admin only. |
| A-15 | Configurable limits listed in Req 18.4 count as "privileged platform settings". |
| A-16 | Contact disclosure fails closed if its audit event cannot be written. |
| A-17 | API requests with unknown fields are rejected. |

## Dependencies

| ID | Dependency | Blocks |
|---|---|---|
| D-01 | WhatsApp Business Platform account or approved BSP, approved OTP message template, credentials stored in Secrets Manager (AD-004). | Real OTP delivery for seekers (and donors, if AD-005 chooses WhatsApp OTP). Code can be built and tested in non-production test mode without it. |
| D-02 | Approved donor questionnaire content (AD-008). | Final questionnaire content (structure can be built). |
| D-03 | Authoritative Kerala geography data source and owner (AD-003). | Production reference data (development uses a sample). |
| D-04 | Approved privacy notice, consent text and retention policy (AD-013). | Production launch; TTL/retention values. |
| D-05 | Approved coordinate capture/verification process (AD-001). | Radius search producing real results. |
| D-06 | Centre authorisation evidence criteria and initial centre data (AD-009). | Production centre directory content. |
| D-07 | AWS account with permissions in `ap-south-1`. | Deployment (Stage 6, only with your approval). |
| D-08 | Custom domain and TLS certificate decision (OD-14, C-04). | Custom domain; the default CloudFront domain provides HTTPS without it. |
| D-09 | Legal review: Indian data-protection rules, health-related data, WhatsApp messaging rules (§12). | Production launch. |

## Open Decisions

Do not implement answers to these until decided. Items AD-xxx come from the BRD; OD-xx are additional items found while writing these requirements. Stack conflicts C-01 to C-05 are listed in their own section above.

| ID | Topic | Decision required | Effect until decided |
|---|---|---|---|
| AD-001 | Coordinate strategy | How donor, centre and search-origin coordinates are collected and verified for Phase 1. | Admin-entered verified coordinates only; area fallback otherwise. |
| AD-002 | Matching location | Willingness areas, residence, or both. | Willingness areas only (A-04). |
| AD-003 | Kerala geography | Authoritative source and owner of district/taluk/local body/town/PIN data. | Development sample data. |
| AD-004 | WhatsApp provider | — | **Withdrawn by Change 001: no WhatsApp integration.** |
| AD-005 | Donor authentication | — | **Resolved, then changed by Change 001: mobile number + PIN for donors, username + password for the administrator, Lambda-issued JWTs.** |
| AD-006 | Donation trust | Is self-report enough, or is admin/centre confirmation required? | Self-report suppresses immediately (A-07). |
| AD-007 | Cooldown | Confirm calendar months vs 90 days; donation-date verification policy. | Calendar months (BRD §5.3 and project instructions). |
| AD-008 | Questionnaire | Exact questions, mandatory fields, retention. | Configurable structure, no medical content invented. |
| AD-009 | Centre authorisation | Evidence required; responsible administrator. | Admin records free-text evidence/reference. |
| AD-010 | Custom radius | Minimum and maximum km. | Configurable; values to be supplied. |
| AD-011 | Contact access | Number of contacts revealable; verified-session duration. | Configurable; values to be supplied. |
| AD-012 | Database | Aurora/PostGIS vs DynamoDB. | **Resolved: DynamoDB (C-01).** |
| AD-013 | Legal/privacy | Consent text, privacy notice, retention, access-request process, IP logging. | Placeholders; no hard deletion. |
| OD-01 | Cognito usage | — | **Resolved: no Cognito (C-02).** |
| OD-02 | Admin authentication strength | Does the administrator need an extra factor beyond the password? | Password only, shorter sessions, lockout (Change 001). |
| OD-03 | Donor login channel | — | **Changed by Change 001: mobile number + PIN.** |
| OD-04 | Donor acting as seeker | — | **Withdrawn by Change 001: search is public.** |
| OD-05 | Mobile number change | Is changing a donor's mobile number supported in Phase 1? | Not supported; admin assistance. |
| OD-06 | Willingness limit | Maximum willingness locations per donor. | Configurable; value to be supplied. |
| OD-07 | Blood group matching | Exact match only, or ABO/Rh compatible groups? Any rare groups beyond the standard 8? | Exact match; standard 8 groups. |
| OD-08 | Contact-reveal and session limits | — | **Withdrawn by Change 001: no reveal limits.** AD-011 likewise no longer applies. |
| OD-09 | Search origin | How the seeker chooses an origin with coordinates (area reference point, browser geolocation, other). Browser geolocation would be a new capability. | Area reference only if approved; otherwise area matching. |
| OD-10 | Willingness coordinates | Do willingness locations carry coordinates (e.g., local body reference points) for radius search? | Residence coordinates only, never exposed. |
| OD-11 | Radius phasing | Is radius search required at launch (Phase 1A) or Phase 1B (BRD §16)? | Built in Phase 1 scope, results depend on coordinate data. |
| OD-12 | Deletion process | Rules for donor data erasure requests. | Deactivation only. |
| OD-13 | Donation date bounds | Earliest allowed past donation date; whether the suppression end date is inclusive. | No lower bound; searchable on the end date (A-09). |
| OD-14 | Domain | — | **Resolved: default CloudFront domain (C-04).** |
| OD-15 | Admin reports | What "reports" (BRD §4) contain. | Not built. |
| OD-16 | Static content | Content for How it works, Donor guidance, Privacy, Contact pages. | Placeholder pages. |
| OD-17 | Operational targets | Phase 1 load, availability target, support window, RPO/RTO. | PITR enabled; targets to be supplied. |
