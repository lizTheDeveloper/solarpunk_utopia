# Community Fridge: Design

A fridge is one kind of **sharing spot**. Tables, routes and code keep the name `fridges` (`/api/fridges`, `/fridges`); the interface says "Sharing spots" for the list and uses the kind's word on a spot's page ("Fridge", "Pantry", "Free table").

Lives in the main app (`app/`, port 8000), which has the auth wall, CSRF and sessions. It does not use ValueFlows listings: fridge items have no author and no exchange, and the VF node write routes are not yet authenticated.

## Data (one new migration in app/database/migrations, next free number)

`fridges`
- id, name (≤80), place (≤200, free text such as "outside the laundromat on 4th"), hours (≤120, optional)
- kind: `fridge` | `pantry` (shelf or box, no cold) | `table` (pop-up free table, swap or potluck). Default `fridge`.
- starts_at, ends_at (optional, for pop-ups). On create, ends_at must be after starts_at and not in the past (422).
- accepts (JSON list of strings), refuses (JSON list of strings), with defaults below for fridges and pantries; tables start with empty rules
- status: `open` | `paused` | `closed`; created_at. On read, a spot past its ends_at reports status `ended` (derived, never stored).

`fridge_keepers`: fridge_id, user_id, added_at. The creator is the first keeper. Keepers can add other keepers.

`fridge_items`
- id, fridge_id, what (≤80, required), amount (≤40, optional, such as "6", "a bag", "2 loaves")
- category: `produce` | `bread` | `dairy` | `prepared` | `packaged` | `other` (food), or `goods` (things, clothes, books, tools). `goods` are refused on kind `fridge` (422; cold storage is for food) and allowed on pantries and tables.
- tags: JSON list from a fixed set (`vegetarian`, `vegan`, `halal`, `kosher`, `gluten_free`, `contains_nuts`, `contains_dairy`)
- good_until (date; null for `goods`, which never expire), status: `in` | `gone` | `cleared`, added_at, gone_at
- **No author column. No taker column. Ever.**

`fridge_wants`: id, fridge_id, what (≤80), added_at, done_at

`fridge_checks`
- id, fridge_id, kind: `clean` | `temp` | `cleared_old` | `problem`
- temp_c (REAL, required for `temp`, range -30..30), note (≤200). `temp` checks are only for kind `fridge` (422 otherwise).
- by_user_id (nullable; null when "log without my name"), at

## Freshness rules

Default good-until by food category, counted from when the item is added (`goods` have none):

| Category | Default | Maximum |
|---|---|---|
| produce | 4 days | 14 days |
| bread | 3 days | 7 days |
| dairy | 3 days | 21 days |
| prepared | 2 days | 3 days |
| packaged | 14 days | 365 days |
| other | 2 days | 14 days |

- A good_until date the donor gives is clamped to the maximum and must not be in the past (422 otherwise).
- On read, an `in` item past good_until is not listed in "what's in now". It appears in `needs_clearing` for keepers and counts toward the "check and clear" banner. Nothing is deleted automatically; a keeper (or any signed-in person) clears it.
- Temperature (fridges only; `temp_warning` is always false for other kinds): a `temp` check above 5°C sets `temp_warning: true` until a later temp check is 5°C or below. Shown as a banner, "Temperature was 8°C at 9:10. Check before taking prepared food."
- Stale: `stale: true` when the newest item change or check is older than 24h. Banner: "Nobody has updated this fridge since <time>. What you see may be out of date."

## Default house rules (fridges and pantries; keepers edit them)

- Accepts: fresh fruit and vegetables, bread and baked goods, sealed packaged food, labeled and dated home-cooked meals, drinks (no alcohol).
- Refuses: raw meat or fish, alcohol, opened or half-eaten food, anything past its date, home-canned food.

## API (prefix /api/fridges)

Public (no account; added to the auth-wall PUBLIC allowlist with the reason "a fridge is on the street; reading it creates no record about anyone"):
- `GET /api/fridges`: list, each with id, name, kind, place, hours, starts_at, ends_at, status, `in_count`, `last_update`, `stale`, `temp_warning`. Ended pop-ups are left out unless `?include_ended=1`.
- `GET /api/fridges/{id}`: the fridge plus `items` (in, not expired, newest first), `wants` (open), `care` (`last_clean`, `last_temp` with value and time, `last_cleared_old`), `stale`, `temp_warning`, `needs_clearing_count`, `rules`. The public view has **no user ids or names anywhere**.

