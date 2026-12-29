from __future__ import annotations

import asyncio
import os
from types import FrameType

import uvicorn


class ZeroIdleUvicornServer(uvicorn.Server):
    """Event-driven Uvicorn server with 0.00% idle CPU (no 100ms polling tick)."""

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._exit_event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        super().handle_exit(sig, frame)
        if self._exit_event is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._exit_event.set)

    async def main_loop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._exit_event = asyncio.Event()
        if self.should_exit:
            return
        self.server_state.default_headers = list(self.config.encoded_headers)
        await self._exit_event.wait()


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    config = uvicorn.Config(
        "app.main:app",
        host=host,
        port=port,
        date_header=False,
        server_header=False,
        timeout_keep_alive=5,
    )
    ZeroIdleUvicornServer(config).run()


if __name__ == "__main__":
    main()
