"""Administrative contracts for a future stationery seller panel."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, computed_field, field_validator

from .schemas import ORMModel
from .services.stationery_access import normalize_e164
from .security import stationery_quote_path


class StationeryClientAdminCreate(BaseModel):
    client_id: uuid.UUID
    user_id: uuid.UUID


class StationeryClientAdminOut(ORMModel):
    client_id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime


class StationeryAssignedClientOut(ORMModel):
    id: uuid.UUID
    name: str


class StationerySellerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    whatsapp_number: str = Field(min_length=8, max_length=40)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return value.strip()

    @field_validator("whatsapp_number")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        return normalize_e164(value)


class StationerySellerUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    whatsapp_number: str = Field(min_length=8, max_length=40)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return value.strip()

    @field_validator("whatsapp_number")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        return normalize_e164(value)


class StationerySellerStatusUpdate(BaseModel):
    is_active: bool


class StationerySellerOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    name: str
    whatsapp_number_normalized: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    created_by_user_id: uuid.UUID
    updated_by_user_id: uuid.UUID

    @computed_field
    @property
    def quote_path(self) -> str:
        return stationery_quote_path(str(self.id), str(self.client_id))
