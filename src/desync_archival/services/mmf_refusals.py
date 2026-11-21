"""MMF refusing downloads: a 429 asks the queue to wait, and a web page in place of a file means the
session has likely expired. Either would fail every file after it the same way, so neither is a
problem with one file. On 2026-11-19 both were filed as file problems, and the queue ran on for 27
minutes, about 1,170 requests, before it ran out of jobs.
"""

import email.utils
import time
from datetime import UTC

# Used when a 429 doesn't say how long to wait.
WAIT_DEFAULT_SECONDS = 15 * 60
# A longer wait is the owner's call, so the queue doesn't start again by itself hours later.
WAIT_LONGEST_SECONDS = 60 * 60
# Counted per response, so one bad file's two tries don't hold the queue. Before 2026-11-19 no page
# had ever arrived in place of a file, and that day every file got one.
PAGES_IN_A_ROW = 3

ASK_AGAIN = "Downloads are held until you resume them."
COOKIES = "Your session cookies have likely expired. Paste fresh cookies in Settings, then resume."


class MmfRefused(Exception):
    """MMF turned a request away. Nothing is filed: the job goes back to waiting."""

    def __init__(self, message: str, http_status: int | None = None, wait: float | None = None, page: bool = False):
        super().__init__(message)
        self.http_status = http_status
        self.wait = WAIT_DEFAULT_SECONDS if wait is None else wait
        self.page = page


class QueueHeld(Exception):
    """The queue is waiting or held, so the job stops before its next file and goes back to waiting."""


def retry_after_seconds(header: str | None, now: float | None = None) -> float | None:
    """Retry-After in either of its forms, seconds or an HTTP date. None when absent or unreadable."""
    value = (header or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, when.timestamp() - (time.time() if now is None else now))


def describe_wait(seconds: float) -> str:
    if seconds < 90:
        whole = max(1, round(seconds))
        return f"{whole} second{'s' if whole != 1 else ''}"
    minutes = round(seconds / 60)
    if minutes < 90:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = round(minutes / 60, 1)
    return f"{hours:g} hours"


def limited(what: str, header: str | None) -> MmfRefused:
    wait = retry_after_seconds(header)
    asked = f" and asked for {describe_wait(wait)}" if wait is not None else ""
    return MmfRefused(f"MMF refused {what} with HTTP 429{asked}.", 429, wait)


def held_again() -> str:
    return f"MMF refused downloads again after the queue waited (HTTP 429). {ASK_AGAIN}"


def held_for_long_wait(wait: float) -> str:
    return (
        f"MMF asked the queue to wait {describe_wait(wait)} (HTTP 429), longer than it waits by itself. {ASK_AGAIN}"
    )


def held_for_pages(page_at: str) -> str:
    where = f", the last from {page_at}" if page_at else ""
    return f"MMF sent a web page instead of the file {PAGES_IN_A_ROW} times in a row{where}. {COOKIES}"
