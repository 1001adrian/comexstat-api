import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.aggregation import TradeAggregation
from app.bot_guard import is_scanner_user_agent
from app.config import Settings
from app.database import Database
from app.domain import (
    BrazilianState,
    CountryCode,
    DomainError,
    EmailAddress,
    NcmCode,
    PlainPassword,
)
from app.logging_config import configure_logging
from app.models import TradeRecordRow, UserRecord
from app.rate_limit import RateLimit, SlidingWindowRateLimiter
from app.schemas import (
    AggregateQuery,
    AggregateResponse,
    LoginRequest,
    PageQuery,
    RegisterRequest,
    TokenResponse,
    TradeRecordResponse,
    UserResponse,
)
from app.security import PasswordHasher, TokenService

bearer_scheme = HTTPBearer(auto_error=False)
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
}
HSTS_HEADER = "max-age=31536000; includeSubDomains"


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings.from_environment()
    database = Database(resolved.database_url)
    hasher = PasswordHasher()
    tokens = TokenService(
        resolved.jwt_secret, resolved.jwt_algorithm, resolved.access_token_minutes
    )
    logger = configure_logging()
    rate_limiter = SlidingWindowRateLimiter()
    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        yield
        database.dispose()

    application = FastAPI(
        title="Comexstat API",
        description="Study project for Brazilian foreign-trade data from Comexstat.",
        version="0.1.0",
        lifespan=lifespan,
    )

    @application.middleware("http")
    async def log_requests(request: Request, call_next):
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid.uuid4())
        started = time.perf_counter()
        failure = None
        blocked = (
            resolved.block_scanner_user_agents
            and request.url.path != "/robots.txt"
            and is_scanner_user_agent(request.headers.get("user-agent", ""))
        )
        retry_after = None
        if not blocked and request.url.path not in ("/health", "/robots.txt"):
            address = request.client.host if request.client is not None else "unknown"
            retry_after = rate_limiter.try_acquire(
                [
                    RateLimit(
                        key=f"global:ip:{address}",
                        max_events=resolved.global_ip_max_requests,
                        window_seconds=resolved.global_ip_window_seconds,
                    )
                ]
            )
        if blocked:
            response = JSONResponse({"detail": "forbidden"}, status.HTTP_403_FORBIDDEN)
        elif retry_after is not None:
            response = JSONResponse(
                {"detail": "too many requests, try again later"},
                status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
            )
        else:
            try:
                response = await call_next(request)
            except Exception as error:
                failure = error
                response = JSONResponse(
                    {"detail": "internal server error"},
                    status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["x-request-id"] = request_id
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        if request.url.scheme == "https":
            response.headers["strict-transport-security"] = HSTS_HEADER
        if request.url.path in ("/docs", "/redoc"):
            del response.headers["content-security-policy"]
        if request.url.path.startswith("/auth/"):
            response.headers["cache-control"] = "no-store"
        logger.log(
            logging.ERROR if failure else logging.INFO,
            "request failed"
            if failure
            else "request blocked"
            if blocked or retry_after is not None
            else "request completed",
            exc_info=failure,
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    def get_session():
        with database.session() as session:
            yield session

    def client_address(request: Request) -> str:
        return request.client.host if request.client is not None else "unknown"

    def enforce_rate_limit(limits: list[RateLimit]) -> None:
        retry_after = rate_limiter.try_acquire(limits)
        if retry_after is not None:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many attempts, try again later",
                headers={"Retry-After": str(retry_after)},
            )

    def current_user(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
        session: Annotated[Session, Depends(get_session)],
    ) -> UserRecord:
        if credentials is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
        user_id = tokens.subject(credentials.credentials)
        if user_id is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
        user = session.get(UserRecord, user_id)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
        enforce_rate_limit(
            [
                RateLimit(
                    key=f"global:user:{user.id}",
                    max_events=resolved.authenticated_user_max_requests,
                    window_seconds=resolved.authenticated_user_window_seconds,
                )
            ]
        )
        return user

    @application.get("/robots.txt", include_in_schema=False)
    def robots():
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    @application.get("/health")
    def health():
        if not database.is_reachable():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable")
        return {"status": "ok", "database": "ok"}

    @application.post(
        "/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED
    )
    def register(
        payload: RegisterRequest,
        request: Request,
        session: Annotated[Session, Depends(get_session)],
    ):
        enforce_rate_limit(
            [
                RateLimit(
                    key=f"register:ip:{client_address(request)}",
                    max_events=resolved.register_ip_max_attempts,
                    window_seconds=resolved.register_ip_window_seconds,
                )
            ]
        )
        try:
            email = EmailAddress(str(payload.email))
            password = PlainPassword(payload.password)
        except DomainError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
        user = UserRecord(email=str(email), password_hash=hasher.hash(password.reveal()))
        session.add(user)
        try:
            session.commit()
        except IntegrityError as error:
            session.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "email already registered") from error
        session.refresh(user)
        return UserResponse(id=user.id, email=user.email)

    @application.post("/auth/login", response_model=TokenResponse)
    def login(
        payload: LoginRequest,
        request: Request,
        session: Annotated[Session, Depends(get_session)],
    ):
        email = str(EmailAddress(str(payload.email)))
        address = client_address(request)
        account_key = f"login:account:{address}:{email}"
        enforce_rate_limit(
            [
                RateLimit(
                    key=account_key,
                    max_events=resolved.login_account_max_attempts,
                    window_seconds=resolved.login_account_window_seconds,
                ),
                RateLimit(
                    key=f"login:ip:{address}",
                    max_events=resolved.login_ip_max_attempts,
                    window_seconds=resolved.login_ip_window_seconds,
                ),
            ]
        )
        user = session.scalar(select(UserRecord).where(UserRecord.email == email))
        if user is None or not hasher.verify(payload.password, user.password_hash):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid email or password")
        rate_limiter.clear(account_key)
        return TokenResponse(access_token=tokens.issue(user.id, user.email))

    @application.get("/auth/me", response_model=UserResponse)
    def me(user: Annotated[UserRecord, Depends(current_user)]):
        return UserResponse(id=user.id, email=user.email)

    @application.get("/trade-records", response_model=list[TradeRecordResponse])
    def list_trade_records(
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[UserRecord, Depends(current_user)],
        page: Annotated[PageQuery, Query()],
    ):
        statement = (
            select(TradeRecordRow)
            .order_by(TradeRecordRow.year, TradeRecordRow.month, TradeRecordRow.id)
            .limit(page.limit)
            .offset(page.offset)
        )
        return list(session.scalars(statement))

    @application.get("/trade-records/aggregates", response_model=list[AggregateResponse])
    def aggregate_trade_records(
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[UserRecord, Depends(current_user)],
        query: Annotated[AggregateQuery, Query()],
    ):
        try:
            aggregation = TradeAggregation(
                dimension=query.group_by,
                flow=query.flow,
                year=query.year,
                month=query.month,
                ncm_code=NcmCode(query.ncm_code) if query.ncm_code is not None else None,
                country_code=(
                    CountryCode(query.country_code) if query.country_code is not None else None
                ),
                state_code=(
                    BrazilianState(query.state_code) if query.state_code is not None else None
                ),
                limit=query.limit,
                offset=query.offset,
            )
        except DomainError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
        return aggregation.run(session)

    return application
