"""Optional HTTP interface to the same services used by Streamlit."""

import hashlib
import io
import anyio
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.admin import upsert_user, deactivate_user, reset_password, upload_and_index
from app.auth import authenticate
from app.bootstrap import initialize_users
from app.config import get_settings
from app.dashboard import export_log_csv
from app.ingest import parse_metadata
from app.history import ChatHistory, ConversationNotFound
from app.rag import RagService
from app.rbac import can_access_document, records_to_profiles
from app.sessions import allow_request, issue_session, resolve_session, revoke_session
from app.storage import SQLiteStore
from app.telemetry import performance_summary, record_request, request_id

bearer = HTTPBearer(auto_error=False)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)


class Question(Input):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")


class Rating(Input):
    rating: Literal["helpful", "needs_work"]
    reason: str = Field(default="", max_length=1000)


class FeedbackDetails(Input):
    reason: str = Field(min_length=1, max_length=1000)


class ReviewUpdate(Input):
    status: Literal["open", "triaged", "resolved"]
    notes: str = Field(default="", max_length=2000)


class UserEdit(Input):
    email: str = Field(max_length=254)
    display_name: str = Field(max_length=100)
    title: str = Field(default="", max_length=100)
    role: Literal["employee", "executive", "admin"]
    departments: list[str] = Field(min_length=1, max_length=7)
    active: bool = True
    password: SecretStr | None = Field(default=None, min_length=12, max_length=128)


class PasswordReset(Input):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


class RequestEnvelope:
    """Bound body buffering before validation and correlate every HTTP request."""

    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        identifier, start, status = uuid4().hex, perf_counter(), 500
        scope.setdefault("state", {})["request_id"] = identifier
        context = request_id.set(identifier)

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", identifier.encode()))
                message["headers"].extend([(b"cache-control", b"private, no-store"),
                                           (b"x-content-type-options", b"nosniff")])
            await send(message)

        try:
            if scope["method"] in {"POST", "PUT", "PATCH"}:
                chunks, size = [], 0
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    size += len(chunk)
                    if size > 11 * 1024 * 1024:
                        return await JSONResponse({"detail": "Request body is too large."}, 413)(scope, receive, send_with_id)
                    chunks.append(chunk)
                    if not message.get("more_body", False):
                        break
                body = b"".join(chunks)
                consumed = False

                async def bounded_receive():
                    nonlocal consumed
                    if not consumed:
                        consumed = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                await self.app(scope, bounded_receive, send_with_id)
            else:
                await self.app(scope, receive, send_with_id)
        finally:
            actor = scope.get("state", {}).get("actor")
            route = getattr(scope.get("route"), "path", "/unmatched")
            await anyio.to_thread.run_sync(
                record_request, self.settings, identifier, actor, scope["method"]+" "+route,
                status, (perf_counter()-start)*1000,
            )
            request_id.reset(context)


def document_id(source):
    return hashlib.sha256(source.source.encode()).hexdigest()


def document_info(source):
    return {"id": document_id(source), "title": source.title,
            "filename": Path(source.source).name, "department": source.department,
            "classification": source.classification, "page": source.page,
            "version": source.version, "owner": source.owner, "status": source.status,
            "evidence_id": source.evidence_id,
            "effective_from": source.effective_from, "effective_until": source.effective_until}


