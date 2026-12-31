"""One JSON line per request. Bodies, tokens and cookies are never logged."""
import json
import logging
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("supplysense.request")


class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        out = {"time": self.formatTime(r), "level": r.levelname, "logger": r.name, "message": r.getMessage(),
               **getattr(r, "data", {})}
        if r.exc_info:
            out["trace"] = self.formatException(r.exc_info)
        return json.dumps(out)


def install(app: FastAPI) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("supplysense")
    root.handlers, root.propagate = [handler], False
    root.setLevel(logging.INFO)

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        rid = given if re.fullmatch(r"[A-Za-z0-9-]{8,64}", given) else uuid.uuid4().hex
        request.state.request_id = rid
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error", extra={"data": {"request_id": rid}})
            response = JSONResponse({"error": {"code": "internal_error", "message": "Something went wrong on our side.",
                                               "request_id": rid}}, 500)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        log.info("request", extra={"data": {
            "request_id": rid, "method": request.method, "path": request.url.path, "status": response.status_code,
            "ms": round((time.perf_counter() - start) * 1000, 1)}})
        return response
