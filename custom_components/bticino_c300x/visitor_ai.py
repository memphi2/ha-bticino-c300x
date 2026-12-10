"""Describe a visitor image in one sentence with the AI Task entity the user chose.

Nothing is sent while no entity is chosen. A description runs beside the ring
and the image capture, never in their way, once per visit.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entry_config import ai_settings

MAX_DESCRIPTION = 255
DESCRIBE_TIMEOUT = 30
TASK_NAME = "Visitor description"
DEFAULT_INSTRUCTIONS = (
    "This picture was taken by the camera of a door station when someone rang the doorbell. "
    "Describe in one short sentence of at most 120 characters who or what is at the door. "
    "Describe only what can be seen. Do not guess who a person is and do not name anyone. "
    'Answer with the sentence only, in the language with the code "{language}".'
)
_LOGGER = logging.getLogger(__name__)


def description_text(value: Any) -> str | None:
    """One line of at most 255 printable characters, or None when nothing is left."""

    if not isinstance(value, str):
        return None
    text = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    if len(text) > MAX_DESCRIPTION:
        text = text[:MAX_DESCRIPTION - 1].rstrip() + "…"
    return text or None


def snapshot_media_id(entry_id: str, name: str) -> str:
    """The media-source id of a stored visitor image."""

    return f"media-source://{DOMAIN}/snapshot/{entry_id}/{name}"


def instructions_for(hass: Any, entry: Any) -> str:
    """The user's instructions, or the built-in ones in Home Assistant's language."""

    custom = ai_settings(entry)[1]
    if custom is not None:
        return custom
    language = getattr(getattr(hass, "config", None), "language", None)
    return DEFAULT_INSTRUCTIONS.format(language=language if isinstance(language, str) and language else "en")


class VisitorDescriber:
    """One description per visit, stored in the visitor journal."""

    def __init__(self, hass: Any, entry: Any, journal: Any, published: Callable[[], None]) -> None:
        self.hass = hass
        self.entry = entry
        self.journal = journal
        self._published = published
        self.tasks: set[asyncio.Task[None]] = set()
        self._visits: set[str] = set()
        self._warned: set[str] = set()
        self.closed = False

    def snapshot_attached(self, visit: str) -> None:
        """Start the one description of a visit whose image has just been stored."""

        entity = ai_settings(self.entry)[0]
        record = self.journal.records.get(visit)
        if (self.closed or entity is None or visit in self._visits or record is None
                or record["snapshot"] is None or record.get("description")):
            return
        # Forget visits the journal has dropped; one run per visit it still has.
        self._visits &= self.journal.records.keys()
        self._visits.add(visit)
        task = self.entry.async_create_background_task(
            self.hass, self._describe(visit, entity, record["snapshot"]["name"]),
            f"{DOMAIN}_visitor_description_{visit}",
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _describe(self, visit: str, entity: str, image: str) -> None:
        try:
            # Loaded only when used: AI Task is an optional part of Home Assistant.
            from homeassistant.components import ai_task  # noqa: PLC0415

            async with asyncio.timeout(DESCRIBE_TIMEOUT):
                result = await ai_task.async_generate_data(
                    self.hass, task_name=TASK_NAME, entity_id=entity,
                    instructions=instructions_for(self.hass, self.entry),
                    attachments=[{
                        "media_content_id": snapshot_media_id(self.entry.entry_id, image),
                        "media_content_type": "image/jpeg",
                    }],
                )
        except TimeoutError:
            self._failed("timeout")
            return
        except (ImportError, KeyError):
            # Not installed, or not set up in this Home Assistant.
            self._failed("ai_task_unavailable")
            return
        except HomeAssistantError as err:
            self._failed(f"refused:{type(err).__name__}")
            return
        except Exception as err:  # noqa: BLE001 - the entity is somebody else's code
            self._failed(f"error:{type(err).__name__}")
            return
        text = description_text(getattr(result, "data", None))
        if text is None:
            self._failed("no_text")
            return
        if self.closed or not self.journal.set_description(visit, text, time.time()):
            return
        self._warned.clear()
        self._published()

    def _failed(self, cause: str) -> None:
        """Warn once per cause until a description succeeds again; never the image or the prompt."""

        if cause not in self._warned and not self.closed:
            self._warned.add(cause)
            _LOGGER.warning("C300X visitor image could not be described (%s)", cause)

    def close(self) -> None:
        self.closed = True
        for task in self.tasks:
            task.cancel()
