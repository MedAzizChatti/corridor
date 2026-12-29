# Phase 4: the agent harness

**Stop 2 (ADR 0028).** The agent built everything around the harness. **You write the two pieces in the middle:** the tool registry, then the loop, with their tests.

| Piece | File | Who | State |
|---|---|---|---|
| Model adapter + `ScriptedModel` | `app/agent/llm.py` | agent | done |
| Context builder | `app/agent/context.py` | agent | done |
| Tables `threads`, `runs`, `run_steps` | `app/models/agent.py` | agent | done |
| **Tool registry** | `app/agent/registry.py` | **you** | Part A |
| **Harness loop** | `app/agent/harness.py` | **you** | Part B |

## The idea in five lines
1. A model only produces text. It cannot touch the database.
2. We send it the conversation plus a list of tools (name, description, argument schema).
3. It answers with text (finished), or with "call tool X with these arguments".
4. **We** run the tool, add the result to the conversation, and call the model again.
5. Repeat until it answers with text, or until we decide to stop it.

Lines 3 to 5 are the loop. Line 4 is the registry.

You already know the registry: it is FastAPI. A router maps a path to a function, validates the body with Pydantic, and answers `422` with a precise message when the body is wrong. A registry maps a *tool name* to a function, validates the *arguments* with Pydantic, and returns a precise message when they are wrong. The difference is the client: a language model that reads your error message and tries again.

## Read first
1. `app/agent/llm.py`: `ToolCall`, `ModelReply.as_message()`, `ScriptedModel`.
2. `tests/test_llm.py`, the last test: how a script works.
3. `app/models/agent.py`: `Run` and `RunStep`.

---

## Part A: tool registry

**What it must do**
- A `Tool` has: a name, a description, a Pydantic model for its arguments, and an async function.
- `ToolRegistry` can add a tool. The same name twice is a `ValueError` (our bug, found at startup).
- `schemas()` returns the list the model receives. One entry:
  ```json
  {"type": "function", "function": {"name": "...", "description": "...", "parameters": { JSON schema }}}
  ```
- `call(name, arguments, ctx)` takes the **raw text** from `ToolCall.arguments` and returns a result with two parts: the text for the model, and whether it is an error.
- `ctx` carries what a tool needs from us and the model must never choose: the database session, the company id, the current simulated time (later: the user).

**Three kinds of failure. Decide what happens for each before you code.**

| Failure | Whose mistake? | What should happen |
|---|---|---|
| Unknown tool, broken JSON, wrong argument type | the model's | return an error text it can learn from |
| "No truck T99" | the model's | the tool raises your own `ToolError`; return its message |
| `KeyError`, database down | ours | let it raise; the loop marks the run as failed |

**Tests to write first** (`tests/test_registry.py`; use a small fake tool, no database)
1. `schemas()` contains the name, the description and the argument names.
2. A valid call runs the function with a *validated object*, not a dict.
3. An unknown tool returns an error that lists the tools that exist.
4. Broken JSON returns an error and does not raise.
5. A wrong type returns an error that names the field.
6. An extra argument that does not exist is refused.
7. `ToolError` becomes an error result; a `KeyError` is *not* swallowed.
8. Adding the same name twice raises `ValueError`.

**Hints**
- `SomeModel.model_json_schema()` gives the `parameters`.
- `SomeModel.model_validate_json(text)` parses *and* validates. Broken JSON and wrong types raise the same exception.
- For test 6, look at `Spec` in `app/world/scenario.py`.
- `exc.errors()` gives the location and message of each problem. Which parts help a model, and which are noise?

---

## Part B: harness loop

**What it must do**: `run_agent(...)` receives the session, a `Run` row, a `Model`, a registry, the starting messages, the `ctx` and `max_steps` (8 by default).
- Call the model. Save a `RunStep` (`kind="model"`) with its message, model name, tokens and latency.
- Text and no tool calls: save the answer, `status="completed"`, stop.
- Tool calls: run **each one**, save a `RunStep` (`kind="tool"`) for each, add each result to the messages, and go round again.
- The result message for the model is `{"role": "tool", "tool_call_id": ..., "content": ...}`.
- After `max_steps` model calls without an answer: `status="failed"`, with a clear `error`.
- If anything raises: `status="failed"` with the reason. A run must never stay `running` forever.
- Commit after every step, so that a crash loses at most one step.

**Tests to write first** (`tests/test_harness.py`; `ScriptedModel` + `db_session`)
1. A text reply at once: completed, 1 step.
2. **Two tools, then an answer:** completed, and the steps are model, tool, model, tool, model with `seq` 1 to 5.
3. Two tool calls in *one* reply: both results are in the next call, each with its own id.
4. Bad arguments, then corrected: the error text is in `model.calls[1]`, and the run still completes.
5. A model that asks for tools forever: stopped at `max_steps`, failed.
6. The model raises `TimeoutError`: failed, with the reason saved.
7. The saved step messages, in order, equal the messages sent in the last call (after the starting ones). *This is what makes pause and resume possible in Phase 6.*

**Hints**
- Write test 1 and make it pass before you read test 2. The loop grows one test at a time.
- `for step in range(max_steps)` is safer than `while True`. Why?
- `time.perf_counter()` measures latency. It is a stopwatch, not a clock, so ADR 0021 allows it.
- A reply can contain text **and** tool calls. Which one decides if the run is finished?
- If the database itself failed, can you still save `status="failed"` in the same transaction? What must happen first?

---

## How we work here
- Write a test, see it fail, make it pass. Send me the code when a part is done, or as soon as you are stuck for 20 minutes.
- I review it like a pull request. I give hints, not solutions.

## Questions before you start (moved here from stop 1)
1. Why do we check a truck's status with a `CHECK` in the database, and not only in Python?
2. `truck.home_warehouse` raises an error unless we load it explicitly. Which problem of the POS project (`routers/employee.py:58`) does that prevent?
3. Why is simulated time a counter, and not "start time + real time elapsed"?
4. If the leader process is killed, who releases its lock?
5. What would happen to a truck without `LEAST(...)`?
