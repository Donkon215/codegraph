"""Generate the README GIF from actual CLI output (requires Pillow)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import wrap

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def frame(title: str, command: str, lines: list[str], footer: str) -> Image.Image:
    image = Image.new("RGB", (1050, 444), "#101823")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype("DejaVuSans.ttf", 37) if os.name != "nt" else ImageFont.truetype("segoeuib.ttf", 37)
    mono_name = "DejaVuSansMono.ttf" if os.name != "nt" else "consola.ttf"
    mono = ImageFont.truetype(mono_name, 21)
    small = ImageFont.truetype(mono_name, 16)

    draw.text((39, 32), title, font=title_font, fill="#f1f7ff")
    draw.text((39, 88), "examples/trading", font=small, fill="#8da6bd")
    draw.rounded_rectangle((38, 122, 1012, 379), radius=10, fill="#182536", outline="#334960")
    draw.text((59, 143), "$ " + command, font=mono, fill="#9eede3")
    draw.line((59, 181, 990, 181), fill="#334960", width=1)
    row = 194
    for line in lines:
        color = "#ffb6a6" if "REJECT" in line or "failed" in line else "#e6edf6"
        for segment in wrap(line, width=73, subsequent_indent="  ") or [""]:
            draw.text((59, row), segment, font=mono, fill=color)
            row += 28
    draw.text((39, 404), footer, font=small, fill="#a8bbc9")
    return image


def main() -> None:
    with TemporaryDirectory(prefix="codegraph-demo-") as directory:
        sample = shutil.copytree(ROOT / "examples" / "trading", Path(directory) / "trading",
                                 ignore=shutil.ignore_patterns(".codegraph", "__pycache__"))
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}

        def cli(*args: str) -> str:
            return subprocess.check_output(
                [sys.executable, "-m", "codegraph", *args], cwd=sample, env=env, encoding="utf-8",
            )

        build = cli("build")
        query = "callers('src/signal.py::generate_signal')"
        callers = cli("query", query).splitlines()
        verdict = cli("arch-simulate", "--plan", "plans/reject-cycle.json").splitlines()

        cli("arch-simulate", "--plan", "plans/remove-redundant-fetch.json", "--save-prediction")
        pipeline = sample / "src" / "pipeline.py"
        source = pipeline.read_text(encoding="utf-8")
        source = source.replace("from src.data import fetch_data\n", "")
        source = source.replace("        data = fetch_data(symbol)\n", "")
        pipeline.write_text(source, encoding="utf-8")
        cli("build")
        reconciliation = json.loads(cli("arch-reconcile", "--json"))
        assert reconciliation["matches"], reconciliation
        assert verdict[0] == "Verdict: REJECT", verdict

        slides = [
            frame("Build a local architecture graph", "codegraph build",
                  [line for line in build.splitlines() if line.startswith(("Files processed", "Total nodes"))],
                  "Python symbols and resolved calls are indexed locally."),
            frame("Find what calls a function", f'codegraph query "{query}"', callers,
                  "Two existing callers of the signal generator."),
            frame("Catch a cycle before editing", "codegraph arch-simulate --plan plans/reject-cycle.json",
                  verdict[:4], "The proposed call back to the pipeline closes a cycle."),
            frame("Verify the actual refactor", "codegraph arch-reconcile --json",
                  ['{', f'  "matches": {str(reconciliation["matches"]).lower()},',
                   f'  "predicted_node_count": {reconciliation["predicted_node_count"]},',
                   f'  "actual_node_count": {reconciliation["actual_node_count"]}', '}'],
                  "A separate edit removes the redundant fetch and matches the saved prediction."),
        ]

    destination = ROOT / "assets" / "refactor-demo.gif"
    slides[0].save(destination, save_all=True, append_images=slides[1:],
                   duration=[5500, 6500, 9500, 8500], loop=0, disposal=2)
    print(destination)


if __name__ == "__main__":
    main()
