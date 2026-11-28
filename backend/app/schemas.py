from typing import Optional

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str
    password: str


class DishOut(BaseModel):
    code: str
    name: str
    station: str
    cook_seconds: int
    max_wait_seconds: int
    daily_total: int
    reserved: int
    consumed: int
    available: int
    price: int
    spec_options: dict


class SessionIn(BaseModel):
    physical_table_no: str = Field(min_length=1, max_length=16)
    party_size: int = Field(default=1, ge=1, le=20)


class ConfirmLineIn(BaseModel):
    dish_code: str
    spec: dict
    qty: int = Field(ge=1, le=20)
    remark: str = Field(default="", max_length=256)


class ConfirmIn(BaseModel):
    dispatch_policy: str = Field(default="batch", pattern="^(batch|immediate)$")
    lines: list[ConfirmLineIn] = Field(min_length=1)


class ModifyLineIn(BaseModel):
    qty: Optional[int] = Field(default=None, ge=1, le=20)
    remark: Optional[str] = Field(default=None, max_length=256)


class ItemIdsIn(BaseModel):
    item_ids: list[int] = Field(min_length=1)


class ServeIn(BaseModel):
    item_ids: list[int] = Field(min_length=1)
    # 旧地址出餐单重核：item_id -> 传菜员现场确认的当前位置标签
    expected_addresses: dict[str, str] | None = None


class DisposalConfirmIn(BaseModel):
    note: str = Field(default="", max_length=256)


class AdvanceIn(BaseModel):
    seconds: int = Field(ge=1, le=7200)


# ---------------- 领位 ----------------


class SeatRequestIn(BaseModel):
    party_size: int = Field(ge=1, le=20)
    splittable: bool = False
    max_wait_seconds: int = Field(ge=0, le=7200)
    note: str = Field(default="", max_length=128)


class ProposePlanIn(BaseModel):
    kind: str = Field(pattern="^(combine|move)$")
    table_codes: list[str] | None = None  # combine：成员桌 code 列表
    from_table_code: str | None = None  # move：源桌（老客）
    to_table_code: str | None = None  # move：目的桌


class ConsentIn(BaseModel):
    agreed: bool


class CancelPlanIn(BaseModel):
    reason: str = Field(default="cancelled", max_length=64)
