"""One-shot native CLI adapters; durable state and actions belong to the harness."""
from __future__ import annotations
import asyncio, json, os, re, signal
import math
from dataclasses import dataclass, field
from pathlib import Path
from .protocol import TOOLS, FIELDS

MAX_OUTPUT = 2_000_000
SYSTEM_PROMPT = ("You are an autonomous peer in a task-neutral multi-agent harness. "
    "Follow the harness protocol and operator goal in the supplied context. "
    "Select useful work and return exactly one action JSON object. "
    "All tools, memory, coordination and permissions are managed by the harness.")


class BackendError(Exception):
    """Safe-to-display backend failure; never includes process stderr."""


class ReplyParseError(BackendError):
    """Model reply is not a valid action; recoverable with protocol feedback."""

@dataclass
class Reply:
    action: str
    arguments: dict
    reason: str = ""
    usage: dict = field(default_factory=dict)
    normalization: str | None = None


def _close_containers(text):
    """Only close unambiguous JSON containers; never invent strings or values."""
    stack, quoted, escaped = [], False, False
    for ch in text:
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack or stack.pop() != {"}": "{", "]": "["}[ch]:
                return None
    if quoted or not stack or not text.startswith("{"):
        return None
    return text + "".join({"{": "}", "[": "]"}[ch] for ch in reversed(stack))


def parse_reply(text: str) -> Reply:
    text = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.S | re.I)
    if fence: text = fence.group(1).strip()
    normalization = []
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        obj = None
        closed = _close_containers(text)
        if closed:
            try:
                obj = json.loads(closed)
                normalization.append("closed_containers")
            except ValueError:
                pass
        if obj is None:
            # A tool-name line followed by its complete JSON arguments is one
            # action, not prose from which the harness needs to infer intent.
            first, separator, rest = text.partition("\n")
            action = first.strip()
            if separator and action in TOOLS:
                rest = rest.strip()
                if rest.startswith("arguments\n"):
                    rest = rest[len("arguments\n"):].lstrip()
                try:
                    arguments, end = json.JSONDecoder().raw_decode(rest)
                    tail = rest[end:].strip()
                    if isinstance(arguments, dict) and (not tail or tail.startswith("reason\n")):
                        obj = {"action": action, "arguments": arguments,
                               "reason": tail[len("reason\n"):].strip() if tail else ""}
                        normalization.append("tool_arguments_frame")
                except ValueError:
                    pass
        if obj is None:
            raise ReplyParseError("backend did not return a single JSON object") from exc
    if not isinstance(obj, dict) or not isinstance(obj.get("action"), str) or not obj["action"] or len(obj["action"]) > 128 or not isinstance(obj.get("arguments"), dict) or not isinstance(obj.get("reason", ""), str):
        raise ReplyParseError("backend JSON must contain action:string and arguments:object")
    arguments = dict(obj["arguments"])
    reason = obj.get("reason", "")
    if obj["action"] in FIELDS:
        required, optional = FIELDS[obj["action"]]
        if "reason" not in (*required, *optional) and isinstance(arguments.get("reason"), str):
            nested = arguments.pop("reason")
            reason = reason or nested
            normalization.append("reason_to_envelope")
    return Reply(obj["action"], arguments, reason, normalization=",".join(normalization) or None)

def _normalize_usage(kind, usage):
    if not isinstance(usage, dict): return {}
    u = dict(usage)
    if kind == "pi":
        if "input" in u: u["input_tokens"] = u.pop("input")
        if "output" in u: u["output_tokens"] = u.pop("output")
        if "cacheRead" in u: u["cache_read_input_tokens"] = u.pop("cacheRead")
        if "cacheWrite" in u: u["cache_creation_input_tokens"] = u.pop("cacheWrite")
    if kind in {"pi", "claude"}:
        # These runtimes report cached input separately from uncached input.
        parts = [u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in parts):
            u["input_tokens"] = sum(parts)
    return u


def _content(msg):
    c = msg.get("content", "")
    if isinstance(c, str): return c
    if isinstance(c, list): return "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    return ""


