"""The per-entry state of the system metrics cache.

A leaf module: the runtime data holds it without importing the metrics
reader, which reaches the call mirror and the display status watch.
"""

from __future__ import annotations

from asyncio import Task
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class SystemMetricsCache:
    """Ordering, connection generation and a single non-polling expiry timer."""

    generation: int = 0
    needs_refresh: bool = False
    expires_at: float | None = None
    cancel_expiry: Callable[[], None] | None = None
    refresh_task: Task[dict[str, Any]] | None = None
    retired_instances: deque[str] = field(default_factory=lambda: deque(maxlen=32))

    def cancel(self) -> None:
        """Release both resources when this entry runtime is unloaded."""
        self.generation += 1
        self.needs_refresh = True
        if self.cancel_expiry is not None:
            self.cancel_expiry()
            self.cancel_expiry = None
        if self.refresh_task is not None:
            self.refresh_task.cancel()
            self.refresh_task = None
