# Change 002 (part A) — All Kerala districts and taluks, and the KSACS blood centres

**Status:** PROPOSED in task D.1, waiting for the project owner's approval. The code changes are tasks D.2–D.6 in `tasks.md`.
**Requested by:** project owner ("upload all blood centers"; "include all districts in kerala including taluk and local body").
**Applies to:** reference data, centre data model, centre directory, admin centre form, scripts. `dev` first; the same scripts may later run in `prod` (owner approved).

Part B (local bodies for the 11 districts that have none) waits for an authoritative local-body list. Change 003 was done while this change was on hold.

## 1. Decisions (from the project owner)

| # | Decision |
|---|---|
| D1 | Load all 14 districts and all 78 taluks of Kerala. |
| D2 | Import the 181 centres from the KSACS list and show them at once (verified), with the note "Source: KSACS 2020; details may be out of date". |
| D3 | "Nearest" means by area, following what the user searched: local body, then taluk, then district. No GPS or map coordinates. |
| D4 | Keep **local bodies** as the third level (option "b"); do not replace them with revenue villages. Donors in districts without local bodies wait for part B. |
| D5 | The scripts may run in `prod` too, after a confirmation. |
| D6 | Centres are shown on the Blood centres page. Showing them on the donor search page is not part of this change (assumed; the owner did not answer). |

## 2. Sources

| Data | Source file | Notes |
|---|---|---|
| Districts and taluks | `C:\Users\santh\Downloads\kerala_villages.csv` (provided by the owner) | 14 districts and 78 taluks ("Mandal") with LGD codes, 1,666 revenue villages with PIN codes. Matches the Revenue Department count of 78 taluks. It has **no local-body column**. |
| Blood centres | `C:\Users\santh\Downloads\List-of-Blood-Centers-in-Kerala.pdf` (KSACS, 2020) | 181 rows: name, postal address with PIN, district, Govt/Pvt/Co-operative/Defence, category (BB or BCSU), NACO supported. **No phone numbers, no local bodies.** |

The repository keeps only the derived JSON files (section 4.5), not the downloads. Village names are used only to map PIN codes to taluks; they are not loaded as reference data.

## 3. Risks accepted with this change

- **Out-of-date centres.** The list is from 2020. Some centres may have closed, moved or changed status. Every centre shows the source note, and administrators can correct or revoke any centre.
- **No phone numbers.** Centres show "Phone not listed" until an administrator adds one.
- **Taluk matching.** Each centre's taluk is worked out from its PIN code and address (section 4.4). Centres that cannot be matched with confidence are listed for the owner to review before import.
- **Donors in 11 districts cannot register yet.** Their districts have taluks but no local bodies until part B. The registration form says so.
- **Verified without individual checks.** The owner accepts the KSACS list as the evidence for all 181 centres (AD-009).

## 4. Design

### 4.1 Reference data

- **IDs stay stable.** The current sample IDs are kept: districts `tvm`, `ekm`, `kkd`; taluks `tvm-tvm`, `tvm-nta`, `ekm-kny`, `ekm-koc`, `ekm-alv`, `kkd-kkd`. Existing donors and local bodies keep working.
- **New district IDs** (three letters, south to north, `sort` 1–14): `tvm` Thiruvananthapuram, `klm` Kollam, `pta` Pathanamthitta, `alp` Alappuzha, `ktm` Kottayam, `idk` Idukki, `ekm` Ernakulam, `tsr` Thrissur, `pkd` Palakkad, `mlp` Malappuram, `kkd` Kozhikode, `wyd` Wayanad, `knr` Kannur, `ksd` Kasaragod.
- **New taluk IDs:** `<district>-<short name>`, for example `idk-tdp` (Thodupuzha). Each item also stores `lgd_code`.
- **Names:** the CSV spells some taluks differently from common use (for example "Tribal Taluk Office Attappadi"). The loader uses a short list of display names (for example "Attappady") and keeps the CSV name in `lgd_name`.
- **PIN mappings:** one `pin_mapping` item per PIN code and district found in the CSV (about 1,020 PIN codes). These drive the existing PIN-to-district check in registration and centre forms.
- The loader **adds missing items and leaves existing ones unchanged**, so admin edits are never overwritten. A second run changes nothing.

### 4.2 Centre data model

