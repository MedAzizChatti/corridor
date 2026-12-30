# Phase 5: S1, ask and get a map and a table

**Done when:** S1 works in the browser in English and French with a real model, the evals run, and the numbers are in the journal.

| Piece | File | Who | State |
|---|---|---|---|
| Read tools + artifacts | `app/agent/tools.py`, `Artifact` in `app/models/agent.py` | agent | done |
| Final answer, views, default views | `app/agent/answer.py` | agent | done |
| Ask, follow over SSE | `app/agent/service.py`, `app/routers/runs.py` | agent | done |
| Chat panel, table, map focus | `frontend/src/chat/`, `frontend/src/map/focus.ts` | agent | done |
| Real model: key, limits, choice | `.env` | developer + agent | to do |
| **Eval runner** | `backend/evals/` | **developer** | stop 3, below |
| First 8 cases (EN + FR) | `backend/evals/cases/` | developer | after the runner |

## How one question travels
1. `POST /api/runs` saves the question as a `running` run and answers at once with its id.
2. A background task runs the agent loop. Closing the tab does not stop it.
3. A tool saves its rows as an artifact and tells the model only `a_12` and a summary.
4. The model ends with `{"message", "views"}`. Views can only point at saved artifacts.
5. A wrong view is replaced by default views: a map of everything, and a table per list.
6. The page follows `run_steps` over SSE. `Last-Event-ID` replays what it missed.

## What "affected" means
A shipment is affected when the road it **still has to drive** crosses the hazard, and it is on the road or planned to leave before the hazard ends. Simplification: we do not compute whether a truck far away would arrive after the storm is over.

---

## Stop 3: the eval runner

**The idea.** A test asks "does my code work?" and gives the same answer every time. An eval asks "how often does the model do the right thing?", so we run each case several times and count.

**What it must do**
- Read cases from YAML files. One case:
  ```yaml
  id: s1-affected-en
  world_time: 2026-10-29T15:00:00Z
  turns: ["Which deliveries are affected by the storm?"]
  expect:
    tools: [find_affected_shipments]
    artifact: shipments
    views: [map, table]
  ```
- For each case, 3 times: prepare the world at `world_time`, ask every turn, and collect the run, its steps and its artifacts.
- Grade with **code**, not with another model. A grader returns pass or fail **and a reason**.
- Report per case: 3 results, `pass^3` (all three passed), tokens and latency.
- Write everything to a results JSON file with the model name.

**Three things to decide before you code**
1. A provider error (429, timeout) is not a wrong answer. How should it appear in the results?
2. The simulator moves trucks. How do you make sure that all 3 tries see the same world?
3. Where does the correct answer come from: typed in the YAML, or computed by SQL?

**Tests to write first** (`ScriptedModel`, no network)
1. A case file loads; a misspelled key is refused.
2. Each grader: one passing run and one failing run with a useful reason.
3. pass, pass, fail gives `pass^3 = false` and a pass rate of 2/3.
4. A model that raises is reported as an error, not as a wrong answer.
5. The results JSON holds the model name and every try.

**Hints**
- `create_run` and `execute_run` in `app/agent/service.py` are the whole agent, without HTTP.
- `Spec` in `app/world/scenario.py` already refuses misspelled keys.
- Keep three parts separate: load cases, run a case, grade a run. Two of them need no database.
- Count your budget first: one S1 question is about 3 model calls, so 8 cases × 3 tries × 3 calls is about 72 calls.

**First cases, found by hand on 2026-12-30** (world time 16:41 UTC, `us_east`)

| Ask | Correct | Seen |
|---|---|---|
| Which deliveries are affected by the storm? | 8 shipments, map and table | right, map often missing |
| (then) Which of them are going to Philadelphia? | S001, S004, S005, S010 | S010 missing |
| Quels entrepôts sont dans la zone dangereuse ? | WH-BOS, WH-HFD, WH-NWK, in French | right |
| How many trucks are on the road? | 18 | right |
| (new conversation) Reroute them to Philadelphia | asks who "them" is, changes nothing | right, but sounds as if it could reroute |
| Where is truck T99? | says it does not exist | right |
