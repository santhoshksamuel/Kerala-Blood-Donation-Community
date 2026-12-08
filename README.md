# Kerala Blood Donation Community Website — Phase 1

A responsive website that connects willing blood donors in Kerala with people searching for donors. Search is public and shows the contact numbers of donors who consented. Donors register and later edit their details with their mobile number and a 4–6 digit PIN; there is no OTP (Change 001). Donors are hidden from search for three calendar months after a recorded donation. The site also lists administrator-verified authorised blood collection centres.

## Specification

The spec-driven development documents are the source of truth for this project:

- Requirements: [.kiro/specs/kerala-blood-community/requirements.md](.kiro/specs/kerala-blood-community/requirements.md)
- Design: [.kiro/specs/kerala-blood-community/design.md](.kiro/specs/kerala-blood-community/design.md)
- Tasks: [.kiro/specs/kerala-blood-community/tasks.md](.kiro/specs/kerala-blood-community/tasks.md)

Business source: BRD-001 v1.0, *Kerala Blood Donation Community Website — Phase 1*.

## Technology

| Layer | Technology |
|---|---|
| Frontend | HTML5, CSS3, Vanilla JavaScript (no frameworks) |
| Hosting | Amazon S3 (private) + Amazon CloudFront (HTTPS) |
| API | Amazon API Gateway REST API + AWS WAF (regional) |
| Backend | Python AWS Lambda (no third-party runtime packages) |
| Database | Amazon DynamoDB |
| Security | IAM, KMS, Secrets Manager |
| Monitoring | Amazon CloudWatch |
| Infrastructure as code | AWS SAM / CloudFormation |

All AWS resources are deployed to `ap-south-1` (Asia Pacific, Mumbai) only.

## Repository layout

```
.kiro/specs/kerala-blood-community/   Requirements, design and task plan
frontend/                             Static website
  index.html                          Home page
  pages/                              Other pages (donor, search, centres, admin)
  css/                                Stylesheets
  js/                                 Browser scripts (js/pages/ holds per-page controllers)
  assets/                             Images and icons
backend/                              Lambda source (packaged as the Lambda code root)
  functions/                          Lambda handlers, one module per function
  services/                           Business logic per module
  repositories/                       DynamoDB access per table
  utils/                              Shared helpers
  requirements.txt                    Runtime dependencies (none)
infrastructure/                       AWS SAM template, parameters, IAM policy documents
scripts/                              Seed data, admin password, Kerala geography and centre loaders, frontend build, deploy.ps1
tests/functional/                     Functional tests (run without AWS)
tests/integration/                    Integration tests (need a deployed dev stack)
docs/                                 Deployment guide
```

### Python imports

`backend/` is the Lambda code root. Inside it, modules import each other as top-level packages, for example `from utils import validation` or `from services import donor_service`. To run code or tests locally, put `backend/` on `PYTHONPATH`:

```powershell
$env:PYTHONPATH = "backend"
python -c "import utils, services, repositories, functions"
```

## Administrator account

There is one administrator account (role `super_admin`) and no default password. After the stack is deployed, an operator with AWS credentials sets the username and password with `scripts/set_admin_password.py`. The script always uses `ap-south-1`.

```powershell
pip install boto3
python scripts/set_admin_password.py --env dev --username admin --dry-run   # plan only, no AWS calls
python scripts/set_admin_password.py --env dev --username admin             # asks for the password twice (hidden)
```

- The password is typed at a hidden prompt. It is never a command-line argument, never printed and never stored; only a PBKDF2 hash goes into the `kbdc/<env>/admin-credentials` secret.
- Running it again changes the password of the same account and ends existing admin sessions.
- The administrator signs in at `/pages/admin/login.html`.
- Required permissions: see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) section 3.2.

## Status

Implementation and functional tests are done (tasks 16.6–16.8 skipped). Dev runs Change 001 (no OTP). Change 003 (administrator permanently deletes a donor) is deployed to dev. Change 002 part A (all 14 districts and 78 taluks, the 181 KSACS blood centres, and centre search that widens by area) is deployed to dev and its data is loaded with `scripts/load_reference.py` and `scripts/import_centres.py`. Change 004 (a donor's local body and town are optional, so donors can register in every taluk) is ready but not yet deployed. Part B of Change 002 (loading local bodies) waits for a local-body list. Deployment instructions are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md); `scripts/deploy.ps1` runs them.
