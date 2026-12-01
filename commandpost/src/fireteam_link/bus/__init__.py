"""MQTT topics, payload helpers, and bus clients (decision 0014).

Services talk to the bus through the `Bus` protocol: `MqttBus` on the Pi, `MemoryBroker` in
tests. Both enforce the topic table's publishers and subscribers, which the broker ACL mirrors.
"""

from fireteam_link.bus.base import Bus, Handler, Message, Payload, decode_payload, encode_payload
from fireteam_link.bus.memory import MemoryBroker, MemoryBus
from fireteam_link.bus.topics import TOPICS, TopicSpec

__all__ = [
    "TOPICS",
    "Bus",
    "Handler",
    "MemoryBroker",
    "MemoryBus",
    "Message",
    "Payload",
    "TopicSpec",
    "decode_payload",
    "encode_payload",
]
