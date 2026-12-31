"""轻量进程内事件总线，用于 /api/v1/events SSE 实时推送。

Uses ``asyncio.Queue`` for HTTP SSE consumers so open browser tabs consume zero
worker threads, while keeping ``publish()`` thread-safe and non-blocking (drop
oldest on slow subscribers).
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator

MAX_SUBSCRIBER_QUEUE = 64
MAX_SUBSCRIBERS = 128


class EventHub:
    def __init__(self, *, max_subscribers: int = MAX_SUBSCRIBERS, queue_size: int = MAX_SUBSCRIBER_QUEUE):
        self._lock = threading.Lock()
        self._async_subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._max_subscribers = max_subscribers
        self._queue_size = queue_size
        self._seq = 0

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._async_subs)

    def _enqueue_nowait(self, q: asyncio.Queue, event: dict) -> None:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def publish(self, topic: str, data: dict | None = None) -> None:
        with self._lock:
            self._seq += 1
            event = {
                'id': self._seq,
                'topic': str(topic),
                'at': time.time(),
                'data': data or {},
            }
            targets = list(self._async_subs)
        for loop, q in targets:
            try:
                loop.call_soon_threadsafe(self._enqueue_nowait, q, event)
            except RuntimeError:
                # Event loop already closed; drop dead subscriber cleanly.
                with self._lock:
                    self._async_subs.discard((loop, q))

    def subscribe_async(self, loop: asyncio.AbstractEventLoop) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue] | None:
        sub = (loop, asyncio.Queue(maxsize=self._queue_size))
        with self._lock:
            if len(self._async_subs) >= self._max_subscribers:
                return None
            self._async_subs.add(sub)
        return sub

    def unsubscribe_async(self, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            self._async_subs.discard(sub)


def format_sse(event: dict) -> str:
    payload = json.dumps(event.get('data') or {}, ensure_ascii=False)
    topic = str(event.get('topic') or 'message').replace('\n', ' ').replace('\r', ' ')
    event_id = event.get('id', '')
    lines = []
    if event_id != '':
        lines.append(f'id: {event_id}')
    lines.append(f'event: {topic}')
    lines.append(f'data: {payload}')
    return '\n'.join(lines) + '\n\n'


async def aiter_sse(hub: EventHub, *, heartbeat_seconds: float = 15.0) -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    sub = hub.subscribe_async(loop)
    if sub is None:
        yield format_sse({'topic': 'busy', 'data': {'message': 'Too many active event subscribers'}})
        return
    _, q = sub
    try:
        yield format_sse({'topic': 'connected', 'data': {'subscribers': hub.subscriber_count}})
        while True:
            try:
                event = await asyncio.wait_for(q.get(), timeout=heartbeat_seconds)
                yield format_sse(event)
            except asyncio.TimeoutError:
                yield ': heartbeat\n\n'
    finally:
        hub.unsubscribe_async(sub)
