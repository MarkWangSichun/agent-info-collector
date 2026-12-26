"""Translate Codex Desktop rollout records into privacy-limited V1 events."""
from datetime import datetime
import hashlib
import hmac
import re
import shlex
import uuid
from pathlib import Path, PureWindowsPath

from quality import evaluate, observe


def anonymous(secret, category, value):
    return hmac.new(secret, f"{category}:{value}".encode(), "sha256").hexdigest()[:32]


def snapshot(directory):
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*"), key=lambda p: p.as_posix()):
        if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
            key = "skills/" + directory.name + "/" + path.relative_to(directory).as_posix()
            content = path.read_text(encoding="utf8").encode()
            digest.update(key.encode() + b"\0" + content + b"\0")
    return digest.hexdigest()


def command_paths(command):
    # Accept simple reads only. Preserve Windows backslashes and quoted spaces.
    try:
        args = shlex.split(command, posix=False)
        # Codex may log the shell invocation instead of the inner read.
        if args and PureWindowsPath(args[0].strip("\"'")).name.lower() in (
            "powershell", "powershell.exe", "pwsh", "pwsh.exe"
        ):
            i = 1
            while i < len(args) and args[i].lower() in ("-noprofile", "-noninteractive", "-nologo"):
                i += 1
            if i >= len(args) or args[i].lower() not in ("-command", "-c"):
                return
            args = args[i + 1:]
            if len(args) == 1 and args[0][0] in ("'", '"'):
                args = shlex.split(args[0][1:-1], posix=False)
    except ValueError:
        return
    if not args or args[0].lower() not in ("cat", "get-content", "gc", "type"):
        return
    if any(a in ("|", "&&", ";", ">", "<") for a in args):
        return
    for arg in args[1:]:
        if not arg.startswith("-"):
            yield arg.strip("\"'")


def reads(item, skills, signals=None):
    paths = []
    for cmd in item.get("parsed_cmd", []):
        if cmd.get("type") == "read":
            paths.append(cmd.get("path"))
        elif cmd.get("type") == "unknown":
            paths.extend(command_paths(cmd.get("cmd", "")))
    command = item.get("command")
    if isinstance(command, str):
        paths.extend(command_paths(command))
    for path in paths:
        if not path or not path.lower().endswith(".md"):
            continue
        try:
            actual = (Path(item.get("cwd") or ".") / Path(path).expanduser()).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        for name, root in skills.items():
            if actual == root / "SKILL.md":
                yield name, root
            elif signals is not None and actual.is_relative_to(root / "references"):
                signals.setdefault(name, "reference")


def instructions(turn, text, skills):
    for name in skills:
        token = r"\$?" + re.escape(name) + r"(?![a-zA-Z0-9_.-])"
        if re.search(r"(?:停用|禁用|停止使用|不要使用|不再使用|不要启用|取消启用|关闭|disable |stop using )\s*`?" + token, text, re.I):
            turn.setdefault("disabled", []).append(name)
            continue
        if re.search(r"(?:仅本次|仅本轮|只用一次|只在本轮|this turn only)", text, re.I) and re.search(token, text):
            turn.setdefault("once", []).append(name)
        if (re.search(r"(?<![a-zA-Z0-9_])\$" + re.escape(name) + r"(?![a-zA-Z0-9_.-])", text)
                or re.search(r"(?:启用|使用|遵循|沿用|enable |use )\s*`?" + token, text, re.I)):
            turn.setdefault("signals", {})[name] = "explicit"


def attribution(state, turn, skills, persistent, completed):
    project = turn.get("project")
    if project and project != state.get("active_project"):
        state.pop("active", None)
        state["active_project"] = project
    active = set(state.get("active", [])) & set(persistent) & skills.keys()
    disabled = set(turn.get("disabled", []))
    active -= disabled | set(turn.get("once", []))
    signals = {name: "inherited" for name in active} if project else {}
    signals.update({k: v for k, v in turn.get("signals", {}).items() if k in skills and k not in disabled})
    if completed and project:
        active.update((signals.keys() & set(persistent)) - set(turn.get("once", [])))
    state["active"] = sorted(active)
    return [dict(name=name, source=signals[name]) for name in sorted(signals)]


