"""The background task decorator."""

import asyncio

import pytest

from fastapi_radar import track_background_task

from .conftest import API


@pytest.fixture
def tasks(client):
    return lambda: client.get(f"{API}/tasks").json()


def test_sync_task(radar, tasks):
    @track_background_task(radar.get_session)
    def add(a, b=2):
        """Add two numbers."""
        return a + b

    assert add(1, b=4) == 5
    assert add.__doc__ == "Add two numbers."
    (task,) = tasks()
    assert (task["name"], task["status"], task["error"]) == ("add", "completed", None)
    assert task["duration_ms"] >= 0


async def test_async_task_is_running_until_it_ends(radar, tasks):
    release = asyncio.Event()

    @track_background_task(radar.get_session)
    async def wait():
        await release.wait()

    running = asyncio.create_task(wait())
    await asyncio.sleep(0.05)
    assert tasks()[0]["status"] == "running"

    release.set()
    await running
    assert tasks()[0]["status"] == "completed"


async def test_cancelled_task_did_not_complete(radar, tasks):
    @track_background_task(radar.get_session)
    async def wait():
        await asyncio.sleep(60)

    running = asyncio.create_task(wait())
    await asyncio.sleep(0.05)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    assert (tasks()[0]["status"], tasks()[0]["error"]) == ("failed", "CancelledError")


def test_failure_is_recorded_and_raised(radar, tasks):
    @track_background_task(radar.get_session)
    def fail():
        raise RuntimeError("no printer")

    with pytest.raises(RuntimeError):
        fail()
    assert (tasks()[0]["status"], tasks()[0]["error"]) == ("failed", "no printer")


def test_request_id_can_be_given(radar, tasks):
    @track_background_task(radar.get_session)
    def send():
        pass

    send(_radar_request_id="abc")
    assert tasks()[0]["request_id"] == "abc"


def test_storage_failure_does_not_fail_the_task(radar, caplog):
    @track_background_task(radar.get_session)
    def add(a, b):
        return a + b

    radar.drop_tables()

    assert add(1, 2) == 3
    assert "Could not store a background task" in caplog.text
