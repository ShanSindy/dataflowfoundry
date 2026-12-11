"""Forward TCP connections: `python -m dataflowfoundry.forward LISTEN:HOST:PORT ...`.

The web interfaces sit on internal networks with no route out. This is the only thing that
publishes a port, so it holds no secrets and parses nothing it carries.
"""

import asyncio
import contextlib
import sys

CONNECT_SECONDS = 5
CHUNK = 65_536


def parse_route(text: str) -> tuple[int, str, int]:
    listen, host, port = text.split(":")
    return int(listen), host, int(port)


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(CHUNK):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def serve(listen_host: str, listen_port: int, host: str, port: int) -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream = None
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                upstream_reader, upstream = await asyncio.open_connection(host, port)
            async with asyncio.TaskGroup() as group:
                group.create_task(_copy(reader, upstream))
                group.create_task(_copy(upstream_reader, writer))
        except* (OSError, TimeoutError):
            pass  # either side went away; closing both is the whole response
        finally:
            for stream in (writer, upstream):
                if stream is not None:
                    stream.close()
                    with contextlib.suppress(OSError):
                        await stream.wait_closed()

    return await asyncio.start_server(handle, listen_host, listen_port)


async def main(routes: list[str]) -> None:
    servers = [
        await serve("0.0.0.0", listen, host, port)  # noqa: S104 - inside the container network
        for listen, host, port in map(parse_route, routes)
    ]
    await asyncio.gather(*(server.serve_forever() for server in servers))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