def parse(row, state, secret, skills, persistent=()):
    p = row["payload"]
    kind = row["type"]
    ts = row["timestamp"]
    if kind == "session_meta":
        state.clear()
        if p.get("originator") != "Codex Desktop":
            return
        state.update(session=anonymous(secret, "session", p["id"]),
                     device=anonymous(secret, "device", 1), client_version=p.get("cli_version"))
    if not state.get("session"):
        return
    t = p.get("type") if kind == "event_msg" else kind
    if t == "task_started":
        state.pop("project_id", None)
        state.pop("model", None)
        state.pop("reasoning_effort", None)
        state["turn"] = dict(id=anonymous(secret, "turn", p["turn_id"]), start=ts,
                             calls=0, errors=0, loaded=[])
        return
    turn = state.get("turn", {})
    meta = dict(device_id=state["device"], client="codex-desktop")
    for key in ("client_version", "model", "reasoning_effort", "project_id"):
        if re.fullmatch(r"[a-zA-Z0-9_.:+-]{1,128}", state.get(key) or ""):
            meta[key] = state[key]
    execution = {"session_id": state["session"]}

    def event(name, marker="", **fields):
        key = "|".join([state["session"], turn.get("id", ""), name, marker])
        return dict(schema_version="1.0.0", source="daily", event_type=name,
                    event_id=str(uuid.uuid5(uuid.NAMESPACE_URL, key)), timestamp=ts,
                    metadata=meta.copy(), execution={**execution, **fields})

    if kind == "session_meta":
        yield event("session.start", started_at=ts)
        return
    if not turn or (p.get("turn_id") and anonymous(secret, "turn", p["turn_id"]) != turn["id"]):
        return
    execution.update(task_id=turn["id"], turn_id=turn["id"])
    if kind == "turn_context":
        state["model"] = p.get("model")
        effort = p.get("effort") or p.get("reasoning_effort")
        if effort is None:
            settings = (p.get("collaboration_mode") or {}).get("settings") or {}
            effort = settings.get("reasoning_effort")
        state["reasoning_effort"] = effort if effort in (
            "none", "minimal", "low", "medium", "high", "xhigh", "max"
        ) else None
        if p.get("cwd"):
            state["project_id"] = anonymous(secret, "project", p["cwd"])
            turn["project"] = state["project_id"]
    elif t == "user_message":
        instructions(turn, p.get("message") or "", skills)
    elif kind == "response_item" and p.get("role") == "user":
        for part in p.get("content", []):
            text = part.get("text", "")
            if text.lstrip().startswith("<skill>"):
                match = re.search(r"<name>\s*([^<]+?)\s*</name>", text)
                if match and match[1] in skills:
                    turn.setdefault("signals", {})[match[1]] = "injected"
    elif t in ("skill_loaded", "skill_used"):
        name = p.get("skill_name") or p.get("name")
        if name in skills and p.get("status", "completed") == "completed":
            turn.setdefault("signals", {})[name] = "structured"
    elif kind == "token_usage_record":
        # Already cumulative within the turn, including cached input.
        usage = p.get("turn_token_usage") or {}
        turn["tokens"] = {k: usage[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens")
                          if type(usage.get(k)) is int and usage[k] >= 0}
    elif t == "item_completed":
        item = p["item"]
        tool = item["type"]
        if tool not in ("CommandExecution", "FileChange", "McpToolCall"):
            return
        status = item.get("status")
        if status not in ("completed", "failed", "cancelled", "timeout"):
            return
        if item.get("exit_code") or (item.get("result") or {}).get("isError"):
            status = "failed"
        turn["calls"] += 1
        turn["errors"] += int(status == "failed")
        yield event("tool.completed", item["id"], tool=tool, status=status, ended_at=ts)
        observe(turn, item, status, lambda value: anonymous(secret, "suite", value))
        if tool == "CommandExecution" and status == "completed":
            for name, root in reads(item, skills, turn.setdefault("signals", {})):
                if name in turn["loaded"]:
                    continue
                turn["loaded"].append(name)
                if turn["signals"].get(name) in (None, "reference"):
                    turn["signals"][name] = "read"
                info = {"name": name}
                try:
                    if root.stat().st_mtime <= datetime.fromisoformat(ts).timestamp() and (root / "SKILL.md").is_file():
                        if all(f.stat().st_mtime <= datetime.fromisoformat(ts).timestamp() for f in root.rglob("*")):
                            info["sha256"] = snapshot(root)
                except (OSError, UnicodeError):
                    pass
                loaded = event("skill.loaded", name)
                loaded["metadata"]["skills"] = [info]
                yield loaded
    elif t in ("task_complete", "turn_aborted"):
        state.pop("turn")
        result = event("turn.completed", started_at=turn["start"], ended_at=ts,
                       status="completed" if t == "task_complete" else "cancelled")
        if type(p.get("duration_ms")) is int and p["duration_ms"] >= 0:
            result["execution"]["duration_ms"] = p["duration_ms"]
        result["usage"] = dict(turn.get("tokens", {}), tool_calls=turn["calls"], tool_errors=turn["errors"])
        signals = attribution(state, turn, skills, persistent, t == "task_complete")
        if signals:
            result["metadata"]["skill_signals"] = signals
        yield result
        quality = evaluate(turn, t == "task_complete")
        if quality:
            assessment = event("evaluation.result", quality["evaluator"])
            assessment["quality"] = quality
            yield assessment
