#!/usr/bin/env python3
"""agent-sessions: one read-only entry for DSH / Codex / Claude Code / AgY history.

Thin dispatcher. Each platform keeps its own parser (sessions.py inside its
*-session-context skill); this file only fans out, maps arguments, and
normalizes the JSON so callers see one schema.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
WINDOWS = os.name == "nt"
SKILL_ROOT = Path(__file__).resolve().parent.parent
_conversation_spec = importlib.util.spec_from_file_location('conversation', Path(__file__).resolve().with_name('conversation.py'))
CONVERSATION = importlib.util.module_from_spec(_conversation_spec)
_conversation_spec.loader.exec_module(CONVERSATION)
# Backends bundled next to this file (repo layout: <root>/scripts/agent_sessions.py + <root>/backends/<name>/sessions.py)
# win over the per-platform skills installed under ~/.codex or ~/.agents. AGENT_SESSIONS_BACKENDS overrides both.
BUNDLED = Path(os.environ.get("AGENT_SESSIONS_BACKENDS") or SKILL_ROOT / "backends")


def backend_script(name: str, installed: str) -> Path:
    bundled = BUNDLED / name / "sessions.py"
    return bundled if bundled.is_file() else HOME / installed


TZ = dt.timezone(dt.timedelta(hours=8))  # Asia/Shanghai, matches every backend's default
BIG = "1000000"  # "scan everything" for backends that cap sessions/messages by default
BACKEND_TIMEOUT = 180
SCHEMA_VERSION = "agent-sessions/3"

# name -> backend description. `flags` lists optional capabilities of that script.
BACKENDS = {
    "dsh": {
        "label": "DSH",
        "script": backend_script("dsh", ".codex/skills/dsh-session-context/scripts/sessions.py"),
        "workspace_flag": "--workspace",
        "search_extra": [],
        "read_flags": {"head", "tail", "char_offset"},
        "list_key": "results",
        "doctor": False,
    },
    "codex": {
        "label": "Codex",
        "script": backend_script("codex", ".codex/skills/codex-session-context/scripts/sessions.py"),
        "workspace_flag": "--cwd",
        "search_extra": ["--max-sessions", BIG, "--max-messages", BIG],
        "read_flags": {"ordinal", "char_offset", "commentary"},
        "list_key": "sessions",
        "doctor": True,
    },
    "claude-code": {
        "label": "Claude Code",
        "script": backend_script("claude-code", ".codex/skills/claude-code-session-context/scripts/sessions.py"),
        "workspace_flag": "--workspace",
        "search_extra": ["--max-sessions", BIG],
        "read_flags": {"head", "tail", "char_offset"},
        "list_key": "results",
        "doctor": True,
    },
    "agy": {
        "label": "AgY",
        "script": backend_script("agy", ".agents/skills/agy-session-context/scripts/sessions.py"),
        "workspace_flag": "--workspace",
        "search_extra": ["--max-sessions", BIG, "--max-messages", BIG],
        "read_flags": {"head", "tail", "ordinal", "char_offset", "commentary"},
        "list_key": "sessions",
        "doctor": True,
    },
}
ALIASES = {"antigravity": "agy", "claude": "claude-code", "cc": "claude-code"}
SKILL_TARGETS = {
    "dsh": {"roots": (".dsh",), "skills_dir": ".dsh/skills"},
    "codex": {"roots": (".codex",), "skills_dir": ".codex/skills"},
    "claude-code": {"roots": (".claude",), "skills_dir": ".claude/skills"},
    "agy": {"roots": (".gemini/antigravity", ".gemini/antigravity-cli", ".agents"), "skills_dir": ".agents/skills"},
}


# ---------------------------------------------------------------- errors and public commands
class CliError(LookupError):
    def __init__(self, code, message, hint=None, next_command=None, details=None, exit_code=1):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.next_command = next_command
        self.details = details or {}
        self.exit_code = exit_code


HINTS = {
    "CLI_ARGS_MISSING": ("Supply the required argument", "--help"),
    "CLI_PARSE_ERROR": ("Check the accepted arguments", "--help"),
    "CLI_INPUT_ERROR": ("Correct the input", "--help"),
    "READ_OPTION_UNSUPPORTED": ("Read with supported options", "read --help"),
    "READ_OUT_OF_RANGE": ("Read a valid page", "read --help"),
    "SESSION_NOT_FOUND": ("Search for the session", "list"),
    "SESSION_AMBIGUOUS": ("Pick a full session ID", "list"),
    "SESSION_IDENTITY_UNCONFIRMED": ("Locate the session again", "list"),
    "EXPORT_INCOMPLETE": ("Inspect the available source", "doctor"),
    "EXPORT_WRITE_FAILED": ("Choose a new writable output file", "export --help"),
    "BACKEND_MISSING": ("Check the backend installation", "doctor"),
    "BACKEND_TIMEOUT": ("Check the backend or increase AGENT_SESSIONS_TIMEOUT", "doctor"),
    "BACKEND_ERROR": ("Check the backend", "doctor"),
    "BACKEND_UNAVAILABLE": ("Check the selected backends", "doctor"),
    "SKILL_SOURCE_MISSING": ("Run from an agent-sessions checkout containing SKILL.md", "skill --help"),
    "SKILL_CONFLICT": ("Re-run with --force to replace existing targets", "skill install --force"),
    "CLI_INTERNAL_ERROR": ("Check the backend setup", "doctor"),
}


# AGENT_SESSIONS_PLAIN_ERRORS=1 keeps only code, message and factual details in errors: the baseline
# ("A") arm when evaluating how much next-step guidance helps agents recover. Unset = normal output.
PLAIN_ERRORS_ENV = "AGENT_SESSIONS_PLAIN_ERRORS"
# suggestion/suggestions: typo fixes and ranked candidates with ready-made commands; read/read_args/export: per-candidate commands.
GUIDANCE_KEYS = frozenset({"hint", "next_command", "suggestion", "suggestions", "read", "read_args", "export"})


def plain_errors() -> bool:
    return os.environ.get(PLAIN_ERRORS_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def strip_guidance(value, key=None):
    """Drop next-step guidance (hints, ready-to-run commands, typo suggestions) at any depth."""
    if isinstance(value, dict):
        return {k: strip_guidance(v, k) for k, v in value.items() if k not in GUIDANCE_KEYS}
    if isinstance(value, list):
        return [strip_guidance(v) for v in value]
    if key == "raw" and isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return value
        clean = strip_guidance(decoded)
        if clean != decoded:
            return json.dumps(clean, ensure_ascii=False)
    return value


def disable_suggestions(parser):
    """Plain errors also silence argparse's own "maybe you meant ..." (on by default from Python 3.15)."""
    parser.suggest_on_error = False
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                disable_suggestions(sub)


def json_mode(a) -> bool:
    return bool(getattr(a, "json", False))


def public_command(tokens, a=None) -> str:
    parts = [str(t) for t in tokens if t is not None]
    parts = [t for t in parts if t not in ("--json", "--text")]
    if parts and parts[0] in ("read", "export") and getattr(a, "keep_injected", False) and "--keep-injected" not in parts:
        parts.append("--keep-injected")
    if json_mode(a):
        parts.append("--json")
    return "agent-sessions " + " ".join(shlex.quote(t) for t in parts)


def retry_command(a, omit=(), updates=None) -> str:
    tokens = list(getattr(a, "_argv", None) or [getattr(a, "command", "doctor")])
    for flag in (*omit, *(updates or {})):
        tokens = [token for token in tokens if not token.startswith(flag + "=")]
        while flag in tokens:
            i = tokens.index(flag)
            del tokens[i:i + (1 if flag in ("--commentary", "--raw", "--keep-injected", "--recent-only", "--all", "--copy", "--force", "--no-bin") else 2)]
    for flag, value in (updates or {}).items():
        tokens += [flag, str(value)]
    return public_command(tokens, a)


def to_error_payload(err, a, argv) -> dict:
    lead, fallback = HINTS[err.code]
    sub = getattr(a, "command", None)
    if fallback == "--help" and sub in ("read", "search", "list", "doctor", "skill", "export"):
        fallback = sub + " --help"
    command = err.next_command
    if command is None and err.code == "CLI_INPUT_ERROR" and getattr(a, "_argv", None):
        flag = err.details.get("argument")
        fixes = {"--offset": 0, "--ordinal": 0, "--char-offset": 0, "--head": 4, "--tail": 8, "--limit": 10, "--max-chars": 20000}
        if flag in fixes:
            command = retry_command(a, updates={flag: fixes[flag]})
    command = command or public_command(shlex.split(fallback), a)
    if json_mode(a) and not command.endswith(" --json"):
        command += " --json"
    hint = err.hint or f"{lead}: `{command}`."
    if err.next_command and err.next_command != command:
        hint = hint.replace(f"`{err.next_command}`", f"`{command}`")
    payload = {"code": err.code, "message": err.message, "hint": hint,
               "next_command": command, "details": err.details}
    return strip_guidance(payload) if plain_errors() else payload


def envelope(out, status=None) -> dict:
    status = status or out.get("status", "ok")
    return {"schema_version": SCHEMA_VERSION, **out, "status": status, "ok": status != "error"}


