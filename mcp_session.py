"""ENH-26: long-lived MCP stdio sessions (opt-in), so a data call costs a round trip instead of a process start.

Today every data call starts ``npx -y mcp-remote <url>``, repeats the MCP handshake, makes ONE call and kills the
process. The code's own notes measure that at ~7 s per call and 15-25 calls per bridge refresh (117-128 s observed
against a 50 s budget). A session keeps one ``mcp-remote`` process per server URL alive and reuses it.

Switches (all environment variables; nothing changes unless SUTRANA_MCP_PERSISTENT is on):
    SUTRANA_MCP_PERSISTENT        1/true to use sessions (default off)
    SUTRANA_MCP_MAX_INFLIGHT      simultaneous calls per server over one process (default 1 = strictly one at a time)
    SUTRANA_MCP_IDLE_TTL_SEC      restart a session that has been idle this long (default 1800)
    SUTRANA_MCP_START_TIMEOUT_SEC allowed for process start + handshake (default 45)

Behavioural contract, chosen so that turning sessions on cannot make data worse than the one-shot path:
  * ``call()`` returns exactly what the one-shot helpers return: the JSON parsed from ``content[0].text``
    (dict or list), or None on a timeout, a tool error or an unparseable reply.
  * ``call()`` raises ``SessionUnavailable`` only for TRANSPORT failures (cannot start, handshake failed, the
    process died, broken pipe). The callers then fall back to the one-shot path for that call. A plain timeout
    does NOT fall back (that would double the wait on a slow server); it returns None, as the one-shot would.
  * After two consecutive timeouts, or any process death, the session is torn down (whole process tree) and
    started afresh on the next call, so a wedged connection or an expired login heals itself.
"""
from __future__ import annotations

import atexit
import itertools
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

_logger = logging.getLogger("sutrana.mcp_session")


class SessionUnavailable(Exception):
    """The session could not be used for transport reasons; the caller may use the one-shot path instead."""


def persistent_enabled() -> bool:
    return os.getenv("SUTRANA_MCP_PERSISTENT", "").strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def default_command(url: str) -> List[str]:
    if os.name == "nt":
        return ["cmd.exe", "/c", "npx.cmd", "-y", "mcp-remote", url]
    return ["npx", "-y", "mcp-remote", url]


# Tests (and local experiments) replace this to run a fake server instead of npx.
COMMAND_FACTORY: Callable[[str], List[str]] = default_command


def _kill_tree(proc: Optional[subprocess.Popen]) -> None:
    """Kill the process and everything under it (cmd.exe -> npx -> node on Windows). Never raises."""
    if proc is None:
        return
    try:
        from kite_mcp_server import _kill_proc_box
        _kill_proc_box([proc], "mcp_session")
        return
    except Exception as exc:  # noqa: BLE001
        _logger.debug("tree kill helper unavailable (%s); using single-process kill", exc)
    try:
        proc.kill()
        proc.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _logger.debug("single-process kill incomplete: %s", exc)


class _Slot:
    __slots__ = ("event", "response", "dead")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.response: Optional[Dict[str, Any]] = None
        self.dead = False


