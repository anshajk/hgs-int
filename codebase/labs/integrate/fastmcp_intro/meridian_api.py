"""Meridian HTTP calls. Localhost by default; only post_ticket is retried."""

import json
import sys
from urllib.parse import urlsplit

from fastmcp.exceptions import ToolError
import httpx
from tenacity import (
    RetryCallState, retry, retry_if_exception, stop_after_attempt, wait_exponential,
)


def retryable(error: BaseException) -> bool:
    if isinstance(error, (httpx.TimeoutException, httpx.NetworkError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (502, 503, 504)
    return False


def log_retry(state: RetryCallState) -> None:
    assert state.outcome is not None and state.next_action is not None
    error = state.outcome.exception()
    reason = (
        f"HTTP {error.response.status_code}"
        if isinstance(error, httpx.HTTPStatusError) else str(error)
    )
    print(json.dumps({
        "event": "retry", "attempt": state.attempt_number,
        "reason": reason, "wait_seconds": state.next_action.sleep,
    }), file=sys.stderr, flush=True)


class MeridianAPI:
    def __init__(
        self, analyst: str, api_key: str, base_url: str,
        simulate_failures: bool = False,
        *, allow_remote_https: bool = False,
    ) -> None:
        destination = urlsplit(base_url)
        local = (
            destination.scheme == "http"
            and destination.hostname in ("localhost", "127.0.0.1", "::1")
        )
        remote = (
            allow_remote_https and destination.scheme == "https"
            and destination.hostname is not None
        )
        if (
            not (local or remote)
            or destination.username or destination.password
            or destination.query or destination.fragment
        ):
            raise ValueError(
                "Writes require a localhost HTTP Meridian URL "
                "or explicitly enabled remote HTTPS"
            )
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.scope = f"type_{analyst}"
        self.simulate_unavailable = simulate_failures
        self.simulate_lost_response = simulate_failures

    def create_ticket(
        self, dispute_id: str, subject: str, body: str, idem_key: str,
    ) -> dict[str, str | bool]:
        if not dispute_id.isdecimal() or not all(
            value.strip() for value in (subject, body, idem_key)
        ):
            raise ToolError("A numeric dispute ID and non-empty fields are required")
        with httpx.Client(timeout=10, trust_env=False) as http:
            self.check_identity(http)
            return self.post_ticket(http, dispute_id, subject, body, idem_key)

    def check_identity(self, http: httpx.Client) -> None:
        response = http.get(f"{self.base_url}/me", headers=self.headers)
        response.raise_for_status()
        principal = response.json()
        # Meridian only deduplicates writes for learner-scoped keys.
        if not principal.get("learnerId"):
            raise ToolError("This key needs a learnerId for safe-to-retry writes")
        if principal.get("scope") != self.scope:
            raise ToolError("API key scope does not match the startup analyst")

    @retry(
        retry=retry_if_exception(retryable),
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=0.25, max=1),
        before_sleep=log_retry,
        reraise=True,
    )
    def post_ticket(
        self, http: httpx.Client, dispute_id: str, subject: str, body: str,
        idem_key: str,
    ) -> dict[str, str | bool]:
        if self.simulate_unavailable:
            self.simulate_unavailable = False
            raise httpx.ConnectError("SIMULATED: backend unavailable before the request")

        response = http.post(
            f"{self.base_url}/disputes/{dispute_id}/tickets",
            headers={**self.headers, "Idempotency-Key": idem_key},
            json={"channel": "chat", "subject": subject, "body": body},
        )
        response.raise_for_status()
        payload = response.json()
        ticket = payload.get("ticket")
        if not isinstance(ticket, dict) or not ticket.get("ticket_id"):
            raise ToolError("Meridian returned no ticket ID")

        if self.simulate_lost_response:
            self.simulate_lost_response = False
            raise httpx.ReadTimeout(
                "SIMULATED: response lost after Meridian accepted the ticket"
            )
        return {
            "ticket_id": str(ticket["ticket_id"]),
            "idempotent_replay": payload.get("idempotent_replay") is True,
        }
