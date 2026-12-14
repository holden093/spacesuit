"""Read and check the configuration files of the agents (JSON, JSONC and TOML)."""
from __future__ import annotations

import json


def load_json(path: Path):
    try:
        data = json.loads(path.read_text() or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def toml_ok(text: str) -> bool:
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        return True     # cannot check on older Python; appending a block is still safe
    try:
        tomllib.loads(text)
        return True
    except tomllib.TOMLDecodeError:
        return False


def strip_jsonc(text: str) -> tuple[str, bool]:
    """Remove // and /* */ comments and trailing commas, outside strings.
    Returns the JSON text and whether any comment was found."""
    out, i, n, in_str, had_comments = [], 0, len(text), False, False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            in_str = c != '"'
            i += 1
        elif c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            had_comments = True
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            had_comments = True
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    s = "".join(out)
    result, in_str, i = [], False, 0
    while i < len(s):
        c = s[i]
        if in_str:
            result.append(c)
            if c == "\\" and i + 1 < len(s):
                result.append(s[i + 1])
                i += 2
                continue
            in_str = c != '"'
        elif c == '"':
            in_str = True
            result.append(c)
        elif c == ",":
            rest = s[i + 1:].lstrip()
            if not rest.startswith(("}", "]")):
                result.append(c)
        else:
            result.append(c)
        i += 1
    return "".join(result), had_comments