class McpSession:
    """One long-lived ``mcp-remote`` process for one server URL. Thread-safe."""

    def __init__(self, url: str, client_name: str = "sutrana-mcp-bridge",
                 command_factory: Optional[Callable[[str], List[str]]] = None,
                 max_inflight: Optional[int] = None, idle_ttl: Optional[float] = None,
                 start_timeout: Optional[float] = None) -> None:
        self.url = url
        self.client_name = client_name
        self._command_factory = command_factory
        self._max_inflight = max(1, int(max_inflight if max_inflight is not None else _env_float("SUTRANA_MCP_MAX_INFLIGHT", 1)))
        self._idle_ttl = float(idle_ttl if idle_ttl is not None else _env_float("SUTRANA_MCP_IDLE_TTL_SEC", 1800))
        self._start_timeout = float(start_timeout if start_timeout is not None else _env_float("SUTRANA_MCP_START_TIMEOUT_SEC", 45))
        self._sem = threading.BoundedSemaphore(self._max_inflight)
        self._life = threading.RLock()        # process lifecycle
        self._wlock = threading.Lock()        # one writer at a time on stdin
        self._plock = threading.Lock()        # pending-slot table
        self._pending: Dict[int, _Slot] = {}
        self._ids = itertools.count(100)
        self._proc: Optional[subprocess.Popen] = None
        self._last_used = 0.0
        self._consecutive_timeouts = 0
        self._stats = {"starts": 0, "calls": 0, "ok": 0, "timeouts": 0, "tool_errors": 0, "unavailable": 0}

    # ------------------------------------------------------------------ lifecycle
    def _spawn_command(self) -> List[str]:
        factory = self._command_factory or COMMAND_FACTORY
        if factory is default_command and not (shutil.which("npx") or shutil.which("npx.cmd")):
            raise SessionUnavailable("npx is not installed")
        return factory(self.url)

    def _alive(self) -> bool:
        p = self._proc
        return p is not None and p.poll() is None

    def _teardown(self, reason: str) -> None:
        with self._life:
            proc, self._proc = self._proc, None
            with self._plock:
                for slot in self._pending.values():
                    slot.dead = True
                    slot.event.set()
                self._pending.clear()
            if proc is not None:
                _logger.info("MCP session closed (%s): %s pid=%s", reason, self.url, getattr(proc, "pid", "?"))
                _kill_tree(proc)

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue                      # banner / log line: not JSON-RPC
                if not isinstance(msg, dict) or msg.get("id") is None or "method" in msg:
                    continue                      # notification or server-initiated request: not our answer
                with self._plock:
                    slot = self._pending.get(msg["id"])
                if slot is not None:
                    slot.response = msg
                    slot.event.set()
        except (OSError, ValueError):
            pass
        finally:
            with self._plock:                    # EOF: wake every waiter so none sleeps until its timeout
                if self._proc is proc:
                    for slot in self._pending.values():
                        slot.dead = True
                        slot.event.set()

    @staticmethod
    def _drain(stream) -> None:
        """Read and discard stderr: a full, unread pipe would eventually block the node process."""
        try:
            for _ in stream:
                pass
        except (OSError, ValueError):
            pass

    def _send(self, payload: Dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise SessionUnavailable("session not running")
        try:
            with self._wlock:
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise SessionUnavailable(f"write failed: {exc}") from exc

    def _request(self, method: str, params: Dict[str, Any], timeout: float) -> Optional[Dict[str, Any]]:
        """Send one request and wait for its reply. Returns the JSON-RPC message, or None on timeout."""
        rid = next(self._ids)
        slot = _Slot()
        with self._plock:
            self._pending[rid] = slot
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            slot.event.wait(timeout)
        finally:
            with self._plock:
                self._pending.pop(rid, None)
        if slot.dead:
            raise SessionUnavailable("process exited while waiting for a reply")
        return slot.response

    def _start(self) -> None:
        cmd = self._spawn_command()
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace", shell=False)
        except OSError as exc:
            raise SessionUnavailable(f"cannot start MCP process: {exc}") from exc
        self._proc = proc
        threading.Thread(target=self._reader, args=(proc,), daemon=True, name="mcp-reader").start()
        threading.Thread(target=self._drain, args=(proc.stderr,), daemon=True, name="mcp-stderr").start()
        self._stats["starts"] += 1
        try:
            reply = self._request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                                 "clientInfo": {"name": self.client_name, "version": "1.0.0"}},
                                  self._start_timeout)
            if reply is None or "error" in reply:
                raise SessionUnavailable("MCP handshake failed or timed out")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except SessionUnavailable:
            self._teardown("handshake failed")
            raise
        self._consecutive_timeouts = 0
        self._last_used = time.time()      # a brand-new session is not idle (else a second caller would kill it)
        _logger.info("MCP session started: %s pid=%s", self.url, proc.pid)

    def _ensure_started(self) -> None:
        with self._life:
            if self._alive() and (time.time() - self._last_used) <= self._idle_ttl:
                return
            if self._proc is not None:
                self._teardown("idle" if self._alive() else "process exited")
            self._start()

    def close(self) -> None:
        self._teardown("shutdown")

    # ------------------------------------------------------------------ calls
    def call(self, tool: str, arguments: Dict[str, Any], timeout: float = 8.0) -> Any:
        """Call a tool. See the module docstring for the return / raise contract."""
        if not self._sem.acquire(timeout=max(0.0, float(timeout))):
            self._stats["timeouts"] += 1
            return None                           # another call held the session for the whole window
        try:
            self._stats["calls"] += 1
            try:
                self._ensure_started()
                self._last_used = time.time()
                # The call's own clock starts once the session is ready: a slow first start must not make the
                # first call time out on a perfectly healthy server.
                reply = self._request("tools/call", {"name": tool, "arguments": arguments}, float(timeout))
            except SessionUnavailable:
                self._stats["unavailable"] += 1
                self._teardown("transport failure")
                raise
            self._last_used = time.time()
            if reply is None:
                self._stats["timeouts"] += 1
                self._consecutive_timeouts += 1
                if self._consecutive_timeouts >= 2:
                    self._teardown("two consecutive timeouts")
                    self._consecutive_timeouts = 0
                return None
            self._consecutive_timeouts = 0
            if "error" in reply:
                self._stats["tool_errors"] += 1
                _logger.debug("MCP tool error (%s %s): %s", self.url, tool, reply.get("error"))
                return None
            try:
                content = reply.get("result", {}).get("content", [])
                text = content[0].get("text", "") if content else ""
                parsed = json.loads(text) if text else None
            except (ValueError, TypeError, AttributeError, IndexError):
                self._stats["tool_errors"] += 1
                return None
            if parsed is not None:
                self._stats["ok"] += 1
            return parsed
        finally:
            self._sem.release()

    def stats(self) -> Dict[str, Any]:
        return dict(self._stats, url=self.url, alive=self._alive())


# --------------------------------------------------------------------------- registry
_SESSIONS: Dict[str, McpSession] = {}
_REG_LOCK = threading.Lock()


def get_session(url: str, client_name: str = "sutrana-mcp-bridge") -> McpSession:
    with _REG_LOCK:
        s = _SESSIONS.get(url)
        if s is None:
            s = _SESSIONS[url] = McpSession(url, client_name)
        return s


def shutdown_all() -> None:
    with _REG_LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for s in sessions:
        s.close()


def stats_line() -> str:
    """One telemetry fragment per session, e.g. 'kite.trade[starts=1 calls=22 ok=22 timeouts=0]'."""
    with _REG_LOCK:
        sessions = list(_SESSIONS.values())
    if not sessions:
        return "no sessions"
    parts = []
    for s in sessions:
        st = s.stats()
        host = st["url"].split("//")[-1].split("/")[0]
        parts.append(f"{host}[starts={st['starts']} calls={st['calls']} ok={st['ok']} timeouts={st['timeouts']} "
                     f"errors={st['tool_errors']} fallbacks={st['unavailable']}]")
    return " ".join(parts)


atexit.register(shutdown_all)
