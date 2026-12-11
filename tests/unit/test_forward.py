import asyncio

import pytest

from dataflowfoundry.forward import parse_route, serve


async def _echo(reader, writer):
    writer.write((await reader.read()).upper())
    await writer.drain()
    writer.close()


async def _exchange(port, payload):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    writer.write_eof()
    reply = await reader.read()
    writer.close()
    return reply


def test_bytes_reach_the_target_and_the_reply_comes_back_whole():
    async def scenario():
        async with await asyncio.start_server(_echo, "127.0.0.1", 0) as target:
            port = target.sockets[0].getsockname()[1]
            async with await serve("127.0.0.1", 0, "127.0.0.1", port) as forwarder:
                listening = forwarder.sockets[0].getsockname()[1]
                return await _exchange(listening, b"x" * 300_000)

    assert asyncio.run(scenario()) == b"X" * 300_000


def test_an_unreachable_target_closes_the_connection_instead_of_hanging():
    async def scenario():
        async with await asyncio.start_server(_echo, "127.0.0.1", 0) as free:
            closed_port = free.sockets[0].getsockname()[1]
        async with await serve("127.0.0.1", 0, "127.0.0.1", closed_port) as forwarder:
            listening = forwarder.sockets[0].getsockname()[1]
            return await asyncio.wait_for(_exchange(listening, b"hello"), 10)

    assert asyncio.run(scenario()) == b""


def test_a_route_is_a_listen_port_and_a_target():
    assert parse_route("8188:superset:8088") == (8188, "superset", 8088)
    with pytest.raises(ValueError):
        parse_route("8188:superset")
