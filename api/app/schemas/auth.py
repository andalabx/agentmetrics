from typing import Annotated

from pydantic import BaseModel, StringConstraints

_Name = Annotated[str, StringConstraints(min_length=1, max_length=255, strip_whitespace=True)]


class OrgResponse(BaseModel):
    id: str
    email: str
    company_name: str
    plan: str
    # What the key making this request may do: "admin", "read" or "ingest".
    scope: str = "admin"


class UpdateOrgRequest(BaseModel):
    company_name: _Name | None = None


class RotateKeyResponse(BaseModel):
    # raw key — shown once, store immediately
    api_key: str


class KeyCreate(BaseModel):
    name: _Name
    # read | ingest | admin
    scope: str


class KeyResponse(BaseModel):
    id: str
    name: str
    scope: str
    prefix: str
    created_at: str | None = None
    last_used_at: str | None = None


class KeyCreated(KeyResponse):
    # raw key: shown once, store it now
    api_key: str
