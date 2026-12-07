"""Lekki klient HTTP oparty wyłącznie o bibliotekę standardową Pythona."""

from __future__ import annotations

from dataclasses import dataclass
from http.cookiejar import CookieJar
import json
import random
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class HttpRequestError(RuntimeError):
    """Błąd transportu HTTP po wyczerpaniu ponowień."""


@dataclass(frozen=True)
class HttpResponse:
    """Odpowiedź HTTP z zachowanym statusem, nagłówkami i treścią tekstową."""

    status: int
    body: str
    headers: dict[str, str]
    url: str


class HttpClient:
    """Klient HTTP z obsługą cookies, ponowień z backoffem i opóźnienia między żądaniami."""

    def __init__(
        self,
        *,
        timeout_s: float = 20.0,
        max_retries: int = 3,
        request_delay_s: float = 0.35,
        user_agent: str = DEFAULT_USER_AGENT,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.timeout_s = timeout_s
        self.max_retries = max(1, max_retries)
        self.request_delay_s = max(0.0, request_delay_s)
        self.user_agent = user_agent
        self._sleep = sleep_fn
        self._cookie_jar = CookieJar()
        self._opener = build_opener(HTTPCookieProcessor(self._cookie_jar))
        self._has_requested = False

    def new_session(self) -> HttpClient:
        """Tworzy nową instancję klienta ze świeżym CookieJar."""
        return HttpClient(
            timeout_s=self.timeout_s,
            max_retries=self.max_retries,
            request_delay_s=self.request_delay_s,
            user_agent=self.user_agent,
            sleep_fn=self._sleep,
        )

    def get(self, url: str, headers: dict[str, str] | None = None) -> HttpResponse:
        return self._request("GET", url, data=None, headers=headers)

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        encoded = urlencode(data).encode("utf-8")
        req_headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        }
        if headers:
            req_headers.update(headers)
        return self._request("POST", url, data=encoded, headers=req_headers)

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers = {
            "Content-Type": "application/json; charset=utf-8",
        }
        if headers:
            req_headers.update(headers)
        return self._request("POST", url, data=encoded, headers=req_headers)

    def post_bytes(
        self,
        url: str,
        data: bytes,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        return self._request("POST", url, data=data, headers=headers)

    def _polite_pause(self) -> None:
        if self._has_requested and self.request_delay_s > 0:
            jitter = random.uniform(0.8, 1.2)
            self._sleep(self.request_delay_s * jitter)
        self._has_requested = True

    def _decode_body(self, raw_bytes: bytes, content_type: str | None) -> str:
        charset = "utf-8"
        if content_type:
            for part in content_type.split(";"):
                part = part.strip()
                if part.lower().startswith("charset="):
                    charset = part.split("=", 1)[1].strip().strip("\"'") or "utf-8"
                    break
        try:
            return raw_bytes.decode(charset, errors="replace")
        except LookupError:
            return raw_bytes.decode("utf-8", errors="replace")

    def _request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | None,
        headers: dict[str, str] | None,
    ) -> HttpResponse:
        req_headers: dict[str, str] = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if headers:
            req_headers.update(headers)

        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            if attempt == 0:
                self._polite_pause()
            else:
                backoff = (2 ** (attempt - 1)) * 0.8 + random.uniform(0.0, 0.4)
                self._sleep(backoff)

            request = Request(url, data=data, headers=req_headers, method=method)
            try:
                with self._opener.open(request, timeout=self.timeout_s) as resp:
                    raw_bytes = resp.read()
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    body = self._decode_body(raw_bytes, resp_headers.get("content-type"))
                    return HttpResponse(
                        status=getattr(resp, "status", resp.getcode()),
                        body=body,
                        headers=resp_headers,
                        url=resp.geturl(),
                    )
            except HTTPError as exc:
                raw_bytes = exc.read() if exc.fp is not None else b""
                resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
                body = self._decode_body(raw_bytes, resp_headers.get("content-type"))
                if exc.code in RETRYABLE_STATUS_CODES and attempt + 1 < self.max_retries:
                    last_exc = exc
                    continue
                if exc.code in RETRYABLE_STATUS_CODES:
                    raise HttpRequestError(
                        f"Błąd HTTP {exc.code} dla {method} {url} po {self.max_retries} próbach."
                    ) from exc
                return HttpResponse(
                    status=exc.code,
                    body=body,
                    headers=resp_headers,
                    url=exc.geturl() or url,
                )
            except (URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt + 1 < self.max_retries:
                    continue
                raise HttpRequestError(
                    f"Błąd połączenia dla {method} {url} po {self.max_retries} próbach: {exc}"
                ) from exc

        raise HttpRequestError(f"Nieznany błąd żądania {method} {url}: {last_exc}")
