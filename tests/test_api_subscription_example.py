"""The subscription example in API.md names events the agent really sends.

Subscriptions are compared with strcmp: the example's "doorbell", "memos" and
"system_metrics" matched no event, so a client built from it got nothing.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = (ROOT / "native_agent" / "API.md").read_text(encoding="utf-8")
SOURCES = "".join(
    path.read_text(encoding="utf-8") for path in sorted((ROOT / "native_agent" / "src").glob("*.[ch]"))
)


def _example() -> dict:
    section = API[API.index("### `POST /api/v1/events/subscriptions`"):]
    section = section[:section.index("\n### ", 1)]
    return json.loads(re.search(r"```json\n(.*?)```", section, re.S).group(1))


def test_the_example_subscribes_to_events_the_agent_sends():
    events = _example()["events"]
    assert events
    for event in events:
        assert "." in event and f'"{event}"' in SOURCES, event


def test_subscriptions_are_compared_as_whole_names():
    source = (ROOT / "native_agent" / "src" / "subscription_events.c").read_text(encoding="utf-8")
    matcher = source[source.index("int subscription_matches_event("):]
    matcher = matcher[:matcher.index("\n}\n")]
    assert "strcmp(subscription_event(subscription, index), event_type) == 0" in matcher
    assert "strncmp" not in matcher
    assert "compared as a whole" in API
