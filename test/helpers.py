import asyncio
import json

from stackslib.game import Card, Deck


class RecordingWebSocket:
    def __init__(self, incoming_messages: list[str] | None = None):
        self.messages: list[dict] = []
        self.closed: bool = False
        self._incoming: list[str] = list(incoming_messages or [])

    async def send(self, message: str) -> None:
        self.messages.append(json.loads(message))

    async def recv(self) -> str:
        if not self._incoming:
            raise EOFError("No more messages")
        return self._incoming.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self._incoming:
            raise StopAsyncIteration
        return self._incoming.pop(0)

    async def close(self) -> None:
        self.closed = True


class QueuedWebSocket(RecordingWebSocket):
    def __init__(self):
        super().__init__()
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._received = asyncio.Event()

    async def send(self, message: str) -> None:
        await super().send(message)
        self._received.set()

    async def wait_for_type(self, msg_type: str) -> None:
        while not any(m.get('type') == msg_type for m in self.messages):
            self._received.clear()
            await self._received.wait()

    async def recv(self) -> str:
        item = await self._queue.get()
        if item is None:
            raise EOFError("Closed")
        return item

    async def __anext__(self) -> str:
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item

    def push(self, payload: dict[str, object] | None) -> None:
        self._queue.put_nowait(json.dumps(payload) if payload is not None else None)


class ScriptedDeck(Deck):
    def __init__(self, cards: list[Card]):
        self._cards = list(cards)

    def draw(self, number: int = 1) -> list[Card]:
        drawn = []
        for _ in range(number):
            if self._cards:
                drawn.append(self._cards.pop(0))
            else:
                drawn.append(self.stack)
        return drawn
