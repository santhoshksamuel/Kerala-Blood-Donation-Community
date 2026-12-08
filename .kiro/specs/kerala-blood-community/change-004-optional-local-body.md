# Change 004 — Local body (and town) optional for donors

**Status:** APPROVED by the project owner (task F.1). Code, tests and docs done (F.2–F.5); waiting for the dev redeploy and the owner's check. The task list is in `tasks.md`.
**Requested by:** project owner ("make local body and town optional now; will update once we get the exact file").
**Applies to:** donor registration, "Edit my details", willingness areas, donor search results, admin donor record, frontend forms, API request models. `dev` first.

This is a stop-gap for Change 002 part B. The district and taluk lists are complete, but local bodies are loaded for only 3 districts, so donors in the other 11 districts could not register. Making the local body optional lets them register now; the local body is added later, when the owner provides the exact list.

## 1. Decisions (from the project owner)

| # | Decision |
|---|---|
| D1 | A donor's local body is optional, for the home area and for every willingness area. District and taluk stay required. |
| D2 | The town is optional (it already is). A town belongs to a local body, so a town can be chosen only together with a local body. |
| D3 | Existing donors are not changed. |
| D4 | When the exact local-body list arrives it is loaded by a script (Change 002 part B). Donors without a local body keep "no local body" until they, or an administrator, choose one. Nobody is assigned automatically. |

## 2. Risks accepted

- **Less precise matching.** A donor without a local body can only match at taluk level or wider. A seeker who searches a specific local body sees these donors, but ranked below donors who chose that local body (the same position as any other donor in the taluk).
- **Mixed data.** Until local bodies are loaded and donors update their area, some donors have one and some do not.
- **Nothing is checked against a list that does not exist yet.** A donor who leaves the local body empty cannot choose a wrong one, but also cannot be matched to it later without an edit.

## 3. Requirement changes

| Requirement | Change |
|---|---|
| Req 2.4 (district, taluk, local body required) | **Changed:** local body optional. If given, it must belong to the chosen taluk. |
| Req 4.2 (donor updates area, same validation as registration) | **Follows 2.4.** An empty local body clears it. |
| Req 6.1, 6.3 (willingness location = district, taluk, local body) | **Changed:** local body optional; a town needs a local body. |
| Req 8.6 (ordering by most specific match) | **Unchanged.** Donors without a local body match at taluk level. |
| Req 17.2 (administrator corrects donor records) | **Follows 2.4.** An administrator may set or clear the local body. |

## 4. Design

### 4.1 Stored data

- Donor profile: `local_body_id` is absent when not chosen. Existing donors keep theirs.
- Willingness location: the location key and the search index key use the placeholder `_` where the local body would be, the same placeholder as centres (Change 002):
  - `location_key` = `WILL#<district>#<taluk>#_#<town or "-">`
  - `area_sort` = `<taluk>#_#-#<donor_id>`
  - The item has no `local_body_id` attribute.
- Reference IDs start with a letter or digit, so `_` cannot clash with a real local body.
- Two areas that differ only in having or not having a local body are different areas.

### 4.2 API

- `POST /donors`, `PUT /donors/me`, `PUT /donors/me/willingness-locations`, `PUT /admin/donors/{id}`:
  - `local_body_id` may be missing or `null`. On an update, `null` clears it.
  - If given, it must exist, be active and belong to the taluk (as now).
  - A willingness `town_id` without a `local_body_id` is refused: "Choose a local body before choosing a town."
- Request models in `template.yaml` stop requiring `local_body_id` and allow `null` (type `[string, "null"]`; no `enum` lists, which would need a bare `null`).
- Responses: `local_body` is `null` for a donor without one; willingness locations show `local_body_id: null`.

### 4.3 Search

- `search_service.area_tier`: a location without a local body returns `taluk` when the seeker chose the same taluk, `district` otherwise (no code change needed beyond treating a missing local body as "no match").
- `location_from_index`: the placeholder `_` becomes `None`.
- The matched-area label for a donor without a local body is built from what exists: "<taluk>, <district>".

### 4.4 Frontend

- Register and "Edit my details": local body labelled "(optional)", no required mark, no client check. The "none listed yet" hint says: "No local bodies are listed for this taluk yet. You can leave this empty and add it later."
- Willingness areas: "Add area" needs only district and taluk; message "Choose a district and taluk first."
- Admin donor page (Correct details): local body optional.
- Search page: unchanged (local body already optional).

### 4.5 Not changed

Donor search rules and ranking, consent, PIN rules, audit events (area changes already record changed field names), centres, reference loaders.

## 5. Testing

- Registration with and without a local body; a given local body of another taluk is refused; existing donors still register as before.
- A donor without a local body appears in a search of their taluk and district, ranked below a donor with a matching local body, and the result shows the label "<taluk>, <district>".
- Willingness areas: with and without a local body; a town without a local body is refused; the two keys are different; replacing areas works.
- "Edit my details": set, change and clear the local body; marks verified coordinates unverified as before.
- Admin view and correction with and without a local body.
- Idukki/Thodupuzha registration (a taluk with no local bodies) now succeeds.
- The template has no bare `null` (existing test).

## 6. Tasks

F.1 spec (this document) · F.2 backend and request models · F.3 frontend · F.4 tests · F.5 docs and the owner's dev redeploy.
