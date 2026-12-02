"""Lightweight pure-Python MQTT 3.1.1 local broker for zero-Docker execution."""

from __future__ import annotations

import asyncio
import logging
import struct
from dataclasses import dataclass, field

logger = logging.getLogger("dev_mqtt_broker")


def _encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


async def _read_remaining_length(reader: asyncio.StreamReader) -> int:
    multiplier = 1
    value = 0
    while True:
        raw = await reader.readexactly(1)
        encoded = raw[0]
        value += (encoded & 127) * multiplier
        if (encoded & 128) == 0:
            return value
        multiplier *= 128


def _topic_matches(topic_filter: str, topic: str) -> bool:
    if topic_filter == "#":
        return True
    f_parts = topic_filter.split("/")
    t_parts = topic.split("/")
    for idx, f_part in enumerate(f_parts):
        if f_part == "#":
            return True
        if idx >= len(t_parts):
            return False
        if f_part != "+" and f_part != t_parts[idx]:
            return False
    return len(f_parts) == len(t_parts)


@dataclass(eq=False)
class _ClientSession:
    writer: asyncio.StreamWriter
    subscriptions: set[str] = field(default_factory=set)


class DevMQTTBroker:
    """Minimal MQTT 3.1.1 TCP broker supporting CONNECT, PUBLISH (QoS 0/1), SUBSCRIBE, PING."""

    def __init__(self, host: str = "127.0.0.1", port: int = 1883) -> None:
        self.host = host
        self.port = port
        self._sessions: set[_ClientSession] = set()
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        logger.info("MQTT 3.1.1 broker listening on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for s in list(self._sessions):
            try:
                s.writer.close()
            except Exception:
                pass
        self._sessions.clear()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session = _ClientSession(writer=writer)
        self._sessions.add(session)
        try:
            while True:
                header = await reader.readexactly(1)
                packet_type = (header[0] >> 4) & 0x0F
                flags = header[0] & 0x0F
                rem_len = await _read_remaining_length(reader)
                payload = await reader.readexactly(rem_len) if rem_len > 0 else b""

                if packet_type == 1:  # CONNECT
                    writer.write(b"\x20\x02\x00\x00")
                    await writer.drain()
                elif packet_type == 3:  # PUBLISH
                    qos = (flags >> 1) & 0x03
                    t_len = struct.unpack("!H", payload[:2])[0]
                    topic = payload[2 : 2 + t_len].decode("utf-8", errors="replace")
                    pos = 2 + t_len
                    packet_id = None
                    if qos > 0:
                        packet_id = struct.unpack("!H", payload[pos : pos + 2])[0]
                        pos += 2
                    msg_body = payload[pos:]
                    if qos == 1 and packet_id is not None:
                        writer.write(b"\x40\x02" + struct.pack("!H", packet_id))
                        await writer.drain()
                    await self._fanout_publish(topic, msg_body)
                elif packet_type == 8:  # SUBSCRIBE
                    packet_id = struct.unpack("!H", payload[:2])[0]
                    pos = 2
                    grants = bytearray()
                    while pos < len(payload):
                        t_len = struct.unpack("!H", payload[pos : pos + 2])[0]
                        pos += 2
                        topic_filter = payload[pos : pos + t_len].decode("utf-8", errors="replace")
                        pos += t_len
                        req_qos = payload[pos]
                        pos += 1
                        session.subscriptions.add(topic_filter)
                        grants.append(min(req_qos, 1))
                    suback_body = struct.pack("!H", packet_id) + bytes(grants)
                    writer.write(b"\x90" + _encode_remaining_length(len(suback_body)) + suback_body)
                    await writer.drain()
                elif packet_type == 10:  # UNSUBSCRIBE
                    packet_id = struct.unpack("!H", payload[:2])[0]
                    writer.write(b"\xB0\x02" + struct.pack("!H", packet_id))
                    await writer.drain()
                elif packet_type == 12:  # PINGREQ
                    writer.write(b"\xD0\x00")
                    await writer.drain()
                elif packet_type == 14:  # DISCONNECT
                    break
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            self._sessions.discard(session)
            try:
                writer.close()
            except Exception:
                pass

    async def _fanout_publish(self, topic: str, body: bytes) -> None:
        t_bytes = topic.encode("utf-8")
        var_header = struct.pack("!H", len(t_bytes)) + t_bytes + body
        packet = b"\x30" + _encode_remaining_length(len(var_header)) + var_header
        for session in list(self._sessions):
            if any(_topic_matches(f, topic) for f in session.subscriptions):
                try:
                    session.writer.write(packet)
                    await session.writer.drain()
                except Exception:
                    self._sessions.discard(session)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    async def _main():
        b = DevMQTTBroker("127.0.0.1", 1883)
        await b.start()
        while True:
            await asyncio.sleep(3600)
    asyncio.run(_main())
