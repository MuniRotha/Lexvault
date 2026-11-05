from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.db.models import MatterStatus, Role


def _check_password(value: str) -> str:
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(value.encode()) > 72:  # bcrypt limit
        raise ValueError("Password is too long (max 72 bytes)")
    return value


# ── Auth ──────────────────────────────────────────────────────────────────────

class RegisterFirmRequest(BaseModel):
    firm_name: str = Field(min_length=2, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return _check_password(v)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return _check_password(v)


# ── Users ─────────────────────────────────────────────────────────────────────

class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    firm_id: int
    email: EmailStr
    full_name: str
    role: Role
    is_active: bool
    created_at: datetime


class FirmOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class MeOut(BaseModel):
    user: UserOut
    firm: FirmOut


class CreateUserRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    role: Role
    temporary_password: str

    @field_validator("temporary_password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return _check_password(v)


class UpdateUserRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: Role | None = None
    is_active: bool | None = None


# ── Matters ───────────────────────────────────────────────────────────────────

class CreateMatterRequest(BaseModel):
    matter_number: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    client_name: str = Field(min_length=1, max_length=200)
    description: str = ""
    lead_partner_id: int | None = None  # partners default to themselves; admins must set it


class UpdateMatterRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    client_name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: MatterStatus | None = None
    lead_partner_id: int | None = None


class MatterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    matter_number: str
    name: str
    client_name: str
    description: str
    status: MatterStatus
    lead_partner_id: int
    created_at: datetime


class MemberOut(BaseModel):
    user_id: int
    full_name: str
    email: EmailStr
    role: Role
    is_lead: bool
    added_at: datetime


class AddMemberRequest(BaseModel):
    user_id: int


# ── Ethical walls ─────────────────────────────────────────────────────────────

class CreateWallRequest(BaseModel):
    user_id: int
    reason: str = Field(min_length=3, max_length=2000)


class WallOut(BaseModel):
    id: int
    matter_id: int
    user_id: int
    user_name: str
    reason: str
    created_by_id: int | None
    created_at: datetime


# ── Audit ─────────────────────────────────────────────────────────────────────

class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None
    action: str
    target_type: str
    target_id: int | None
    detail: dict
    created_at: datetime
