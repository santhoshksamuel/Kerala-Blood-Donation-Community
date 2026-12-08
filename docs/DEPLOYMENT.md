# Deployment guide — Kerala Blood Donation Community Website (Phase 1)

This guide deploys the stack defined in `infrastructure/template.yaml` to
**`ap-south-1` (Asia Pacific, Mumbai) only**. It covers the `dev` and `prod`
environments.

> **Status:** `dev` runs Change 001
> (`.kiro/specs/kerala-blood-community/change-001-no-otp.md`): no OTP,
> public search, donors edit their details with mobile number + PIN, and the
> administrator signs in with username + password. It was deployed and
> checked by hand (task C.9).
> Change 003 (`change-003-delete-donor.md`) lets the administrator delete a
> donor permanently. It is deployed to `dev` and was checked by hand (task
> E.5).
> Change 002 part A (`change-002-kerala-geography-centres.md`: all districts
> and taluks, 181 KSACS blood centres, centre search that widens by area) is
> deployed to `dev` and its data is loaded (section 8.3). Local bodies for
> most taluks are still missing (part B).
> Change 004 (`change-004-optional-local-body.md`: a donor's local body and
> town are optional, so donors can register in every taluk) has passed the
> local checks but is **not deployed yet**. `prod` has never been deployed.

All commands are PowerShell, run from the repository root unless a step says
otherwise. Every AWS CLI command passes `--region ap-south-1`. For the global
services (IAM, CloudFront, STS) the region flag has no effect on where the
resource lives, but it keeps every command in the same form.

The quickest way to deploy is `scripts/deploy.ps1` (section 14). The
sections below describe what it does, step by step.

---

## 1. What gets deployed

One CloudFormation stack per environment: `kbdc-dev` or `kbdc-prod`.

| Area | Resources |
|---|---|
| Website | Private S3 bucket `kbdc-<env>-web-<account-id>` (SSE-KMS, versioned), CloudFront distribution with origin access control and a security-headers policy, default `*.cloudfront.net` domain |
| API | API Gateway REST API (stage `<env>`), regional WAF web ACL, 8 Lambda functions `kbdc-<env>-*` (Python 3.13, arm64), one Lambda TOKEN authorizer |
| Data | 8 DynamoDB tables `kbdc-<env>-*` (on-demand, KMS-encrypted, point-in-time recovery; deletion protection in prod) |
| Security | 3 KMS keys (data, secrets, web; **retained** on stack deletion), 4 Secrets Manager secrets `kbdc/<env>/*`, IAM roles per function |
| Monitoring | CloudWatch log groups (retention from `LogRetentionDays`), 20 CloudWatch alarms (no notification actions; SNS is out of scope, OD-18) |

Secrets created by the stack:

| Secret | Value | Operator action |
|---|---|---|
| `kbdc/<env>/jwt-keys` | Generated signing key | None |
| `kbdc/<env>/mobile-pepper` | Generated. **Retained** on stack deletion. Never rotate it: mobile-number hashes and donor PIN hashes depend on it | None |
| `kbdc/<env>/page-token-key` | Generated | None |
| `kbdc/<env>/admin-credentials` | Placeholder until the operator sets the admin password | Set the admin password (section 8.2) |

A template rule stops the deployment if the region is not `ap-south-1`.

**Upgrading dev from the OTP version:** the change set deletes the old
`otp-pepper`, `whatsapp-provider` and `test-otp` secrets and the seeker and
super-admin functions, and adds `admin-credentials`. Tables and KMS keys
must not be replaced (section 6.4).

---

## 2. Prerequisites

| Tool | Version | Used for |
|---|---|---|
| AWS CLI | v2 | All AWS commands |
| AWS SAM CLI | 1.x, current | `sam validate`, `sam build`, `sam deploy` |
| Python | **3.13** must be on `PATH` for `sam build` | Building the Lambda functions (runtime `python3.13`) |
| Python | 3.11 or newer | Running the scripts and tests |
| boto3 | `pip install boto3` | `scripts/seed_data.py` and `scripts/set_admin_password.py` only |
| Git | any | Checking out the release |

Docker is **not** needed. The backend has no third-party runtime packages
(`backend/requirements.txt` is empty), so `sam build` copies pure Python
code that runs on arm64 Lambda even when built on an x86 Windows machine.

### 2.1 Python 3.13 for `sam build` (without Docker)

