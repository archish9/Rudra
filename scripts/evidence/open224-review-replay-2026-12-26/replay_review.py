"""Re-run ONLY the end-of-run reviewer on a finished project (OPEN-224 replay).

argv: <project dir>

Builds the agent the way `rudra --continue` does (create_main_agent with
resume=True loads the ledger already on disk), calls review_once with that
ledger -- the same request the real run's reviewer got, built from
files_touched -- and closes the agent, which writes the review file and
archives the run like any other. No planning, no coder, no gate: the reviewer
is the only model call.
"""

import asyncio
import sys
from pathlib import Path

from rich.console import Console

from rudra.agent.main_agent import create_main_agent
from rudra.config.loader import get_config
from rudra.loop.engine import review_once
from rudra.loop.ledger import Ledger
from rudra.state.paths import rudra_paths


async def main(project: Path) -> None:
    get_config(project, permission_mode="auto")
    request = Ledger.load(rudra_paths(project).ledger_json).request
    agent = await create_main_agent(
        project_path=project,
        task=request,
        command="auto",
        console=Console(),
        resume=True,
    )
    try:
        ledger = agent._ledger
        print(f"replay: {len(ledger.tasks)} task(s) on the ledger, session {agent.session_id}")
        await review_once(agent._loop_context, ledger)
    finally:
        await agent.close()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]).resolve()))