| Field | Change |
|---|---|
| `local_body_id` | **Optional.** When missing, the index key uses the placeholder `_` (`<district>#<taluk>#_#<centre_id>`). |
| `phone` | **Optional.** |
| `source` (new) | `{"name": "KSACS", "edition": "2020", "note": "Source: KSACS 2020; details may be out of date."}`. Shown on the public page. Admin-created centres have no `source`. |
| `ownership` (new, optional) | `government`, `private`, `co_operative` or `defence` |
| `category` (new, optional) | `BB` (blood bank) or `BCSU` (blood centre with component separation). The PDF's "Upcoming / Upgrading as BCSU" rows are stored as `BB` with `category_note`. |
| `naco_supported` (new, optional) | true or false |

The admin centre form gets the same optional fields. Validation keeps the area hierarchy checks (taluk in district; local body, if given, in that taluk) and the PIN-to-district check.

### 4.3 Public directory (`GET /centres`) — widening search

The user chooses a district, and optionally a taluk and a local body.

1. Show the verified centres in the chosen area.
2. If there are none and a local body was chosen, show the taluk's centres with the notice "No blood centres are listed for this local body. Showing centres in ⟨taluk⟩ taluk."
3. If there are still none and a taluk was chosen, show the district's centres with the notice "… Showing centres in ⟨district⟩ district."
4. If the district has none either, show the existing "No verified blood centres were found for this area."

The response adds `"widened_to": "taluk" | "district" | null`. Each result adds `ownership`, `category`, `naco_supported` and `source_note`. Radius search is unchanged (it stays off by setting, OD-25).

### 4.4 Matching a centre to its taluk

For each PDF row, in this order:

1. **PIN code.** Take the PIN from the address. If the CSV villages with that PIN, within the centre's district, all belong to one taluk, use it.
2. **Place name.** Otherwise look for a taluk name, taluk headquarters or well-known town in the address (for example "Thodupuzha", "Irinjalakuda" → Mukundapuram, "Kanhangad" → Hosdurg).
3. **Review.** Otherwise the centre goes on a review list with the candidate taluks. The owner decides, and the decision is written into the data file.

The district always comes from the PDF. The PDF's "Trivandrum" and "Kasargod" are mapped to `tvm` and `ksd`.

### 4.5 Files and scripts

| File | Purpose |
|---|---|
| `scripts/seed/kerala_districts_taluks.json` | 14 districts, 78 taluks, PIN mappings (generated once from the CSV; the generator is not shipped) |
| `scripts/seed/ksacs_centres_2020.json` | 181 centres with district, taluk, PIN, ownership, category, NACO flag, and how the taluk was matched |
| `scripts/load_reference.py` | Loads the districts, taluks and PIN mappings. `--env dev|prod`, `--dry-run`; prod asks you to type `prod` |
| `scripts/import_centres.py` | Loads the centres with IDs `ksacs-2020-001` … `ksacs-2020-181` (so a second run adds nothing). Same options. Each new centre writes one `CENTRE_CREATED` audit event (actor `system:import`) |
| `scripts/deploy.ps1` | New optional step `reference` (switch `-LoadReference`): both scripts, dry run first |

### 4.6 Frontend

- **Blood centres page:** district → taluk → local body filters (taluk and local body optional), the widening notice, and for each centre: name, address, "Phone not listed" or a callable number, ownership and type labels, "NACO supported" where true, and the source note.
- **Registration and Edit my details:** when the chosen taluk has no local bodies, the local body list says "Local bodies for this area are not added yet. You can register once they are added." and the form cannot be submitted.
- **Admin centre form:** local body and phone are optional; the new fields can be edited.

### 4.7 Not changed

Donor search, donor registration rules (local body still required), radius search, the centre management routes and statuses, and the alarms. No new AWS resources. The only template change is the two admin centre request models (optional phone and local body, new fields), done in D.4.

## 5. Testing

- The loader adds all districts and taluks once and leaves edited items unchanged on a second run.
- The importer adds 181 verified centres once, with audit events, and adds nothing on a second run.
- `GET /centres`: area filter; widening from local body to taluk to district, with the right notice and `widened_to`; centres without local body, phone or source are handled.
- Admin create and update with and without local body and phone; the hierarchy and PIN checks still apply.
- Registration in a district without local bodies is refused with a clear message.
- The data files: 14 districts, 78 taluks, 181 centres, every centre's district and taluk exist, no duplicate IDs.

## 6. Tasks

D.1 spec (this document) · D.2 reference data and loader · D.3 centre data file (owner reviews unmatched centres) · D.4 backend · D.5 frontend · D.6 tests, importer, `deploy.ps1`, docs and the owner's dev load.