`sam build` looks for a Python 3.13 interpreter on `PATH`. If your default
Python is another version, install 3.13 with `uv` and put it first on `PATH`
for the current PowerShell session only:

```powershell
uv python install 3.13
$py313 = Split-Path (uv python find 3.13)
$env:PATH = "$py313;$env:PATH"
python --version        # must print Python 3.13.x
```

`scripts/deploy.ps1` does this by itself for the build step only.

### 2.2 AWS credentials

Use a named profile and check the account before you start. Do not use
access keys of the root user.

```powershell
$env:AWS_PROFILE = "training"               # your profile name
aws sts get-caller-identity --region ap-south-1
aws configure get region                    # should print ap-south-1 (the commands pass it anyway)
```

Check that the account ID printed is the intended account for this
environment before you continue.

---

## 3. Permissions

### 3.1 Deployer (runs `sam deploy` and uploads the website)

`infrastructure/policies/` holds two customer managed policies. **Attach
both** to the deployer role or group. They are split because one policy may
hold at most 6,144 characters. Both deny every regional service outside
`ap-south-1`. See `infrastructure/policies/README.md` for the full scope.
An account with `AdministratorAccess` (as used for dev) does not need them.

```powershell
cd infrastructure/policies
aws accessanalyzer validate-policy --policy-type IDENTITY_POLICY --policy-document file://deployer-policy.json --region ap-south-1
aws accessanalyzer validate-policy --policy-type IDENTITY_POLICY --policy-document file://deployer-policy-2.json --region ap-south-1

aws iam create-policy --policy-name kbdc-deployer-1 --policy-document file://deployer-policy.json --region ap-south-1
aws iam create-policy --policy-name kbdc-deployer-2 --policy-document file://deployer-policy-2.json --region ap-south-1

aws iam attach-role-policy --role-name <deployer-role> --policy-arn arn:aws:iam::<account-id>:policy/kbdc-deployer-1 --region ap-south-1
aws iam attach-role-policy --role-name <deployer-role> --policy-arn arn:aws:iam::<account-id>:policy/kbdc-deployer-2 --region ap-south-1
cd ../..
```

The policies have not been tested against AWS. If a deploy fails with
`AccessDenied`, the CloudFormation event names the missing action. Add it to
the matching statement, scoped in the same way.

### 3.2 Operator (admin password, seeding)

The deployer policies deliberately exclude reading secrets and writing table
data. A separate operator role needs:

| Step | Permissions |
|---|---|
| Set the admin password (`set_admin_password.py`) | `secretsmanager:GetSecretValue` and `PutSecretValue` on `kbdc/<env>/admin-credentials` (with `kms:Decrypt` and `kms:GenerateDataKey` on the secrets key through Secrets Manager); `GetItem`, `PutItem`, `UpdateItem` on `kbdc-<env>-users`; `PutItem` on `kbdc-<env>-audit` |
| Seed dev (`seed_data.py`) | `GetSecretValue` on `kbdc/dev/mobile-pepper`; read and write on the dev tables it seeds (reference, users, donors, donor-locations, audit) |
| Load districts, taluks and centres (`load_reference.py`, `import_centres.py`) | `PutItem`, `Query` on `kbdc-<env>-reference`; `GetItem`, `PutItem` on `kbdc-<env>-centres`; `PutItem` on `kbdc-<env>-audit`; `kms:Decrypt`, `kms:GenerateDataKey` on the data key through DynamoDB |

Grant these only for the time needed and remove them afterwards.

---

## 4. Checks before every deployment

Run these locally. None of them calls AWS.

```powershell
python -m unittest discover tests/functional          # 225 tests at the time of writing (about 25 seconds)
python scripts/check_api_contract.py                  # must report 0 mismatches (35 routes)
cd infrastructure
sam validate --lint --config-file parameters/dev.toml
sam validate --lint --config-file parameters/prod.toml
cd ..
```

Known gaps in test coverage: the centre area (16.6), parts of the admin area
(16.7) and integration against AWS (16.8) were skipped. Section 10 lists
manual checks that partly make up for this.

---

## 5. Parameters

Parameters come from `infrastructure/parameters/<env>.toml`
(`parameter_overrides`). Stack name and region are under
`[default.global.parameters]`.

