"""document-service: upload, list, fetch and delete bank policy documents in Azure Blob Storage
(container `bank-policies`). ADMIN only. Its data store IS Azure Blob Storage."""
import os
import re
from typing import Optional

from fastapi import Depends, File, UploadFile
from fastapi.responses import StreamingResponse

from app.common import ApiError, CurrentUser, create_app, health_response, log_event, require_admin, utcnow

CONNECTION_STRING = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
ALLOWED = {".pdf": "application/pdf", ".txt": "text/plain",
           ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}

app = create_app("document-service", "Bank policy documents in Azure Blob Storage (ADMIN only)")
_container_client = None


def container():
    global _container_client
    if not CONNECTION_STRING or CONNECTION_STRING.startswith("<"):
        raise ApiError(503, "BLOB_NOT_CONFIGURED", "AZURE_STORAGE_CONNECTION_STRING is not set in .env")
    if _container_client is None:
        from azure.storage.blob import BlobServiceClient

        svc = BlobServiceClient.from_connection_string(CONNECTION_STRING)
        cc = svc.get_container_client(CONTAINER)
        if not cc.exists():
            cc.create_container()
            log_event("blob_container_created", container=CONTAINER)
        _container_client = cc
    return _container_client


def _safe_name(name: str) -> str:
    base = os.path.basename(name or "").strip()
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-.")
    if not base:
        raise ApiError(400, "INVALID_FILENAME", "File name is empty or invalid")
    return base.lower()


def _blob_info(b) -> dict:
    cs = b.content_settings
    return {"name": b.name, "blob_path": f"{CONTAINER}/{b.name}", "size_bytes": b.size,
            "content_type": cs.content_type if cs else None, "etag": b.etag.strip('"') if b.etag else None,
            "last_modified": b.last_modified, "metadata": b.metadata or {}}


@app.on_event("startup")
def startup() -> None:
    try:
        container()
    except Exception as exc:  # the service still starts; /health reports the problem
        log_event("blob_storage_unavailable", error=str(exc)[:200])


@app.get("/health")
def health():
    try:
        container().get_container_properties()
        blob = "ok"
    except ApiError as exc:
        blob = exc.code
    except Exception as exc:
        blob = f"error: {str(exc)[:80]}"
    # Blob is reported but not treated as critical so the rest of the platform can start.
    return health_response({"azure_blob_storage": blob}, critical=())


@app.post("/documents", status_code=201)
async def upload(file: UploadFile = File(...), admin: CurrentUser = Depends(require_admin)):
    name = _safe_name(file.filename)
    ext = os.path.splitext(name)[1]
    if ext not in ALLOWED:
        raise ApiError(415, "UNSUPPORTED_TYPE", f"Only {', '.join(ALLOWED)} files are accepted")
    data = await file.read()
    if not data:
        raise ApiError(400, "EMPTY_FILE", "Uploaded file is empty")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ApiError(413, "FILE_TOO_LARGE", f"Maximum upload size is {MAX_UPLOAD_MB} MB")
    from azure.storage.blob import ContentSettings

    cc = container()
    bc = cc.get_blob_client(name)
    existed = bc.exists()
    bc.upload_blob(data, overwrite=True, content_settings=ContentSettings(content_type=ALLOWED[ext]),
                   metadata={"uploaded_by": admin.user_id, "original_name": os.path.basename(file.filename or name)[:200],
                             "uploaded_at": utcnow().isoformat()})
    props = bc.get_blob_properties()
    log_event("document_uploaded", blob=name, size=len(data), replaced=existed)
    return {"name": name, "blob_path": f"{CONTAINER}/{name}", "size_bytes": len(data), "etag": props.etag.strip('"'),
            "last_modified": props.last_modified, "replaced_existing": existed,
            "next_step": "POST /ai/ingest to (re)index documents into the vector database"}


@app.get("/documents")
def list_documents(_: CurrentUser = Depends(require_admin), prefix: Optional[str] = None):
    items = [_blob_info(b) for b in container().list_blobs(name_starts_with=prefix, include=["metadata"])]
    return {"container": CONTAINER, "count": len(items), "items": items}


@app.get("/documents/{name}")
def get_document(name: str, _: CurrentUser = Depends(require_admin)):
    from azure.core.exceptions import ResourceNotFoundError

    bc = container().get_blob_client(_safe_name(name))
    try:
        stream = bc.download_blob()
    except ResourceNotFoundError:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document {name} not found")
    ctype = stream.properties.content_settings.content_type or "application/octet-stream"
    return StreamingResponse(stream.chunks(), media_type=ctype,
                             headers={"Content-Disposition": f'attachment; filename="{bc.blob_name}"'})


@app.delete("/documents/{name}")
def delete_document(name: str, _: CurrentUser = Depends(require_admin)):
    from azure.core.exceptions import ResourceNotFoundError

    try:
        container().delete_blob(_safe_name(name))
    except ResourceNotFoundError:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document {name} not found")
    log_event("document_deleted", blob=name)
    return {"deleted": name, "next_step": "POST /ai/ingest removes its chunks from the vector database"}
