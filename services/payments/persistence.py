"""Durable payment snapshots for the process that owns bot state."""

import asyncio


async def persist_payment_state(tb):
    # A transient volume-write failure must not drop a confirmed paid update.
    for attempt in range(3):
        try:
            await asyncio.wrap_future(tb.save_stats())
            return
        except OSError:
            if attempt == 2:
                raise
            tb.logger.exception('Retrying miniapp payment snapshot')
            await asyncio.sleep(0.2 * (attempt + 1))
