"""AI layer: Claude Code headless (`claude -p --output-format json`).

Every call is schema-constrained (--json-schema) and tool-less (--tools ""):
the AI only sees what we put in the prompt and only returns data. Callers
decide what to do with the answer; the AI never writes to watson.db.
"""
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

MODEL = os.environ.get("WATSON_AI_MODEL", "sonnet")
CLAUDE_BIN = os.environ.get("WATSON_CLAUDE_BIN") or shutil.which("claude") or str(
    Path.home() / ".local/bin/claude")


class AIError(RuntimeError):
    pass


def ask_json(prompt: str, schema: dict, *, system: str | None = None, model: str | None = None,
             timeout: int = 600) -> dict:
    """Run one headless Claude call and return its structured output."""
    cmd = [CLAUDE_BIN, "-p", "--output-format", "json", "--model", model or MODEL,
           "--no-session-persistence", "--tools", "", "--json-schema", json.dumps(schema)]
    if system:
        cmd += ["--append-system-prompt", system]
    log.info("AI call (%s, %d chars)", model or MODEL, len(prompt))
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout,
                              cwd=Path.home())
    except subprocess.TimeoutExpired:
        raise AIError(f"claude -p timed out after {timeout}s") from None
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise AIError(f"claude -p failed (exit {proc.returncode}): "
                      f"{(proc.stderr or proc.stdout)[-500:]}") from None
    if out.get("is_error") or out.get("structured_output") is None:
        raise AIError(f"claude -p error: {str(out.get('result'))[:500]}")
    log.info("AI call ok in %sms, $%s", out.get("duration_ms"), out.get("total_cost_usd"))
    return out["structured_output"]
