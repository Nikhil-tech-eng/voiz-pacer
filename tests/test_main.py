import asyncio
import signal
import time
from datetime import datetime

from pacer.clock import IST, SimClock
from pacer.config import PacerConfig
from pacer.dispatcher import Dispatcher
from pacer.scheduler import QueueItem
from pacer.slots import SlotPool
from pacer.store import Store
from pacer.telephony import CallResult
import pacer.main as main


class DelayedTelephony:
    def __init__(self):
        self.started = asyncio.Event()
        self.completed = False

    async def dial(self, borrower_id, phone):
        self.started.set()
        await asyncio.sleep(0.05)
        self.completed = True
        return CallResult("no_answer", 5)


class FakeLoop:
    def __init__(self):
        self.handlers = {}

    def add_signal_handler(self, signum, callback):
        self.handlers[signum] = callback


def test_sigterm_drains_call_and_releases_queued_borrowers():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([
            {
                "id": borrower_id,
                "lender_id": "LENDER_A",
                "name": "Borrower %d" % borrower_id,
                "phone": "999999999%d" % borrower_id,
                "amount_due": 100,
                "next_attempt_at": clock.now().isoformat(),
            }
            for borrower_id in (1, 2)
        ])
        claimed = await store.claim_due(clock.now(), 3, 2, "sched-a", 660)
        assert [borrower.id for borrower in claimed] == [1, 2]

        queue = asyncio.Queue()
        queue.put_nowait(QueueItem(1, clock.now(), "sched-a"))
        queue.put_nowait(QueueItem(2, clock.now(), "sched-a"))
        stop = asyncio.Event()
        telephony = DelayedTelephony()
        dispatcher = Dispatcher(
            store, queue, telephony, SlotPool(1), clock, PacerConfig()
        )
        worker = asyncio.create_task(dispatcher.worker(0, stop))
        await asyncio.wait_for(telephony.started.wait(), timeout=1)

        loop = FakeLoop()
        main.install_signal_handlers(stop, loop)
        loop.handlers[signal.SIGTERM]()
        await main.graceful_shutdown(
            stop, None, [worker], queue, store, clock, drain_timeout_s=1
        )

        called = await store.get(1)
        queued = await store.get(2)
        assert telephony.completed
        assert called.attempts == 1
        assert called.status == "pending"
        assert queued.status == "pending"
        assert queued.attempts == 0
        assert queued.claim_owner is None

    asyncio.run(go())


def test_health_is_unhealthy_when_worker_dies_or_heartbeat_is_stale():
    class Worker:
        finished = False

        def done(self):
            return self.finished

    worker = Worker()
    health = main.HealthStatus([worker], stale_after_s=30)
    health.heartbeat()
    assert health.is_healthy()

    worker.finished = True
    assert not health.is_healthy()

    worker.finished = False
    health.last_heartbeat = time.monotonic() - 31
    assert not health.is_healthy()


def test_health_endpoint_returns_service_status():
    async def go():
        class Worker:
            def done(self):
                return False

        health = main.HealthStatus([Worker()])
        health.heartbeat()
        server = await main.start_health_server(health, host="127.0.0.1", port=0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
        await writer.drain()
        response = await reader.read()
        writer.close()
        await writer.wait_closed()
        server.close()
        await server.wait_closed()
        assert response.startswith(b"HTTP/1.1 200")

    asyncio.run(go())
