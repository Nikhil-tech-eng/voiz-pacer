"""Service entrypoint with signal-driven drain and an ECS health endpoint."""
import asyncio
import logging
import os
import signal
import time
from datetime import datetime

from .clock import IST, SimClock
from .config import PacerConfig
from .dispatcher import Dispatcher
from .logging_utils import setup_logging
from .scheduler import Scheduler
from .slots import SlotPool
from .store import Store
from .telephony import MockTelephony


HEALTH_STALE_AFTER_S = 30
HEALTH_HEARTBEAT_INTERVAL_S = 10


class HealthStatus:
    def __init__(
        self,
        workers: list[asyncio.Task],
        dialer: Dispatcher | None = None,
        stale_after_s: float = HEALTH_STALE_AFTER_S,
    ):
        self.workers = workers
        self.dialer = dialer
        self.stale_after_s = stale_after_s
        self.last_heartbeat = None

    def heartbeat(self) -> None:
        self.last_heartbeat = time.monotonic()

    def is_healthy(self) -> bool:
        if not self.workers or any(worker.done() for worker in self.workers):
            return False
        activity = [self.last_heartbeat]
        if self.dialer and self.dialer.last_successful_dial is not None:
            activity.append(self.dialer.last_successful_dial)
        recent_activity = max((value for value in activity if value is not None), default=None)
        return (
            recent_activity is not None
            and time.monotonic() - recent_activity <= self.stale_after_s
        )


def install_signal_handlers(stop: asyncio.Event, loop=None) -> None:
    loop = loop or asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signum, stop.set)
        except NotImplementedError:
            signal.signal(
                signum,
                lambda _signum, _frame: loop.call_soon_threadsafe(stop.set),
            )


async def start_health_server(
    health: HealthStatus, host: str = "0.0.0.0", port: int = 8080
) -> asyncio.AbstractServer:
    async def handle_health_request(reader, writer):
        request = await reader.readline()
        if request.split()[:2] == [b"GET", b"/health"]:
            healthy = health.is_healthy()
            status = "200 OK" if healthy else "503 Service Unavailable"
            body = b'{"status":"healthy"}' if healthy else b'{"status":"unhealthy"}'
        else:
            status = "404 Not Found"
            body = b'{"status":"not found"}'
        response = (
            f"HTTP/1.1 {status}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode() + body
        writer.write(response)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    return await asyncio.start_server(handle_health_request, host, port)


async def heartbeat(stop: asyncio.Event, health: HealthStatus) -> None:
    while not stop.is_set():
        health.heartbeat()
        try:
            await asyncio.wait_for(
                stop.wait(), timeout=HEALTH_HEARTBEAT_INTERVAL_S
            )
        except asyncio.TimeoutError:
            pass


async def graceful_shutdown(
    stop: asyncio.Event,
    scheduler_task: asyncio.Task | None,
    worker_tasks: list[asyncio.Task],
    queue: asyncio.Queue,
    store: Store,
    clock: SimClock,
    drain_timeout_s: float,
) -> None:
    stop.set()
    if scheduler_task:
        await scheduler_task

    if worker_tasks:
        _, pending = await asyncio.wait(worker_tasks, timeout=drain_timeout_s)
        if pending:
            logging.getLogger("pacer.main").error(
                "drain deadline expired; cancelling %d workers", len(pending)
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    while True:
        try:
            item = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        try:
            await store.release_if_in_progress(
                item.borrower_id,
                clock.now(),
                item.owner or None,
            )
        finally:
            queue.task_done()


async def serve() -> None:
    cfg = PacerConfig(max_concurrency=int(os.getenv("MAX_CONCURRENCY", "40")))
    drain_timeout_s = float(os.getenv("SHUTDOWN_TIMEOUT_S", "660"))
    if drain_timeout_s <= 0:
        raise ValueError("SHUTDOWN_TIMEOUT_S must be positive")
    health_port = int(os.getenv("HEALTH_PORT", "8080"))
    clock = SimClock(datetime.now(IST), speed=1.0)
    setup_logging(os.getenv("LOG_PATH", "logs/pacer.log"))
    store = Store(clock)
    queue: asyncio.Queue = asyncio.Queue()
    slots = SlotPool(cfg.max_concurrency)
    dispatcher = Dispatcher(store, queue, MockTelephony(clock), slots, clock, cfg)
    stop = asyncio.Event()
    health_stop = asyncio.Event()
    worker_tasks = []
    health = HealthStatus(worker_tasks, dispatcher)
    health.heartbeat()
    install_signal_handlers(stop)
    health_server = await start_health_server(health, port=health_port)

    worker_tasks.extend(
        asyncio.create_task(dispatcher.worker(i, stop))
        for i in range(cfg.workers)
    )
    scheduler_task = None
    if os.getenv("RUN_SCHEDULER", "true") == "true":
        scheduler_task = asyncio.create_task(
            Scheduler("sched", store, queue, clock, cfg).run(stop)
        )
    heartbeat_task = asyncio.create_task(heartbeat(health_stop, health))
    try:
        await stop.wait()
    finally:
        try:
            await graceful_shutdown(
                stop,
                scheduler_task,
                worker_tasks,
                queue,
                store,
                clock,
                drain_timeout_s,
            )
        finally:
            health_stop.set()
            await heartbeat_task
            health_server.close()
            await health_server.wait_closed()


if __name__ == "__main__":
    asyncio.run(serve())
