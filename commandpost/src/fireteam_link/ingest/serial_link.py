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
STOP_TIMEOUT_S: Final = 3.0  # longer than a read plus a write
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
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="serial-link", daemon=True)
        self.opens = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._drop()
        self._thread.join(timeout=STOP_TIMEOUT_S)

    @property
    def is_open(self) -> bool:
        return self._port is not None

    def write(self, data: bytes) -> None:
        """Writes a frame; dropped (and logged) while the port is closed."""
        with self._write_lock:  # the reader waits for this before it closes the port
            port = self._port
            if port is None:
                log.warning("serial port closed, dropping %d bytes", len(data))
                return
            try:
                port.write(data)
            except (serial.SerialException, OSError) as exc:
                # Part of the frame may be out, so the link is unusable: drop later writes and
                # let the reader thread close and reopen the port.
                log.warning("serial write failed, reopening the port: %s", exc)
                self._drop(port)

    def _drop(self, port: Any = None) -> None:
        """Stops using the port (any port, or only this one). Only the reader closes it."""
        with self._lock:
            if port is None or self._port is port:
                self._port = None

    def _close(self, port: Any) -> None:
        self._drop(port)
        with self._write_lock:
            with contextlib.suppress(Exception):  # best effort; termios.error is not an OSError
                port.reset_output_buffer()  # unsent bytes must not delay the close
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
                while not self._stop.is_set() and self._port is port:
                    data = port.read(max(1, port.in_waiting))
                    if data:
                        self._on_bytes(bytes(data))
            except (serial.SerialException, OSError) as exc:
                if not self._stop.is_set():
                    log.warning("serial port %s lost: %s", self.url, exc)
            self._close(port)
            self._on_down()
            if not self._stop.is_set():
                self._stop.wait(self._reopen_delay_s)
