from pydantic import BaseModel, EmailStr, Field

from app.domain import TradeFlow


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