| Parameter | dev | prod | Notes |
|---|---|---|---|
| `EnvName` | `dev` | `prod` | Used in every resource name |
| `AllowedOrigin` | `WebsiteUrl` of dev | placeholder | Set to the `WebsiteUrl` output after the first deploy (section 6.3) |
| `LogRetentionDays` | 14 | 90 | Prod value is a placeholder until AD-013 |
| `ApiThrottleRate` / `Burst` | 10 / 20 | 50 / 100 | Requests per second for all methods |
| `AuthThrottleRate` / `Burst` | 2 / 5 | 5 / 10 | Sign-in routes (`/auth/pin`, `/auth/admin`) |
| `WafAuthRateLimit` | 100 | 100 | Per IP per 5 minutes on the sign-in paths |
| `WafGlobalRateLimit` | 2000 | 2000 | Per IP per 5 minutes on the API |

The application adds its own limits on top: 5 wrong PINs per mobile number
in 15 minutes, 30 PIN attempts per IP per hour, 10 registrations per IP per
hour, and 5 wrong admin passwords in 15 minutes (then admin sign-in is
locked for everyone for the rest of the window), 20 admin attempts per IP
per hour.

To change a value, edit the TOML file and commit the change. Don't pass
`--parameter-overrides` on the command line: it replaces the whole list from
the file.

---

## 6. Deploy the stack

Replace `<env>` with `dev` or `prod`. **Deploy `dev` first** and verify it
(section 10) before you deploy `prod`.

### 6.1 Build

```powershell
cd infrastructure
sam build --config-file parameters/<env>.toml      # needs Python 3.13 on PATH (section 2.1)
```

The output goes to `infrastructure/.aws-sam/build/` (ignored by git).

### 6.2 First deploy

```powershell
sam deploy --config-file parameters/<env>.toml
```

- SAM shows a change set and waits for confirmation (`confirm_changeset = true`). Check that every resource is in `ap-south-1` and named `kbdc-<env>-*` before you answer `y`.
- `resolve_s3 = true` lets SAM create or reuse its managed artifact bucket (`aws-sam-cli-managed-default` stack) in `ap-south-1`. If that stack exists but its bucket was deleted, delete the `aws-sam-cli-managed-default` stack and deploy again.
- The first deploy takes a while because the CloudFront distribution takes time to create.

Read the outputs:

```powershell
aws cloudformation describe-stacks --stack-name kbdc-<env> --region ap-south-1 --query "Stacks[0].Outputs" --output table
```

| Output | Used for |
|---|---|
| `WebsiteUrl` | `AllowedOrigin` (section 6.3); the site address |
| `ApiBaseUrl` | Frontend configuration (section 9) |
| `WebBucketName` | Frontend upload |
| `WebDistributionId` | Cache invalidation |
| `DataKeyArn`, `SecretsKeyArn`, `WebKeyArn` | Reference only |

### 6.3 Second deploy: set `AllowedOrigin`

CORS needs the CloudFront URL, but the stack cannot pass it to the API
without a dependency cycle. So the first deploy uses the placeholder
`https://not-configured.invalid`, and until the second deploy the browser
blocks every API call. (dev already has its real value.)

1. Copy the `WebsiteUrl` value, for example `https://d1234abcd.cloudfront.net` (no trailing slash).
2. In `infrastructure/parameters/<env>.toml`, replace `AllowedOrigin=\"https://not-configured.invalid\"` with that value. Commit the change.
3. Build and deploy again:

```powershell
sam build --config-file parameters/<env>.toml
sam deploy --config-file parameters/<env>.toml
cd ..
```

The change set should only update the Lambda functions' environment and the
API's CORS settings.

### 6.4 Later deployments

Repeat sections 4 and 6.1, then run `sam deploy --config-file parameters/<env>.toml`
and review the change set. If a change set replaces a DynamoDB table or a KMS
key, stop and investigate. Replacing either would lose or orphan data.

---

## 7. Secrets

Secret values never go into the repository, the parameter files or shell
history. Lambda containers cache secret values for **5 minutes**, so a
change takes up to 5 minutes to apply.

The only secret an operator sets is `kbdc/<env>/admin-credentials`, and
only through `scripts/set_admin_password.py` (section 8.2). It holds the
username, account ID, salt and PBKDF2 hash. The plain password is never
stored.

The stack generates `jwt-keys`, `page-token-key` and `mobile-pepper`. Leave
them unchanged. **Never change `mobile-pepper`.** Account lookups and donor
PIN hashes depend on it; changing it would lock every donor out.

---

## 8. Data: seed (dev) and administrator password

### 8.1 Seed dev

