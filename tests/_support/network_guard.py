"""Block real socket connects when ``NO_NETWORK=1`` (defense in depth with respx)."""

from __future__ import annotations

import os
import socket

import pytest


@pytest.fixture(scope="session", autouse=True)
def _block_real_network_connects() -> None:
    if os.environ.get("NO_NETWORK") != "1":
        yield
        return

    original = socket.socket.connect

    def guarded_connect(self: socket.socket, address: object) -> None:
        raise OSError(f"NO_NETWORK=1 forbids socket connect to {address!r}")

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]
