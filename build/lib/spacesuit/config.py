"""The settings of spacesuit (AGY_MCP_* variables) and the choice of the model."""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from .errors import AgyError
from .sandbox import SandboxConfig

def _home_bin(name: str) -> str | None:
    """agy's installer puts it in $HOME/.local/bin, which may be missing from PATH
    (e.g. in a distrobox, where $HOME differs from the host's)."""
    p = Path.home() / ".local" / "bin" / name
    return str(p) if os.access(p, os.X_OK) else None


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise AgyError(f"{name}={raw!r} must be a whole number of 1 or more.")
    return value


class Config(SandboxConfig):
    def __init__(self) -> None:
        super().__init__()
        env = os.environ.get
        self.agy = env("AGY_MCP_AGY") or shutil.which("agy") or _home_bin("agy")
        self.timeout = _positive_int("AGY_MCP_TIMEOUT", 600)
        self.models = [m.strip() for m in env("AGY_MCP_MODELS", "").split(",") if m.strip()]
        self.default_model = env("AGY_MCP_DEFAULT_MODEL") or None
        self.tool_models = parse_tool_models(env("AGY_MCP_TOOL_MODELS", ""))
        # Find a default that the allow-list refuses now, not at the first call.
        defaults = {"AGY_MCP_DEFAULT_MODEL": self.default_model,
                    **{f"AGY_MCP_TOOL_MODELS ({t})": m for t, m in self.tool_models.items()}}
        for name, model in defaults.items():
            if model and self.models and model not in self.models:
                raise AgyError(f"{name} is {model!r}, but AGY_MCP_MODELS allows only: "
                               f"{', '.join(self.models)}")
        self.log_path = Path(os.path.expanduser(
            env("AGY_MCP_LOG", "~/.local/state/agy-mcp/calls.jsonl")))
        self.slots = threading.BoundedSemaphore(_positive_int("AGY_MCP_MAX_CONCURRENT", 2))


    def require_agy(self) -> str:
        if not self.agy:
            raise AgyError("agy not found on PATH. Install the Antigravity CLI, run `agy` once "
                           "interactively to sign in, or set AGY_MCP_AGY.")
        return self.agy

    def extra_expose(self) -> list[Path]:
        if not self.agy:
            return []
        # Both the path that we run and the file that it points to.
        return [Path(os.path.abspath(self.agy)), Path(self.agy).resolve()]


TOOL_KINDS = ("ask", "review", "implement")


def parse_tool_models(raw: str) -> dict[str, str]:
    """AGY_MCP_TOOL_MODELS: "ask=model-a,review=model-b". "agy_ask" works as a key too."""
    out = {}
    for item in raw.split(","):
        if not item.strip():
            continue
        key, sep, value = item.partition("=")
        key = key.strip().removeprefix("agy_")
        if not sep or not value.strip() or key not in TOOL_KINDS:
            raise AgyError(f"AGY_MCP_TOOL_MODELS: cannot read {item.strip()!r}. Use for example "
                           f"\"ask=model-a,review=model-b\". Tools: {', '.join(TOOL_KINDS)}.")
        out[key] = value.strip()
    return out


def pick_model(cfg: Config, model: str | None, tool: str = "ask") -> str | None:
    """The model that a call names, else the default for its tool, else the general default,
    else the first allowed model, else none (agy's own default)."""
    model = (model or cfg.tool_models.get(tool) or cfg.default_model
             or (cfg.models[0] if cfg.models else None))
    if model and cfg.models and model not in cfg.models:
        raise AgyError(f"model {model!r} is not allowed here. Allowed: {', '.join(cfg.models)}")
    return model


def model_defaults(cfg: Config) -> str:
    """One line on the models that this server uses when a call names none."""
    parts = [f"agy_{t}: {pick_model(cfg, None, t) or 'the agy default'}" for t in TOOL_KINDS]
    text = "When a call names no model, this server uses: " + ", ".join(parts) + "."
    if cfg.models:
        text += f" Allowed models: {', '.join(cfg.models)}."
    return text
