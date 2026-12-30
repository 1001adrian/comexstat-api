from pydantic import BaseModel, EmailStr, Field

from app.aggregation import AggregationDimension
from app.domain import LARGEST_STORABLE_AMOUNT, TradeFlow

MAXIMUM_PAGE_SIZE = 200


class PageQuery(BaseModel):
    limit: int = Field(default=50, ge=1, le=MAXIMUM_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=LARGEST_STORABLE_AMOUNT)


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserResponse(BaseModel):
    id: int
    email: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TradeRecordRequest(BaseModel):
    flow: TradeFlow
    year: int
    month: int
    ncm_code: str
    country_code: str
    state_code: str
    fob_value_usd_cents: int
    net_weight_kg: int


class TradeRecordResponse(TradeRecordRequest):
    id: int


class AggregateQuery(PageQuery):
    group_by: AggregationDimension
    flow: TradeFlow | None = None
    year: int | None = None
    month: int | None = None
    ncm_code: str | None = None
    country_code: str | None = None
    state_code: str | None = None


class AggregateResponse(BaseModel):
    ncm_code: str | None
    country_code: str | None
    state_code: str | None
    year: int | None
    month: int | None
    record_count: int
    fob_value_usd_cents: int
    net_weight_kg: int
