"""Lifetime of page-dependent panel work."""

import asyncio

PAGE_SETTLE_SECONDS = 0.15


def start(jobs, coroutine):
    """Keep cancelled tasks reachable until they have finished cleanup."""
    job = asyncio.create_task(coroutine)
    jobs.add(job)
    job.add_done_callback(jobs.discard)
    return job
