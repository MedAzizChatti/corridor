"""Run the evals: uv run python -m evals [--case ID] [--tries 3]

Real model, real tokens. A full run is saved in evals/results/, one file per model,
so git shows what changed between two runs.
"""

import argparse
import asyncio
import json
import logging
from datetime import datetime
from itertools import groupby
from pathlib import Path

import httpx
import structlog

from app.agent.llm import Model, OpenAIModel, ReliableModel, make_client
from app.db import engine
from app.settings import get_settings
from app.world.routing import OsrmRouter, Router
from app.world.scenario import load_scenario
from evals.cases import Case, load_cases
from evals.run import Try, World, frozen_world, run_try, summarize

ROOT = Path(__file__).parent
SCENARIOS = ROOT.parent / "scenarios"
MARK = {True: "PASS", False: "FAIL", None: "????"}


async def attempt(world: World, model: Model, case: Case, router: Router, per_minute: int) -> Try:
    """One try, then a pause so that the next one starts with a fresh per-minute budget."""
    result = await run_try(world, model, case, router)
    print(f"  {case.id}: {result.result} {'; '.join(result.reasons)}", flush=True)
    share = 1.2 * result.model_calls / per_minute
    await asyncio.sleep(60 * (1 if result.result == "error" else share))
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals")
    parser.add_argument("--case", help="run only this case and save nothing")
    parser.add_argument("--tries", type=int, default=3)
    parser.add_argument("--requests-per-minute", type=int, default=10, help="the provider's limit")
    args = parser.parse_args()
    # The report is printed here; one log line per step would hide it.
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.ERROR))

    cases = [c for c in load_cases() if args.case in (None, c.id)]
    if not cases:
        parser.error(f"no case {args.case!r}")
    settings = get_settings()
    if not settings.llm_model:
        parser.error("LLM_MODEL is not set")
    name = settings.llm_model
    # No backup here: a result must belong to one model.
    main_model = OpenAIModel(make_client(settings.llm_base_url, settings.llm_api_key), name)
    model = ReliableModel([main_model])
    out = ROOT / "results" / f"{name.replace('/', '-').replace(':', '-')}.json"

    done = []
    async with httpx.AsyncClient() as client:
        router = OsrmRouter(client, settings.osrm_url)

        def moment(case: Case) -> tuple[str, datetime]:
            return case.world, case.world_time

        for (world_name, world_time), group in groupby(sorted(cases, key=moment), key=moment):
            scenario = load_scenario(SCENARIOS / f"{world_name}.yaml")
            # Building takes seconds, so cases at the same moment share one world.
            async with frozen_world(engine, scenario, router, world_time) as world:
                for case in group:
                    tries: list[Try] = []
                    for _ in range(args.tries):
                        result = await attempt(world, model, case, router, args.requests_per_minute)
                        if result.result == "error":  # we do not know: ask once more
                            result = await attempt(
                                world, model, case, router, args.requests_per_minute
                            )
                        tries.append(result)
                    done.append(summarize(case.id, tries))
                    if args.case is None:  # after every case, so a stopped run keeps what it has
                        report = {
                            "model": settings.llm_model,
                            "cases": done,
                        }
                        text = json.dumps(report, indent=2, ensure_ascii=False)
                        out.write_text(text + "\n", encoding="utf-8", newline="\n")
    await engine.dispose()

    print()
    for row in done:
        passed = sum(t["result"] == "pass" for t in row["tries"])
        print(f"{MARK[row['pass_all']]}  {row['id']}  {passed}/{len(row['tries'])}")


if __name__ == "__main__":
    asyncio.run(main())
