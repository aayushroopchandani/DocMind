"""A real MongoDB that lasts only as long as the tests that use it.

The stand-in databases in the other tests can't show everything that MongoDB
does. This starts the `mongod` installed on this computer in a temporary folder,
or uses the server in MONGODB_TEST_URI if that is set. It never uses MONGODB_URI,
which is the application's own database.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from functools import lru_cache

from pymongo import MongoClient
from pymongo.errors import PyMongoError


_START_SECONDS = 30


@lru_cache(maxsize=1)
def temporary_mongodb_uri() -> str:
    """Return the address of a replica set, or skip the tests that need one."""

    configured = os.getenv("MONGODB_TEST_URI", "").strip()
    if configured:
        return configured
    program = shutil.which("mongod")
    if program is None:
        raise unittest.SkipTest("install MongoDB or set MONGODB_TEST_URI")
    return _start(program)


def _start(program: str) -> str:
    folder = tempfile.mkdtemp(prefix="docmind-test-mongodb-")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen(
        [
            program,
            "--dbpath",
            folder,
            "--port",
            str(port),
            "--bind_ip",
            "127.0.0.1",
            # Transactions only work in a replica set, even one with one member.
            "--replSet",
            "rs0",
            "--wiredTigerCacheSizeGB",
            "0.25",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def stop() -> None:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - stuck shutdown
            server.kill()
            server.wait()
        shutil.rmtree(folder, ignore_errors=True)
        temporary_mongodb_uri.cache_clear()

    unittest.addModuleCleanup(stop)
    client = MongoClient(
        "127.0.0.1",
        port,
        directConnection=True,
        serverSelectionTimeoutMS=1_000,
    )
    try:
        _wait_for(lambda: client.admin.command("ping"))
        client.admin.command(
            "replSetInitiate",
            {"_id": "rs0", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]},
        )
        _wait_for(lambda: client.admin.command("hello")["isWritablePrimary"])
    finally:
        client.close()
    return f"mongodb://127.0.0.1:{port}/?replicaSet=rs0"


def _wait_for(is_ready) -> None:
    deadline = time.monotonic() + _START_SECONDS
    while True:
        try:
            if is_ready():
                return
        except PyMongoError:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError("the temporary MongoDB did not start")
        time.sleep(0.1)


__all__ = ["temporary_mongodb_uri"]
