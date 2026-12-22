"""Exceptions raised by the C300X device-agent API client."""

from __future__ import annotations

from typing import Any

# The agent refuses the media-user setup for an active route it does not own:
# a regular route.conf is another tool's (foreign); a route it cannot read or
# that links elsewhere is unknown (unsupported). Only the first names a cause.
FOREIGN_ACTIVE_ROUTE = "foreign_active_route"
UNSUPPORTED_ACTIVE_ROUTE = "unsupported_active_route"
ACTIVE_ROUTE_REFUSALS = frozenset({FOREIGN_ACTIVE_ROUTE, UNSUPPORTED_ACTIVE_ROUTE})


class C300XAgentApiError(Exception):
    """Base error for device-agent API failures."""


class C300XAgentApiConnectionError(C300XAgentApiError):
    """Raised when the device agent cannot be reached.

    Also raised for an HTTP error answer; ``http_status`` then holds its
    status (None when no answer came at all) and ``agent_state`` the
    ``state`` or ``error`` field of the agent's answer.
    """

    def __init__(self, *args: object, http_status: int | None = None,
                 agent_state: str | None = None) -> None:
        super().__init__(*args)
        self.http_status = http_status
        self.agent_state = agent_state


MAINTENANCE_BUSY = "maintenance_busy"


def is_maintenance_busy(err: BaseException) -> bool:
    """The agent answered `409 maintenance_busy`: another maintenance job runs.

    It refused the request before doing anything for it, so the request can
    be repeated once that job ends.
    """

    return (
        isinstance(err, C300XAgentApiConnectionError)
        and err.http_status == 409
        and err.agent_state == MAINTENANCE_BUSY
    )


class C300XDisplayBridgeNotRegisteredError(C300XAgentApiConnectionError):
    """The event route is reachable but has lost its runtime bridge registration."""


class AgentUploadInterrupted(C300XAgentApiConnectionError):
    """The staged file transfer disconnected twice, before apply."""


class C300XAgentUpdateError(C300XAgentApiConnectionError):
    """Structured failure from a maintenance/update endpoint, without retry advice."""

    def __init__(self, message: str, *, status: int, code: str | None) -> None:
        super().__init__(message, http_status=status, agent_state=code)
        self.status = status
        self.code = code

    @property
    def repair_key(self) -> str:
        """Translate only known status/code pairs; never infer from error text."""

        if (self.status, self.code) in {
            (409, "update_root_already_writable"),
            (500, "update_root_readonly_failed"),
            (500, "update_apply_failed"),
        }:
            return str(self.code)
        return "update_failed"


class C300XDeviceNotRegisteredError(C300XAgentApiConnectionError):
    """The C300X has no SIP domain: it was never added in the app.

    Flexisip on the device gets its user, domain and certificates only from
    that registration, so the Home Assistant media user cannot be created yet.
    """


class C300XUnsupportedActiveRouteError(C300XAgentApiConnectionError):
    """The agent refused the media-user setup for the station's active SIP route.

    ``agent_state`` is `foreign_active_route` (another tool, BTicino Companion
    for example, replaced the stock route link with a file) or
    `unsupported_active_route` (a route the agent cannot read or does not
    know). The agent writes nothing to a route it does not own, so no retry
    can succeed.
    """

    @property
    def refusal(self) -> str:
        """The refusal, which is also the key of its translated text."""

        state = self.agent_state
        return state if state in ACTIVE_ROUTE_REFUSALS else UNSUPPORTED_ACTIVE_ROUTE


class C300XStationBusyError(C300XAgentApiConnectionError):
    """The agent answered `409 station_busy`: a call or stream is running.

    The station does not run the command meanwhile; nothing was changed.
    """


# The agent's code of an activation it refuses after an unanswered view request.
VIEW_UNIT_RETRY_WAIT = "view_unit_retry_wait"


class C300XViewUnitRetryWaitError(C300XAgentApiConnectionError):
    """The agent answered `503 video_activate_failed` with `last_error` `view_unit_retry_wait`.

    The outdoor unit this start would dial did not answer the station's view
    request a moment ago. For up to 65 s the agent does not ask the station
    again; nothing reached the station.
    """


class C300XCallNotCurrentError(C300XAgentApiConnectionError):
    """The agent answered `409 call_not_current`: that call cannot be acted on.

    It is unknown, over or not the current call; ``current_call_id`` is the
    call that can (None when there is none). Nothing reached the station.
    """

    def __init__(self, message: str, current_call_id: str | None) -> None:
        super().__init__(message, http_status=409, agent_state="call_not_current")
        self.current_call_id = current_call_id


class C300XRingCallNotActiveError(C300XAgentApiConnectionError):
    """The agent answered `409 ring_call_not_active`: it has no ring leg of that call.

    Only the station rings (smartphone forwarding, for example), so Home
    Assistant can neither answer nor hang up. Nothing reached the station.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, http_status=409, agent_state="ring_call_not_active")


class C300XCallUnitPendingError(C300XAgentApiConnectionError):
    """The agent answered `409 call_unit_pending`: the ringing unit is not known yet.

    Its caller frame comes about 300 ms after the ring; at the latest after
    ``retry_after_ms`` the default unit stands in. Nothing reached the station.
    """

    def __init__(self, message: str, retry_after_ms: int) -> None:
        super().__init__(message, http_status=409, agent_state="call_unit_pending")
        self.retry_after_ms = retry_after_ms


class C300XUnknownUnitError(C300XAgentApiConnectionError):
    """The agent answered `404 unknown_unit`: the station has no such outdoor unit."""


class C300XUnitVideoUnsupportedError(C300XAgentApiConnectionError):
    """The agent answered `409 unit_video_unsupported`: the station cannot view that unit's address."""


class C300XAgentApiAuthError(C300XAgentApiError):
    """A credential was rejected, independently of transport availability."""

    def __init__(self, *, maintenance: bool = False) -> None:
        self.maintenance = maintenance
        super().__init__(
            "device agent rejected the maintenance key"
            if maintenance else "device agent rejected the access key"
        )


class C300XDisplayNotConfirmedError(C300XAgentApiError):
    """The display step ran on the station, but its display is not confirmed.

    The Qt 5 overlay is quarantined, incomplete or off, no display program
    runs, or the display restart was still running when the wait ended.
    """


class C300XAgentApiResponseError(C300XAgentApiError):
    """Raised when the device agent returns an invalid response."""


class SmartphoneRouteNotConfirmed(C300XAgentApiResponseError):
    """Keep the station's observed state, not the value Home Assistant requested."""

    def __init__(self, status: dict[str, Any]) -> None:
        super().__init__("The station did not confirm the requested Smartphone ring route")
        self.status = status


class C300XAgentApiUnsupportedError(C300XAgentApiError):
    """Raised when the installed device agent does not expose an endpoint."""
