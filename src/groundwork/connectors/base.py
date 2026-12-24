import httpx


class Transient(Exception):
    """Worth retrying: timeouts, rate limits, server errors."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Permanent(Exception):
    """Retrying cannot help: bad credentials, rejected data."""


class Client:
    name = ""
    base_url = ""

    def __init__(self, headers: dict, transport=None):
        self._http = httpx.Client(base_url=self.base_url, headers=headers, timeout=20,
                                  transport=transport)

    def request(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = self._http.request(method, path, **kw)
        except httpx.TransportError as e:
            # The request may or may not have taken effect. The caller must cope with both.
            raise Transient(f"{self.name}: {type(e).__name__}") from e
        if r.status_code == 429 or r.status_code >= 500:
            wait = r.headers.get("Retry-After", "")
            raise Transient(f"{self.name}: HTTP {r.status_code}",
                            float(wait) if wait.replace(".", "", 1).isdigit() else None)
        if r.status_code >= 400:
            # Status only. Error bodies often echo back the customer's details.
            raise Permanent(f"{self.name}: HTTP {r.status_code}")
        return r
