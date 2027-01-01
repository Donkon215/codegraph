"""Exercise an installed wheel from outside the source tree."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    example = Path(__file__).resolve().parents[1] / "examples" / "trading"
    with TemporaryDirectory(prefix="codegraph-wheel-") as directory:
        work = Path(directory).resolve()
        sample = shutil.copytree(example, work / "trading")
        env = {**os.environ, "PYTHONUTF8": "1"}

        def cli(*args: str) -> str:
            return subprocess.check_output(
                [sys.executable, "-m", "codegraph", *args], cwd=sample, encoding="utf-8",
                env=env,
            )

        assert f"codegraph {version('codegraph-architecture')}" in cli("version")
        entry_point = shutil.which("codegraph")
        assert entry_point, "The wheel must install the codegraph executable"
        subprocess.run([entry_point, "version"], cwd=sample, env=env, check=True)
        assert json.loads(cli("schema", "graph0"))["title"] == "Graph_0"
        cli("build")
        callers = cli("query", "callers('src/signal.py::generate_signal')")
        assert set(callers.splitlines()) == {
            "src/pipeline.py::run_pipeline", "src/trade.py::execute_order",
        }, callers
        cli("index", "check")
        plan = json.loads(cli("arch-simulate", "--plan", "plans/reject-cycle.json", "--json"))
        assert plan["verdict"] == "REJECT" and plan["function_checks_available"], plan
        cli("suggest", "import-template", "generic-python")
        dashboard = work / "demo.html"
        cli("viewer", "--output", str(dashboard))
        assert "<html" in dashboard.read_text(encoding="utf-8").lower()
        print("Installed CodeGraph wheel passed the quickstart, schema, template, and viewer checks.")


if __name__ == "__main__":
    main()
