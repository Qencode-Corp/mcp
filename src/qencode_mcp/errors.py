"""Qencode API error codes.

Source: https://docs.qencode.com/api-reference/transcoding/#error-codes
"""

from __future__ import annotations

ERROR_MESSAGES: dict[int, str] = {
    0: "Operation completed successfully",
    1: "Internal server error. Contact support@qencode.com.",
    2: "API key did not pass validation.",
    3: "API key not found (portal-side credential issue). Contact support@qencode.com.",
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
