"""The gateway's USB serial port, reopened whenever it disappears (plan Phase 5, milestone 1).

A reader thread opens the port, reads whatever arrives, and hands bytes to `on_bytes`. When the
port fails or vanishes (the gateway was unplugged or reset), it calls `on_down`, waits, and
tries again; each successful open calls `on_up`. Writes come from the ingest worker thread.
"""

import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Any, Final

import serial

from fireteam_link.protocol.constants import SERIAL_BAUD

log = logging.getLogger(__name__)

READ_TIMEOUT_S: Final = 0.05
# A board that stops reading must not block the ingest worker thread forever.
WRITE_TIMEOUT_S: Final = 1.0
REOPEN_DELAY_S: Final = 1.0


class SerialLink:
    def __init__(
        self,
        url: str,
        on_bytes: Callable[[bytes], None],
        on_up: Callable[[], None],
        on_down: Callable[[], None],
        *,
        baud: int = SERIAL_BAUD,
        reopen_delay_s: float = REOPEN_DELAY_S,
    ) -> None:
        self.url = url
        self._on_bytes = on_bytes
        self._on_up = on_up
        self._on_down = on_down
        self._baud = baud
        self._reopen_delay_s = reopen_delay_s
        self._port: Any = None  # a pyserial port, or None while closed
        self._lock = threading.Lock()
        self._partial = False  # a failed write may have left part of a frame at the gateway
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="serial-link", daemon=True)
        self.opens = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._close()
        self._thread.join(timeout=2)

    @property
    def is_open(self) -> bool:
        return self._port is not None

    def write(self, data: bytes) -> None:
        """Writes a frame; dropped (and logged) while the port is closed."""
        with self._lock:
            port = self._port
        if port is None:
            log.warning("serial port closed, dropping %d bytes", len(data))
            return
        try:
            # The delimiter ends the broken frame, so that only it is lost. The link stays up
            # after a failed write: uplinks, SOS included, must keep arriving.
            port.write(b"\0" + data if self._partial else data)
            self._partial = False
        except (serial.SerialException, OSError, TypeError) as exc:
            # TypeError: pyserial raises it from a port closed during the write.
            self._partial = True
            log.warning("serial write failed: %s", exc)

    def _close(self) -> None:
        with self._lock:
            port, self._port = self._port, None
        if port is not None:
            with contextlib.suppress(serial.SerialException, OSError):
                port.close()

    def _open(self) -> Any:
        try:
            return serial.serial_for_url(
                self.url,
                baudrate=self._baud,
                timeout=READ_TIMEOUT_S,
                write_timeout=WRITE_TIMEOUT_S,
            )
        except NotImplementedError:  # some pyserial URLs, such as rfc2217://, have no write timeout
            return serial.serial_for_url(self.url, baudrate=self._baud, timeout=READ_TIMEOUT_S)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                port = self._open()
            except (serial.SerialException, OSError) as exc:
                log.debug("cannot open %s: %s", self.url, exc)
                self._stop.wait(self._reopen_delay_s)
                continue
            with self._lock:
                self._port = port
            self.opens += 1
            log.info("serial port %s open", self.url)
            self._on_up()
            try:
                while not self._stop.is_set():
                    data = port.read(max(1, port.in_waiting))
                    if data:
                        self._on_bytes(bytes(data))
            except (serial.SerialException, OSError, TypeError) as exc:
                # TypeError: pyserial raises it from a port closed under the reader.
                if not self._stop.is_set():
                    log.warning("serial port %s lost: %s", self.url, exc)
            self._close()
            self._on_down()
            if not self._stop.is_set():
                self._stop.wait(self._reopen_delay_s)
