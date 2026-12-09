"""Live events per project, delivered to the browser over Server-Sent Events."""
import asyncio
from collections import defaultdict
from typing import AsyncIterator

HEARTBEAT_SECONDS = 20  # well under Azure's four-minute idle timeout for TCP connections
_subscribers: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(set)


def publish(project_id: int, event: dict) -> None:
    """Safe to call from any thread: request handlers run in a thread pool, the agent on the loop."""
    for loop, queue in list(_subscribers.get(project_id, ())):
        loop.call_soon_threadsafe(queue.put_nowait, event)


async def subscribe(project_id: int) -> AsyncIterator[dict | None]:
    """Yields the project's events, and None after HEARTBEAT_SECONDS without one."""
    entry = (asyncio.get_running_loop(), asyncio.Queue())
    _subscribers[project_id].add(entry)
    try:
        while True:
            try:
                yield await asyncio.wait_for(entry[1].get(), HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                yield None
    finally:
        _subscribers[project_id].discard(entry)
