"""Async client for the C300X device-agent HTTP API."""

from __future__ import annotations

from ._api_brightness import _ApiBrightnessMixin
from ._api_content import _ApiContentMixin
from ._api_device import _ApiDeviceMixin
from ._api_display import _ApiDisplayMixin
from ._api_maintenance import _ApiMaintenanceMixin
from ._api_media import _ApiMediaMixin
from ._api_mic import _ApiMicMixin
from ._api_normalize import (
    build_agent_base_url as build_agent_base_url,
)
from ._api_normalize import (
    display_bridge_callback_fingerprint as display_bridge_callback_fingerprint,
)
from ._api_normalize import (
    normalize_agent_diagnostics as normalize_agent_diagnostics,
)
from ._api_normalize import (
    normalize_answering_machine_messages as normalize_answering_machine_messages,
)
from ._api_normalize import (
    normalize_memos as normalize_memos,
)
from ._api_normalize import (
    normalize_system_metrics as normalize_system_metrics,
)
from ._api_panel import _ApiPanelMixin
from .api_errors import (
    C300XAgentApiAuthError as C300XAgentApiAuthError,
)
from .api_errors import (
    C300XAgentApiConnectionError as C300XAgentApiConnectionError,
)
from .api_errors import (
    C300XAgentApiError as C300XAgentApiError,
)
from .api_errors import (
    C300XAgentApiResponseError as C300XAgentApiResponseError,
)
from .api_errors import (
    C300XAgentApiUnsupportedError as C300XAgentApiUnsupportedError,
)
from .api_validation import (
    normalize_memo_id as normalize_memo_id,
)
from .api_validation import (
    normalize_text_memo_text as normalize_text_memo_text,
)
from .api_validation import (
    normalize_video_message_id as normalize_video_message_id,
)


class C300XAgentApi(
    _ApiBrightnessMixin,
    _ApiMediaMixin,
    _ApiMicMixin,
    _ApiMaintenanceMixin,
    _ApiDeviceMixin,
    _ApiDisplayMixin,
    _ApiContentMixin,
    _ApiPanelMixin,
):
    """Small async client for the C300X device agent API."""
