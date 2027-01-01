"""Look up advisory Herdr activity for unassessed attempts."""

import json
import os
import subprocess
from concurrent.futures import Future, wait
from pathlib import Path
from threading import Thread
from time import monotonic

from . import harnesses
from .herdr import reject_nonfinite
from .text import unique_keys


OUTPUT_LIMIT = 64 * 1024
FULL_LIST_LIMIT = 512 * 1024
QUERY_TIMEOUT = 2
TOTAL_TIMEOUT = 5
LABEL = "gongyu.attempt="
OPTIONAL_FIELDS = {"parent": str, "status": str, "exit_code": int, "reason": str}


class OutputTooLarge(Exception):
    pass


def capture_listing(argv, timeout, *, limit=OUTPUT_LIMIT):
    deadline = monotonic() + timeout
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, shell=False)
    output = Future()

    def read_stdout():
        try:
            with proc.stdout as stream:
                data = stream.read(limit + 1)
            output.set_result(data)
        except Exception as exc:
            output.set_exception(exc)

    try:
        # The reader owns stdout. A descendant holding the pipe open cannot stall cleanup.
        Thread(target=read_stdout, daemon=True).start()
        completed, _ = wait((output,), timeout=max(0, deadline - monotonic()))
        if not completed:
            raise subprocess.TimeoutExpired(argv, timeout)
        data = output.result()
        if len(data) > limit:
            raise OutputTooLarge()
        return proc.wait(timeout=max(0, deadline - monotonic())), data
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def terminal_result(lookup, *, error=None, row=None):
    row = row or {}
    return {
        "lookup": lookup, "address": row.get("address"), "parent": row.get("parent"),
        "state": row.get("state"), "status": row.get("status") if row.get("state") == "live" else None,
        "exit_code": row.get("exit_code"), "reason": row.get("reason"), "error": error,
    }


def decode_listing(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys, parse_constant=reject_nonfinite)


def parse_listing(data):
    try:
        payload = decode_listing(data)
    except (ValueError, RecursionError):
        return terminal_result("unavailable", error="bad_response")
    rows = payload.get("terminals") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("address"), str)
        or row.get("state") not in ("live", "finished")
        or any(row.get(key) is not None and type(row[key]) is not kind for key, kind in OPTIONAL_FIELDS.items())
        for row in rows
    ):
        return terminal_result("unavailable", error="bad_response")
    if not rows:
        return terminal_result("none")
    if len(rows) > 1:
        return terminal_result("ambiguous")
    return terminal_result("found", row=rows[0])


def parse_full_listing(data):
    payload = decode_listing(data)
    rows = payload.get("terminals") if isinstance(payload, dict) else None
    hidden = payload.get("hidden_finished", 0) if isinstance(payload, dict) else None
    if not isinstance(rows, list) or type(hidden) is not int or hidden != 0:
        raise ValueError("expected a complete terminal list")
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("address"), str) or not row["address"]
                or row.get("state") not in ("live", "finished")
                or not isinstance(row.get("cwd"), str) or "\0" in row["cwd"]
                or not Path(row["cwd"]).is_absolute()):
            raise ValueError("expected a terminal address, state, and absolute cwd")
    return rows


def resolve_hc():
    executable = harnesses.resolve_executable("hc")
    if (executable and os.path.isabs(executable)
            and (os.name != "nt" or executable.lower().endswith(".exe"))):
        return executable
    return None


def probe(executable, attempt_id, timeout):
    """Return the observation and any error that should stop further queries."""
    try:
        argv = [executable, "ls", "--all", "--json", "--label", LABEL + attempt_id]
        code, data = capture_listing(argv, timeout)
        if code == 0:
            return parse_listing(data), None
        stop = f"exit_{code}"
    except OutputTooLarge:
        return terminal_result("unavailable", error="output_too_large"), None
    except subprocess.TimeoutExpired:
        stop = "timeout"
    except Exception:
        # Fail at the probe boundary so failures in Herdr cannot fail the ledger read.
        stop = "exec_failed"
    return terminal_result("unavailable", error=stop), stop


def enrich(assignments):
    if not os.environ.get("HC_TERMINAL_ID"):
        for row in assignments:
            row["terminal"] = terminal_result("unavailable", error="outside_herdr")
        return

    deadline = monotonic() + TOTAL_TIMEOUT
    stop = None
    try:
        executable = resolve_hc()
        if executable is None:
            stop = "hc_not_found"
    except Exception:
        stop = "exec_failed"

    for row in assignments:
        if stop is None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                stop = "budget"
            else:
                row["terminal"], stop = probe(executable, row["attempt_id"], min(QUERY_TIMEOUT, remaining))
                continue
        row["terminal"] = terminal_result("unavailable", error=stop)
