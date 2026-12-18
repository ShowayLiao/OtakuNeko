"""HTTP surface for managed attachments.

Authentication and CSRF/session handling are delegated to the same context
factory the rest of the backend uses; this module never parses credentials
itself. The raw request body is streamed into :class:`AttachmentService` — there
is no multipart dependency and no buffering of the whole upload in memory.

The display filename arrives URL-encoded in ``X-OtakuNeko-Filename`` (for
example ``%E7%94%BB%E9%9D%A2.png``); the declared MIME type comes from
``Content-Type`` and is re-verified against the bytes by the service. Responses
never include storage keys, paths, owner refs, or tenant ids.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import quote, unquote

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from otakuneko_services.attachments import (
    AttachmentError,
    AttachmentIdentity,
    AttachmentService,
)
from otakuneko_services.contracts import ServiceRequestContext

FILENAME_HEADER = "x-otakuneko-filename"
MAX_FILENAME_HEADER_CHARS = 1024
MAX_FILENAME_HEADER_BYTES = 4096

ContextFactory = Callable[[Request], ServiceRequestContext]
Handler = Callable[[Request, AttachmentIdentity, AttachmentService], Awaitable[Response]]

_STATUS_BY_CODE = {
    "attachment_not_found": 404,
    "attachment_not_ready": 409,
    "attachment_linked": 409,
    "attachment_too_large": 413,
    "attachment_unsupported": 415,
    "attachment_quota_exceeded": 429,
}

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_CONTENT_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
}


@dataclass(frozen=True, slots=True)
class AttachmentOwner:
    """Owner identity slice derived from the authenticated request context."""

    owner_ref: str
    tenant_id: str


def _error(code: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status_code)


def _declared_size(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def _has_body(request: Request) -> bool:
    if "transfer-encoding" in request.headers:
        return True
    size = _declared_size(request)
    return size is not None and size > 0


def _filename_header(request: Request) -> str | None:
    raw = request.headers.get(FILENAME_HEADER)
    if raw is None:
        return None
    if len(raw) > MAX_FILENAME_HEADER_CHARS or len(raw.encode("utf-8")) > MAX_FILENAME_HEADER_BYTES:
        return None
    decoded = unquote(raw).strip()
    if not decoded or "\ufffd" in decoded:
        return None
    return decoded


def _owner_from_context(context: ServiceRequestContext) -> AttachmentOwner:
    return AttachmentOwner(
        owner_ref=context.authorization_subject_ref or context.principal_id,
        tenant_id=context.tenant_id,
    )


def _content_disposition(filename: str) -> str:
    return f"inline; filename*=UTF-8''{quote(filename, safe='')}"


def create_attachment_routes(
    *,
    context_factory: ContextFactory,
    attachments: AttachmentService | None,
) -> list[Route]:
    """Build the attachment routes; unconfigured storage fails closed with 503."""

    def resolve(request: Request) -> AttachmentIdentity:
        return _owner_from_context(context_factory(request))

    def wrap(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            owner = resolve(request)
            service = attachments
            if service is None:
                return _error("attachment_unavailable", 503)
            try:
                return await handler(request, owner, service)
            except AttachmentError as error:
                return _error(error.code, _STATUS_BY_CODE.get(error.code, 400))

        return endpoint

    async def upload(
        request: Request, owner: AttachmentIdentity, service: AttachmentService
    ) -> Response:
        if not _has_body(request):
            return _error("invalid_request", 400)
        filename = _filename_header(request)
        if filename is None:
            return _error("invalid_request", 400)
        content_type = request.headers.get("content-type")
        if content_type is None or not content_type.strip():
            return _error("invalid_request", 400)
        record = await service.upload(
            owner,
            filename=filename,
            content_type=content_type,
            declared_size=_declared_size(request),
            chunks=request.stream(),
        )
        return JSONResponse(record.to_dict(), status_code=201, headers=_NO_STORE_HEADERS)

    async def metadata(
        request: Request, owner: AttachmentIdentity, service: AttachmentService
    ) -> Response:
        record = service.get(owner, _attachment_id(request))
        return JSONResponse(record.to_dict(), headers=_NO_STORE_HEADERS)

    async def content(
        request: Request, owner: AttachmentIdentity, service: AttachmentService
    ) -> Response:
        record, data = service.open_bytes(owner, _attachment_id(request))
        headers = dict(_CONTENT_HEADERS)
        headers["Content-Type"] = record.content_type
        headers["Content-Disposition"] = _content_disposition(record.filename)
        return Response(content=data, headers=headers)

    async def cancel(
        request: Request, owner: AttachmentIdentity, service: AttachmentService
    ) -> Response:
        service.cancel(owner, _attachment_id(request))
        return Response(status_code=204, headers=_NO_STORE_HEADERS)

    return [
        Route("/api/v2/attachments", wrap(upload), methods=["POST"]),
        Route("/api/v2/attachments/{attachment_id}", wrap(metadata), methods=["GET"]),
        Route(
            "/api/v2/attachments/{attachment_id}/content",
            wrap(content),
            methods=["GET"],
        ),
        Route("/api/v2/attachments/{attachment_id}", wrap(cancel), methods=["DELETE"]),
    ]


def _attachment_id(request: Request) -> str:
    return str(request.path_params["attachment_id"])