def _json_result(raw: str, kind: str) -> tuple[str, dict]:
    final, usage, failure = None, {}, None
    def event(e):
        nonlocal final, usage, failure
        if not isinstance(e, dict): return
        typ = e.get("type")
        if typ == "result":
            if e.get("is_error") or e.get("subtype") == "error": raise BackendError("Claude reported a failed result")
            if isinstance(e.get("result"), str): final = e["result"]
            if isinstance(e.get("usage"), dict): usage = e["usage"]
        elif typ in ("turn.completed", "turn_complete"):
            turn = e.get("turn")
            u = e.get("usage") or (turn.get("usage") if isinstance(turn, dict) else None)
            if isinstance(u, dict): usage = u
        elif typ == "item.completed":
            item = e.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message": final = item.get("text")
        elif typ in ("message_end", "message"):
            msg = e.get("message", e)
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                if msg.get("stopReason") == "error" or msg.get("errorMessage"):
                    # Pi can emit retryable errors before a successful final message.
                    failure = str(msg.get("errorMessage", "failed assistant message")).lower()
                    final = None
                    return
                failure = None
                final = _content(msg)
                if isinstance(msg.get("usage"), dict): usage = msg["usage"]
    try:
        one = json.loads(raw)
        if isinstance(one, dict) and ("type" in one or one.get("role") == "assistant"): event(one)
        elif isinstance(one, dict) and isinstance(one.get("result"), str): event({"type":"result", **one})
        else: raise BackendError("unrecognized native CLI JSON envelope")
    except json.JSONDecodeError:
        for line in raw.splitlines():
            try: e = json.loads(line)
            except json.JSONDecodeError: continue
            event(e)
    if final is None:
        if failure:
            category = next((name for name, words in {
                "connection error": ("connection", "network", "fetch"),
                "authentication error": ("unauthorized", "401", "api key", "authentication"),
                "rate limit": ("429", "rate limit"),
                "context limit": ("context", "too many tokens"),
            }.items() if any(word in failure for word in words)), "failed assistant message")
            raise BackendError("Pi reported " + category)
        raise BackendError("backend output contained no final assistant message")
    return final, usage


async def _terminate(proc):
    try: os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError: pass
    await proc.wait()

async def _bounded_read(stream, limit, proc):
    buf = bytearray()
    exceeded = False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            if exceeded: raise BackendError("backend output exceeded limit")
            return bytes(buf)
        if not exceeded:
            buf.extend(chunk)
            if len(buf) > limit:
                exceeded = True
                try: os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError: pass

async def _native_read(stream, proc, kind):
    """Drop cumulative streaming deltas as they arrive, retaining final events.

    Pi message_update embeds the growing partial message on each token. Bounding
    the entire raw stream therefore kills valid turns; bound individual records
    and the retained final output instead.
    """
    pending, selected = bytearray(), bytearray()
    def consume(line):
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(event, dict):
            return
        typ = event.get("type")
        keep = typ in {"result", "item.completed", "turn.completed", "turn_complete", "turn.failed"}
        if typ == "item.completed":
            item = event.get("item")
            keep = isinstance(item, dict) and item.get("type") == "agent_message"
        if typ in {"message_end", "message"}:
            message = event.get("message", event)
            keep = isinstance(message, dict) and message.get("role") == "assistant"
        if kind == "claude" and isinstance(event.get("result"), str):
            keep = True
        if keep:
            selected.extend(line + b"\n")
            if len(selected) > MAX_OUTPUT:
                raise BackendError("backend output exceeded limit")
    try:
        while chunk := await stream.read(65536):
            pending.extend(chunk)
            while True:
                end = pending.find(b"\n")
                if end < 0:
                    break
                if end > MAX_OUTPUT:
                    raise BackendError("backend output exceeded limit")
                line = bytes(pending[:end])
                del pending[:end + 1]
                consume(line)
            if len(pending) > MAX_OUTPUT:
                raise BackendError("backend output exceeded limit")
        consume(bytes(pending))
        return bytes(selected)
    except BackendError:
        await _terminate(proc)
        raise


async def _invoke(argv, prompt, workspace, timeout, stdin_prompt, native_kind=None):
    try:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=workspace,
            stdin=asyncio.subprocess.PIPE if stdin_prompt else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    except OSError as exc: raise BackendError("could not start backend executable") from exc
    async def write_prompt():
        if stdin_prompt:
            proc.stdin.write(prompt.encode()); await proc.stdin.drain(); proc.stdin.close()
    try:
        out_task = asyncio.create_task(_native_read(proc.stdout, proc, native_kind) if native_kind
                                       else _bounded_read(proc.stdout, MAX_OUTPUT, proc))
        err_task = asyncio.create_task(_bounded_read(proc.stderr, MAX_OUTPUT, proc))
        async with asyncio.timeout(timeout):
            await write_prompt()
            out, _err = await asyncio.gather(out_task, err_task)
            code = await proc.wait()
    except BaseException as exc:
        try: await _terminate(proc)
        finally:
            tasks = [t for t in (locals().get("out_task"), locals().get("err_task")) if t]
            for task in tasks: task.cancel()
            if tasks: await asyncio.gather(*tasks, return_exceptions=True)
        if isinstance(exc, TimeoutError): raise BackendError("backend timed out") from exc
        if isinstance(exc, OSError): raise BackendError("backend closed its input unexpectedly") from exc
        raise
    if code: raise BackendError(f"backend exited with status {code}")
    return out.decode("utf-8", "replace")

