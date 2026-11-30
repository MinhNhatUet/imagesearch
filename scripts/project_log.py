#!/usr/bin/env python3
"""Per-prompt project history.

Each user message gets its own Markdown file under logs/prompts/. The active
file is recorded in logs/active-prompt.json. Only the standard library is used.

  prompt --slug NAME [--backfilled]   start a new history file (message on stdin)
  chat   --role assistant|user        append a visible message (stdin)
  run    -- PROGRAM ARGS...           run a command; record output, exit code,
                                      duration and detected file changes
  tool   --name NAME                  record a non-shell tool action (stdin)
  change --file PATH --function NAME  summarise an edit (stdin: what and why)
  status                              show the active history file

Masking of secrets is best-effort. Commands run outside `run` are not captured.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
PROMPTS = LOGS / "prompts"
ACTIVE = LOGS / "active-prompt.json"

# Directories never scanned for file changes: history itself, caches, and the
# user's live review folder (it changes on its own and is not ours to track).
SCAN_EXCLUDE = {".git", ".venv", "__pycache__", "node_modules", "logs", "work", "loc_anh", ".pytest_cache"}
MAX_OUTPUT_CHARS = 20_000

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[MASKED PRIVATE KEY]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"), "[MASKED]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:password|passwd|secret|token|api[_-]?key)[A-Z0-9_]*)(\s*[=:]\s*)(\S+)"), r"\1\2[MASKED]"),
    (re.compile(r"(?i)(://[^/\s:@]+:)([^@\s/]+)(@)"), r"\1[MASKED]\3"),
]


def mask(text: str) -> str:
    for pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def read_stdin() -> str:
    if sys.stdin is None or sys.stdin.isatty():
        return ""
    return sys.stdin.read().strip()


def active_file() -> Path:
    if not ACTIVE.exists():
        sys.exit("No active prompt. Run: project_log.py prompt --slug NAME (message on stdin)")
    path = ROOT / json.loads(ACTIVE.read_text(encoding="utf-8"))["file"]
    if not path.exists():
        sys.exit(f"Active history file is missing: {path}")
    return path


def append(path: Path, block: str) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(block.rstrip("\n") + "\n\n")


def fenced(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


def snapshot() -> dict[str, tuple[int, int]]:
    state: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SCAN_EXCLUDE]
        for name in filenames:
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            state[os.path.relpath(full, ROOT)] = (st.st_mtime_ns, st.st_size)
    return state


def diff(before: dict, after: dict) -> list[str]:
    lines = [f"- added: `{p}`" for p in sorted(after.keys() - before.keys())]
    lines += [f"- deleted: `{p}`" for p in sorted(before.keys() - after.keys())]
    lines += [f"- modified: `{p}`" for p in sorted(p for p in before.keys() & after.keys() if before[p] != after[p])]
    if len(lines) > 60:
        lines = lines[:60] + [f"- ... and {len(lines) - 60} more"]
    return lines


def cmd_prompt(args) -> int:
    slug = re.sub(r"[^a-z0-9]+", "-", args.slug.lower()).strip("-") or "prompt"
    PROMPTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = PROMPTS / f"{stamp}-{slug}.md"
    n = 1
    while path.exists():  # never overwrite history
        n += 1
        path = PROMPTS / f"{stamp}-{slug}-{n}.md"
    message = mask(read_stdin()) or "(no message captured)"
    note = "\n> **Backfilled**: written after the fact from a summary, not captured live.\n" if args.backfilled else ""
    path.write_text(f"# Prompt: {slug}\n\n- Started: {now()}\n{note}\n## User message\n\n{message}\n\n## Timeline\n\n", encoding="utf-8")
    ACTIVE.write_text(json.dumps({"file": str(path.relative_to(ROOT)), "started": now()}, indent=1), encoding="utf-8")
    print(path.relative_to(ROOT))
    return 0


def cmd_chat(args) -> int:
    append(active_file(), f"### {now()} — {args.role}\n\n{mask(read_stdin())}")
    return 0


def cmd_tool(args) -> int:
    append(active_file(), f"### {now()} — tool: {args.name}\n\n{mask(read_stdin())}")
    return 0


def cmd_change(args) -> int:
    append(active_file(), f"### {now()} — change: `{args.file}` · {args.function}\n\n{mask(read_stdin())}")
    return 0


def cmd_run(args) -> int:
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        sys.exit("usage: project_log.py run -- PROGRAM ARGS...")
    target = active_file()  # pinned now: a long command stays with the prompt that started it
    before = snapshot()
    started = time.monotonic()
    chunks: list[str] = []
    try:
        proc = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            chunks.append(line)
        code = proc.wait()
    except FileNotFoundError as exc:
        chunks.append(f"{exc}\n")
        sys.stdout.write(chunks[-1])
        code = 127
    duration = time.monotonic() - started
    output = mask("".join(chunks)).rstrip("\n")
    if len(output) > MAX_OUTPUT_CHARS:
        half = MAX_OUTPUT_CHARS // 2
        output = f"{output[:half]}\n... [{len(output) - MAX_OUTPUT_CHARS} characters truncated] ...\n{output[-half:]}"
    changes = diff(before, snapshot())
    shown = mask(" ".join(a if re.fullmatch(r"[\w@%+=:,./-]+", a) else repr(a) for a in command))
    block = (f"### {now()} — run\n\n{fenced(shown)}\n\n- Exit code: {code}\n- Duration: {duration:.2f}s\n\n"
             f"Output:\n\n{fenced(output or '(no output)')}\n\nFile changes:\n\n"
             + ("\n".join(changes) if changes else "- none detected"))
    append(target, block)
    return code


def cmd_status(_args) -> int:
    print(active_file().relative_to(ROOT))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prompt"); p.add_argument("--slug", required=True); p.add_argument("--backfilled", action="store_true"); p.set_defaults(fn=cmd_prompt)
    p = sub.add_parser("chat"); p.add_argument("--role", default="assistant", choices=["assistant", "user"]); p.set_defaults(fn=cmd_chat)
    p = sub.add_parser("tool"); p.add_argument("--name", required=True); p.set_defaults(fn=cmd_tool)
    p = sub.add_parser("change"); p.add_argument("--file", required=True); p.add_argument("--function", required=True); p.set_defaults(fn=cmd_change)
    p = sub.add_parser("run"); p.add_argument("command", nargs=argparse.REMAINDER); p.set_defaults(fn=cmd_run)
    p = sub.add_parser("status"); p.set_defaults(fn=cmd_status)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
