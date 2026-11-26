"""Qencode API error codes.

Source: https://docs.qencode.com/api-reference/transcoding/#error-codes
"""

from __future__ import annotations

from typing import Any

ERROR_MESSAGES: dict[int, str] = {
    0: "Operation completed successfully",
    1: "Internal server error. Contact support@qencode.com.",
    2: "API key did not pass validation.",
    3: "API key not found. Contact support@qencode.com.",
    4: "Token did not pass validation.",
    5: "Token not found. The session token may have expired.",
    6: "Service is suspended. Resolve billing issues at https://portal.qencode.com.",
    7: "Internal server error. Contact support@qencode.com.",
    8: "System busy. Retry after the number of seconds in the response.",
    9: "Payload value is too long.",
    10: "Project not found. Contact support@qencode.com.",
    11: "Profile field value did not pass validation.",
    12: "Profile not found.",
    13: "task_tokens field did not pass validation.",
    14: "A required field is missing. See the response for which field.",
    # 15 / 17 / 20 are unused. 16–22 appear on docs-qa (not yet on prod docs).
    16: "The supplied token has already been used and cannot be reused.",
    18: "The processing queue is currently full. Retry later when capacity is available.",
    19: "One or more request parameters failed validation. Please check the request format.",
    21: "One or more token array elements are out of the permitted range.",
    22: "The limit for simultaneously queued tasks has been reached.",
}


class QencodeAPIError(Exception):
    """Raised when the Qencode API returns a non-zero error code."""

    def __init__(self, code: int, message: str | None = None, response: dict | None = None):
        self.code = code
        self.response = response or {}
        self.api_message = message
        friendly = ERROR_MESSAGES.get(code, "Unknown error")
        # Do not append raw upstream ``message`` — it may echo user input or secrets.
        super().__init__(f"Qencode error {code}: {friendly}")


# ---------------------------------------------------------------------------
# Typed tool-boundary errors (QCD-4520).
#
# These subclass ``RuntimeError`` so existing behavior is byte-for-byte
# unchanged — any ``except RuntimeError`` still catches them and the message
# text is identical to the plain ``RuntimeError`` they replace. Their only
# purpose is to let usage analytics classify an outcome by *type* instead of
# by fragile message-substring matching (see ``usage/events.py``). Do not
# widen their meaning or change their messages without updating both the
# classifier and the tests that assert on the message text.
# ---------------------------------------------------------------------------
class ValidationError(ValueError):
    """A tool argument failed a boundary validation check.

    Subclasses ``ValueError`` so every existing ``except ValueError`` /
    ``pytest.raises(ValueError)`` still catches it and the message text is
    unchanged. Carries a stable, low-cardinality ``detail`` label (e.g.
    ``source_scheme``, ``format_output_inversion``) that usage analytics stores
    in ``error_detail`` to pinpoint which check fired (QCD-4529). The label is
    analytics-only — never surface it to the caller in place of the message.
    """

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class ScopeError(RuntimeError):
    """A required OAuth scope was missing on the access token."""


class AuthContextError(RuntimeError):
    """The authenticated user context was missing or lacked required claims."""


class ReauthRequiredError(RuntimeError):
    """Fixed text for an access token whose grant has been idle for 30 days.

    The portal still issued the token so the client does not drop the connector.
    The tool call returns this text as a normal result, before portal derive or
    the tool body. Do not reword it per call.
    """

    text = (
        "This Qencode connector has been idle for 30 days and the user must "
        "sign in again. Do not retry until they do."
    )

    def __init__(self) -> None:
        super().__init__(self.text)


class BridgeError(RuntimeError):
    """The portal derive exchange failed (HTTP error or transport timeout).

    ``str(exc)`` is the short, client-safe label that may reach the LLM: no
    portal URL, no response body, no operational hint (QCD-5490). Those live in
    ``detail`` and are logged server-side by ``bridge.py`` only.
    """

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class ToolFailure(RuntimeError):
    """A handled tool failure whose message is static and safe to show the model.

    Use it for ``raise``s whose text is built only from constants, an HTTP
    status code or an exception *type name*. Anything else must stay a plain
    exception so ``usage/instrument.py`` replaces it with a generic message
    (QCD-5490). Do not put URLs, upstream bodies or user input in the message.
    """


class LivestreamError(RuntimeError):
    """A live-streaming portal op (``derive_livestream_access``) returned a non-200.

    Same role as :class:`StorageError`: a handled tool failure, not a crash.
    ``extra`` keeps portal fields the agent must see, notably ``live_projects``
    on ``409 live_project_ambiguous`` and ``stream_status`` on ``stream_active``.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        status: int = 0,
        detail: str = "",
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.detail = detail
        self.extra = extra or {}


class StorageError(RuntimeError):
    """A Media Storage portal op (``derive_storage_access``) returned a non-200.

    Subclasses ``RuntimeError`` so existing ``except RuntimeError`` /
    ``pytest.raises(RuntimeError)`` still catch it and the message text is
    byte-for-byte unchanged. Carries the portal ``code`` (e.g.
    ``bucket_not_found``, ``invalid_bucket_name``, ``bucket_conflict``,
    ``storage_not_ready``) and the HTTP ``status`` so usage analytics can record
    it as a *handled* tool error with a fine-grained ``error_detail`` instead of
    an ``unexpected`` crash. ``code`` is already redacted by the caller.
    """

    def __init__(self, message: str, *, code: str = "", status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