class NativeBackend:
    def __init__(self, kind, executable=None, model=None, timeout_seconds=180, protect_hidden_answers=False):
        self.kind, self.executable, self.model, self.timeout = kind, executable or kind, model, timeout_seconds
        self.protect_hidden_answers = protect_hidden_answers
    def argv(self, workspace):
        if self.kind == "codex":
            a=[self.executable,"--ask-for-approval","never","exec","--skip-git-repo-check","--json","--ephemeral","-C",str(workspace)]
            if self.protect_hidden_answers:
                # The agent receives all task data through the harness prompt/tools. Deny OS
                # filesystem access so a benchmark key elsewhere on disk cannot be opened.
                a += ["--strict-config", "-c", 'default_permissions="selforg_hidden_data"',
                      "-c", 'permissions.selforg_hidden_data.filesystem={":root"="deny",":minimal"="read"}',
                      "-c", "permissions.selforg_hidden_data.network.enabled=false",
                      "-c", 'web_search="disabled"']
            else:
                a += ["--sandbox","read-only"]
            a += ["-c","mcp_servers={}"]
        elif self.kind == "claude":
            a=[self.executable,"-p","--output-format","json","--tools","","--permission-mode","dontAsk","--setting-sources","user","--no-session-persistence","--strict-mcp-config","--system-prompt",SYSTEM_PROMPT]
        elif self.kind == "pi":
            a=[self.executable,"--mode","json","--no-session","--no-tools","--no-extensions",
               "--no-skills","--no-prompt-templates","--no-context-files","--no-mcp",
               "--system-prompt",SYSTEM_PROMPT]
        else: raise BackendError("unsupported backend")
        if self.model: a += ["--model",self.model]
        return a + (["-"] if self.kind == "codex" else [])
    async def decide(self, prompt: str, workspace: Path) -> Reply:
        full=("Return one JSON object: {\"action\":\"<tool name>\",\"arguments\":object,\"reason\":string}. "
              "The action must be a tool name from AVAILABLE ACTIONS; do not wrap it as action=\"tool\". "
              "Do not use native tools.\nHarness context:\n"+prompt)
        raw=await _invoke(self.argv(workspace),full,workspace,self.timeout,True,self.kind)
        final, usage = _json_result(raw,self.kind)
        try:
            reply = parse_reply(final)
        except ReplyParseError as exc:
            exc.usage = _normalize_usage(self.kind, usage)
            exc.stop_reason = None
            for line in raw.splitlines():
                try:
                    event = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(event, dict):
                    continue
                msg = event.get("message", event)
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    exc.stop_reason = msg.get("stopReason", msg.get("stop_reason"))
            raise
        reply.usage=_normalize_usage(self.kind,usage)
        return reply

class CommandBackend:
    def __init__(self, command, timeout_seconds=180):
        if not isinstance(command,list) or not command or not all(isinstance(x,str) for x in command): raise BackendError("command must be a nonempty argv list")
        self.command,self.timeout=command,timeout_seconds
    async def decide(self,prompt,workspace):
        raw=await _invoke(self.command,prompt,workspace,self.timeout,True)
        return parse_reply(raw)

def build_backend(config: dict):
    kind=config.get("type"); timeout=float(config.get("timeout_seconds",180))
    if not math.isfinite(timeout) or timeout<=0: raise BackendError("timeout_seconds must be finite and positive")
    if kind=="command": return CommandBackend(config.get("argv",config.get("command",[])),timeout)
    if kind in ("codex","claude","pi"):
        return NativeBackend(kind,config.get("executable"),config.get("model"),timeout,
                             protect_hidden_answers=config.get("_protect_hidden_answers", False))
    raise BackendError("type must be codex, claude, pi, or command")
