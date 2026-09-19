# VOYA — Adaptive + Autonomous Trip Manager

A Python/Streamlit prototype for **minimum-disruption replanning**: detect an issue,
generate local alternatives, reject unsafe changes, score the remaining options,
then apply action-level autonomy rules. Keeping the plan is an explicit outcome.

## Preserved starting point

The supplied folder had no Git metadata and its `ai_planner.py` was a placeholder.
The original source is preserved on branch `stable_backup`, commit `0a39608`.
Implementation is on `astra_rebuild`. `places.py`, `weather.py`, and `routing.py`
retain their original implementations. No credentials or archives are committed.

To inspect the original without changing the working tree:

```powershell
git show stable_backup:app.py
git diff stable_backup..astra_rebuild
```

## Setup and run

Python 3.12 was used for validation. From this project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the local URL shown by Streamlit, normally http://localhost:8501.
No OpenAI key is required for **Load offline demo** or the deterministic planner.
Real destination discovery and weather require network access. Walking routes
are fetched only when **Load real walking routes** is enabled. Maps are optional.

For OpenAI, create `.env` from `.env.example` **only if `.env` does not already exist**:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` locally:

```dotenv
OPENAI_API_KEY=your_openai_api_key_here
OPENAI_MODEL=gpt-5.6
```

The model value above is the requested project default. Set it to a Responses API
model your account can access if that exact identifier is unavailable. Nothing
silently substitutes another model. Missing credentials, unsupported models,
network failures, refusals, incomplete output and malformed JSON fall back to
deterministic planning/candidates. Existing environment variables take precedence
over `.env`. Never put a real key in source, screenshots, feedback or Git.

Enable **Use OpenAI for planning and options** to send trip context when you
explicitly build or evaluate. Ordinary widget reruns do not trigger model calls.
Only local itinerary patches are executable; no booking/payment tools exist.

The integration uses `OpenAI()` and `client.responses.create(...)` with
`text.format` JSON schemas and `store=False`, following the
[official Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs).
JSON schema compliance does not prove factual truth: all IDs, references and
constraints are validated locally. Model reasoning remains labelled as unverified
proposal text and cannot become a `LiveFact` or supply its own score.

## Try the decision loop

1. Click **Load offline demo**. Its venues, reservation flags and coordinates are
   synthetic fixtures; they are not live place results.
2. Select the optional garden and **Simulate heavy rain**. A single indoor
   replacement wins over changing the trip. It requires approval because opening
   hours, prices and availability are unknown.
3. Approve, inspect the updated itinerary/map, then **Undo last change**.
4. Select the booked, paid must-do landmark and simulate rain: the system protects
   it. Simulating closure instead blocks changes and requests manual intervention.
5. Simulate a **20 minute delay** for the optional garden to exercise `AUTO`, or
   a **45 minute delay** to exercise `ASK`. A small weather change yields `NO_CHANGE`.
6. Reject an option or rate it and inspect the session learning evidence.

Simulation observations are isolated from the live weather snapshot. The UI labels
them explicitly. Approved/AUTO simulations change only the current session itinerary.
To plan with real data, enter a destination, find places, choose must-dos/avoids,
then build. Sparse API results can produce partially filled days; the app does not
invent additional places to fill them.

## Architecture and files

```text
app.py                    Streamlit setup, itinerary, maps, controls and explanations
trip_models.py            Dataclasses/enums for taste, intent, activities, state,
                          dependencies, live facts, events and candidates
planning.py               Normalization, initial planner, AI-assignment validation,
                          distance/time helpers and explicit demo fixtures
ai_planner.py             Responses API client, JSON schemas, parsing and fallback
event_detector.py         Freshness-aware rain, closure, delay and free-time detection
candidate_generator.py    Local alternatives plus optional OpenAI proposals
constraints.py            Hard constraints, dependency validation and pure patches
decision_engine.py        Configurable deterministic scoring and NO_CHANGE threshold
autonomy_engine.py        AUTO / ASK / INFORM / BLOCK action-level policies
trip_manager.py           Snapshot evaluation, approval, stale checks, apply and undo
learning.py               Conservative append-only feedback evidence
places.py                 Existing Nominatim + Overpass adapters
weather.py                Existing Open-Meteo adapter
routing.py                Existing walking-route adapter and formatting
requirements.txt          Runtime dependencies; unittest is in Python's standard library
.env.example              Placeholder configuration only
.gitignore                Secrets, environments, archives and local data exclusions
tests/
  test_decisions.py        Domain, constraints, scoring, apply, undo and learning
  test_ai_boundary.py      Mocked Responses API contract and untrusted output
  test_data_sources.py    Mocked existing adapter contracts and provenance
  test_app.py             Streamlit integration tests (no real service requests)
test_ai.py                Original manual API smoke script, now guarded by main()
test_ai_planner.py        Original manual context script, now guarded by main()
test_places.py            Original interactive place check, now guarded by main()
test_weather.py           Original manual forecast check, now guarded by main()
```

```text
Taste + Trip Intent → initial TripState
TripState + LiveFacts → Event Detector → DecisionContext snapshot
    → Local + optional OpenAI candidates → Hard constraints → Deterministic score
    → Autonomy policy → approved/AUTO local patch → same TripState → feedback
