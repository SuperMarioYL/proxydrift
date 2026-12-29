#!/usr/bin/env python3
"""Record assets/proxydrift-demo.gif from a real `proxydrift demo` run.

Invoked by scripts/record-demo.sh; can also be run directly once Playwright
for Node.js and Pillow are available:

    uv run --frozen python scripts/record_demo.py [out.gif]

The script runs the two demo commands for real, turns their exact stdout into
the terminal frames, renders the freshly written report.html in a 1000x484
viewport, and assembles the frames into the animated GIF.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

WIDTH, HEIGHT = 1080, 620
REPORT_VIEW = (1000, 484)
REPORT_BACKDROP = (40, 42, 54)

VERSION_CMD = "uv run --frozen proxydrift --version"
DEMO_CMD = "uv run --frozen proxydrift demo"


def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, check=False)


def _node_env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    paths = [p for p in env.get("NODE_PATH", "").split(os.pathsep) if p]
    candidates = []
    npm = shutil.which("npm")
    if npm:
        probe = subprocess.run([npm, "root", "-g"], text=True, capture_output=True, check=False)
        if probe.returncode == 0 and probe.stdout.strip():
            candidates.append(probe.stdout.strip())
    candidates += [
        "/opt/homebrew/lib/node_modules",
        "/usr/local/lib/node_modules",
    ]
    for candidate in candidates:
        if candidate and (Path(candidate) / "playwright").exists() and candidate not in paths:
            paths.append(candidate)
    env["NODE_PATH"] = os.pathsep.join(paths)
    return env


def _chunks(text: str, size: int = 3) -> list[str]:
    return [text[:i] for i in range(size, len(text), size)] + [text]


def _terminal_frames(out1: str, out2: str) -> list[dict]:
    frames: list[dict] = [{"kind": "terminal", "text": "> ", "cursor": True, "duration": 520}]
    for partial in _chunks(VERSION_CMD):
        frames.append({"kind": "terminal", "text": f"> {partial}", "cursor": True, "duration": 90})
    first = f"> {VERSION_CMD}\n{out1}\n> "
    frames.append({"kind": "terminal", "text": first, "cursor": True, "duration": 600})
    for partial in _chunks(DEMO_CMD):
        frames.append({"kind": "terminal", "text": f"{first}{partial}", "cursor": True, "duration": 90})
    frames.append({
        "kind": "terminal",
        "text": f"> {VERSION_CMD}\n{out1}\n> {DEMO_CMD}\n{out2}\n> ",
        "cursor": True,
        "duration": 2400,
    })
    frames.append({"kind": "report", "selector": None, "top": 0, "duration": 1600})
    frames.append({"kind": "report", "selector": "#trend img.trend", "offset": -12, "duration": 2600})
    frames.append({"kind": "report", "selector": "#flags", "offset": -12, "duration": 1800})
    frames.append({"kind": "report", "selector": None, "bottom": True, "duration": 3200})
    return frames


def _assemble(spec: dict, frames_dir: Path, out_path: Path) -> None:
    images = []
    durations = []
    for index, frame in enumerate(spec["frames"]):
        shot = Image.open(frames_dir / f"frame-{index:03d}.png").convert("RGB")
        if frame["kind"] == "report":
            canvas = Image.new("RGB", (WIDTH, HEIGHT), REPORT_BACKDROP)
            x = (WIDTH - shot.width) // 2
            y = (HEIGHT - shot.height) // 2
            canvas.paste(shot, (x, y))
            shot = canvas
        images.append(shot)
        durations.append(frame["duration"])
    quantized = [
        img.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        for img in images
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    quantized[0].save(
        out_path,
        save_all=True,
        append_images=quantized[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else repo / "assets/proxydrift-demo.gif"
    out_path = out_path.resolve()

    env = os.environ.copy()
    for key in ("ZHIPU_API_KEY", "DEEPSEEK_API_KEY", "PROXYDRIFT_LLM_PROVIDER"):
        env.pop(key, None)

    version = _run(["uv", "run", "--frozen", "proxydrift", "--version"], repo, env)
    if version.returncode != 0:
        print(version.stderr, file=sys.stderr)
        return 1
    out1 = version.stdout.strip()

    demo = _run(["uv", "run", "--frozen", "proxydrift", "demo"], repo, env)
    if demo.returncode != 0:
        print(demo.stderr, file=sys.stderr)
        return 1
    out2 = demo.stdout.rstrip("\n")

    report_path = repo / "report.html"
    if not report_path.is_file():
        print("demo did not write report.html", file=sys.stderr)
        return 1

    terminal = {
        "width": WIDTH,
        "height": HEIGHT,
        "background": "#1c1e28",
        "fontSize": 14.5,
        "lineHeight": 19,
    }
    spec = {
        "terminal": terminal,
        "report": {
            "file": str(report_path),
            "width": REPORT_VIEW[0],
            "height": REPORT_VIEW[1],
        },
        "frames": _terminal_frames(out1, out2),
    }

    with tempfile.TemporaryDirectory(prefix="proxydrift-demo-") as tmp:
        tmp_path = Path(tmp)
        spec_path = tmp_path / "spec.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        capture = repo / "scripts/capture_demo.js"
        result = subprocess.run(
            ["node", str(capture), str(spec_path), str(tmp_path)],
            cwd=repo,
            env=_node_env(repo),
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            print(result.stdout, file=sys.stderr)
            print(result.stderr, file=sys.stderr)
            return 1
        _assemble(spec, tmp_path, out_path)

    print(
        f"wrote {out_path} ({out_path.stat().st_size} bytes, "
        f"{len(spec['frames'])} frames, {WIDTH}x{HEIGHT})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
