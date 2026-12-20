"""Retry ESPN requests that its CDN refuses for a moment.

Since about 2026-12-08 ESPN intermittently answers requests from Render's
shared egress with 403 Forbidden, in bursts of minutes that don't follow this
API's own request rate. One refused scoreboard fetch failed a whole props
sweep. Most requests inside a burst still succeed, so a retry a few seconds
later on a new connection usually gets through. See specs/espn_403s.md.

These transports wrap the shared clients: every GET to an espn.com host is
covered, and other hosts pass straight through.
"""
import asyncio
import logging
import time

import httpx

logger = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({403, 429, 500, 502, 503, 504})
# Seconds before each retry. Short enough for the props guard window.
RETRY_DELAYS = (2.0, 6.0)
# A read timeout is left alone: three 15-second waits would overrun the props
# guard window, and the 403s arrive immediately. RemoteProtocolError covers a
# stale pooled keep-alive connection closing mid-response; safe on GET.
RETRY_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError)
_DIAGNOSTIC_HEADERS = ("server", "via", "x-cache", "retry-after", "cf-ray", "x-amz-cf-id", "akamai-grn")


def _retries(request: httpx.Request) -> bool:
    host = request.url.host
    return request.method == "GET" and (host == "espn.com" or host.endswith(".espn.com"))


def _diagnostic_headers(response: httpx.Response | None) -> str:
    if response is None:
        return ""
    found = [f"{name}={response.headers[name]}" for name in _DIAGNOSTIC_HEADERS if name in response.headers]
    return f" ({', '.join(found)})" if found else ""


def _log_retry(
    request: httpx.Request,
    reason: object,
    attempt: int,
    delay: float,
    response: httpx.Response | None = None,
) -> None:
    logger.warning(
        "ESPN %s answered %s%s; retry %d of %d in %.0fs",
        request.url.path, reason, _diagnostic_headers(response), attempt, len(RETRY_DELAYS), delay,
    )


class AsyncEspnRetryTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport | None = None):
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def _send(self, request: httpx.Request, fresh: bool) -> httpx.Response:
        if not fresh:
            return await self._inner.handle_async_request(request)
        # A new connection, in case the refusal follows the old one's egress.
        # Buffer and close before leaving the transport context so the caller
        # gets a detached response without re-running Content-Encoding decoders.
        async with httpx.AsyncHTTPTransport() as transport:
            response = await transport.handle_async_request(request)
            await response.aread()
            await response.aclose()
            return response

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not _retries(request):
            return await self._inner.handle_async_request(request)
        for attempt, delay in enumerate(RETRY_DELAYS):
            response = None
            try:
                response = await self._send(request, fresh=attempt > 0)
            except RETRY_ERRORS as exc:
                reason = type(exc).__name__
            else:
                if response.status_code not in RETRY_STATUSES:
                    return response
                reason = response.status_code
                await response.aclose()
            _log_retry(request, reason, attempt + 1, delay, response)
            await asyncio.sleep(delay)
        # The last attempt's answer or error is the caller's to handle.
        return await self._send(request, fresh=True)

    async def aclose(self) -> None:
        await self._inner.aclose()


class EspnRetryTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport | None = None):
        self._inner = inner or httpx.HTTPTransport()

    def _send(self, request: httpx.Request, fresh: bool) -> httpx.Response:
        if not fresh:
            return self._inner.handle_request(request)
        with httpx.HTTPTransport() as transport:
            response = transport.handle_request(request)
            response.read()
            response.close()
            return response

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not _retries(request):
            return self._inner.handle_request(request)
        for attempt, delay in enumerate(RETRY_DELAYS):
            response = None
            try:
                response = self._send(request, fresh=attempt > 0)
            except RETRY_ERRORS as exc:
                reason = type(exc).__name__
            else:
                if response.status_code not in RETRY_STATUSES:
                    return response
                reason = response.status_code
                response.close()
            _log_retry(request, reason, attempt + 1, delay, response)
            time.sleep(delay)
        return self._send(request, fresh=True)

    def close(self) -> None:
        self._inner.close()
