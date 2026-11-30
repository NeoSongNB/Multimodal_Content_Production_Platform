"""Use LangGraph's PostgreSQL saver from any asyncio event loop."""

import asyncio
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres import PostgresSaver


class ThreadedPostgresSaver(PostgresSaver):
    async def aget_tuple(self, config):
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        rows = await asyncio.to_thread(lambda: list(self.list(config, filter=filter, before=before, limit=limit)))
        for row in rows:
            yield row

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)


def setup_saver(saver):
    saver.conn.execute("SELECT pg_advisory_lock(41990327)")
    try:
        saver.setup()
    finally:
        saver.conn.execute("SELECT pg_advisory_unlock(41990327)")


@asynccontextmanager
async def postgres_saver(connection):
    scope = ThreadedPostgresSaver.from_conn_string(connection)
    saver = await asyncio.to_thread(scope.__enter__)
    try:
        yield saver
    finally:
        await asyncio.to_thread(scope.__exit__, None, None, None)