`scripts/seed_data.py` writes sample geography, the 8 blood groups, default
settings, an empty questionnaire (version 1) and 4 test donors. It refuses
to run against prod and leaves existing items unchanged, except that it adds
the dev PIN to seeded test donors that have none.

```powershell
python scripts/seed_data.py --env dev --dry-run    # plan only, no AWS calls
python scripts/seed_data.py --env dev
```

The test donors use the numbers `+919800000001` to `+919800000004` and the
dev-only PIN **2580** (from `scripts/seed/test_donors.json`). Use them only
in dev.

The geography is a **sample**, not authoritative data (AD-003).

**prod:** `seed_data.py` never runs against prod. Use section 8.3 for the
districts, taluks and centres. Blood groups, local bodies and towns still
have no prod loader (blood groups can be added through the admin reference
pages). Platform settings use the built-in defaults until the administrator
changes them. Questionnaire content is pending AD-008.

### 8.2 Administrator password

There is one administrator account (role `super_admin`). Set its password
after the stack exists, and again whenever it should change:

```powershell
python scripts/set_admin_password.py --env <env> --username admin --dry-run   # no AWS calls
python scripts/set_admin_password.py --env <env> --username admin
```

- The script asks for the password twice at a hidden prompt. It is never a command-line argument, so it is not in shell history. It must be 8 to 128 characters and must not start or end with a space.
- Running it again keeps the same account, changes the password and ends existing admin sessions.
- The administrator signs in at `<WebsiteUrl>/pages/admin/login.html`.
- After 5 wrong passwords in 15 minutes, admin sign-in is locked for the rest of the window. Wait, or set the password again.
- Use a long, unique password for prod.

### 8.3 Kerala districts, taluks and blood centres (Change 002)

Two scripts load official data into dev or prod. Both **add only what is
missing**: items that exist are left unchanged (including administrator
edits), so they are safe to run again. Run them in this order, either
through `deploy.ps1 -LoadReference` or by hand:

```powershell
python scripts/load_reference.py --env <env> --dry-run     # plan only, no AWS calls
python scripts/load_reference.py --env <env>
python scripts/import_centres.py --env <env> --dry-run
python scripts/import_centres.py --env <env>
```

| Script | Loads | Source |
|---|---|---|
| `load_reference.py` | 14 districts, 78 taluks (with LGD codes), about 1,000 PIN-to-district mappings | `scripts/seed/kerala_districts_taluks.json`, from the owner's `kerala_villages.csv` |
| `import_centres.py` | 181 blood centres as **verified** centres, IDs `ksacs-2020-001` to `-181` | `scripts/seed/ksacs_centres_2020.json`, from the KSACS "List of Blood Centers in Kerala" (2020) |

- The sample IDs on dev (`tvm`, `ekm`, `kkd` and their six taluks) are the
  same IDs, so existing test donors are not affected.
- Imported centres show "Source: KSACS 2020; details may be out of date." They
  have **no phone numbers and no local bodies** (the list has neither). An
  administrator can add a phone number or correct any centre on the admin
  Centres page.
- `import_centres.py` checks each centre's district, taluk and PIN code against
  the reference data in the table. If you run it before `load_reference.py`,
  centres in districts that are not loaded yet are **skipped and reported**;
  run both again in order.
- **Local bodies are not loaded.** Only the six sample local bodies on dev exist.
  Since Change 004 the local body is optional for donors, so donors in every
  taluk can register without one. When a local-body list is loaded later
  (Change 002 part B), donors keep "no local body" until they, or an
  administrator, choose one; nobody is assigned automatically.
  The register form says so.
- Each script writes audit events (`REFERENCE_LOADED`, and `CENTRE_CREATED` for
  every new centre, actor `system:import`).
- The scripts write one item at a time and take a few minutes (about 6 for the
  reference data, about 3 for the centres). They print a progress line as they
  go. **Do not press Ctrl+C**; if a run is interrupted, run it again.
- For **prod**, each script asks you to type `prod` before it writes. The
  owner approved loading this data in prod; the centre list is from 2020 and
  its details should be reviewed before real use.
- Permissions: `PutItem` and `Query` on `kbdc-<env>-reference`, `PutItem` on
  `kbdc-<env>-centres` and `kbdc-<env>-audit`, `GetItem` on `kbdc-<env>-centres`.
- The public pages show the new data within a few minutes (server caches of
  60 seconds and browser caches).

---

## 9. Frontend: build, upload, invalidate

