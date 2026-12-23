import asyncio
from time import monotonic

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from memento.config import PublicSettings, SecureSettings


class SecureHttpGuard:
    def __init__(
        self, app: ASGIApp, settings: SecureSettings | PublicSettings, *, max_body_bytes: int
    ) -> None:
        self.app = app
        self.authority = settings.authority
        self.max_requests = settings.requests_per_minute
        self.max_body_bytes = max_body_bytes
        self.minute = -1
        self.requests: dict[str, int] = {}

    def _allow_request(self, ip: str) -> bool:
        minute = int(monotonic()) // 60
        if minute != self.minute:
            self.requests.clear()
            self.minute = minute
        if ip not in self.requests and len(self.requests) >= 4096:
            return False
        count = self.requests.get(ip, 0)
        if count >= self.max_requests:
            return False
        self.requests[ip] = count + 1
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        def error(status: int, message: str) -> JSONResponse:
            headers = {"Cache-Control": "no-store"}
            if status == 429:
                headers["Retry-After"] = "60"
            return JSONResponse({"error": message}, status_code=status, headers=headers)

        headers = Headers(scope=scope)
        origins = headers.getlist("origin")
        client = scope.get("client")
        response = None
        if scope["scheme"] != "https":
            response = error(426, "HTTPS is required.")
        elif headers.getlist("host") != [self.authority]:
            response = error(421, "Host is not allowed.")
        elif origins and origins != [f"https://{self.authority}"]:
            response = error(403, "Origin is not allowed.")
        elif not self._allow_request(client[0] if client else ""):
            response = error(429, "Request rate exceeded.")
        if response is not None:
            await response(scope, receive, send)
            return

        if scope["method"] == "POST":
            body = bytearray()
            try:
                async with asyncio.timeout(10):
                    while True:
                        message = await receive()
                        if message["type"] != "http.request":
                            return
                        chunk = message.get("body", b"")
                        if len(body) + len(chunk) > self.max_body_bytes:
                            await error(413, "Request body is too large.")(scope, receive, send)
                            return
                        body.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except TimeoutError:
                await error(408, "Request body timed out.")(scope, receive, send)
                return

            buffered: Message | None = {"type": "http.request", "body": bytes(body)}
            del body

            async def buffered_receive() -> Message:
                nonlocal buffered
                if buffered is None:
                    return await receive()
                message, buffered = buffered, None
                return message

            await self.app(scope, buffered_receive, send)
        else:
            await self.app(scope, receive, send)