def emit(out, as_text=False):
    if as_text and out["status"] == "error":
        err = out["error"]
        lines = [f"✗ {err['message']}"]
        if err["code"] == "SESSION_AMBIGUOUS" and "hint" in err:
            for i, row in enumerate(err["details"]["candidates"], 1):
                lines.append(f"  {i}. [{row['platform']}] {row['last_activity'] or '?'}  "
                             f"{row['workspace'] or '?'}  {row['title'] or '?'}")
                if "status" in row:
                    lines.append(f"     {row['session_id']} ({row['status']})")
                    lines.extend(f"     {path}" for path in row.get("source_dirs", []))
                if "read" in row:
                    label = "Preview" if "export" in row else "Read"
                    lines.append(f"     {label}: {row['read']}")
                if "export" in row:
                    lines.append(f"     Export: {row['export']}")
        if "hint" in err:
            lines.append(f"  Hint: {err['hint']}")
        if "next_command" in err:
            lines.append(f"  Next: {err['next_command']}")
        print("\n".join(lines), file=sys.stderr)
    else:
        print(render_text(out) if as_text else json.dumps(out, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- helpers
def parse_platforms(value: str | None) -> list[str]:
    if not value or value == "all":
        return list(BACKENDS)
    out = []
    for raw in value.split(","):
        if not raw.strip():
            continue
        name = ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if name not in BACKENDS:
            raise CliError("CLI_INPUT_ERROR", f"unknown platform: {raw}",
                           next_command="agent-sessions list -p dsh,codex",
                           details={"argument": "--platform", "valid": list(BACKENDS), "aliases": ALIASES}, exit_code=2)
        if name not in out:
            out.append(name)
    if not out:
        raise CliError("CLI_INPUT_ERROR", "Select at least one platform", next_command="agent-sessions list -p dsh,codex",
                       details={"argument": "--platform", "valid": list(BACKENDS), "aliases": ALIASES}, exit_code=2)
    return out


def split_platform_id(value: str) -> tuple[str | None, str]:
    """`dsh:session-xxx` -> ("dsh", "session-xxx"); plain IDs -> (None, id)."""
    if ":" in value:
        head, tail = value.split(":", 1)
        name = ALIASES.get(head.lower(), head.lower())
        if name in BACKENDS:
            return name, tail
    return None, value


def iso_time(value) -> str | None:
    """Normalize any backend timestamp (ISO, epoch s, epoch ms) to ISO +08:00."""
    if not value or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            secs = value / 1000 if value > 1e11 else value
            return dt.datetime.fromtimestamp(secs, TZ).isoformat(timespec="seconds")
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=TZ)
        return d.astimezone(TZ).isoformat(timespec="seconds") if d.timestamp() else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def bound_time(value: str | None) -> str | None:
    """CLI --since/--until -> full ISO with timezone (Codex requires one)."""
    if not value:
        return None
    v = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        v += "T00:00:00"
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?", v):
            raise ValueError("expected YYYY-MM-DD or ISO datetime")
        d = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as err:
        raise CliError("CLI_INPUT_ERROR", f"Invalid date: {value} ({err})",
                       hint="Use `--since 2026-12-01` or `--since 2026-12-01T08:00:00`; run `agent-sessions list --since 2026-12-01`.",
                       next_command="agent-sessions list --since 2026-12-01", exit_code=2) from err
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    return d.isoformat(timespec="seconds")


def first(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, "", []):
            return v
    return None


def diagnostics(items, code="BACKEND_WARNING", a=None) -> list:
    if not items:
        return []
    out = []
    for item in items:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except json.JSONDecodeError:
                pass
        if isinstance(item, dict):
            row = {"code": item.get("code", code), "message": str(first(item, "message", "error", "warning") or item)}
            if item.get("session_id"):
                row["session_id"] = item["session_id"]
        else:
            row = {"code": code, "message": str(item)}
        row["message"] = rewrite_backend_text(row["message"], a)
        out.append(row)
    return out


def rewrite_backend_text(text, a=None, name=None, sid=None):
    script = r"(?:(?:python3?|\S*/python3?)\s+(?:-B\s+)?)?(?:[^\s`]+/)?(?:agent_sessions|sessions)\.py"
    def quoted(match):
        tokens = shlex.split(match[1])
        script_index = next(i for i, token in enumerate(tokens) if token.endswith(("sessions.py", "agent_sessions.py")))
        tokens = tokens[script_index + 1:]
        if "--session" in tokens and name:
            i = tokens.index("--session")
            selected = sid or tokens[i + 1]
            del tokens[i:i + 2]
            tokens.insert(1, f"{name}:{selected}")
        return f"`{public_command(tokens, a)}`"
    text = re.sub(r"`(" + script + r"[^`]*)`", quoted, str(text))
    replacement = public_command(["read", f"{name}:{sid}"]) if name and sid else public_command([getattr(a, "command", "doctor")])
    return re.sub(script + r"(?:\s+read)?(?:\s+--session\s+\S+)?", replacement, text)


def backend_failure(name, message, exit_code=None, raw=None, code="BACKEND_ERROR", **details):
    if isinstance(message, str):
        try:
            decoded = json.loads(message)
            if isinstance(decoded, dict):
                message = decoded.get("error", decoded.get("message", message))
        except json.JSONDecodeError:
            pass
    if isinstance(message, dict):
        details.setdefault("backend_error", message)
        message = message.get("message", str(message))
    message = str(message)
    if code == "BACKEND_ERROR":
        if "ambiguous session prefix" in message.lower() or "id prefix is ambiguous" in message.lower() or re.search(r"session selector matched (?:[2-9]|\d{2,}) logs", message):
            code = "SESSION_AMBIGUOUS"
        elif re.search(r"session not found|no matching session|session selector matched 0", message, re.I):
            code = "SESSION_NOT_FOUND"
        elif re.search(r"char-offset exceeds|ordinal absent|offset.*out of range", message, re.I):
            code = "READ_OUT_OF_RANGE"
    return {"ok": False, "exit": exit_code, "error": message, "code": code,
            "details": {"backend": {"platform": name, "exit": exit_code, "raw": raw if raw is not None else message}, **details}}


def run_backend(name: str, argv: list[str]) -> dict:
    t0 = time.monotonic()
    r = _run_backend(name, argv)
    r["elapsed_s"] = round(time.monotonic() - t0, 2)
    return r


def spawn_backend(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    """subprocess.run, but in its own process group so a timeout also ends the backend's workers."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace", env=env, **group)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if WINDOWS:
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            try:
                proc.kill()
            except OSError:
                pass
            try:
                # A surviving descendant may still hold an inherited pipe open.
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _run_backend(name: str, argv: list[str]) -> dict:
    """Run one backend script; return {ok, data|error, exit}. Exit 1 + JSON = partial."""
    b = BACKENDS[name]
    if not b["script"].is_file():
        return backend_failure(name, f"backend script missing: {b['script']}", code="BACKEND_MISSING", script=str(b["script"]))
    try:
        timeout = int(os.environ.get("AGENT_SESSIONS_TIMEOUT", str(BACKEND_TIMEOUT)))
    except ValueError as err:
        raise CliError("CLI_INPUT_ERROR", "AGENT_SESSIONS_TIMEOUT must be an integer", exit_code=2,
                       next_command="agent-sessions doctor", details={"argument": "AGENT_SESSIONS_TIMEOUT"}) from err
    if timeout <= 0:
        raise CliError("CLI_INPUT_ERROR", "AGENT_SESSIONS_TIMEOUT must be > 0", exit_code=2,
                       next_command="agent-sessions doctor", details={"argument": "AGENT_SESSIONS_TIMEOUT"})
    try:
        p = spawn_backend([sys.executable, "-B", str(b["script"]), *argv], timeout)
    except subprocess.TimeoutExpired:
        return backend_failure(name, f"timeout after {timeout}s", code="BACKEND_TIMEOUT")
    except OSError as err:
        return backend_failure(name, str(err))
    # Claude Code sends its entire error object on stderr. Never let diagnostics
    # override valid stdout, or promote stderr to a successful response.
    for stream, raw in enumerate((p.stdout, p.stderr) if p.returncode else (p.stdout,)):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            break
    else:
        return backend_failure(name, (p.stderr or p.stdout).strip() or "Backend returned no JSON object", p.returncode)
    if p.returncode not in (0, 1) or data.get("error") or stream == 1:
        nested = data.get("error")
        info = {**data, **nested} if isinstance(nested, dict) else data
        code = info.get("code")
        if code not in ("SESSION_AMBIGUOUS", "SESSION_NOT_FOUND", "SESSION_IDENTITY_UNCONFIRMED",
                        "READ_OUT_OF_RANGE", "BACKEND_TIMEOUT", "BACKEND_MISSING"):
            code = "BACKEND_ERROR"
        message = nested or data.get("message") or p.stderr or str(data)
        return backend_failure(name, message, p.returncode, raw=raw, code=code, backend_error=info)
    return {"ok": True, "exit": p.returncode, "partial": p.returncode == 1 or bool(data.get("partial")), "data": data}


def fan_out(jobs: dict[str, list[str]]) -> dict[str, dict]:
    with ThreadPoolExecutor(max_workers=len(jobs) or 1) as ex:
        futures = {n: ex.submit(run_backend, n, argv) for n, argv in jobs.items()}
        return {n: f.result() for n, f in futures.items()}


# Options that take free text, which may itself start with "-" (a keyword such as --encode).
FREE_TEXT_FLAGS = ("--query", "--title", "--workspace")


def opt_value(flag: str, value) -> list[str]:
    """`flag value`, or `flag=value` when the value starts with "-" so argparse cannot take it for an option."""
    value = str(value)
    return [f"{flag}={value}"] if value.startswith("-") else [flag, value]


def query_tokens(query) -> list[str]:
    """The search keyword as public command tokens: positional, or `--query=...` when it starts with "-"."""
    query = str(query)
    return [f"--query={query}"] if query.startswith("-") else [query]


def filter_args(name: str, a) -> list[str]:
    b = BACKENDS[name]
    argv = []
    if getattr(a, "title", None):
        argv += opt_value("--title", a.title)
    if getattr(a, "workspace", None):
        argv += opt_value(b["workspace_flag"], a.workspace)
    if getattr(a, "since", None):
        argv += ["--since", bound_time(a.since)]
    if getattr(a, "until", None):
        argv += ["--until", bound_time(a.until)]
    return argv


def norm_session(name: str, s: dict, a=None) -> dict:
    ws = first(s, "workspace", "cwd")
    if ws is None and isinstance(s.get("workspaces"), list) and s["workspaces"]:
        ws = s["workspaces"][0]
    sid = first(s, "session_id", "id")
    return {
        "platform": name,
        "session_id": sid,
        "title": first(s, "title", "name", "preview"),
        "last_activity": iso_time(first(s, "last_activity", "updated_at_ms", "updated_at")),
        "workspace": ws,
        "messages": first(s, "total_messages", "step_count"),
        "source_path": first(s, "source_path", "rollout_path", "transcript_path"),
        "read": public_command(["read", f"{name}:{sid}"], a),
    }


def norm_message(m: dict, name=None, sid=None, a=None) -> dict:
    out = {
        "index": first(m, "message_index", "index", "step_index", "ordinal"),
        "role": m.get("role"),
        "time": iso_time(first(m, "time", "created_at", "created_at_ms")),
        "text": first(m, "text", "snippet", "excerpt") or "",
    }
    if m.get("phase"):
        out["phase"] = m["phase"]
    for key in ("char_offset", "original_chars"):
        if key in m:
            out[key] = m[key]
    truncated = bool(m["has_more_chars"]) if "has_more_chars" in m else bool(m.get("truncated"))
    if truncated:
        out["truncated"] = True
        if m.get("next_char_offset") is not None:
            out["next_char_offset"] = m["next_char_offset"]
        if name and sid and out["index"] is not None:
            caps = BACKENDS[name]["read_flags"]
            tokens = ["read", f"{name}:{sid}"]
            tokens += ["--ordinal", out["index"]] if "ordinal" in caps else ["--offset", out["index"], "--limit", 1]
            if "char_offset" in caps and m.get("next_char_offset") is not None:
                tokens += ["--char-offset", m["next_char_offset"], "--max-chars", 12000]
            else:
                tokens += ["--max-chars", max(20000, (getattr(a, "max_chars", 4000) or 4000) * 2, m.get("original_chars") or 0)]
            if getattr(a, "commentary", False):
                tokens.append("--commentary")
            out["next_command"] = public_command(tokens, a)
    if m.get("images"):
        out["images"] = len(m["images"])
    return out


def sort_key(item: dict):
    return item.get("last_activity") or ""


def backend_error(name, r, a=None, sid=None) -> CliError:
    code = r.get("code", "BACKEND_ERROR")
    details = dict(r.get("details") or {})
    message = rewrite_backend_text(r["error"], a, name, sid)
    command = public_command(["doctor", "-p", name], a)
    hint = None
    if code == "BACKEND_TIMEOUT":
        retry = retry_command(a) if a else public_command(["doctor", "-p", name])
        hint = f"Run `AGENT_SESSIONS_TIMEOUT=600 {retry}`; narrow search with --recent-only, -p or --since."
    elif details.get("backend_error", {}).get("hint"):
        hint = rewrite_backend_text(details["backend_error"]["hint"], a, name, sid)
    backend_next = details.get("backend_error", {}).get("next_command")
    if backend_next:
        rewritten = rewrite_backend_text(backend_next, a, name, sid)
        if rewritten.startswith("agent-sessions "):
            command = rewritten
    elif hint:
        embedded = re.search(r"`(agent-sessions [^`]+)`", hint)
        if embedded:
            command = embedded[1]
    if "raise --max-chars" in r["error"] and sid:
        command = public_command(["read", f"{name}:{sid}", "--max-chars", 20000], a)
    return CliError(code, message, hint=hint, next_command=command, details=details,
                    exit_code=3 if code.startswith("SESSION_") else 2 if code == "READ_OUT_OF_RANGE" else 1)


def platform_status(name: str, r: dict, extra: dict | None = None, a=None) -> dict:
    st = {"platform": name, "ok": r["ok"], "elapsed_s": r.get("elapsed_s")}
    if not r["ok"]:
        err = to_error_payload(backend_error(name, r, a), a, [])
        st["error"] = err["message"]
        st.update({key: err[key] for key in ("code", "hint", "next_command", "details") if key in err})
        st.update({"warnings": [], "errors": [], "warnings_omitted": 0, "errors_omitted": 0})
        return st
    d = r["data"]
    if r.get("partial") or d.get("partial"):
        st["partial"] = True
    cov = d.get("coverage") or {}
    for k in ("sessions_available", "sessions_attempted", "complete", "files_scanned"):
        if k in cov:
            st[k] = cov[k]
    if "scanned_files" in d:
        st["files_scanned"] = d["scanned_files"]
    for key, code in (("warnings", "BACKEND_WARNING"), ("errors", "BACKEND_ERROR")):
        rows = diagnostics(d.get(key), code, a)
        st[key] = rows[:3]
        st[key + "_omitted"] = max(0, len(rows) - 3)
    if cov.get("complete") is False:
        st["partial"] = True
    if extra:
        st.update(extra)
    return st


def platform_summary(rows, a):
    failed = [r["platform"] for r in rows if not r["ok"]]
    partial = [r["platform"] for r in rows if r.get("partial")]
    if rows and len(failed) == len(rows):
        raise CliError("BACKEND_UNAVAILABLE", "All selected platforms failed", next_command=public_command(["doctor"], a),
                       details={"platforms": rows})
    return {"failed_platforms": failed, "partial_platforms": partial, "complete": not failed and not partial,
            "status": "partial" if failed else "ok"}


def validate_filters(a):
    for key in ("since", "until"):
        value = getattr(a, key, None)
        if value is not None:
            try:
                bound_time(value)
            except CliError as err:
                err.details["argument"] = "--" + key
                raise


def widen_command(a):
    tokens = ["list"]
    if getattr(a, "platform", None):
        tokens += ["-p", a.platform]
    return public_command(tokens, a)


# ---------------------------------------------------------------- commands
def cmd_doctor(a):
    names = parse_platforms(a.platform)
    jobs = {n: (["doctor"] if BACKENDS[n]["doctor"] else ["list", "--limit", "1"]) for n in names}
    res = fan_out(jobs)
    rows = []
    for n in names:
        r = res[n]
        row = {**platform_status(n, r, a=a), "script": str(BACKENDS[n]["script"])}
        if r["ok"]:
            d = r["data"]
            row["root"] = d.get("root")
        rows.append(row)
    return {"command": "doctor", "platforms": rows, **platform_summary(rows, a)}


def cmd_list(a):
    names = parse_platforms(a.platform)
    validate_filters(a)
    jobs = {n: ["list", "--limit", str(a.limit + 1), *filter_args(n, a)] for n in names}
    res = fan_out(jobs)
    sessions, status = [], []
    for n in names:
        r = res[n]
        if r["ok"]:
            d = r["data"]
            items = d.get(BACKENDS[n]["list_key"]) or []
            sessions += [norm_session(n, s, a) for s in items]
            status.append(platform_status(n, r, {"total": first(d, "total", "total_matches"), "returned": len(items)}, a))
        else:
            status.append(platform_status(n, r, a=a))
    sessions.sort(key=sort_key, reverse=True)
    more = len(sessions) > a.limit or any((p.get("total") or 0) > p.get("returned", 0) for p in status if p["ok"])
    out = {"command": "list", "returned": min(len(sessions), a.limit), "limit": a.limit,
           "has_more": more, "truncated": more, "sessions": sessions[: a.limit], "platforms": status, **platform_summary(status, a)}
    if not sessions:
        out.update(hint=f"Widen the filters: `{widen_command(a)}`.", next_command=widen_command(a))
    return out


def cmd_search(a):
    names = parse_platforms(a.platform)
    validate_filters(a)
    if not a.query.strip():
        raise CliError("CLI_INPUT_ERROR", "Query must contain a non-space character", exit_code=2,
                       details={"argument": "--query"}, next_command=public_command(["search", "CDN"], a))
    per = str(a.limit + a.offset)
    jobs = {}
    for n in names:
        argv = ["search", *opt_value("--query", a.query), "--group-by-session", "--limit", per,
                "--max-chars", str(a.max_chars), *filter_args(n, a)]
        if a.full_scan:
            argv += BACKENDS[n]["search_extra"]
        jobs[n] = argv
    res = fan_out(jobs)
    results, status = [], []
    for n in names:
        r = res[n]
        if not r["ok"]:
            status.append(platform_status(n, r, a=a))
            continue
        d = r["data"]
        items = d.get("results") if "results" in d else d.get("matches") or []
        for it in items:
            row = norm_session(n, it, a)
            row["title_match"] = bool(it.get("title_match"))
            row["hits"] = first(it, "message_matches", "matching_messages") or 0
            snips = it.get("snippets") or it.get("excerpts") or []
            row["snippets"] = [norm_message(s, n, row["session_id"], a) for s in snips[:3]]
            results.append(row)
        status.append(platform_status(n, r, {"matched_sessions": first(d, "matched_sessions", "total_matched_sessions", "total", "total_matches"), "returned": len(items)}, a))
    results.sort(key=sort_key, reverse=True)
    page = results[a.offset: a.offset + a.limit]
    # Resolve ordinals to sections inside this CLI call, never ask the Agent to count.
    def attach_sections(row):
        if not row["snippets"]:
            return
        try:
            c = load_conversation(row["platform"], row["session_id"], a, clean_injected=False)
            by_index = {m["index"]: m["section"] for m in c["messages"]}
            for snippet in row["snippets"]:
                snippet["section"] = by_index.get(snippet["index"])
                if snippet["section"] is not None:
                    snippet["read_section"] = public_command(["read", f"{row['platform']}:{row['session_id']}",
                                                              "--section", snippet["section"]], a)
        except CliError as err:
            for snippet in row["snippets"]:
                snippet["section"] = None
            row["section_warning"] = {"code": err.code, "message": err.message}
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(attach_sections, page))
    known = all(p["ok"] and p.get("matched_sessions") is not None for p in status)
    matched = sum(p["matched_sessions"] for p in status) if known else None
    more = len(results) > a.offset + a.limit or any((p.get("matched_sessions") or 0) > p.get("returned", 0) for p in status if p["ok"])
    next_offset = a.offset + len(page) if more and page else None
    out = {"command": "search", "query": a.query, "full_scan": a.full_scan,
            "total": len(results), "offset": a.offset, "returned": len(page),
            "matched_sessions": matched, "limit": a.limit, "has_more": more, "next_offset": next_offset,
            "results": page, "platforms": status, **platform_summary(status, a)}
    if next_offset is not None:
        tokens = ["search", *query_tokens(a.query), "--offset", next_offset, "--limit", a.limit, "--max-chars", a.max_chars]
        for key in ("platform", "title", "workspace", "since", "until"):
            if getattr(a, key, None):
                tokens += opt_value("--" + key, getattr(a, key))
        if not a.full_scan:
            tokens.append("--recent-only")
        out["next_command"] = public_command(tokens, a)
    elif not page:
        out.update(hint=f"Try fewer keywords or drop --since/--workspace; browse `{widen_command(a)}`.", next_command=widen_command(a))
    return out


def read_argv(name: str, sid: str, a, offset=None, limit=None, head=None, tail=None) -> list[str]:
    caps = BACKENDS[name]["read_flags"]
    check_read_options(name, sid, a)
    argv = ["read", "--session", sid, "--max-chars", str(a.max_chars)]
    if head is not None or tail is not None:
        if head is not None:
            argv += ["--head", str(head)]
        if tail is not None:
            argv += ["--tail", str(tail)]
    else:
        argv += ["--offset", str(offset or 0), "--limit", str(limit)]
    if a.ordinal is not None:
        argv = ["read", "--session", sid, "--max-chars", str(a.max_chars)]
        # DSH / Claude Code index messages by position, so ordinal == offset there.
        argv += ["--ordinal", str(a.ordinal)] if "ordinal" in caps else ["--offset", str(a.ordinal), "--limit", "1"]
    if a.char_offset is not None:
        argv += ["--char-offset", str(a.char_offset)]
    if a.commentary:
        argv += ["--commentary"]
    return argv


def check_read_options(name, sid, a):
    for key in ("char_offset", "commentary"):
        enabled = getattr(a, key, None) is not None if key == "char_offset" else getattr(a, key, False)
        if enabled and key not in BACKENDS[name]["read_flags"]:
            flag = "--" + key.replace("_", "-")
            if key == "char_offset":
                command = public_command(["read", f"{name}:{sid}", "--offset", a.ordinal if a.ordinal is not None else a.offset or 0,
                                          "--limit", 1, "--max-chars", max(20000, a.max_chars)], a)
            else:
                command = retry_command(a, omit=(flag,)) if getattr(a, "_argv", None) else public_command(["read", f"{name}:{sid}"], a)
            raise CliError("READ_OPTION_UNSUPPORTED", f"{name} read does not support {flag}", next_command=command,
                           details={"platform": name, "option": flag,
                                    "supported_platforms": [n for n, b in BACKENDS.items() if key in b["read_flags"]]}, exit_code=2)


def display_value(value, limit):
    if not isinstance(value, str):
        return None
    clean = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", value).split())
    return (clean if len(clean) <= limit else clean[:limit-1] + "…") or None


def candidate_command(a, command, platform, sid):
    tokens = [command, f"{platform}:{sid}"]
    if getattr(a, "section", None) is not None:
        tokens += opt_value("--section", a.section)
    if getattr(a, "keep_injected", False):
        tokens.append("--keep-injected")
    if command == "export":
        if a.output is not None:
            tokens.append("--output=" + a.output)
    elif getattr(a, "command", "read") == "read":
        for key in ("head", "tail", "offset", "limit", "ordinal", "char_offset"):
            value = getattr(a, key, None)
            if value is not None:
                tokens += ["--" + key.replace("_", "-"), str(value)]
        if getattr(a, "_max_chars_explicit", False):
            tokens += ["--max-chars", str(a.max_chars)]
        if getattr(a, "raw", False):
            tokens.append("--raw")
        if getattr(a, "commentary", False) and "commentary" in BACKENDS[platform]["read_flags"]:
            tokens.append("--commentary")
    if getattr(a, "text", False):
        tokens.append("--text")
    elif json_mode(a) and (command == "read" or getattr(a, "_json_explicit", False)):
        tokens.append("--json")
    return "agent-sessions " + shlex.join(tokens)


def ambiguity_candidates(name, r, a):
    if r["ok"]:
        candidates = [r["data"].get("session") or r["data"]]
    else:
        backend = r.get("details", {}).get("backend_error", {})
        candidates = backend.get("candidates")
        if not isinstance(candidates, list):
            match = re.search(r"(?:Ambiguous session prefix|ID prefix is ambiguous|session selector matched \d+ logs):\s*(.*)",
                              r["error"], re.I | re.S)
            ids = [item.strip().strip("'\"") for item in match[1].split(",")] if match else []
            candidates = [sid for sid in ids if re.fullmatch(r"[\w.-]+", sid)]
    rows = {}
    for candidate in candidates:
        meta = candidate if isinstance(candidate, dict) else {"id": candidate}
        session = norm_session(name, meta)
        sid = session["session_id"]
        if not isinstance(sid, str) or not sid.strip():
            continue
        if sid in rows:
            row = rows[sid]
            row.update(status="multiple_sources", source_count=row.get("source_count", 1) + 1)
            continue
        row = rows[sid] = dict(platform=name, session_id=sid, last_activity=session["last_activity"],
                               title=display_value(session["title"], 160), workspace=display_value(session["workspace"], 400))
        if meta.get("status") in ("multiple_sources", "identity_conflict", "missing_body", "metadata_error"):
            row["status"] = meta["status"]
            for key in ("source_count", "header_id"):
                if key in meta:
                    row[key] = meta[key]
            if meta.get("source_dirs"):
                row["source_dirs"] = [display_value(path, 400) for path in meta["source_dirs"]]
        elif meta.get("has_transcript") is False:
            row["status"] = "missing_body"
    return list(rows.values())


def ambiguity_error(a, sid, probe):
    platforms, failed, candidates = [], [], []
    total, truncated, known = 0, False, True
    for name, result in probe.items():
        if not result["ok"] and result.get("code") != "SESSION_AMBIGUOUS":
            if result.get("code") != "SESSION_NOT_FOUND":
                failed.append(name)
            continue
        platforms.append(name)
        rows = ambiguity_candidates(name, result, a)
        candidates.extend(rows)
        if result["ok"]:
            total += 1
            continue
        info = result.get("details", {}).get("backend_error", {})
        count = info.get("total_candidates")
        if isinstance(count, int) and count >= len(rows):
            total += count
            truncated |= count > len(rows)
        else:
            known = False
        truncated |= bool(info.get("candidates_truncated")) or (len(rows) >= 10 and count is None)

    # Stable secondary order also covers candidates with no usable timestamp.
    candidates.sort(key=lambda c: (c["platform"], c["session_id"]))
    candidates.sort(key=sort_key, reverse=True)
    truncated |= len(candidates) > 10
    shown = candidates[:10]
    omitted = []
    for row in shown:
        if "status" in row:
            continue
        name = row["platform"]
        row["read"] = candidate_command(a, "read", name, row["session_id"])
        if getattr(a, "command", None) == "export":
            row["export"] = candidate_command(a, "export", name, row["session_id"])
        if getattr(a, "commentary", False) and "commentary" not in BACKENDS[name]["read_flags"]:
            if name not in omitted:
                omitted.append(name)

    details = dict(candidates=shown, total_candidates=total if known else None, candidates_truncated=truncated)
    hint = ("Choose by title, time and workspace in details.candidates and run only the matching agent-sessions command. "
            "If unsure, use a longer ID prefix or restrict the platform. The list command only shows recent sessions.")
    if shown and not any("read" in row for row in shown):
        hint = ("Check the source status and directories in details.candidates before retrying. "
                "The agent-sessions list command only shows recent sessions.")
    if truncated or not known:
        hint += " Only known candidates are shown. Narrow the results with a longer prefix."
    if omitted:
        hint += " Omitted unsupported --commentary for " + ", ".join(omitted) + "."
    if failed:
        details["failed_platforms"] = failed
        hint += " Could not check: " + ", ".join(failed) + "."
    command = public_command(["list", "-p", ",".join(platforms)], a)
    if getattr(a, "text", False):
        command += " --text"
    return CliError("SESSION_AMBIGUOUS", f"ID prefix is ambiguous: {display_value(sid, 160)}", hint=hint,
                    next_command=command, details=details, exit_code=3)


def resolve(a) -> tuple[str, str, dict]:
    """Find which platform owns the ID. Returns (platform, id, probe data)."""
    forced, sid = split_platform_id(a.session)
    if not sid.strip():
        raise CliError("CLI_INPUT_ERROR", "Session ID must not be blank", details={"argument": "--session"}, exit_code=2)
    selected = parse_platforms(a.platform)
    names = [forced] if forced else selected
    probe = fan_out({n: ["read", "--session", sid, "--offset", "0", "--limit", "1", "--max-chars", "1"] for n in names})
    hits = {n: r for n, r in probe.items() if r["ok"]}
    if len(hits) > 1 or any(r.get("code") == "SESSION_AMBIGUOUS" for r in probe.values()):
        raise ambiguity_error(a, sid, probe)
    for name, result in probe.items():
        if result.get("code") == "SESSION_IDENTITY_UNCONFIRMED":
            raise backend_error(name, result, a, sid)
    if not hits:
        failed = [n for n in names if probe[n].get("code") != "SESSION_NOT_FOUND"]
        if failed:
            if len(names) == 1:
                raise backend_error(names[0], probe[names[0]], a, sid)
            raise CliError("BACKEND_UNAVAILABLE", "Session detection could not complete", next_command=public_command(["doctor"], a),
                           details={"platforms": [platform_status(n, probe[n], a=a) for n in names]})
        details = {"tried": {n: {"code": r.get("code", "BACKEND_ERROR"), "message": rewrite_backend_text(r["error"], a, n, sid)} for n, r in probe.items()}}
        if not forced and ":" in a.session:
            details.update(unrecognized_prefix=a.session.split(":", 1)[0], valid_prefixes=list(BACKENDS), aliases=ALIASES)
        raise CliError("SESSION_NOT_FOUND", f"session not found: {sid}", next_command=public_command(["search", sid], a), details=details, exit_code=3)
    name = next(iter(hits))
    data = dict(hits[name]["data"])
    if hits[name].get("partial"):
        data["partial"] = True
    meta = data.get("session") or data
    return name, first(meta, "session_id", "id") or sid, data


def total_of(d: dict):
    s = d.get("session") if isinstance(d.get("session"), dict) else {}
    total = first(d, "total_messages", "total")
    return total if total is not None else first(s, "total_messages", "step_count")


def read_range_error(name, sid, a, total, message):
    if a.char_offset is not None and "char-offset" in message:
        command = retry_command(a, updates={"--char-offset": 0})
    else:
        command = public_command(["read", f"{name}:{sid}", "--offset", max(0, (total or 0) - 20), "--limit", 20,
                                  "--max-chars", a.max_chars], a)
        if a.commentary:
            command = public_command(shlex.split(command)[1:] + ["--commentary"], a)
    return CliError("READ_OUT_OF_RANGE", message, next_command=command,
                    details={"total_messages": total}, exit_code=2)


def load_conversation(name, sid, a, *, clean_injected=True):
    """Scan internally once for a complete directory; only selected bodies reach the caller."""
    argv = ["read", "--session", sid, "--offset", "0", "--limit", "2147483647",
            "--max-chars", "2147483647"]
    if "commentary" in BACKENDS[name]["read_flags"]:
        argv.append("--commentary")
    r = run_backend(name, argv)
    if not r["ok"]:
        if r.get("code") == "SESSION_AMBIGUOUS":
            raise CliError("SESSION_IDENTITY_UNCONFIRMED", "Multiple sources appeared while reading",
                           details={"platform": name, "session_id": sid}, exit_code=3)
        raise backend_error(name, r, a, sid)
    d = r["data"]
    meta = d.get("session") if isinstance(d.get("session"), dict) else d
    if first(meta, "session_id", "id") != sid:
        raise CliError("SESSION_IDENTITY_UNCONFIRMED", "Session identity changed while reading",
                       details={"platform": name, "session_id": sid}, exit_code=3)
    messages = [norm_message(m) for m in d.get("messages") or []
                if m.get("role") in ("user", "assistant")]
    warnings = diagnostics(d.get("warnings"), a=a)
    errors = diagnostics(d.get("errors"), "BACKEND_ERROR", a)
    source = d.get("source") or {}
    coverage = d.get("coverage") or {}
    source_complete = not (r.get("partial") or d.get("partial") or errors
                           or source.get("source_complete") is False
                           or coverage.get("complete") is False
                           or coverage.get("total_is_exact") is False
                           or any(m.get("truncated") or m.get("char_offset") for m in messages)
                           or (total_of(d) is not None and total_of(d) != len(messages)))
    previews = None
    if clean_injected and not getattr(a, "keep_injected", False):
        previews = []
        for message in messages:
            message["text"], preview = CONVERSATION.body_and_preview(message["text"])
            previews.append(preview)
    directory = CONVERSATION.make_sections(messages, previews=previews)
    for section in directory:
        section["read_command"] = public_command(["read", f"{name}:{sid}", "--section", section["section"]], a)
    return dict(data=d, meta=meta, messages=messages, directory=directory, warnings=warnings,
                errors=errors, source_complete=source_complete)


def section_selection(value, conversation, a):
    try:
        return CONVERSATION.select_sections(value, conversation["directory"])
    except (ValueError, IndexError) as err:
        code = "READ_OUT_OF_RANGE" if isinstance(err, IndexError) else "CLI_INPUT_ERROR"
        raise CliError(code, str(err), details={"argument": "--section",
                       "available_sections": [row["section"] for row in conversation["directory"]]},
                       next_command=public_command(["read", a.session], a), exit_code=2) from err


def validate_read_selection(a):
    section = getattr(a, "section", None)
    if a.head == 0 and a.tail == 0:
        raise CliError("CLI_INPUT_ERROR", "--head and --tail cannot both be zero", exit_code=2)
    if (section is not None and any(v is not None for v in (a.head, a.tail, a.offset, a.limit, a.ordinal, a.char_offset))
            or (a.head is not None or a.tail is not None) and any(v is not None for v in (a.offset, a.limit, a.ordinal, a.char_offset))
            or a.ordinal is not None and (a.offset is not None or a.limit is not None)):
        raise CliError("CLI_INPUT_ERROR", "Choose one of --section, --head/--tail, --offset/--limit or --ordinal", exit_code=2)
    if a.char_offset is not None and a.ordinal is None and a.limit != 1:
        raise CliError("CLI_INPUT_ERROR", "--char-offset requires --ordinal or --offset with --limit 1", exit_code=2)


def cmd_read(a):
    parse_platforms(a.platform)
    validate_read_selection(a)
    forced, input_sid = split_platform_id(a.session)
    if forced:
        check_read_options(forced, input_sid, a)
    name, sid, probe = resolve(a)
    check_read_options(name, sid, a)
    c = load_conversation(name, sid, a)
    items = c["messages"]
    total = len(items)
    total_chars = sum(len(m["text"]) for m in items)
    short_session = c["source_complete"] and total <= 12 and total_chars <= 12000
    section = getattr(a, "section", None)
    sampled = a.offset is None and a.limit is None and a.ordinal is None and section is None
    default = sampled and a.head is None and a.tail is None
    maximum = a.max_chars
    if default and short_session:
        mode, positions = "full", list(range(total))
        if maximum == 4000 and not getattr(a, "_max_chars_explicit", False):
            maximum = 12000
    elif sampled:
        head, tail = (4, 8) if default else (a.head or 0, a.tail or 0)
        mode = "sample"
        positions = sorted(set(range(min(head, total))) | set(range(max(0, total-tail), total)))
    elif section is not None:
        mode = "section"
        selected = section_selection(section, c, a)
        positions = [m["position"] for m in items if m["section"] in selected]
    elif a.ordinal is not None:
        mode = "page"
        positions = [m["position"] for m in items if m["index"] == a.ordinal]
        if len(positions) != 1:
            raise read_range_error(name, sid, a, total, "Ordinal absent or ambiguous in selected scope")
    else:
        mode = "page"
        offset = a.offset or 0
        if offset >= total and (total or offset):
            raise read_range_error(name, sid, a, total, f"Message offset {offset} is out of range")
        positions = list(range(offset, min(total, offset + (a.limit or 20))))
    messages = []
    for position in positions:
        m = dict(items[position])
        text = m["text"]
        offset = a.char_offset or 0
        if offset > len(text):
            raise read_range_error(name, sid, a, total, f"char-offset exceeds message length ({len(text)})")
        end = min(len(text), offset + maximum)
        m.update(text=text[offset:end], char_offset=offset, original_chars=len(text),
                 truncated=end < len(text), next_char_offset=end if end < len(text) else None)
        if end < len(text):
            m["next_command"] = public_command(["read", f"{name}:{sid}", "--ordinal", m["index"],
                                                "--char-offset", end, "--max-chars", maximum], a)
        messages.append(m)
    unread = CONVERSATION.unread_ranges(total, positions)
    complete = c["source_complete"] and not unread and all(not m["truncated"] and m["char_offset"] == 0 for m in messages)
    next_offset = None
    if mode == "sample" and unread:
        next_offset = unread[0]["start"]
    elif mode == "page" and a.ordinal is None:
        end_position = (a.offset or 0) + len(positions)
        if end_position < total:
            next_offset = end_position
    session = norm_session(name, c["meta"], a)
    session["messages"] = total
    out = dict(command="read", platform=name, session=session, mode=mode, returned=len(messages),
               total_chars=total_chars, short_session=short_session, directory=c["directory"],
               omitted_messages=total-len(messages), next_offset=next_offset,
               has_more=next_offset is not None or any(m["truncated"] for m in messages),
               complete=complete, partial=not c["source_complete"],
               status="ok" if c["source_complete"] else "partial", messages=messages,
               warnings=c["warnings"], errors=c["errors"],
               coverage=dict(source_complete=c["source_complete"], directory_complete=c["source_complete"],
                             read_positions=positions, unread_ranges=unread,
                             truncated_messages=[dict(index=m["index"], position=m["position"],
                                                      char_offset=m["char_offset"], next_char_offset=m["next_char_offset"],
                                                      original_chars=m["original_chars"])
                                                 for m in messages if m["truncated"] or m["char_offset"]]))
    if next_offset is not None:
        out["next_command"] = public_command(["read", f"{name}:{sid}", "--offset", next_offset,
                                              "--limit", a.limit or 20, "--max-chars", maximum], a)
    if not c["source_complete"] and not out["warnings"] and not out["errors"]:
        out["warnings"].append(dict(code="SOURCE_INCOMPLETE", message="Source could not be read completely; directory and counts cover available messages only"))
    if a.raw:
        out["raw"] = c["data"]
    return out


def cmd_export(a):
    name, sid, _ = resolve(a)
    c = load_conversation(name, sid, a)
    if not c["source_complete"]:
        raise CliError("EXPORT_INCOMPLETE", "Source is incomplete; export was not written",
                       details={"warnings": c["warnings"], "errors": c["errors"]},
                       next_command=public_command(["read", f"{name}:{sid}"], a))
    selected = section_selection(a.section, c, a) if a.section is not None else [s["section"] for s in c["directory"]]
    messages = [m for m in c["messages"] if m["section"] in selected]
    markdown = CONVERSATION.markdown(messages)
    out = dict(command="export", platform=name, session_id=sid, sections=selected,
               returned=len(messages), body_chars=sum(len(m["text"]) for m in messages))
    if a.output:
        path = Path(a.output).expanduser().resolve()
        try:
            # Exclusive creation keeps existing histories and exports untouched.
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(markdown)
        except OSError as err:
            raise CliError("EXPORT_WRITE_FAILED", f"Cannot write export: {err}",
                           details={"output": str(path)}, hint="Choose a new writable output file") from err
        out["output_path"] = str(path)
    else:
        out["markdown"] = markdown
    return out


# ---------------------------------------------------------------- skill management
CMD_MARKER = ":: managed-by: agent-sessions"
FALLBACK_MARKER = ".agent-sessions-symlink-fallback"


def windows_symlink_unavailable(exc: OSError) -> bool:
    return WINDOWS and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (1314, 1, 5))


def same_resolved(path: Path, expected: Path) -> bool:
    try:
        return path.resolve(strict=True) == expected.resolve(strict=True)
    except OSError:
        return False


def is_managed_skill_dir(path: Path) -> bool:
    return (not path.is_symlink() and path.is_dir()
            and (path / "SKILL.md").is_file() and (path / "scripts" / "agent_sessions.py").is_file())


def default_skill_name(src_root: Path) -> str:
    skill_md = src_root / "SKILL.md"
    if not skill_md.is_file():
        raise CliError("SKILL_SOURCE_MISSING", f"SKILL.md not found in {src_root}",
                       next_command="agent-sessions skill --help", details={"source": str(src_root)})
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"\A---\s*\n(.*?)\n---", text, re.S)
    if m:
        nm = re.search(r"(?m)^name:\s*(.+?)\s*$", m.group(1))
        if nm:
            cleaned = nm.group(1).strip().strip("\"'")
            if cleaned:
                return cleaned
    return src_root.name or "agent-sessions"


def resolve_skill_name(raw: str | None, src_root: Path) -> str:
    default = default_skill_name(src_root)
    name = default if raw is None else raw.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or any(c.isspace() for c in name):
        raise CliError("CLI_INPUT_ERROR", f"Invalid skill name: {raw!r}",
                       next_command="agent-sessions skill install", details={"argument": "--name"}, exit_code=2)
    return name


def copy_skill_tree(src: Path, dst: Path):
    dst.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".DS_Store")
    for fname in ("SKILL.md", "README.md", "LICENSE"):
        fp = src / fname
        if fp.is_file():
            shutil.copy2(fp, dst / fname)
    for dname in ("scripts", "backends"):
        dp = src / dname
        if dp.is_dir():
            shutil.copytree(dp, dst / dname, dirs_exist_ok=True, ignore=ignore)
    entry = dst / "scripts" / "agent_sessions.py"
    if entry.is_file():
        entry.chmod(entry.stat().st_mode | 0o111)


def inspect_skill_target(platform: str, skill_name: str, src_root: Path) -> dict:
    cfg = SKILL_TARGETS[platform]
    detected = any((HOME / r).exists() for r in cfg["roots"])
    target = HOME / cfg["skills_dir"] / skill_name
    base = {"platform": platform, "detected": detected, "path": str(target)}
    if not os.path.lexists(target):
        return {**base, "ok": True, "installed": False, "mode": None, "action": "not_installed"}
    if not target.is_symlink() and same_resolved(target, src_root):
        return {**base, "ok": True, "detected": True, "installed": True, "mode": "source", "action": "installed", "source": str(src_root)}
    if target.is_symlink():
        points_to = str(os.readlink(target))
        if same_resolved(target, src_root):
            return {**base, "ok": True, "detected": True, "installed": True, "mode": "symlink", "action": "installed", "source": str(src_root)}
        mode = "broken_symlink" if not target.exists() else "foreign_symlink"
        return {**base, "ok": False, "detected": True, "installed": False, "mode": mode, "action": "conflict",
                "points_to": points_to, "reason": f"existing symlink points to {points_to}"}
    if is_managed_skill_dir(target):
        return {**base, "ok": True, "detected": True, "installed": True, "mode": "copy", "action": "installed"}
    return {**base, "ok": False, "detected": True, "installed": False, "mode": "conflict", "action": "conflict",
            "reason": "non-agent-sessions path already exists"}


def windows_launcher_target(path: Path) -> Path | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    if CMD_MARKER in lines:
        for line in lines:
            match = re.fullmatch(r'"[^"\r\n]+" -B "([^"\r\n]+)" %\*', line)
            if match:
                target = Path(match[1].replace("%%", "%"))
                if target.is_absolute():
                    return target
    return None


def write_windows_launcher(path: Path, script: Path):
    python = sys.executable.replace("%", "%%")
    script_arg = str(script).replace("%", "%%")
    lines = ["@echo off", CMD_MARKER, "setlocal DisableDelayedExpansion", 'set "PYTHONUTF8=1"']
    command = f'"{python}" -B "{script_arg}" %*'
    if not command.isascii():
        # cmd reads batch files using the console code page. Restore it for the caller.
        lines.extend(['set "AGENT_SESSIONS_CODEPAGE="',
                      '''for /f "tokens=2 delims=:" %%P in ('chcp') do set "AGENT_SESSIONS_CODEPAGE=%%P"''',
                      "chcp 65001 >nul", command,
                      "if defined AGENT_SESSIONS_CODEPAGE call :restore_codepage %errorlevel%",
                      "exit /b %errorlevel%", ":restore_codepage",
                      "chcp %AGENT_SESSIONS_CODEPAGE% >nul", "exit /b %1"])
    else:
        lines.extend([command, "exit /b %errorlevel%"])
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\r\n", dir=path.parent,
                                         delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write("\n".join(lines) + "\n")
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def inspect_bin_target(bin_dir: Path, src_script: Path, copy_dirs=()) -> dict:
    bin_path = bin_dir / ("agent-sessions.cmd" if WINDOWS else "agent-sessions")
    path_entries = [Path(p).expanduser() for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    in_path = any(p == bin_dir or same_resolved(p, bin_dir) for p in path_entries)
    base = {"path": str(bin_path), "bin_dir": str(bin_dir), "in_path": in_path}
    if not os.path.lexists(bin_path):
        return {**base, "ok": True, "installed": False, "mode": None, "action": "not_installed"}
    if WINDOWS:
        target = windows_launcher_target(bin_path)
        if target is not None:
            if same_resolved(target, src_script) or any(
                is_managed_skill_dir(root) and same_resolved(target, root / "scripts" / "agent_sessions.py")
                for root in copy_dirs
            ):
                return {**base, "ok": True, "installed": True, "mode": "cmd", "action": "installed", "source": str(target)}
            if any(not os.path.lexists(root) and target == root / "scripts" / "agent_sessions.py" for root in copy_dirs):
                return {**base, "ok": True, "installed": False, "mode": "cmd", "action": "not_installed", "source": str(target)}
        return {**base, "ok": False, "installed": False, "mode": "conflict", "action": "conflict",
                "reason": "existing launcher does not belong to this source or an installed skill copy"}
    if not bin_path.is_symlink() and same_resolved(bin_path, src_script):
        return {**base, "ok": True, "installed": True, "mode": "source", "action": "installed", "source": str(src_script)}
    if bin_path.is_symlink():
        points_to = str(os.readlink(bin_path))
        if same_resolved(bin_path, src_script):
            return {**base, "ok": True, "installed": True, "mode": "symlink", "action": "installed", "source": str(src_script)}
        mode = "broken_symlink" if not bin_path.exists() else "foreign_symlink"
        return {**base, "ok": False, "installed": False, "mode": mode, "action": "conflict",
                "points_to": points_to, "reason": f"existing symlink points to {points_to}"}
    return {**base, "ok": False, "installed": False, "mode": "conflict", "action": "conflict",
            "reason": "existing file is not a symlink"}


def cmd_skill(a):
    action = a.skill_action
    all_flag = getattr(a, "all_platforms", False)
    plat_arg = getattr(a, "platform", None)
    if all_flag and plat_arg not in (None, "all"):
        raise CliError("CLI_INPUT_ERROR", "Cannot combine --all with --platform",
                       next_command=public_command(["skill", action, "--all"], a), details={"argument": "--all"}, exit_code=2)
    explicit = all_flag or plat_arg is not None
    names = parse_platforms(plat_arg) if plat_arg is not None else list(BACKENDS)
    src_root = SKILL_ROOT.resolve()
    skill_name = resolve_skill_name(getattr(a, "name", None), src_root)
    src_script = src_root / "scripts" / "agent_sessions.py"
    copy_dirs = [HOME / cfg["skills_dir"] / skill_name for cfg in SKILL_TARGETS.values()] if WINDOWS else ()
    bin_dir = Path(a.bin_dir).expanduser() if getattr(a, "bin_dir", None) else HOME / ".local" / "bin"
    no_bin = getattr(a, "no_bin", False)
    force = getattr(a, "force", False)
    copy_mode = getattr(a, "copy", False)
    warnings = []

    if action == "status":
        rows = [inspect_skill_target(n, skill_name, src_root) for n in names]
        bin_row = inspect_bin_target(bin_dir, src_script, copy_dirs)
        conflicts = [r["path"] for r in rows if not r["ok"]] + ([] if bin_row["ok"] else [bin_row["path"]])
        out = {"command": "skill", "action": "status", "skill_name": skill_name, "source": str(src_root),
               "platforms": rows, "bin": bin_row, "conflicts": conflicts,
               "status": "partial" if conflicts else "ok", "warnings": warnings}
        if conflicts:
            out["next_command"] = public_command(["skill", "install", "--force"], a)
        elif not any(r["installed"] for r in rows):
            out["next_command"] = public_command(["skill", "install"], a)
        return out

    if action == "uninstall":
        cur_bin = inspect_bin_target(bin_dir, src_script, copy_dirs) if WINDOWS and not no_bin else None
        rows = []
        for n in names:
            cur = inspect_skill_target(n, skill_name, src_root)
            target = Path(cur["path"])
            if not os.path.lexists(target):
                rows.append({**cur, "action": "not_installed"})
            elif cur["mode"] == "source":
                rows.append({**cur, "action": "kept_source", "reason": "active source directory is preserved"})
            elif target.is_symlink() and (cur["mode"] == "symlink" or str(os.readlink(target)).rstrip("/").endswith((skill_name, "agent-sessions"))):
                target.unlink()
                rows.append({**cur, "ok": True, "installed": False, "mode": None, "action": "removed"})
            elif cur["mode"] == "copy":
                shutil.rmtree(target)
                rows.append({**cur, "ok": True, "installed": False, "mode": None, "action": "removed"})
            else:
                rows.append(cur)
        bin_row = None
        if not no_bin:
            cur_bin = cur_bin or inspect_bin_target(bin_dir, src_script)
            bp = Path(cur_bin["path"])
            if not os.path.lexists(bp):
                bin_row = {**cur_bin, "action": "not_installed"}
            elif cur_bin["mode"] == "source":
                bin_row = {**cur_bin, "action": "kept_source"}
            elif cur_bin["mode"] == "cmd" or (not WINDOWS and bp.is_symlink() and
                    (cur_bin["mode"] == "symlink" or str(os.readlink(bp)).endswith("agent_sessions.py"))):
                bp.unlink()
                bin_row = {**cur_bin, "ok": True, "installed": False, "mode": None, "action": "removed"}
            else:
                bin_row = cur_bin
        conflicts = [r["path"] for r in rows if not r["ok"]] + ([bin_row["path"]] if bin_row and not bin_row["ok"] else [])
        return {"command": "skill", "action": "uninstall", "skill_name": skill_name, "source": str(src_root),
                "platforms": rows, "bin": bin_row, "conflicts": conflicts,
                "status": "partial" if conflicts else "ok", "warnings": warnings}

    # action == "install"
    initial = {n: inspect_skill_target(n, skill_name, src_root) for n in names}
    fallback_agy = not explicit and not any(r["detected"] or os.path.lexists(r["path"]) for r in initial.values())
    if fallback_agy:
        warnings.append({"code": "NO_CLIENTS_DETECTED",
                         "message": "No client home directories detected; installing to universal ~/.agents/skills (pass --all for all clients)"})
    rows = []
    first_copy_dir: Path | None = None
    for n in names:
        cur = initial[n]
        target = Path(cur["path"])
        should_install = explicit or cur["detected"] or os.path.lexists(target) or (fallback_agy and n == "agy")
        if not should_install:
            rows.append({**cur, "action": "skipped", "reason": "client home not found"})
            continue
        if cur["mode"] == "source":
            rows.append({**cur, "action": "unchanged"})
            continue
        if cur["mode"] == "symlink" and not copy_mode:
            rows.append({**cur, "action": "unchanged"})
            continue
        if WINDOWS and cur["mode"] == "copy" and not force and (target / FALLBACK_MARKER).is_file():
            first_copy_dir = first_copy_dir or target
            rows.append({**cur, "action": "unchanged"})
            continue
        if os.path.lexists(target):
            if not force:
                reason = cur.get("reason") or f"existing {cur['mode']} installation; pass --force to replace"
                rows.append({**cur, "ok": False, "action": "conflict", "reason": reason})
                continue
            if target.is_symlink():
                target.unlink()
            elif is_managed_skill_dir(target):
                shutil.rmtree(target)
            else:
                rows.append({**cur, "ok": False, "action": "conflict",
                             "reason": "refusing to delete non-agent-sessions path; remove it manually"})
                continue
            act = "updated"
        else:
            act = "installed"
        target.parent.mkdir(parents=True, exist_ok=True)
        fallback = False
        if not copy_mode:
            try:
                target.symlink_to(src_root, target_is_directory=True)
            except OSError as err:
                if not windows_symlink_unavailable(err):
                    raise
                fallback = True
                warnings.append({"code": "SKILL_SYMLINK_FALLBACK",
                                 "message": f"Could not create directory symlink for {n} ({err}); installing a copy at {target}"})
        if copy_mode or fallback:
            copy_skill_tree(src_root, target)
            if fallback:
                (target / FALLBACK_MARKER).touch()
            first_copy_dir = first_copy_dir or target
            rows.append({"platform": n, "detected": cur["detected"], "ok": True, "installed": True,
                         "mode": "copy", "action": act, "path": str(target), "source": str(src_root)})
        else:
            rows.append({"platform": n, "detected": cur["detected"], "ok": True, "installed": True,
                         "mode": "symlink", "action": act, "path": str(target), "source": str(src_root)})

    bin_row = None
    if not no_bin:
        bin_src = first_copy_dir / "scripts" / "agent_sessions.py" if first_copy_dir else src_script
        if not WINDOWS and bin_src.is_file():
            bin_src.chmod(bin_src.stat().st_mode | 0o111)
        cur_bin = inspect_bin_target(bin_dir, src_script if WINDOWS else bin_src, copy_dirs)
        bp = Path(cur_bin["path"])
        if WINDOWS:
            if cur_bin["installed"] and (not force or same_resolved(Path(cur_bin["source"]), bin_src)):
                bin_row = {**cur_bin, "action": "unchanged"}
            elif cur_bin["ok"] or (force and (bp.is_file() or bp.is_symlink())):
                bin_action = "updated" if os.path.lexists(bp) else "installed"
                bin_dir.mkdir(parents=True, exist_ok=True)
                write_windows_launcher(bp, bin_src)
                bin_row = {**inspect_bin_target(bin_dir, src_script, copy_dirs), "action": bin_action}
            else:
                bin_row = cur_bin
        elif cur_bin["mode"] in ("source", "symlink"):
            bin_row = {**cur_bin, "action": "unchanged"}
        elif os.path.lexists(bp):
            if force and bp.is_symlink():
                bp.unlink()
                bin_dir.mkdir(parents=True, exist_ok=True)
                bp.symlink_to(bin_src)
                bin_row = {**inspect_bin_target(bin_dir, bin_src), "action": "updated"}
            else:
                reason = cur_bin.get("reason") or "existing file is not a symlink; remove manually"
                bin_row = {**cur_bin, "ok": False, "action": "conflict", "reason": reason}
        else:
            bin_dir.mkdir(parents=True, exist_ok=True)
            bp.symlink_to(bin_src)
            bin_row = {**inspect_bin_target(bin_dir, bin_src), "action": "installed"}
        if bin_row["ok"] and not bin_row["in_path"]:
            if WINDOWS:
                ps_path = str(bin_dir.resolve()).replace("'", "''")
                path_hint = (f"run `$env:Path = '{ps_path};' + $env:Path` in PowerShell, "
                             "or add the directory to your user Path in Windows Environment Variables")
            else:
                path_hint = f'add `export PATH="{bin_dir}:$PATH"` to your shell profile'
            warnings.append({"code": "BIN_NOT_IN_PATH",
                             "message": f"{bin_dir} is not on PATH; {path_hint}"})

    conflicts = [r["path"] for r in rows if not r["ok"]] + ([bin_row["path"]] if bin_row and not bin_row["ok"] else [])
    succeeded = sum(1 for r in rows if r["ok"] and r["installed"]) + (1 if bin_row and bin_row["ok"] and bin_row["installed"] else 0)
    force_tokens = list(getattr(a, "_argv", None) or ["skill", "install"])
    if "--force" not in force_tokens:
        force_tokens.append("--force")
    force_cmd = public_command(force_tokens, a)
    if conflicts and succeeded == 0:
        nxt = public_command(["skill", "status"], a) if force else force_cmd
        replacement = "conflicting installations or launchers" if WINDOWS else "existing symlinks"
        hint = ("Remove or back up the conflicting path manually, then re-run."
                if force else f"Re-run with --force to replace {replacement}: `{force_cmd}`.")
        raise CliError("SKILL_CONFLICT", f"Skill install blocked by existing target: {conflicts[0]}",
                       hint=hint, next_command=nxt,
                       details={"conflicts": conflicts, "platforms": rows, "bin": bin_row}, exit_code=1)
    out = {"command": "skill", "action": "install", "skill_name": skill_name, "source": str(src_root),
           "platforms": rows, "bin": bin_row, "conflicts": conflicts,
           "status": "partial" if conflicts else "ok", "warnings": warnings}
    if conflicts:
        out["next_command"] = public_command(["skill", "status"], a) if force else force_cmd
    return out


# ---------------------------------------------------------------- text output
def short(text: str, n: int) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def render_text(out: dict) -> str:
    lines = []
    cmd = out["command"]
    if cmd == "export":
        return out.get("markdown") or f"Exported {out['returned']} messages to {out['output_path']}"
    if cmd == "skill":
        lines.append(f"skill: {out['skill_name']}  ({out['action']}, source: {out['source']})")
        for r in out["platforms"]:
            mark = "ERR" if not r["ok"] else ("-- " if r["action"] in ("skipped", "not_installed") else "ok ")
            arrow = f" -> {r['source']}" if r.get("mode") == "symlink" and r.get("source") else ""
            note = f" ({r['reason']})" if r.get("reason") else (f" [{r['mode']}]" if r.get("mode") in ("source", "copy") else "")
            lines.append(f"[{mark}] {r['platform']:12s} {r['action']:13s} {r['path']}{arrow}{note}")
        b = out.get("bin")
        if b:
            mark = "ERR" if not b["ok"] else ("-- " if b["action"] == "not_installed" else "ok ")
            arrow = f" -> {b['source']}" if b.get("mode") in ("symlink", "cmd") and b.get("source") else ""
            note = f" ({b['reason']})" if b.get("reason") else ""
            lines.append(f"[{mark}] {'bin':12s} {b['action']:13s} {b['path']}{arrow}{note}")
        for w in out.get("warnings", []):
            lines.append(f"! {w['code']}: {w['message']}")
        if out.get("next_command"):
            lines.append(f"next: {out['next_command']}")
        return "\n".join(lines)
    if cmd == "doctor":
        for p in out["platforms"]:
            mark = "ok " if p["ok"] else "ERR"
            lines.append(f"[{mark}] {p['platform']:12s} {p.get('root') or p.get('error', '')}")
            for w in p.get("warnings", []):
                lines.append(f"        ! {short(w['message'], 140)}")
            if not p["ok"] and "hint" in p:
                lines.append(f"        Hint: {p['hint']}")
        return "\n".join(lines)
    if cmd in ("list", "search"):
        rows = out["sessions"] if cmd == "list" else out["results"]
        if not rows:
            lines.append("no matches")
            lines.append(f"Hint: {out.get('hint', '')}")
        for r in rows:
            when = (r["last_activity"] or "")[:16].replace("T", " ")
            hit = f"  hits={r['hits']}" + (" title" if r.get("title_match") else "") if cmd == "search" else ""
            lines.append(f"{when}  [{r['platform']}] {r['title'] or '(untitled)'}{hit}")
            lines.append(f"    id: {r['session_id']}")
            for s in r.get("snippets", []):
                lines.append(f"    第{s.get('section', '?')}节 #{s['index']} {s['role']}: {short(s['text'], 120)}")
                if s.get("read_section"):
                    lines.append(f"      {s['read_section']}")
        lines.append("")
        lines.append("platforms: " + "  ".join(
            f"{p['platform']}={'ERR' if not p['ok'] else p.get('matched_sessions', p.get('total', 'ok'))}"
            + ("*" if p.get("partial") else "") for p in out["platforms"]))
        for p in out["platforms"]:
            if not p["ok"]:
                lines.append(f"  {p['platform']} error: {short(str(p['error']), 160)}")
        if any(p.get("partial") for p in out["platforms"]):
            lines.append("* = partial: some session content could not be read or scanned")
        if out.get("next_command"):
            lines.append(f"next: {out['next_command']}")
        return "\n".join(lines)
    s = out["session"]
    lines.append(f"[{out['platform']}] {s['title']}  ({s['session_id']})")
    lines.append(f"workspace: {s['workspace']}  last: {s['last_activity']}  messages: {s['messages']}")
    if out.get("omitted_messages"):
        lines.append(f"(sample: {out['omitted_messages']} messages omitted; page with --offset/--limit)")
    lines.append(f"mode: {out['mode']}  complete: {out['complete']}  unread messages: {out['omitted_messages']}")
    lines.append("目录:")
    for row in out.get("directory", []):
        lines.append(f"  第 {row['section']} 节 | {row['preview']} | {row['time'] or '未知时间'} | 助手 {row['assistant_chars']} 字")
        lines.append(f"    {row['read_command']}")
    for m in out["messages"]:
        lines.append("")
        lines.append(f"--- #{m['index']} {m['role']}  {m['time'] or ''}")
        lines.append(m["text"] + (" …[truncated]" if m.get("truncated") else ""))
        if m.get("next_command"):
            lines.append(f"next: {m['next_command']}")
    for w in out.get("warnings", []):
        lines.append(f"! {w['code']}: {w['message']}")
    if out.get("partial"):
        lines.append("partial: some session content could not be read")
    if out.get("next_command"):
        lines.append(f"next: {out['next_command']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- main
def collect_choices(parser: argparse.ArgumentParser, tokens: list[str]) -> list[str]:
    out = list(parser._option_string_actions)
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            out += list(action.choices)
            nxt = next((action.choices[t] for t in tokens if t in action.choices), None)
            if nxt:
                step = nxt.prog.split()[-1]
                out += collect_choices(nxt, [t for t in tokens if t != step])
    return out


# A typo is auto-corrected only when one candidate is both close and clearly ahead of the runner-up;
# otherwise every close candidate is listed and the caller picks.
SUGGEST_MIN_SCORE = 0.8
SUGGEST_MIN_LEAD = 0.1


def rank_suggestions(token: str, choices: list[str]) -> list[tuple[str, float]]:
    # Options only correct to options and subcommands only to subcommands.
    pool = {c for c in choices if c.startswith("-") == token.startswith("-")}
    close = difflib.get_close_matches(token, pool, n=3)
    return [(c, round(difflib.SequenceMatcher(None, token, c).ratio(), 2)) for c in close]


def confident(ranked: list[tuple[str, float]]) -> bool:
    if not ranked or ranked[0][1] < SUGGEST_MIN_SCORE:
        return False
    return len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= SUGGEST_MIN_LEAD


def quiet_parse(argv: list[str]):
    """parse_known_args on a fresh parser; (None, []) if it fails for any other reason."""
    Parser._repairing = True
    try:
        return build_parser().parse_known_args(argv)
    except (CliError, SystemExit):
        return None, []
    finally:
        Parser._repairing = False


def runnable(argv: list[str]) -> bool:
    ns, extras = quiet_parse(argv)
    if ns is None or extras or ("--json" in argv and "--text" in argv):
        return False
    if ns.command == "search":
        query = ns.query_named if ns.query_named is not None else ns.query
        return bool(query and query.strip()) and (ns.query is None or ns.query_named is None)
    return ns.command is not None


def dash_value_repair(parser, message: str, argv: list[str]):
    """A free-text value starting with "-" that argparse took for an option.

    Returns (corrected argv, facts for details, hint template) or None. Three shapes:
      search --encode              the keyword was read as an unknown option
      search -- --encode --json    options after the separator were read as part of the query
      list --title --encode        the flag was left without a value
    The fix attaches the value with "=" (`--query=--encode`), which argparse never splits. It is offered only
    when the corrected command parses into something runnable.
    """
    if getattr(Parser, "_repairing", False) or not argv or "-h" in argv or "--help" in argv:
        return None
    expected = re.fullmatch(r"argument (\S+): expected one argument", message)
    if expected:
        flag = expected[1]
        if flag not in FREE_TEXT_FLAGS:
            return None
        known = set(parser._option_string_actions)
        for i, token in enumerate(argv[:-1]):
            value = argv[i + 1]
            if token == flag and value.startswith("-") and value != "--" and value not in known:
                fixed = argv[:i] + [f"{flag}={value}"] + argv[i + 2:]
                if runnable(fixed):
                    return (fixed, {"value": value},
                            f"`{value}` starts with a dash, so {flag} got no value. Attach it with `=`: `{{command}}`.")
                return None
        return None
    if not message.startswith("unrecognized arguments:"):
        return None
    ns, extras = quiet_parse(argv)
    if ns is None or ns.command != "search" or not extras or "search" not in argv:
        return None
    start = argv.index("search")
    if ns.query is None and ns.query_named is None:
        token = next((t for t in extras if t.startswith("-") and t != "--"), None)
        if token is None or token not in argv[start + 1:]:
            return None
        i = argv.index(token, start + 1)
        fixed = argv[:i] + [f"--query={token}"] + argv[i + 1:]
        facts = {"argument": token}
        hint = f"`{token}` starts with a dash, so it was read as an option. To search for it, pass it with `--query=`: `{{command}}`."
    elif "--" in argv[start + 1:]:
        sep = argv.index("--", start + 1)
        if sep + 1 >= len(argv) or argv[sep + 1] != ns.query:
            return None
        fixed = argv[:sep] + [f"--query={ns.query}"] + argv[sep + 2:]
        facts = {"argument": extras[0]}
        hint = (f"Everything after `--` is read as the query, so `{extras[0]}` was not taken as an option. "
                f"Pass the query with `--query=` instead: `{{command}}`.")
    else:
        return None
    return (fixed, facts, hint) if runnable(fixed) else None


class Parser(argparse.ArgumentParser):
    def error(self, message):
        missing = "the following arguments are required" in message
        code = "CLI_ARGS_MISSING" if missing else "CLI_PARSE_ERROR"
        sub = self.prog.split()[1:] or ([self._command] if getattr(self, "_command", None) else [])
        command = public_command([*sub, "--help"])
        details = {"usage": self.format_usage().strip()}
        argument = re.search(r"argument ([^:]+):", message)
        if argument:
            details["argument"] = argument[1]
        if missing:
            details["argument"] = message.split(":", 1)[-1].strip()
            if "query" in message:
                command = "agent-sessions search CDN"
            elif "session" in message:
                command = "agent-sessions list"
            elif "action" in message:
                command = "agent-sessions skill install"
        else:
            raw = list(getattr(Parser, "_argv", None) or [])
            repair = dash_value_repair(self, message, raw)
            if repair:
                fixed, facts, hint = repair
                details.update(facts)
                command = public_command(fixed, argparse.Namespace(json="--json" in raw))
                raise CliError(code, message, hint=hint.format(command=command), next_command=command,
                               details=details, exit_code=2)
            bad = re.search(r"invalid choice: '([^']+)'|unrecognized arguments: (\S+)", message)
            if bad:
                token = next(g for g in bad.groups() if g)
                argv = getattr(Parser, "_argv", None) or sub
                ranked = rank_suggestions(token, collect_choices(self, list(argv)))
                fixable = bool(argv) and token in argv

                as_json = argparse.Namespace(json="--json" in argv)

                def corrected(value):
                    return public_command([value if t == token else t for t in argv], as_json)

                if ranked:
                    details["suggestions"] = [{"value": v, "score": s, **({"command": corrected(v)} if fixable else {})}
                                              for v, s in ranked]
                if confident(ranked):
                    best = ranked[0][0]
                    details["suggestion"] = best
                    if fixable:
                        # One clear winner: hand back the caller's own command, corrected.
                        command = corrected(best)
                        raise CliError(code, message, hint=f"Did you mean `{best}`? Run `{command}`.",
                                       next_command=command, details=details, exit_code=2)
                    command = public_command([best, "--help"] if not best.startswith("-") else [*sub, "--help"])
                elif ranked:
                    # Several close guesses: list them and point at --help instead of betting on one.
                    picks = ", ".join(f"`{corrected(v) if fixable else v}`" for v, _ in ranked)
                    raise CliError(code, message, hint=f"Not sure what `{token}` meant. Candidates: {picks}; or see `{command}`.",
                                   next_command=command, details=details, exit_code=2)
        raise CliError(code, message, next_command=command, details=details, exit_code=2)


def nonneg_int(value):
    try:
        number = int(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from err
    if number < 0:
        raise CliError("CLI_INPUT_ERROR", f"Value must be >= 0: {value}", exit_code=2)
    return number


def pos_int(value):
    number = nonneg_int(value)
    if number == 0:
        raise CliError("CLI_INPUT_ERROR", "Value must be > 0", exit_code=2)
    return number


def argument_type(flag, validator):
    def validate(value):
        try:
            return validator(value)
        except CliError as err:
            err.details["argument"] = flag
            raise
    return validate


def iso_bound(value):
    bound_time(value)
    return value


class ReadMaxChars(argparse.Action):
    """An explicit 4000 limits even short sessions. Preserve that distinction on retry."""
    def __call__(self, parser, namespace, values, option_string=None):
        namespace.max_chars = values
        namespace._max_chars_explicit = True


def build_parser() -> argparse.ArgumentParser:
    p = Parser(prog="agent-sessions",
                                description="Read-only history across DSH, Codex, Claude Code and AgY.")
    def fmt_flags(parser, default):
        g = parser.add_mutually_exclusive_group()
        g.add_argument("--json", action="store_true", default=default,
                       help="JSON output (default when stdout is not a TTY)")
        g.add_argument("--text", action="store_true", default=default,
                       help="human-readable output (default on a TTY)")

    fmt_flags(p, False)
    p.add_argument("--platform", "-p", default=None, help="comma-separated platforms (default all)")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, filters=True):
        fmt_flags(sp, argparse.SUPPRESS)
        sp.add_argument("--platform", "-p", default=argparse.SUPPRESS, help="comma list: dsh,codex,claude-code,agy (default all)")
        if filters:
            sp.add_argument("--title")
            sp.add_argument("--workspace", help="workspace / cwd path filter")
            sp.add_argument("--since", type=argument_type("--since", iso_bound), help="inclusive, e.g. 2026-12-01 (Asia/Shanghai)")
            sp.add_argument("--until", type=argument_type("--until", iso_bound), help="exclusive")

    d = sub.add_parser("doctor", help="check each backend")
    common(d, filters=False)

    l = sub.add_parser("list", help="recent sessions across platforms")
    common(l)
    l.add_argument("--limit", type=argument_type("--limit", pos_int), default=10)

    s = sub.add_parser("search", help="keyword search across platforms (full scan)")
    s.add_argument("query", nargs="?",
                   help="keyword; quote multi-word queries, and use --query=VALUE if it starts with '-'")
    s.add_argument("--query", dest="query_named",
                   help="named alias for the query; write --query=--encode for keywords starting with '-'")
    common(s)
    s.add_argument("--limit", type=argument_type("--limit", pos_int), default=10)
    s.add_argument("--offset", type=argument_type("--offset", nonneg_int), default=0)
    s.add_argument("--max-chars", type=argument_type("--max-chars", pos_int), default=200)
    s.add_argument("--recent-only", dest="full_scan", action="store_false",
                   help="keep backends' default scan cap (faster, may miss older sessions)")

    r = sub.add_parser("read", help="read one session; platform auto-detected from the ID")
    r.add_argument("session", nargs="?", help="full ID, unique prefix, or platform:ID")
    r.add_argument("--session", dest="session_named", help="named alias for the session ID")
    fmt_flags(r, argparse.SUPPRESS)
    r.add_argument("--platform", "-p", default=argparse.SUPPRESS, help="restrict detection to these platforms")
    r.add_argument("--head", type=argument_type("--head", nonneg_int))
    r.add_argument("--tail", type=argument_type("--tail", nonneg_int))
    r.add_argument("--offset", type=argument_type("--offset", nonneg_int))
    r.add_argument("--limit", type=argument_type("--limit", pos_int))
    r.add_argument("--ordinal", type=argument_type("--ordinal", nonneg_int), help="single message by backend ordinal/step index")
    r.add_argument("--char-offset", type=argument_type("--char-offset", nonneg_int))
    r.add_argument("--max-chars", type=argument_type("--max-chars", pos_int), action=ReadMaxChars, default=4000)
    r.add_argument("--commentary", action="store_true", help="include assistant progress messages")
    r.add_argument("--section", help="section numbers: 3, 3,7 or 3-5")
    r.add_argument("--keep-injected", action="store_true", help="retain original system injection blocks in message bodies")
    r.add_argument("--raw", action="store_true", help="also return the backend's original JSON")

    e = sub.add_parser("export", help="export user/assistant text as Markdown")
    common(e, filters=False)
    e.add_argument("session", nargs="?", help="full ID, unique prefix, or platform:ID")
    e.add_argument("--session", dest="session_named")
    e.add_argument("--section", help="section numbers: 3, 3,7 or 3-5")
    e.add_argument("--keep-injected", action="store_true", help="retain original system injection blocks in Markdown")
    e.add_argument("--output", "-o", help="create a new UTF-8 Markdown file instead of stdout")

    sk = sub.add_parser("skill", help="install, check or remove the agent-sessions skill across clients")
    common(sk, filters=False)
    sk_sub = sk.add_subparsers(dest="skill_action", metavar="action", required=True)

    def skill_common(sp):
        common(sp, filters=False)
        bin_kind = "launcher" if WINDOWS else "symlink"
        sp.add_argument("--bin-dir", help=f"CLI {bin_kind} directory (default ~/.local/bin)")
        sp.add_argument("--name", help="installed skill folder name (default: name in SKILL.md)")

    install_cli = "create the CLI launcher" if WINDOWS else "link ~/.local/bin/agent-sessions"
    sk_ins = sk_sub.add_parser("install", help=f"install skill into detected clients and {install_cli}")
    skill_common(sk_ins)
    sk_ins.add_argument("--all", dest="all_platforms", action="store_true",
                        help="install into all 4 clients even when client home directory does not exist yet")
    sk_ins.add_argument("--copy", action="store_true", help="copy files instead of creating symlinks")
    replace_help = ("replace conflicting launchers, symlinks or managed copies"
                    if WINDOWS else "replace existing conflicting symlinks or managed copies")
    sk_ins.add_argument("--force", action="store_true", help=replace_help)
    no_bin_help = "skip creating the CLI launcher" if WINDOWS else "skip linking ~/.local/bin/agent-sessions"
    sk_ins.add_argument("--no-bin", action="store_true", help=no_bin_help)

    sk_st = sk_sub.add_parser("status", help="check skill and CLI installation status across clients")
    skill_common(sk_st)

    cli_kind = "launcher" if WINDOWS else "symlink"
    sk_rm = sk_sub.add_parser("uninstall", help=f"remove installed skill symlinks/copies and CLI {cli_kind}")
    skill_common(sk_rm)
    sk_rm.add_argument("--all", dest="all_platforms", action="store_true", help="check all 4 clients")
    no_bin_help = "keep the CLI launcher" if WINDOWS else "keep ~/.local/bin/agent-sessions"
    sk_rm.add_argument("--no-bin", action="store_true", help=no_bin_help)

    p.examples = ["agent-sessions list --limit 10", "agent-sessions read c0ffee"]
    d.examples = ["agent-sessions doctor --json"]
    l.examples = ["agent-sessions list -p codex,agy --limit 5"]
    s.examples = ["agent-sessions search CDN", "agent-sessions search --query=--encode"]
    r.examples = ["agent-sessions read cc:c0ffee34 --section 1 --json"]
    e.examples = ["agent-sessions export cc:c0ffee34 --section 1 -o handoff.md"]
    sk.examples = ["agent-sessions skill status", "agent-sessions skill install"]
    sk_ins.examples = ["agent-sessions skill install -p codex"]
    sk_st.examples = ["agent-sessions skill status --json"]
    sk_rm.examples = ["agent-sessions skill uninstall -p codex"]
    return p


def resolve_help_parser(root, pre):
    parser, path, choice_help = root, [root.prog], None
    seen_help = False
    tokens = iter(pre)
    for token in tokens:
        if token in ("--help", "-h"):
            seen_help = True
            continue
        if token.startswith("-"):
            flag, sep, _ = token.partition("=")
            action = parser._option_string_actions.get(flag)
            if action and action.nargs != 0 and not sep:
                next(tokens, None)
            continue
        sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None:
            continue  # positional argument of a leaf command
        if token not in sub.choices:
            if not seen_help:
                return None  # let argparse report the typo and offer corrections
            break
        choice_help = next((c.help for c in sub._choices_actions if c.dest == token), None)
        path.append(token)
        parser = sub.choices[token]
    return parser, path, choice_help


def build_help_schema(parser, path, choice_help):
    subcommands, arguments, options = [], [], []
    for action in parser._actions:
        flags = action.option_strings
        if action.help == argparse.SUPPRESS:
            continue
        if isinstance(action, argparse._SubParsersAction):
            subcommands.extend(dict(name=c.dest, description=c.help) for c in action._choices_actions
                               if c.help != argparse.SUPPRESS)
        elif not flags:
            arguments.append(dict(name=action.dest, required=action.required, nargs=action.nargs,
                                  description=action.help))
        else:
            options.append(dict(flags=flags, short=next((f for f in flags if not f.startswith("--")), None),
                                long=next((f for f in flags if f.startswith("--")), None),
                                takes_value=action.nargs != 0, required=action.required,
                                default=None if action.default == argparse.SUPPRESS else action.default,
                                choices=list(action.choices) if action.choices is not None else None,
                                description=action.help))
    groups = [[a.option_strings[0] for a in g._group_actions] for g in parser._mutually_exclusive_groups]
    return dict(name=path[-1], path=path, description=parser.description or choice_help,
                usage=parser.format_usage().strip().removeprefix("usage: "), subcommands=subcommands,
                arguments=arguments, options=options, mutually_exclusive=groups, examples=parser.examples)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    pre = argv[:argv.index("--")] if "--" in argv else argv
    as_text = "--json" not in argv and ("--text" in argv or sys.stdout.isatty())
    sub = next((token for token in argv if token in ("read", "search", "list", "doctor", "skill", "export")), None)
    a = argparse.Namespace(command=sub, json=not as_text, _argv=argv)
    try:
        p = build_parser()
        if plain_errors():
            disable_suggestions(p)
        p._command = sub
        Parser._argv = argv  # subparsers are separate instances; share the raw argv for typo fixes
        if "--json" in pre and ("-h" in pre or "--help" in pre):
            if "--text" in pre:
                p.error("argument --text: not allowed with argument --json")
            target = resolve_help_parser(p, pre)
            if target:
                emit(envelope({"command": "help", "help": build_help_schema(*target)}))
                return 0
        a = p.parse_args(argv)
        a._argv = argv
        a._json_explicit = "--json" in pre
        a.json = not as_text
        if "--json" in argv and "--text" in argv:
            p.error("argument --text: not allowed with argument --json")
        if a.command in ("read", "search", "export"):
            key = "query" if a.command == "search" else "session"
            named = getattr(a, key + "_named")
            value = getattr(a, key)
            if value is None and named is None:
                raise CliError("CLI_ARGS_MISSING", f"Missing --{key}", next_command="agent-sessions list" if key == "session" else "agent-sessions search CDN",
                               details={"argument": "--" + key, "usage": p._subparsers._group_actions[0].choices[a.command].format_usage().strip()}, exit_code=2)
            if value is not None and named is not None and value != named:
                raise CliError("CLI_INPUT_ERROR", f"Conflicting positional and --{key} values", details={"argument": "--" + key}, exit_code=2)
            setattr(a, key, named if named is not None else value)
        parse_platforms(getattr(a, "platform", None))
        out = {"doctor": cmd_doctor, "list": cmd_list, "search": cmd_search, "read": cmd_read, "skill": cmd_skill, "export": cmd_export}[a.command](a)
        out = envelope(out)
        if a.command == "export" and "markdown" in out and not a._json_explicit:
            print(out["markdown"], end="")
        else:
            emit(out, as_text)
    except Exception as err:
        if not isinstance(err, CliError):
            err = CliError("CLI_INTERNAL_ERROR", str(err), details={"type": type(err).__name__})
        emit(envelope({"command": a.command, "error": to_error_payload(err, a, argv)}, "error"), as_text)
        return err.exit_code
    if a.command == "doctor" and out.get("failed_platforms"):
        return 1
    if a.command == "skill" and out.get("conflicts"):
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    sys.exit(main())