### 9.1 Build

`scripts/build_frontend.py` reads `ApiBaseUrl` and `WebsiteUrl` from the
stack (read-only `describe-stacks`), writes `frontend/js/config.js` and
copies the site to `dist/<env>/`. It never uploads anything.

```powershell
python scripts/build_frontend.py --env <env> --privacy-notice-version draft-1
```

Use the approved privacy notice version for prod (AD-013). The default
`draft-1` is for dev only. Without AWS access, pass the outputs instead:

```powershell
aws cloudformation describe-stacks --stack-name kbdc-<env> --region ap-south-1 --output json > "$env:TEMP\kbdc-outputs.json"
python scripts/build_frontend.py --env <env> --stack-outputs-file "$env:TEMP\kbdc-outputs.json"
```

### 9.2 Upload

```powershell
$bucket = aws cloudformation describe-stacks --stack-name kbdc-<env> --region ap-south-1 --query "Stacks[0].Outputs[?OutputKey=='WebBucketName'].OutputValue" --output text
aws s3 sync "dist/<env>/" "s3://$bucket/" --delete --region ap-south-1 --dryrun     # review the list first
aws s3 sync "dist/<env>/" "s3://$bucket/" --delete --region ap-south-1
```

`--delete` removes pages that no longer exist (for example the old super
admin pages). The bucket encrypts objects with its KMS key by default. Do
not make the bucket or its objects public, because CloudFront reads them
through origin access control.

### 9.3 Invalidate the CloudFront cache

```powershell
$dist = aws cloudformation describe-stacks --stack-name kbdc-<env> --region ap-south-1 --query "Stacks[0].Outputs[?OutputKey=='WebDistributionId'].OutputValue" --output text
aws cloudfront create-invalidation --distribution-id $dist --paths "/*" --region ap-south-1
aws cloudfront wait invalidation-completed --distribution-id $dist --id <invalidation-id> --region ap-south-1
```

The distribution uses the AWS managed "CachingOptimized" policy, so without
an invalidation, browsers may get old pages for up to a day.

---

## 10. Verify after deployment

The integration test script (16.8) was skipped, so check these after each
`dev` deployment. `deploy.ps1 -Steps verify` runs rows 1–6 and 12. Rows 7–11
and 13–16 are manual, in a browser. Row 14 deletes data: use a test donor only.

| # | Check | Expected |
|---|---|---|
| 1 | `aws cloudformation describe-stacks --stack-name kbdc-<env> --region ap-south-1 --query "Stacks[0].StackStatus"` | `CREATE_COMPLETE` or `UPDATE_COMPLETE` |
| 2 | `Invoke-WebRequest "<ApiBaseUrl>/reference/districts"` | 200 with the seeded districts (dev) |
| 3 | Same request with header `Origin: <WebsiteUrl>` | Response has `Access-Control-Allow-Origin: <WebsiteUrl>`. If missing, section 6.3 was not done |
| 4 | `Invoke-WebRequest "<ApiBaseUrl>/donors/me"` (no token) | 401 |
| 5 | Open `<WebsiteUrl>` | Home page loads over HTTPS; HTTP redirects to HTTPS; security headers present (for example `Strict-Transport-Security`, `Content-Security-Policy`) |
| 6 | Open `https://<bucket>.s3.ap-south-1.amazonaws.com/index.html` | Access denied (bucket is private) |
| 7 | Register as a donor with your mobile number and a PIN (4–6 digits) | Registered and signed in; dashboard shows the profile |
| 8 | Sign out, then "Edit my details" with the same number and PIN; change a field | Signed in; the change is saved |
| 9 | Search (not signed in) for that blood group and district | The donor appears with the contact number (only if contact consent was given) |
| 10 | "Edit my details" with a wrong PIN 5 times | Sign-in refused, then locked for 15 minutes for that number |
| 11 | Admin sign-in at `<WebsiteUrl>/pages/admin/login.html` with username `admin` and the password from section 8.2 | Admin pages load; reset a test donor's PIN from the donor page; a donor token gets "Not allowed" on admin pages |
| 12 | CloudWatch alarms: `aws cloudwatch describe-alarms --alarm-name-prefix kbdc-<env>- --region ap-south-1 --query "MetricAlarms[].[AlarmName,StateValue]" --output table` | 20 alarms in `OK` or `INSUFFICIENT_DATA` |
| 13 | CloudWatch Logs for `kbdc-<env>-auth` | JSON log lines; no PINs, passwords, tokens or full mobile numbers |
| 16 | Register a **test** donor in a taluk that has no local bodies: district Idukki, taluk Thodupuzha, PIN code 685584, leave "Local body (optional)" empty, add the area Idukki / Thodupuzha. Then search Idukki, taluk Thodupuzha, and open "Edit my details" for that donor | The form says "None listed yet" with the hint "You can leave this empty and add it later"; registration succeeds; the donor appears in the search with the area "Thodupuzha, Idukki"; "Edit my details" shows the local body as not chosen and saves a change. Delete the test donor afterwards (row 14) |
| 15 | After section 8.3: open `<WebsiteUrl>/pages/centres.html`; choose Idukki, then Thodupuzha; then Idukki and Peerumade | Thodupuzha shows 4 centres with the labels, "Phone not listed" and the KSACS source note. Peerumade has no centre, so the page says "Showing centres in Idukki district" and lists the 9 centres of Idukki. The district list has all 14 districts |
| 14 | Admin: open a **test** donor, "Delete donor permanently", enter a reason and type `DELETE` | The button stays disabled until the box says `DELETE`; after confirming, the donor list shows "The donor was deleted permanently."; the donor is gone from search and from admin search by mobile; their PIN no longer signs in; the same number can register again; the audit log shows `DONOR_DELETED` with the reason |

