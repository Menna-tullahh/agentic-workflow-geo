"""Shared pytest fixtures. Tests never hit the network or read `.env` (use `Settings(_env_file=None)`)."""
from __future__ import annotations

import pytest

from app.integrations.taskmgmt import TaskMgmtClient
from tests.helpers.fake_transport import FakeTransport


@pytest.fixture()
def fake_transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture()
def client(fake_transport: FakeTransport) -> TaskMgmtClient:
    return TaskMgmtClient(
        base_url="https://x/taskmgmt",
        token="Bearer TESTTOKEN",
        backoff_s=0,
        transport=fake_transport,
    )
