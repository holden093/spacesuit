"""The D-Bus filter: agy reaches only the keyring calls that it needs for its login."""
from __future__ import annotations

import contextlib
import os
import select
import shutil
import subprocess
import tempfile
from pathlib import Path

from .errors import AgyError

# The keyring calls that agy makes to read its login, as seen with AGY_MCP_DBUS_LOG
# (agy 1.5.30): open a session, unlock, search the "login" collection, read an item,
# close the session. Only these pass the filter: no writes or deletes, no bulk
# Service.GetSecrets, and no other collection. The filter cannot see call arguments,
# so inside the "login" collection agy can still read any item.
SECRETS = "org.freedesktop.secrets"


_S = "/org/freedesktop/secrets"


DBUS_CALLS = [
    f"org.freedesktop.DBus.Peer.Ping@{_S}",
    f"org.freedesktop.DBus.Properties.Get@{_S}",
    f"org.freedesktop.Secret.Service.OpenSession@{_S}",
    f"org.freedesktop.Secret.Service.Unlock@{_S}",
    f"org.freedesktop.Secret.Session.Close@{_S}/session/*",
    f"org.freedesktop.Secret.Collection.SearchItems@{_S}/collection/login",
    f"org.freedesktop.Secret.Item.GetSecret@{_S}/collection/login/*",
]


def dbus_rules(mode: str) -> list[str]:
    """xdg-dbus-proxy rules. "filter": only DBUS_CALLS. "keyring": all of the Secret Service."""
    if mode == "keyring":
        return [f"--talk={SECRETS}"]
    return [f"--call={SECRETS}={rule}" for rule in DBUS_CALLS]


@contextlib.contextmanager
def dbus_filter(cfg: SandboxConfig):
    """Yield the socket to show as the session bus in the sandbox, or None.

    With xdg-dbus-proxy (the filter that Flatpak uses), agy reaches only the keyring.
    Without it, agy reaches the whole session bus, and check() warns about it."""
    if not cfg.dbus:
        yield None
        return
    if cfg.dbus_mode not in ("filter", "keyring"):
        yield cfg.dbus
        return
    tmp = Path(tempfile.mkdtemp(prefix="spacesuit-bus-"))
    ready_r = ready_w = -1
    proxy = None
    try:
        sock = tmp / "bus"
        ready_r, ready_w = os.pipe()
        with open(cfg.dbus_log, "a") if cfg.dbus_log else open(os.devnull, "w") as log:
            proxy = subprocess.Popen(
                [cfg.dbus_proxy, f"--fd={ready_w}", f"unix:path={cfg.dbus}", str(sock), "--filter",
                 *dbus_rules(cfg.dbus_mode), *(["--log"] if cfg.dbus_log else [])],
                pass_fds=(ready_w,), stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True)
        os.close(ready_w)
        ready_w = -1
        ok, _, _ = select.select([ready_r], [], [], 10)
        if not ok or not os.read(ready_r, 1):
            raise AgyError("xdg-dbus-proxy did not start. Set AGY_MCP_DBUS=open to run without "
                           "the filter, or AGY_MCP_DBUS=off to give agy no D-Bus access.")
        yield sock
    except OSError as e:
        raise AgyError(f"could not start the D-Bus filter: {e}") from e
    finally:
        for fd in (ready_w, ready_r):
            if fd >= 0:
                os.close(fd)  # the proxy stops when the read end closes
        if proxy is not None:
            try:
                proxy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proxy.kill()
                proxy.wait()
        shutil.rmtree(tmp, ignore_errors=True)