In dev, the seeded test donors (`+919800000001` to `+919800000004`) sign in
with PIN 2580. If the browser shows "Could not reach the service", open the
browser developer tools (Network tab) and check the failing request: a CORS
error points to `AllowedOrigin` (row 3); a 4xx or 5xx status points to the
Lambda logs.

---

## 11. Rollback and recovery

| Situation | Action |
|---|---|
| A stack update fails | CloudFormation rolls back automatically to the previous state. Check the events: `aws cloudformation describe-stack-events --stack-name kbdc-<env> --region ap-south-1 --max-items 30` |
| A deployed change is wrong (code or configuration) | Check out the previous release in git, then run sections 6.1 and 6.4 again. The change set should show only the reverted changes. Rolling back past Change 001 recreates the OTP secrets with new values |
| The first create fails (`ROLLBACK_COMPLETE`) | Delete the stack and deploy again: `aws cloudformation delete-stack --stack-name kbdc-<env> --region ap-south-1`. **Caveat:** the KMS keys and `kbdc/<env>/mobile-pepper` are retained. In dev, a new create then fails because the secret name already exists. Delete the retained secret first, which is irreversible and only acceptable when no data was stored: `aws secretsmanager delete-secret --secret-id kbdc/dev/mobile-pepper --force-delete-without-recovery --region ap-south-1`. Schedule deletion of unused retained KMS keys to stop their monthly charge |
| A bad frontend release | Rebuild `dist/<env>/` from the previous git release and upload it again (sections 9.1–9.3). The bucket keeps older object versions for 30 days |
| PIN guessing or abuse | The PIN and admin failure alarms fire (`kbdc-<env>-pin-login-failures`, `kbdc-<env>-admin-login-failures`). Lower `AuthThrottleRate` or `WafAuthRateLimit` in the TOML file and deploy (section 6.4) |
| Admin password lost or locked | Run `set_admin_password.py` again (section 8.2) |
| A donor forgot the PIN | The administrator resets it from the donor's admin page (a reason is required and audited) |
| A donor was deleted by mistake | The application cannot undo it (Change 003). The person can register again with the same number. Restoring the old record needs point-in-time recovery to a **new** table (row below) within 35 days, then a manual, approved copy back |
| A deletion stopped part-way (error message on the admin page) | Press Delete again on the same donor; it finishes the remaining steps. If the record page no longer opens, the deletion already completed |
| Data damaged or deleted | Point-in-time recovery (35 days) restores a table to a **new** table: `aws dynamodb restore-table-to-point-in-time --source-table-name kbdc-<env>-<table> --target-table-name kbdc-<env>-<table>-restore --restore-date-time <UTC time> --region ap-south-1`. Moving the restored data back is a manual, approved operation |

**Never** delete the prod stack to roll back. In prod, the tables have
deletion protection, and deleting the stack would remove the API, the site
and all data access.

---

## 12. Open decisions that affect deployment