```

`TripState.itinerary` is the single source for the displayed plan and map. Initial AI
planning assigns supplied place IDs to application-created slots; it does not
create a parallel AI itinerary. Local replanning patches one activity or swaps two.
Every application increments the state revision. Application also compares the full
trip snapshot and rechecks fact freshness; edits, expired observations, duplicate
application and stale approvals are rejected. Undo refuses to overwrite newer edits.

Taste is separate from this trip's intent. Explicit interests override usual
categories; empty trip interests inherit taste. Trip setup uses usual budget/pace
as editable defaults. Other taste/intent fields are available to reasoning but do
not imply verified crowding, food, pricing or suitability data.

Activities carry priorities, importance, reasons, beneficiaries, schedule bounds,
reservation flags, mutability, state and AFTER/BEFORE/SAME_DAY/SAME_AREA dependencies.
Dependencies are enforced in code; there is no graph editor yet. SAME_AREA uses a
2 km straight-line threshold. Must-dos, booked/paid activities, and reservation
references cannot be replaced. Locked/non-planned activities cannot be replanned.
Fixed timing, cross-day restrictions, overlaps and elapsed-time checks are enforced.

## Scoring and autonomy

`ScoreWeights` in `decision_engine.py` configures all dimensions. Event residual
risk carries weight 100; disruption carries weight 18 per changed activity plus
additional charges for replacement, time shifts and day movement. Scores also
include preferences, trip intent, importance preservation, geographic efficiency,
confidence, unknown cost, travel and risk. A change must beat feasible KEEP by at
least 5 points. Negative scores are expected; compare scores within one event.

The model cannot assign these scores. Geographic efficiency uses straight-line
distance, **not live travel time**. Unknown admission cost incurs an uncertainty
penalty, not an invented price. Missing future weather never implies improvement.
Forecast confidence is an application-set evidence weight, not provider calibration.
Hard constraints are checked before scoring. A closure with no safe replacement
returns `BLOCK` and retains state pending human resolution, rather than pretending
that the closed activity is feasible or silently dropping it.

| Decision | Current policy |
| --- | --- |
| AUTO | Valid, reversible timing shift ≤30 minutes on an unprotected flexible activity, adequate confidence, no proposal assumptions |
| ASK | Replacements, swaps, day moves, bigger timing shifts, protected activities or uncertainty |
| INFORM | Keep the current plan |
| BLOCK | No validated feasible option; unsupported/removal/payment/cancellation actions |

Standalone route adjustment is reserved in the action enum but not executable yet.
Routes are recalculated for the stored itinerary on request. No external irreversible
actions, spending or reservation modifications are implemented.

## Real data, simulations and limits

| Capability | Status |
| --- | --- |
| City coordinates and POIs | Real Nominatim/Overpass APIs |
| Daily weather | Real Open-Meteo; date matched; 30-minute cached facts; up to 16-day query horizon |
| Walking geometry, distance and time | Existing routing service; 1-hour cache; optional display |
| Candidate reasoning / initial assignments | Real Responses API integration when enabled; mocked in automated tests |
| Rain, closure, delay, free-time developer scenarios | Explicit simulated facts with source, timestamp, confidence and expiry |
| Opening hours, admission price, bookings, availability, traffic, crowds | Not connected; unknown or explicit user/demo input |
| Indoor/outdoor exposure | Category heuristic for real POIs, explicitly unverified |
| Initial times/durations | Draft planning choices, not provider facts |
| Preference learning | Session evidence only; no automatic profile rewriting |

The prototype does not run a background monitor. Live weather events are detected
from fresh loaded facts on UI reruns and evaluated when requested. It does not yet
detect reservation approach/congestion from real feeds or enforce real travel time
between slots. Session state is lost when the session/server resets; export is
available, but import/database persistence is not implemented. Free time is captured
in state and can be simulated as an event; it is not continuously measured.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q app.py ai_planner.py trip_models.py planning.py event_detector.py candidate_generator.py constraints.py decision_engine.py autonomy_engine.py trip_manager.py learning.py places.py weather.py routing.py tests
```

Automated tests mock network/model boundaries. They cover all eight requested
scenarios, hard constraints, expired/missing facts, malformed model output, stale
approvals, one-time application, undo, and the Streamlit user flow/map consistency.
Do not use the root manual smoke scripts as the unit suite: explicitly running
`test_ai.py` or `test_ai_planner.py` can make a billable API call with your configured key.
AppTest may emit Streamlit's harmless missing-ScriptRunContext warning in the test runner.

Validation for this rebuild: **48 tests passed**, including five Streamlit integration
tests. Syntax compilation and `pip check` passed. Live API credentials/provider
availability were not exercised; there were no paid model requests during testing.

## Next five technical steps

1. Connect trusted opening-hours/closure/availability data, including provider IDs,
   provenance and conflict handling; replace exposure heuristics where possible.
2. Use API routing legs and visit-duration evidence to validate travel buffers,
   reservations and low-walking constraints before accepting schedules.
3. Add hourly weather and bounded background event checks with deduplication,
   prioritization and a notification budget.
4. Add versioned local persistence/import and an auditable decision/feedback history,
   then conservative user-reviewed taste updates from repeated evidence.
5. Build a larger replay dataset to calibrate disruption weights and autonomy policies,
   including multi-event conflicts and explanations evaluated with users.