def create_app(settings=None, service=None):
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app):
        initialize_users(settings)
        if settings.chroma_dir.exists():
            from app.search import ensure_keyword_index
            if app.state.service.collection_count():
                ensure_keyword_index(settings)
        yield

    app = FastAPI(title="Secure RAG Assistant API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.service = service or RagService(settings)
    app.add_middleware(RequestEnvelope, settings=settings)
    from app.quota import ChatRateLimited

    @app.exception_handler(ChatRateLimited)
    async def chat_rate_limit(request, exc):
        return JSONResponse({"detail": "Too many chat requests."}, 429, headers={"Retry-After": "60"})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Pydantic's default error payload can echo a submitted secret.
        return JSONResponse({"detail": [
            {"loc": error["loc"], "type": error["type"], "msg": "Invalid input."}
            for error in exc.errors()
        ]}, 422)

    @app.exception_handler(ValueError)
    async def invalid_operation(request, exc):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        return JSONResponse({"detail": "Operation not permitted."}, 403)

    @app.exception_handler(ConversationNotFound)
    async def missing_conversation(request, exc):
        return JSONResponse({"detail": "Conversation not found."}, 404)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        return JSONResponse({"detail": "Request could not be completed."}, 500,
                            headers={"X-Request-ID": getattr(request.state, "request_id", "")})

    def actor(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        user = resolve_session(settings, credentials.credentials) if credentials else None
        if not user:
            raise HTTPException(401, "Sign in required.", headers={"WWW-Authenticate": "Bearer"})
        request.state.actor = user
        if not allow_request(settings, "user:"+user.email, settings.api_requests_per_minute):
            raise HTTPException(429, "Too many requests.", headers={"Retry-After": "60"})
        return user

    def admin(user=Depends(actor)):
        if not user.can_manage_users:
            raise HTTPException(403, "Administrator access required.")
        return user

    @app.get("/health", tags=["Health"])
    def health():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["Health"])
    def ready(user=Depends(actor)):
        if not app.state.service.collection_count():
            raise HTTPException(503, "Document index is not ready.")
        with SQLiteStore(settings.db_path).connection() as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise HTTPException(503, "Storage is not ready.")
        return {"status": "ready"}

    @app.post("/auth/login", tags=["Authentication"])
    def login(body: Login, request: Request):
        host = request.client.host if request.client else "unknown"
        if not allow_request(settings, "login:"+host, settings.api_logins_per_minute):
            raise HTTPException(429, "Too many sign-in attempts.", headers={"Retry-After": "60"})
        user = authenticate(body.email, body.password.get_secret_value(), settings)
        if not user:
            raise HTTPException(401, "Invalid email or password.")
        return {"access_token": issue_session(settings, user), "token_type": "bearer",
                "expires_in": settings.api_session_seconds, "user": asdict(user)}

    @app.post("/auth/logout", status_code=204, tags=["Authentication"])
    def logout(user=Depends(actor), credentials=Depends(bearer)):
        revoke_session(settings, credentials.credentials)
        return Response(status_code=204)

    @app.get("/me", tags=["Authentication"])
    def me(user=Depends(actor)):
        return asdict(user)

    @app.post("/questions", tags=["Chat"])
    def ask(body: Question, user=Depends(actor)):
        if not body.question.strip():
            raise HTTPException(422, "Question must not be blank.")
        history = ChatHistory(settings)
        messages = history.load(body.conversation_id, user)["messages"] if body.conversation_id else []
        response = app.state.service.ask(body.question, user, history=messages)
        from app.rag import is_document_listing_request

        conversation, turn = history.save_turn(
            user, body.question, response, identifier=body.conversation_id,
            listing=is_document_listing_request(body.question),
        )
        return {"answer": response.answer, "sources": [document_info(s) for s in response.sources],
                "mode": response.usage.mode if response.usage else "no_generation",
                "request_id": response.request_id, "timings": response.timings,
                "conversation_id": conversation, "turn_id": turn,
                "response_type": response.dialogue.get("response_type", "answer"),
                "evidence": response.usage.evidence if response.usage else [],
                "evidence_status": response.usage.evidence_status if response.usage else "not_requested",
                "planning": response.dialogue.get("planning", {}),
                "options": [o["label"] for o in response.dialogue.get("options", [])]}

    @app.get("/conversations", tags=["Chat"])
    def conversations(q: Annotated[str, Query(max_length=200)] = "", user=Depends(actor)):
        return ChatHistory(settings).list(user, search=q)

    @app.get("/conversations/{identifier}/transcript", tags=["Chat"])
    def transcript(identifier: str, user=Depends(actor)):
        return Response(ChatHistory(settings).transcript(identifier, user), media_type="text/plain",
                        headers={"Content-Disposition": 'attachment; filename="conversation.txt"'})

    @app.get("/conversations/{identifier}", tags=["Chat"])
    def conversation(identifier: str, user=Depends(actor)):
        result = ChatHistory(settings).load(identifier, user)
        from app.rag import RetrievedSource

        for message in result["messages"]:
            if "sources" in message:
                message["sources"] = [document_info(RetrievedSource(**s)) for s in message["sources"]]
        return result

    @app.delete("/conversations/{identifier}", status_code=204, tags=["Chat"])
    def delete_conversation(identifier: str, user=Depends(actor)):
        ChatHistory(settings).delete(identifier, user)
        return Response(status_code=204)

    @app.post("/conversations/{identifier}/turns/{turn_id}/feedback", tags=["Chat"])
    def feedback(identifier: str, turn_id: int, body: Rating, user=Depends(actor)):
        return {"saved": ChatHistory(settings).feedback(identifier, turn_id, user, body.rating, body.reason)}

    @app.put("/conversations/{identifier}/turns/{turn_id}/feedback/reason", status_code=204, tags=["Chat"])
    def feedback_details(identifier: str, turn_id: int, body: FeedbackDetails, user=Depends(actor)):
        ChatHistory(settings).feedback_reason(identifier, turn_id, user, body.reason)
        return Response(status_code=204)

    @app.get("/documents", tags=["Documents"])
    def documents(as_of: date | None = None, user=Depends(actor)):
        query = "as of " + as_of.isoformat() if as_of else ""
        return [document_info(s) for s in app.state.service.list_documents(query, user).sources]

    @app.get("/documents/{identifier}", tags=["Documents"])
    def download(identifier: str, as_of: date | None = None, user=Depends(actor)):
        query = "as of " + as_of.isoformat() if as_of else ""
        source = next((s for s in app.state.service.list_documents(query, user).sources if document_id(s) == identifier), None)
        if source:
            path = Path(source.source).resolve()
            roots = [settings.sample_docs_dir.resolve(), settings.upload_dir.resolve()]
            if path.is_file() and any(path.is_relative_to(root) for root in roots) and can_access_document(user, parse_metadata(path)):
                return FileResponse(path, filename=path.name)
        raise HTTPException(404, "Document not found.")

    @app.post("/admin/documents", status_code=201, tags=["Administration"])
    def upload(file: Annotated[UploadFile, File()], department: Annotated[str, Form()],
               classification: Annotated[str, Form()], version_metadata: Annotated[str | None, Form()] = None,
               user=Depends(admin)):
        import json

        try:
            if version_metadata and len(version_metadata) > 16384:
                raise ValueError()
            metadata = json.loads(version_metadata) if version_metadata else None
        except ValueError as exc:
            raise ValueError("Invalid document version metadata.") from exc
        content = file.file.read(10*1024*1024+1)
        buffer = io.BytesIO(content)
        buffer.name = file.filename or "document.txt"
        path, chunks = upload_and_index(settings, buffer, department, classification, actor=user,
                                        version_metadata=metadata)
        return {"filename": path.name, "chunks": chunks}

    @app.get("/admin/users", tags=["Administration"])
    def users(user=Depends(admin)):
        return [asdict(p) for p in records_to_profiles(SQLiteStore(settings.db_path).load_users()).values()]

    @app.put("/admin/users", status_code=204, tags=["Administration"])
    def edit_user(body: UserEdit, user=Depends(admin)):
        values = body.model_dump(exclude={"password"})
        upsert_user(settings.db_path, **values,
                    password=body.password.get_secret_value() if body.password else None, actor=user)
        return Response(status_code=204)

    @app.delete("/admin/users/{email}", status_code=204, tags=["Administration"])
    def disable_user(email: str, user=Depends(admin)):
        deactivate_user(settings.db_path, email, actor=user)
        return Response(status_code=204)

    @app.post("/admin/users/{email}/password", status_code=204, tags=["Administration"])
    def change_password(email: str, body: PasswordReset, user=Depends(admin)):
        if not authenticate(user.email, body.current_password.get_secret_value(), settings):
            raise HTTPException(403, "Administrator verification failed.")
        reset_password(settings.db_path, email, body.new_password.get_secret_value(), actor=user)
        return Response(status_code=204)

    @app.get("/admin/logs/{kind}", tags=["Administration"])
    def logs(kind: Literal["usage", "audit", "feedback"], user=Depends(admin)):
        return Response(export_log_csv(settings.db_path, user, kind), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'})

    @app.get("/monitoring/performance", tags=["Monitoring"])
    def performance(user=Depends(actor)):
        if not user.can_view_monitoring:
            raise HTTPException(403, "Monitoring access required.")
        return performance_summary(settings)

    @app.get("/monitoring/quality", tags=["Monitoring"])
    def quality(user=Depends(actor)):
        from app.telemetry import quality_summary

        return quality_summary(settings, user)

    @app.get("/admin/reviews", tags=["Administration"])
    def reviews(status: Literal["open", "triaged", "resolved", "all"] = "open", user=Depends(admin)):
        from app.reviews import ReviewQueue

        return ReviewQueue(settings).list(user, status)

    @app.patch("/admin/reviews/{identifier}", status_code=204, tags=["Administration"])
    def review_update(identifier: int, body: ReviewUpdate, user=Depends(admin)):
        from app.reviews import ReviewQueue

        try:
            ReviewQueue(settings).update(user, identifier, body.status, body.notes)
        except LookupError:
            raise HTTPException(404, "Review not found.") from None
        return Response(status_code=204)

    @app.get("/admin/reviews/{identifier}/regression", tags=["Administration"])
    def review_candidate(identifier: int, user=Depends(admin)):
        from app.reviews import ReviewQueue

        try:
            return ReviewQueue(settings).candidate(user, identifier)
        except LookupError:
            raise HTTPException(404, "Review not found.") from None

    return app


app = create_app()