| Item | Effect |
|---|---|
| Public search (Change 001) | Anyone can see the contact numbers of consenting donors, with no reveal limit. Scraping is limited only by the API and WAF rate limits. Needs the legal and privacy review (AD-013) |
| Permanent deletion (Change 003) | The administrator can erase a donor with no second-person check; audit events about the donor are kept, and backups keep the data for 35 days. The legal and privacy review (AD-013) should confirm these rules |
| PIN strength | 4–6 digit PINs can be guessed; the per-number lockout and rate limits slow this down but do not prevent it |
| AD-003 Geography source | Districts and taluks come from the owner's LGD-coded list (section 8.3). Local bodies and towns are not loaded; donors register without a local body (Change 004), so their matches are at taluk level until a local-body list is loaded and donors choose one |
| KSACS centre list (Change 002) | The 181 centres are from 2020, have no phone numbers and are shown as verified on the owner's decision; some may have closed or moved. Review before real use |
| AD-013 Privacy notice, legal text, retention | Privacy notice version for the prod build; log retention (prod 90 days is a placeholder) |
| AD-008 Questionnaire content | Questionnaire version 1 has no questions |
| OD-12 Reactivation | Deactivated accounts cannot sign in again |
| OD-13 Earliest donation date | No lower bound on donation dates |
| OD-16 Static page content | Information pages show "Draft content" notices |
| OD-18 Notifications | Alarms have no actions; someone must watch them in the console |
| WAF thresholds | `WafAuthRateLimit` 100 and the alarm thresholds are proposals |
| Medical content review | Home and guidance page facts need review before prod |
| Admin mobile lookup | `GET /admin/donors?mobile=` puts the number in the query string, so it can appear in API access logs |

---

## 13. Final deployment review

### 13.1 Infrastructure summary

| Service | Configuration (from `template.yaml` and the parameter files) |
|---|---|
| CloudFront | 1 distribution, default `*.cloudfront.net` certificate, `PriceClass_200`, HTTP/2 and HTTP/3, redirect to HTTPS, AWS managed "CachingOptimized" policy, security headers (HSTS 1 year, CSP limited to the site and the API, `nosniff`, `X-Frame-Options: DENY`, referrer and permissions policies) |
| S3 | 1 private bucket, public access blocked, bucket-owner-enforced ownership, SSE-KMS with a bucket key, versioning, old versions expire after 30 days |
| API Gateway | 1 REST API, 35 routes (CORS methods GET, POST, PUT, DELETE), 1 Lambda TOKEN authorizer (no result cache), method throttling per section 5, execution logging and data tracing off, access logs on |
| WAF | 1 regional web ACL on the API stage, per-IP rate rules (`WafAuthRateLimit`, `WafGlobalRateLimit`). WAF on CloudFront is not possible inside `ap-south-1` (OD-19) |
| Lambda | 8 functions, Python 3.13, arm64, 256 MB, 10 s timeout, one IAM role per function with access only to its tables and secrets |
| DynamoDB | 8 tables, on-demand capacity, KMS encryption, point-in-time recovery (35 days), deletion protection in prod |
| KMS | 3 customer managed keys (data, secrets, web), retained on stack deletion |
| Secrets Manager | 4 secrets per environment (section 1) |
| CloudWatch | Log groups with `LogRetentionDays`, 20 alarms without actions (OD-18) |

**Cost:** no estimate is given here, because no pricing was checked. Some
items have a fixed monthly charge whatever the traffic: KMS keys, secrets,
the WAF web ACL and its rules, and CloudWatch alarms. Everything else is
charged by use. Estimate both with the AWS Pricing Calculator for
`ap-south-1` before the prod deployment.

### 13.2 Integrations

| Integration | State |
|---|---|
| WhatsApp, SMS or email | None. Change 001 removed OTP; nothing is sent to users |
| Notifications | None. Alarms are console-only (OD-18) |
| Custom domain and certificate | None. Default CloudFront domain (OD-14, OD-20) |

### 13.3 Open items that affect production

