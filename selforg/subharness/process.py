"""Subprocess runner with whole-process-group cleanup, bounded stderr, and line streaming."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import signal
from typing import Awaitable, Callable


@dataclass
class ProcessOutcome:
    returncode: int | None
    stderr_tail: str
    timed_out: bool


async def _drain_stderr(stream: asyncio.StreamReader, sink: bytearray, limit: int) -> None:
    try:
        while True:
            chunk = await stream.read(8192)
            if not chunk:
                break
            sink.extend(chunk)
            if len(sink) > limit:
                del sink[:len(sink) - limit]
    except asyncio.CancelledError:
        raise
    except Exception:
        return


async def _kill_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            return
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except (asyncio.TimeoutError, ProcessLookupError):
        pass


async def run_streaming(argv: list[str], cwd: Path, env: dict[str, str], timeout_sec: float,
                        on_line: Callable[[str], Awaitable[None]],
                        stdin_text: str | None = None, log_path: Path | None = None,
                        max_stderr: int = 65536, keep_raw_line=None,
                        append_log: bool = False) -> ProcessOutcome:
    cwd.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=str(cwd), env=env,
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    stderr_buf = bytearray()
    stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, stderr_buf, max_stderr))  # type: ignore[arg-type]
    stdin_task: asyncio.Task | None = None
    log_file = None
    timed_out = False
    try:
        if log_path is not None:
            log_file = log_path.open("a" if append_log else "w", encoding="utf-8")
        if stdin_text is not None and proc.stdin is not None:
            async def write_stdin() -> None:
                try:
                    proc.stdin.write(stdin_text.encode("utf-8"))
                    await proc.stdin.drain()
                    proc.stdin.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass
            stdin_task = asyncio.create_task(write_stdin())

        async def read_loop() -> None:
            buf = bytearray()
            while True:
                chunk = await proc.stdout.read(65536)  # type: ignore[union-attr]
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    nl = buf.find(b"\n")
                    if nl < 0:
                        break
                    raw = bytes(buf[:nl])
                    del buf[:nl + 1]
                    line = raw.decode("utf-8", errors="replace")
                    if log_file is not None and (keep_raw_line is None or keep_raw_line(line)):
                        log_file.write(line + "\n")
                    await on_line(line)
            if buf:
                line = bytes(buf).decode("utf-8", errors="replace")
                if log_file is not None and (keep_raw_line is None or keep_raw_line(line)):
                    log_file.write(line + "\n")
                await on_line(line)
            if log_file is not None:
                log_file.flush()

        try:
            async with asyncio.timeout(max(0.1, float(timeout_sec))):
                await read_loop()
        except asyncio.TimeoutError:
            timed_out = True
        await _kill_group(proc)
        await proc.wait()
    except BaseException:
        await _kill_group(proc)
        raise
    finally:
        if log_file is not None:
            log_file.close()
        for task in (stdin_task, stderr_task):
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    return ProcessOutcome(proc.returncode, stderr_buf.decode("utf-8", errors="replace"), timed_out)
