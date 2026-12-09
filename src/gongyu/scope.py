"""Resolve each logical selection from flags, the installation record, or PATH."""

import json
import re
import shutil
from dataclasses import dataclass

from . import __version__
from .herdr import TOOLS
from .paths import regular

HARNESSES = ("claude", "agy", "codex", "copilot")


class UsageError(ValueError):
    pass


def harness_list(value):
    names = value.split(",") if value != "all" else list(HARNESSES)
    if any(n not in HARNESSES for n in names) or len(set(names)) != len(names):
        raise UsageError("--harnesses requires all or distinct names from " + ", ".join(HARNESSES))
    return names


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def saved_record(path):
    if regular(path) is None:
        return None
    return parse_record(path.read_bytes())


def parse_record(raw):
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    keys = {"schema_version", "gongyu_version", "harnesses", "runtime", "manuals"}
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError("unexpected or missing installation record fields")
    names = data["harnesses"]
    if (type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["gongyu_version"], str)
            or not re.fullmatch(r"\d+\.\d+\.\d+", data["gongyu_version"])
            or not isinstance(names, list) or not names or any(n not in HARNESSES for n in names)
            or len(names) != len(set(names)) or data["runtime"] not in ("herdr", "none")
            or data["manuals"] not in ("generate", "existing")
            or (data["runtime"] == "none" and data["manuals"] != "existing")):
        raise ValueError("invalid installation record values")
    return data


@dataclass
class Scope:
    harnesses: list[str]
    runtime: str
    manuals: str
    origin: dict[str, str]
    clis: dict[str, str | None]
    saved: dict | None
    error: str | None

    @classmethod
    def resolve(cls, args, homes):
        paths = {tool: shutil.which(tool) for tool in (*HARNESSES, *TOOLS)}
        error = None
        try:
            saved = saved_record(homes.record)
        except (ValueError, OSError, RecursionError) as exc:
            saved = None
            error = f"Cannot use {homes.record}: {exc}"
        origin = {}

        def select(key, explicit, default, *, inherit=True):
            if explicit is not None:
                origin[key] = "explicit"
                return explicit
            if saved is not None and inherit:
                origin[key] = "persisted"
                return saved[key]
            origin[key] = "auto"
            return default

        names = select("harnesses", args.harnesses, [n for n in HARNESSES if paths[n]])
        runtime = select("runtime", args.runtime, "herdr" if all(paths[t] for t in TOOLS) else "none")
        manual_flag = getattr(args, "manuals", None)
        if runtime == "none" and manual_flag is not None:
            raise UsageError("--manuals requires --runtime herdr")
        manuals = select("manuals", manual_flag, "generate" if runtime == "herdr" else "existing",
                         inherit=runtime == "herdr" and saved is not None and saved["runtime"] == "herdr")
        return cls(names, runtime, manuals, origin, paths, saved, error)

    def logical(self):
        return {"harnesses": self.harnesses, "runtime": self.runtime, "manuals": self.manuals}

    def selection(self):
        return {**self.logical(), "origin": self.origin}

    def record(self):
        return {"schema_version": 1, "gongyu_version": __version__, **self.logical()}