| Item | Effect on prod | Blocks prod launch? |
|---|---|---|
| AD-013 Legal and privacy | Public search shows donor contacts; privacy notice and consent text, retention periods, access-request process, IP logging; log retention 90 days is a placeholder | **Yes** |
| AD-003 Kerala geography | Districts and taluks can be loaded (section 8.3); **local bodies are missing for most taluks**, so donors there can only be matched at taluk level (Change 004) | **Yes** |
| OD-16 Static content | How it works, Donor guidance, Privacy and Contact pages show "Draft content" | **Yes** (Privacy page is part of AD-013) |
| Medical content review | Facts on the home and guidance pages are unreviewed | **Yes** |
| Admin password for prod | Must be long and unique, set with `set_admin_password.py` | **Yes** |
| AD-008 Questionnaire | Questions, mandatory fields and retention not defined; version 1 has no questions | Decision needed |
| AD-006 Donation trust | Self-reported donations hide the donor at once (A-07) | Decision needed |
| AD-007 Cooldown | Three calendar months implemented; confirm the policy | Confirm |
| AD-001, AD-002, OD-09, OD-10, OD-11 Coordinates and radius search | Radius search is off (`radius_search_enabled = false`, OD-25); area search only | No (works without) |
| AD-009 Centre authorisation evidence | Admins record free-text evidence | Decision needed |
| OD-05 Mobile number change | Not supported; needs admin help | Confirm |
| OD-07 Blood group matching | Exact match, standard 8 groups | Confirm |
| OD-12 Deletion process | Deactivation only; deactivated accounts cannot sign in again | Decision needed |
| OD-13 Donation date bounds | No earliest date | Decision needed |
| OD-15 Admin reports | Not built | No |
| OD-17 Operational targets | Load, availability, support window and RPO/RTO not set; PITR is on | Decision needed |
| WAF and lockout thresholds | `WafAuthRateLimit` 100 per 5 minutes, PIN and admin lockouts (section 5) are proposals | Confirm |
| Admin mobile lookup | The number appears in the query string, so it can reach API access logs | Accept or change |
| Test coverage | Centre (16.6) and most admin (16.7) functional tests and the integration test (16.8) were skipped | Run section 10 on dev |

### 13.4 Pre-deployment checklist

**Every deployment**

- [ ] Section 4 checks pass (functional tests, API contract, `sam validate --lint` for both environments).
- [ ] `aws sts get-caller-identity --region ap-south-1` shows the intended account.
- [ ] The change set has been reviewed. No DynamoDB table or KMS key is replaced.
- [ ] The git commit being deployed is tagged or recorded.

**First deployment of an environment**

- [ ] Deployer permissions are in place (section 3.1).
- [ ] Operator permissions are ready for the admin password and seeding (section 3.2).
- [ ] Python 3.13 is available for `sam build`.
- [ ] After the first deploy, `AllowedOrigin` is set and the stack redeployed (section 6.3).
- [ ] The admin password is set (section 8.2); dev is seeded (section 8.1).
- [ ] The frontend is built, uploaded and invalidated (section 9).
- [ ] All 16 checks in section 10 pass.

**Before any prod deployment**

- [ ] Dev has run without problems and section 10 passes on dev.
- [ ] Every item marked **Yes** in section 13.3 is resolved.
- [ ] Prod districts, taluks and centres are loaded (section 8.3) and the centre list is reviewed; local bodies are loaded from an approved list (AD-003).
- [ ] The privacy notice version is approved and passed to `build_frontend.py`.
- [ ] `LogRetentionDays` for prod is confirmed (AD-013).
- [ ] Someone is named to watch the CloudWatch alarms (no notifications, OD-18).
- [ ] Costs are estimated (section 13.1).

---

## 14. Deployment script

`scripts/deploy.ps1` runs sections 4, 6, 8, 9 and 10 in order, and asks
before every step that changes AWS. Steps: `checks`, `build`, `deploy`,
`origin`, `adminpw`, `seed`, `reference`, `frontend`, `verify`. `adminpw` runs
only with `-SetAdminPassword`, `seed` only with `-Seed` (dev only) and
`reference` only with `-LoadReference` (or when named in `-Steps`). See the
header of the script for all options.

```powershell
$env:AWS_PROFILE = "training"

# Change 001 on dev: everything, including the admin password and the seed:
powershell -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 -Env dev -SetAdminPassword -Seed

# Later releases: code and frontend only
powershell -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 -Env dev -Steps checks,build,deploy,frontend,verify

# Change 002: deploy the code, load all districts, taluks and the KSACS centres, update the site
powershell -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 -Env dev -Steps checks,build,deploy,reference,frontend,verify

# Change only the admin password:
powershell -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 -Env dev -Steps adminpw

# Print the plan only (no AWS calls, nothing changed):
powershell -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 -Env dev -SetAdminPassword -Seed -DryRun
```

For prod, `-Yes` and `-Seed` are refused, the script asks you to type
`prod`, and `-PrivacyNoticeVersion` must be the approved version.
