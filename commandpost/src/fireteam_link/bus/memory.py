"""In-process bus doubles for tests: a broker that routes like Mosquitto with the ACL.

`MemoryBroker` delivers synchronously, applies the topic table's publisher and subscriber
rules (the same rules the committed ACL encodes), keeps retained messages, and records every
publish, so tests can check topic, QoS, retain flag, and expiry without a running broker.
"""

import logging
from dataclasses import dataclass, field

from fireteam_link.bus.base import (
    Handler,
    Message,
    Payload,
    check_publisher,
    check_subscriber,
    decode_payload,
    message_for,
)
from fireteam_link.bus.topics import TopicSpec, matches

log = logging.getLogger(__name__)


@dataclass
class MemoryBroker:
    published: list[Message] = field(default_factory=list)
    retained: dict[str, Message] = field(default_factory=dict)
    _subs: list[tuple[str, str, Handler]] = field(default_factory=list)
    connected: bool = True

    def client(self, service: str) -> "MemoryBus":
        return MemoryBus(service, self)

    def deliver(self, message: Message) -> None:
        self.published.append(message)
        if message.retain:
            self.retained[message.topic] = message
        for _service, topic_filter, handler in list(self._subs):
            if matches(topic_filter, message.topic):
                # A round trip through JSON, as on the real bus.
                copy = Message(
                    message.topic,
                    decode_payload(message.raw),
                    message.qos,
                    False,
                    message.expiry_s,
                    message.response_topic,
                    message.correlation,
                    message.raw,
                )
                try:
                    handler(copy)
                except Exception:
                    log.exception("handler for %s raised", message.topic)

    def on(self, topic_filter: str) -> list[Message]:
        return [m for m in self.published if matches(topic_filter, m.topic)]


@dataclass
class MemoryBus:
    service: str
    broker: MemoryBroker

    def publish(
        self,
        spec: TopicSpec,
        payload: Payload,
        *,
        response_topic: str | None = None,
        correlation: bytes | None = None,
        **parts: object,
    ) -> None:
        check_publisher(self.service, spec)
        self.broker.deliver(message_for(spec, payload, response_topic, correlation, **parts))

    def subscribe(self, spec: TopicSpec, handler: Handler) -> None:
        check_subscriber(self.service, spec)
        self.broker._subs.append((self.service, spec.filter, handler))
        for topic, message in self.broker.retained.items():
            if matches(spec.filter, topic):
                handler(message)

    def inject(self, spec: TopicSpec, payload: Payload, **parts: object) -> None:
        """Delivers a message as if another service had published it (no publisher check)."""
        self.broker.deliver(message_for(spec, payload, None, None, **parts))
