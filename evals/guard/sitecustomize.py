"""Network guard for the offline evals.

Loaded into every Python subprocess through PYTHONPATH. Any attempt to resolve or
connect to a non-loopback host is recorded in $SCROLLCLAW_GUARD_LOG and refused, so
a test that would have reached a real provider fails instead of spending.
"""
import os
import socket

_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}


def _record(target):
    path = os.environ.get("SCROLLCLAW_GUARD_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"python {target}\n")


def _host_of(address):
    if isinstance(address, tuple) and address:
        return str(address[0])
    return ""


def install():
    if getattr(socket, "_scrollclaw_guard", False):
        return
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def getaddrinfo(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name not in _LOCAL and not name.startswith("127."):
            _record(f"resolve {name}")
            raise OSError(f"network guard: blocked lookup of {name}")
        return real_getaddrinfo(host, *args, **kwargs)

    def check(sock, address):
        if sock.family == getattr(socket, "AF_UNIX", None):
            return
        host = _host_of(address)
        if host not in _LOCAL and not host.startswith("127."):
            _record(f"connect {address}")
            raise OSError(f"network guard: blocked connection to {address}")

    def connect(self, address):
        check(self, address)
        return real_connect(self, address)

    def connect_ex(self, address):
        check(self, address)
        return real_connect_ex(self, address)

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket._scrollclaw_guard = True


if os.environ.get("SCROLLCLAW_GUARD_LOG"):
    install()
