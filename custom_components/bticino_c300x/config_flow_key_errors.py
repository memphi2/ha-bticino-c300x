"""Form errors for a key the station rejected while an options step talked to it."""

from __future__ import annotations

from typing import Any

from .api_errors import C300XAgentApiAuthError
from .runtime_auth import (
    async_classify_runtime_auth_error,
    async_request_maintenance_reauth,
)


async def async_rejected_key_errors(
    flow: Any, api: Any, err: C300XAgentApiAuthError, fallback: str,
) -> dict[str, str]:
    """Name the rejected key and where it is entered again.

    A maintenance 403 also comes when maintenance is not permitted; only a key
    the agent really rejects counts, otherwise the step's own ``fallback``
    stays. A rejected maintenance key also asks for a new one, as a service
    call does; a rejected access key makes the connection ask for it.

    ``api`` is the client the step used. Each runtime builds its own client
    and no key changes in place, so when the entry no longer runs with that
    client (unloaded or reloaded meanwhile) its key is not the one in use:
    the step keeps its own error, without a key check or a reauth. The same
    holds when that happens during the key check.
    """

    entry = flow._config_entry
    if api is None or not _in_use(entry, api):
        return {"base": fallback}
    failure = await async_classify_runtime_auth_error(api, err)
    if not isinstance(failure, C300XAgentApiAuthError) or not _in_use(entry, api):
        return {"base": fallback}
    if failure.maintenance:
        async_request_maintenance_reauth(flow.hass, entry)
        return {"base": "maintenance_key_rejected"}
    return {"base": "access_key_rejected"}


def _in_use(entry: Any, api: Any) -> bool:
    return getattr(getattr(entry, "runtime_data", None), "api", None) is api
