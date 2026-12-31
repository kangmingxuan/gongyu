"""Resolve each logical selection from flags, the installation record, or PATH."""

import json
import re
import shutil
from dataclasses import dataclass

from . import __version__
from . import herdr
from .harnesses import REGISTRY
from .herdr import TOOLS
from .paths import regular
from .text import unique_keys

HARNESSES = tuple(REGISTRY)


class UsageError(ValueError):
    pass


def harness_list(value):
    names = value.split(",") if value != "all" else list(HARNESSES)
    if any(n not in HARNESSES for n in names) or len(set(names)) != len(names):
        raise UsageError("--harnesses requires all or distinct names from " + ", ".join(HARNESSES))
    return names


def saved_record(path):
    if regular(path) is None:
        return None
    return parse_record(path.read_bytes())


def parse_record(raw):
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    version = data.get("schema_version") if isinstance(data, dict) else None
    if type(version) is not int or version not in (1, 2, 3, 4):
        raise ValueError("invalid installation record version")
    keys = {"schema_version", "gongyu_version", "harnesses", "runtime"}
    if version == 1:
        keys.add("manuals")
    if version >= 3:
        keys.add("herdr_assets")
    if set(data) != keys:
        raise ValueError("unexpected or missing installation record fields")
    names = data["harnesses"]
    if (not isinstance(data["gongyu_version"], str)
            or not re.fullmatch(r"\d+\.\d+\.\d+", data["gongyu_version"])
            or not isinstance(names, list) or not names or any(n not in HARNESSES for n in names)
            or len(names) != len(set(names)) or data["runtime"] not in ("herdr", "none")):
        raise ValueError("invalid installation record values")
    if version == 1 and (data["manuals"] not in ("generate", "existing")
                         or (data["runtime"] == "none" and data["manuals"] != "existing")):
        raise ValueError("invalid installation record values")
    if version >= 3:
        herdr.validate_ownership(data["herdr_assets"], with_program_digests=version == 4)
    return data


@dataclass
class Scope:
    harnesses: list[str]
    runtime: str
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
            if not isinstance(exc, OSError):
                error += (". Preserve this file. Use the Gongyu version that wrote it, "
                          "or restore a verified backup.")
        origin = {}

        def select(key, explicit, default):
            if explicit is not None:
                origin[key] = "explicit"
                return explicit
            if saved is not None:
                origin[key] = "persisted"
                return saved[key]
            origin[key] = "auto"
            return default

        names = select("harnesses", args.harnesses, [n for n in HARNESSES if paths[n]])
        runtime = select("runtime", args.runtime, "herdr" if all(paths[t] for t in TOOLS) else "none")
        return cls(names, runtime, origin, paths, saved, error)

    def logical(self):
        return {"harnesses": self.harnesses, "runtime": self.runtime}

    def selection(self):
        return {**self.logical(), "origin": self.origin}

    def record(self, ownership):
        record = {"schema_version": 2, "gongyu_version": __version__, **self.logical()}
        if any(ownership.values()):
            record.update(schema_version=4 if ownership.get("program_digests") else 3, herdr_assets=ownership)
        return record
