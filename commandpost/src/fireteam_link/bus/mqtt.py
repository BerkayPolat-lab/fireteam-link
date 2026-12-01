"""paho-mqtt client with the delivery settings of decision 0014.

MQTT v5, the fixed client ID `fl-<service>`, `clean_start = False`, a one-hour session expiry,
and a retained last will of `online: false`. paho runs its network loop on its own thread; when
an event loop is given, handlers are handed to it with `call_soon_threadsafe`.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from fireteam_link.bus.base import (
    Handler,
    Message,
    Payload,
    check_publisher,
    check_subscriber,
    decode_payload,
    encode_payload,
    message_for,
)
from fireteam_link.bus.topics import SVC_ONLINE, TopicSpec, matches
from fireteam_link.protocol.constants import (
    PI_MQTT_HOST,
    PI_MQTT_PORT,
    PI_MQTT_SESSION_EXPIRY_S,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MqttSettings:
    host: str = PI_MQTT_HOST
    port: int = PI_MQTT_PORT
    username: str | None = None  # fl-<service> on the Pi
    password: str | None = None
    client_id: str | None = None  # default fl-<service>


def presence(service: str, online: bool) -> Payload:
    return {"schema": SVC_ONLINE.schema, "service": service, "online": online}


class MqttBus:
    def __init__(
        self,
        service: str,
        settings: MqttSettings,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.service = service
        self._settings = settings
        self._loop = loop
        self._subs: list[tuple[TopicSpec, Handler]] = []
        self.connected = asyncio.Event() if loop else None
        client = mqtt.Client(
            CallbackAPIVersion.VERSION2,
            client_id=settings.client_id or f"fl-{service}",
            protocol=mqtt.MQTTv5,
        )
        if settings.username:
            client.username_pw_set(settings.username, settings.password)
        client.will_set(
            SVC_ONLINE.topic(service=service),
            encode_payload(presence(service, False)),
            qos=SVC_ONLINE.qos,
            retain=True,
        )
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client

    # Lifecycle ----------------------------------------------------------------------------

    def start(self) -> None:
        props = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
        props.SessionExpiryInterval = PI_MQTT_SESSION_EXPIRY_S
        self._client.connect_async(
            self._settings.host,
            self._settings.port,
            clean_start=False,
            properties=props,
        )
        self._client.loop_start()

    def stop(self) -> None:
        info = self._client.publish(
            SVC_ONLINE.topic(service=self.service),
            encode_payload(presence(self.service, False)),
            qos=SVC_ONLINE.qos,
            retain=True,
        )
        if self._client.is_connected():
            info.wait_for_publish(timeout=2)
        self._client.disconnect()
        self._client.loop_stop()

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _props: Properties | None,
    ) -> None:
        if reason.is_failure:
            log.error("broker refused the connection: %s", reason)
            return
        for spec, _handler in self._subs:
            client.subscribe(spec.filter, qos=spec.qos)
        client.publish(
            SVC_ONLINE.topic(service=self.service),
            encode_payload(presence(self.service, True)),
            qos=SVC_ONLINE.qos,
            retain=True,
        )
        log.info("connected to the broker as %s", self.service)
        if self._loop is not None and self.connected is not None:
            self._loop.call_soon_threadsafe(self.connected.set)

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        reason: ReasonCode,
        _props: Properties | None,
    ) -> None:
        log.warning("disconnected from the broker: %s", reason)
        if self._loop is not None and self.connected is not None:
            self._loop.call_soon_threadsafe(self.connected.clear)

    # Bus ------------------------------------------------------------------------------------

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
        message = message_for(spec, payload, response_topic, correlation, **parts)
        props = Properties(PacketTypes.PUBLISH)  # type: ignore[no-untyped-call]
        if message.expiry_s is not None:
            props.MessageExpiryInterval = message.expiry_s
        if response_topic is not None:
            props.ResponseTopic = response_topic
        if correlation is not None:
            props.CorrelationData = correlation
        self._client.publish(
            message.topic, message.raw, qos=message.qos, retain=message.retain, properties=props
        )

    def subscribe(self, spec: TopicSpec, handler: Handler) -> None:
        check_subscriber(self.service, spec)
        self._subs.append((spec, handler))
        if self._client.is_connected():
            self._client.subscribe(spec.filter, qos=spec.qos)

    def _on_message(self, _client: mqtt.Client, _userdata: object, msg: mqtt.MQTTMessage) -> None:
        try:
            payload = decode_payload(bytes(msg.payload))
        except ValueError:
            log.warning("dropping a message on %s that is not a JSON object", msg.topic)
            return
        props = getattr(msg, "properties", None)
        message = Message(
            msg.topic,
            payload,
            msg.qos,
            bool(msg.retain),
            getattr(props, "MessageExpiryInterval", None),
            getattr(props, "ResponseTopic", None),
            getattr(props, "CorrelationData", None),
            bytes(msg.payload),
        )
        for spec, handler in self._subs:
            if matches(spec.filter, msg.topic):
                self._dispatch(handler, message)

    def _dispatch(self, handler: Handler, message: Message) -> None:
        def run() -> None:
            try:
                handler(message)
            except Exception:
                log.exception("handler for %s raised", message.topic)

        if self._loop is not None:
            self._loop.call_soon_threadsafe(run)
        else:
            run()


BusFactory = Callable[[str], MqttBus]