Signed-in (`require_auth`):
- `POST /api/fridges`: create; only name, kind and place are required; the caller becomes keeper.
- `POST /api/fridges/{id}/items`: add one or more items (`{"items":[...]}`, up to 20 per call). Rejected with 409 when the spot is not `open` or has ended. Per-user rate limit, in memory, of 60 items per hour (429). The limiter key is never written to the DB.
- `POST /api/fridges/{id}/items/{item_id}/gone`: mark taken. Idempotent. Nothing about the caller is recorded.
- `POST /api/fridges/{id}/items/{item_id}/clear`: mark cleared. Anyone signed in may clear an item past its good_until (it stays good through the whole good_until day, UTC). Clearing anything still good, including goods (which never expire), is keeper-only (403).
- `GET /api/fridges/{id}/clearing`: items past good_until that are still `in`.
- `POST /api/fridges/{id}/checks`: log care; `anonymous: true` stores by_user_id NULL.
- `GET /api/fridges/{id}/checks`: recent checks for signed-in members, with first names (or "someone").
- `GET /api/fridges/{id}/keeper`: `{"is_keeper": bool}` for the caller, so the page knows whether to show keeper tools (the public view names no one, so it cannot say).

Keeper only (403 otherwise):
- `PATCH /api/fridges/{id}`: name, place, hours, starts_at, ends_at, accepts, refuses, status. Kind is fixed at creation (changing a warm fridge into a pantry would hide its temperature warning); unknown fields return 422.
- `POST /api/fridges/{id}/wants`, `POST /api/fridges/{id}/wants/{want_id}/done`.
- `POST /api/fridges/{id}/keepers` with `{"user_id"}`.

## Text input

All text fields share one set of rules: required text (what, name, place, want) is trimmed and may not be blank (422); optional text (hours, amount, note) is trimmed and blank becomes null, on create and on PATCH alike; text holding a lone UTF-16 surrogate is refused with 422.

A keeper may PATCH ends_at to a time already past (that is how a pop-up ends early), but ends_at must still come after starts_at. A pop-up accepts items before its starts_at, so people can set a table up early.

## Screens (frontend, phone-first)

- `/fridges` ("Sharing spots"): a "Start a sharing spot" form on one short screen (name, kind, place; optional hours and end time), and cards showing kind, name, place, "14 things in · updated 20 min ago", plus chips for Stale, Check temp, Paused and Ended. Add `/fridges` and `/fridges/:id` as routes reachable **without login** (outside ProtectedRoute); actions prompt sign-in.
- `/fridges/:id`:
  - Header: the kind's word, name, place, hours (and start/end for pop-ups), care strip ("Cleaned yesterday · 3°C this morning").
  - Banners: stale, temperature (fridges), paused, ended.
  - "Wanted" chips when present.
  - "What's in now", grouped by category, each row showing what, amount, tags and "good until Thu". Signed in, each row has a **Taken** button (one tap, undo toast).
  - Primary button: **I dropped off food**.
- Drop-off sheet:
  - A list of rows with what, amount and category chips (no "Things" chip on a fridge).
  - Good-until is pre-filled from the category and editable within the maximum. `goods` rows have no good-until.
  - Tags are toggles.
  - "Add another" adds a row.
  - The fridge rules are shown above the submit button, with "Thanks, this goes a long way."
- Keeper tools, on the same page and visible only to keepers:
  - Edit rules and hours, and pause.
  - Manage wants.
  - The "Check and clear" list, with a Clear button per item. Signed-in non-keepers see the same list (only items past their date) so anyone can clear old food.
  - Log a check: clean, temp (number pad, fridges only), cleared old or problem, with an optional note and "don't show my name".
- Plain language throughout. No "listings", "resources" or "agents".
- Nav: add "Fridges" to the everyday nav.

## Acceptance

Backend (`tests/test_fridge.py`, written first and failing on base):
1. Public GET of a fridge and its items works with no session and contains no user id or name anywhere in the JSON.
2. Adding items with no session returns 401. Signed in, it returns 201, and the stored row has no author column (assert against the table schema).
3. `gone` records nothing about the caller: after the call, no column in any fridge table contains the caller's user id.
4. Prepared food with good_until 10 days out is clamped to 3 days. A date in the past is rejected with 422.
5. An item past good_until is absent from `items`, present in `/clearing`, and counted in `needs_clearing_count`.
6. A temp check of 8°C sets temp_warning; a later 4°C check clears it. A temp check without temp_c returns 422.
7. stale flips true when the newest activity is older than 24h.
8. A non-keeper PATCH returns 403, and a keeper PATCH returns 200. Adding items to a paused fridge returns 409.
9. The rate limit returns 429 after 60 items in an hour.
10. An anonymous check stores NULL by_user_id, and signed-in `GET /checks` shows "someone".
11. The auth-wall test still passes with only the two GET routes added to PUBLIC.
12. A pop-up past its ends_at reads as `ended`, is hidden from the default list (shown with `include_ended=1`), and adding items returns 409. Tables start with empty rules.
13. ends_at in the past, or not after starts_at, returns 422 on create. Name, kind and place alone are enough to create; pantries get the default rules.
14. A `goods` item has null good_until, never leaves "what's in now" for age, and never appears in `/clearing`.
15. A temp check on a non-fridge returns 422, and temp_warning stays false there. Kind defaults to `fridge`.

Frontend (vitest): the fridge page renders items grouped by category with good-until, the stale and temp banners, drop-off form defaults (picking "prepared" sets good-until to +2 days and won't allow beyond +3), the Taken button hidden when signed out, the kind's word on the spot page, and a goods row in the drop-off sheet having no good-until.
