"""API request/response schemas."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Base64Bytes, BaseModel, ConfigDict, Field, PlainSerializer

from pos_api.db.models import (
    OrderChannel,
    OrderItemStatus,
    OrderSource,
    OrderStatus,
    PaymentMethod,
    ReservationStatus,
    StaffRole,
    StockReason,
    TableStatus,
    UserType,
)

# Decimals are exact internally but serialized as JSON numbers.
Money = Annotated[Decimal, PlainSerializer(lambda v: float(v), return_type=float, when_used="json")]
Qty = Money


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Staff ----------


class StaffRead(Schema):
    id: int
    name: str
    role: StaffRole
    is_active: bool
    hourly_wage: Money = Decimal(0)


# ---------- Customers ----------


class UserRead(Schema):
    id: int
    type: UserType
    name: str
    email: str | None
    created_at: datetime
    district: str | None = None
    marketing_opt_in: bool = False


# ---------- Menu ----------


class CategoryRead(Schema):
    id: int
    name: str
    item_count: int = 0


class ModifierRead(Schema):
    id: int
    name: str
    price_delta: Money


class ModifierGroupRead(Schema):
    id: int
    name: str
    min_select: int
    max_select: int
    modifiers: list[ModifierRead]


class MenuItemRead(Schema):
    id: int
    name: str
    description: str
    price: Money
    category: str
    is_active: bool
    has_options: bool = False
    station: str = ""
    prep_minutes: int = 0
    is_vegetarian: bool = False
    allergens: str = ""


class RecipeLine(BaseModel):
    ingredient: str
    quantity: Qty
    unit: str
    cost: Money


class MenuItemDetail(MenuItemRead):
    modifier_groups: list[ModifierGroupRead]
    cost: Money = Decimal(0)  # ingredient cost of one portion
    recipe: list[RecipeLine] = []


# ---------- Tables ----------


class TableRead(Schema):
    id: int
    name: str
    area: str
    capacity: int
    status: TableStatus
    open_order_id: int | None = None


class TableStatusUpdate(BaseModel):
    status: TableStatus


# ---------- Orders ----------


class OrderItemRead(Schema):
    id: int
    menu_item_id: int
    name: str
    quantity: int
    unit_price: Money
    line_total: Money
    modifiers: str
    note: str
    status: OrderItemStatus
    void_reason: str | None
    # preparing -> ready (the kitchen finished) -> served (reached the guest); or void
    kitchen_status: str = "preparing"
    ordered_at: datetime | None = None
    ready_at: datetime | None = None
    served_at: datetime | None = None


class PaymentRead(Schema):
    method: PaymentMethod
    amount: Money
    paid_at: datetime


class OrderSummary(Schema):
    id: int
    channel: OrderChannel
    status: OrderStatus
    table: str | None
    staff: str | None
    customer: str | None = None
    opened_at: datetime
    closed_at: datetime | None
    subtotal: Money
    discount: Money
    total: Money
    source: OrderSource = OrderSource.in_store
    guest_count: int | None = None
    tip: Money = Decimal(0)
    delivery_fee: Money = Decimal(0)


class OrderRead(OrderSummary):
    discount_reason: str | None
    tax: Money = Decimal(0)
    commission: Money = Decimal(0)
    delivery_zone: str | None = None
    courier: str | None = None
    delivered_at: datetime | None = None
    # Dine-in at a glance: has everything that was ordered reached the table?
    all_served: bool = False
    items: list[OrderItemRead]
    payments: list[PaymentRead]


class OrderItemCreate(BaseModel):
    menu_item_id: int
    quantity: int = Field(default=1, ge=1, le=50)
    modifier_ids: list[int] = Field(default_factory=list)
    note: str = Field(default="", max_length=200)


class OrderCreate(BaseModel):
    channel: OrderChannel = OrderChannel.dineIn
    table_id: int | None = None
    staff_id: int | None = None
    user_id: int | None = None
    source: OrderSource = OrderSource.in_store
    guest_count: int | None = Field(default=None, ge=1, le=40)
    items: list[OrderItemCreate] = Field(min_length=1, max_length=50)


class OrderItemsAdd(BaseModel):
    items: list[OrderItemCreate] = Field(min_length=1, max_length=50)


class ReasonRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=200)
    return_to_stock: bool = Field(
        default=False,
        description="Put the ingredients back in stock (only if the food was never prepared).",
    )


class PayRequest(BaseModel):
    method: PaymentMethod
    discount_rate: Decimal = Field(default=Decimal(0), ge=0, le=Decimal("0.5"))
    discount_reason: str | None = Field(default=None, max_length=100)
    tip: Decimal = Field(default=Decimal(0), ge=0, le=100000)


class ProgressRequest(BaseModel):
    stage: Literal["ready", "served"]
    item_ids: list[int] | None = Field(
        default=None, description="Order line ids. Omit for every active line of the order."
    )


# ---------- Inventory ----------


class IngredientRead(Schema):
    id: int
    name: str
    unit: str
    stock_qty: Qty
    reorder_level: Qty
    unit_cost: Money
    below_reorder: bool
    avg_daily_usage: Qty  # last 7 days
    days_of_cover: float | None  # stock / avg daily usage
    supplier: str | None = None


class StockMovementRead(Schema):
    id: int
    change: Qty
    reason: StockReason
    note: str
    created_at: datetime
    unit_cost: Money = Decimal(0)


class PurchaseCreate(BaseModel):
    ingredient_id: int
    quantity: Decimal = Field(gt=0, le=10000)
    note: str = Field(default="Manual purchase", max_length=200)
    unit_cost: Decimal | None = Field(
        default=None, gt=0, description="Price paid per unit. Default: the ingredient's cost."
    )


# ---------- Reservations ----------


class ReservationRead(Schema):
    id: int
    table: str
    guest_name: str
    party_size: int
    reserved_for: datetime
    status: ReservationStatus
    source: str
    created_at: datetime
    order_id: int | None
    note: str


# ---------- Reports ----------


class SalesRow(BaseModel):
    key: str
    orders: int
    revenue: Money
    avg_ticket: Money


class SalesReport(BaseModel):
    date_from: date
    date_to: date
    group_by: str
    total_orders: int
    total_revenue: Money
    avg_ticket: Money
    rows: list[SalesRow]


class TopItemRow(BaseModel):
    menu_item_id: int
    name: str
    category: str
    quantity: int
    revenue: Money


class StaffPerformanceRow(BaseModel):
    staff_id: int
    name: str
    role: StaffRole
    orders: int
    revenue: Money
    avg_ticket: Money


class VoidRow(BaseModel):
    name: str
    reason: str
    quantity: int
    value: Money


class DailySummary(BaseModel):
    date: date
    orders_paid: int
    orders_open: int
    orders_cancelled: int | None
    gross_sales: Money
    discounts: Money | None
    net_sales: Money
    avg_ticket: Money
    by_channel: dict[str, Money]
    by_payment_method: dict[str, Money] | None
    voided_items: int | None
    voided_value: Money | None
    not_recorded: dict[str, str] | None = None  # imported data without these; null above


# ---------- Audit ----------


class AuditLogRead(Schema):
    id: int
    actor: str
    action: str
    payload: str
    created_at: datetime


# ---------- Data ----------


class TableCount(BaseModel):
    name: str
    rows: int


class DataStatus(BaseModel):
    tables: list[TableCount]
    first_order: datetime | None
    last_order: datetime | None
    changes: int  # writes made through the API since the data was made
    days: int | None  # None: made before this was recorded
    created_at: datetime | None
    own_data: bool  # imported by the restaurant, not demo data
    not_recorded: dict[str, str]  # what imported data lacks
    auto_refresh: bool
    auto_refresh_locked: bool  # turned off by POS_DEMO_REFRESH=0


ImportKind = Literal["menu", "orders", "order_lines"]


class ImportFile(BaseModel):
    name: str = Field(max_length=200)
    content: Base64Bytes  # as it is: the text encoding is found out here


class ImportSource(BaseModel):
    """How to read one of the files. Without `columns` it must use our column names."""

    file: int = Field(ge=0)  # its place in `files`
    columns: dict[str, str] = {}  # our column -> the file's column
    every: dict[str, str] = {}  # our column -> the value of all rows, e.g. channel: pickup
    sheet: str | None = None  # needed when a workbook has several
    # opened_at or closed_at -> the file's column with the time, when `columns` has only the day.
    # closed_at may name the same column as opened_at: it closed on the day it was opened.
    times: dict[str, str] = {}
    next_day: bool = False  # and if that is before it was opened, on the day after


class ImportRequest(BaseModel):
    files: list[ImportFile]
    menu: list[ImportSource]
    orders: list[ImportSource]
    order_lines: list[ImportSource]
    # Our column -> the files' word -> our value, for all files.
    words: dict[str, dict[str, str]] = {}


class LookRequest(BaseModel):
    kind: ImportKind
    content: Base64Bytes
    sheet: str | None = None


class FileField(BaseModel):
    """One of our columns."""

    name: str
    required: bool
    choices: list[str] | None  # the only values it takes


class FileWord(BaseModel):
    key: str  # the same for "To Go" and "TO-GO"
    text: str
    count: int
    # Our columns that do not know the word -> what it probably means there.
    unknown: dict[str, str | None]


class FileColumn(BaseModel):
    name: str
    examples: list[str]
    words: list[FileWord] | None  # None: too many different ones
    # Only days, only days written with 00:00, only times; None for anything else.
    holds: Literal["date", "midnight", "time"] | None = None


class FileSheet(BaseModel):
    name: str
    rows: int
    # What it probably holds; "none" for a sheet beside others that use our names.
    kind: ImportKind | Literal["none"] | None


class FileLook(BaseModel):
    error: str | None
    # Several sheets: each has to be looked at on its own, and nothing else is filled in.
    sheets: list[FileSheet] = []
    rows: int
    fields: list[FileField]
    columns: list[FileColumn]
    matches: dict[str, str]  # our column -> the file's, as proposed
    times: dict[str, str] = {}  # like ImportSource.times, as proposed
    our_names: bool  # it can be read without a match: the required columns have our names


class ImportProblem(BaseModel):
    kind: ImportKind
    file: str | None
    row: int | None  # line in the file, the header is 1; in JSON, the place in the list
    column: str | None  # our name
    their_column: str | None  # the file's name, if it is another one
    message: str


class ImportReport(BaseModel):
    ok: bool
    problems: list[ImportProblem]  # the first ones; problem_count has them all
    problem_count: int
    warnings: list[str]
    ignored_columns: dict[str, list[str]]
    menu_items: int
    orders: int
    order_lines: int
    first_order: datetime | None
    last_order: datetime | None
    revenue: Money | None
    not_recorded: list[str]
