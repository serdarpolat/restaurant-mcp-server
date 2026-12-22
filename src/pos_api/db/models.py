"""Data model for the mock restaurant POS.

Design notes:
- Money is stored as Decimal (2 decimal places) to avoid float rounding errors.
- Order items keep a snapshot of `unit_price` so price changes never rewrite history.
- Stock is tracked both as a current level (`Ingredient.stock_qty`) and as an
  append-only ledger (`StockMovement`) so "why did X run low?" is answerable.
- `AuditLog` records every write performed through the MCP server (AI actions).
- `User` is a demo-only customer record (registered or guest); `Order.user_id` is
  optional because orders placed live through the MCP tools have no sign-in step.
- Everything a restaurant's back office asks about has a home: where an order came from
  (`Order.source`), who sat at the table (`guest_count`), what it cost to make
  (`OrderItem.unit_cost`, a snapshot like the price), when the kitchen finished and the
  food reached the guest (`OrderItem.ready_at` / `served_at`), delivery, tips, VAT,
  marketplace commission, reservations, shifts (labor cost), suppliers, expenses, reviews
  and refunds.
- `Order.total` is what the food sold for after discounts, VAT included. Tips and delivery
  fees are kept beside it, never inside it, so sales figures stay comparable.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from sqlmodel import Field, Relationship, SQLModel


def money(default: Decimal | None = None, **kwargs) -> Decimal:
    return Field(default=default, max_digits=10, decimal_places=2, **kwargs)


# ---------- Enums ----------


class StaffRole(str, Enum):
    waiter = "waiter"
    cashier = "cashier"
    manager = "manager"
    chef = "chef"
    courier = "courier"


class TableStatus(str, Enum):
    free = "free"
    occupied = "occupied"
    reserved = "reserved"


class OrderChannel(str, Enum):
    dineIn = "dineIn"
    pickup = "pickup"
    delivery = "delivery"


class OrderSource(str, Enum):
    """Where an order came from. The channel says how the guest gets the food; the source
    says who took the order (and who takes a commission)."""

    in_store = "in_store"  # a waiter or the counter
    phone = "phone"
    website = "website"
    mobile_app = "mobile_app"
    yemeksepeti = "yemeksepeti"  # delivery marketplaces: they charge a commission
    getir = "getir"
    trendyol = "trendyol"


class OrderStatus(str, Enum):
    open = "open"
    paid = "paid"
    cancelled = "cancelled"


class OrderItemStatus(str, Enum):
    active = "active"
    void = "void"


class PaymentMethod(str, Enum):
    cash = "cash"
    credit_card = "credit_card"
    meal_voucher = "meal_voucher"
    apple_pay = "apple_pay"
    google_pay = "google_pay"


class UserType(str, Enum):
    registered = "registered"
    guest = "guest"


class ReservationStatus(str, Enum):
    booked = "booked"  # upcoming
    seated = "seated"  # the party is at the table now
    completed = "completed"
    cancelled = "cancelled"
    no_show = "no_show"


class ExpenseCategory(str, Enum):
    rent = "rent"
    utilities = "utilities"
    marketing = "marketing"
    maintenance = "maintenance"
    supplies = "supplies"  # packaging, cleaning
    other = "other"


class StockReason(str, Enum):
    sale = "sale"
    purchase = "purchase"
    waste = "waste"
    adjustment = "adjustment"
    returned = "returned"  # ingredients of a voided/cancelled line that was never prepared


# ---------- Staff ----------


class Staff(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    role: StaffRole
    is_active: bool = True
    hourly_wage: Decimal = money(Decimal(0))


class Shift(SQLModel, table=True):
    """One worked shift. The wage is a snapshot, so a raise never rewrites past labor cost."""

    id: int | None = Field(default=None, primary_key=True)
    staff_id: int = Field(foreign_key="staff.id", index=True)
    clock_in: datetime = Field(index=True)
    clock_out: datetime | None = None  # None = still on shift
    hourly_wage: Decimal = money(Decimal(0))


# ---------- Customers ----------


class User(SQLModel, table=True):
    """A demo-only customer record. A guest row is created per guest order (no
    persistent guest identity), like a real guest checkout."""

    __tablename__ = "users"  # "user" is reserved in some SQL dialects

    id: int | None = Field(default=None, primary_key=True)
    type: UserType
    name: str
    email: str | None = None
    created_at: datetime
    district: str | None = None  # where they live (delivery customers)
    marketing_opt_in: bool = False


# ---------- Menu ----------


class Category(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    sort_order: int = 0

    items: list["MenuItem"] = Relationship(back_populates="category")


class MenuItemModifierGroupLink(SQLModel, table=True):
    menu_item_id: int = Field(foreign_key="menuitem.id", primary_key=True)
    modifier_group_id: int = Field(foreign_key="modifiergroup.id", primary_key=True)


class MenuItem(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    category_id: int = Field(foreign_key="category.id", index=True)
    name: str = Field(index=True)
    description: str = ""
    price: Decimal = money()
    is_active: bool = True
    station: str = ""  # kitchen station that prepares it: grill, oven, hot, cold, dessert, bar
    prep_minutes: int = 0  # target preparation time
    is_vegetarian: bool = False
    allergens: str = ""  # comma-separated: gluten, dairy, egg, nuts

    category: Category = Relationship(back_populates="items")
    modifier_groups: list["ModifierGroup"] = Relationship(
        back_populates="menu_items", link_model=MenuItemModifierGroupLink
    )
    recipe: list["RecipeItem"] = Relationship(back_populates="menu_item")


class ModifierGroup(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    min_select: int = 0
    max_select: int = 1

    modifiers: list["Modifier"] = Relationship(back_populates="group")
    menu_items: list[MenuItem] = Relationship(
        back_populates="modifier_groups", link_model=MenuItemModifierGroupLink
    )


class Modifier(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    group_id: int = Field(foreign_key="modifiergroup.id", index=True)
    name: str
    price_delta: Decimal = money(Decimal(0))

    group: ModifierGroup = Relationship(back_populates="modifiers")


# ---------- Inventory ----------


class Supplier(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    category: str = ""  # what they supply: meat, produce, bakery, dairy, beverages, dry goods
    lead_time_days: int = 1


class Ingredient(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    unit: str  # kg, lt, piece
    stock_qty: Decimal = Field(default=Decimal(0), max_digits=12, decimal_places=3)
    reorder_level: Decimal = Field(default=Decimal(0), max_digits=12, decimal_places=3)
    unit_cost: Decimal = money(Decimal(0))
    supplier_id: int | None = Field(default=None, foreign_key="supplier.id", index=True)


class RecipeItem(SQLModel, table=True):
    """How much of an ingredient one portion of a menu item consumes."""

    menu_item_id: int = Field(foreign_key="menuitem.id", primary_key=True)
    ingredient_id: int = Field(foreign_key="ingredient.id", primary_key=True)
    quantity: Decimal = Field(max_digits=10, decimal_places=3)

    menu_item: MenuItem = Relationship(back_populates="recipe")
    ingredient: Ingredient = Relationship()


class StockMovement(SQLModel, table=True):
    """Append-only stock ledger. Positive = stock in, negative = stock out."""

    id: int | None = Field(default=None, primary_key=True)
    ingredient_id: int = Field(foreign_key="ingredient.id", index=True)
    change: Decimal = Field(max_digits=12, decimal_places=3)
    reason: StockReason
    note: str = ""
    created_at: datetime = Field(index=True)
    # Cost per unit when it happened (the price paid for a purchase): values waste and
    # purchases without rewriting them when today's cost changes.
    unit_cost: Decimal = money(Decimal(0))


# ---------- Floor ----------


class DiningTable(SQLModel, table=True):
    __tablename__ = "dining_table"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    area: str
    capacity: int
    status: TableStatus = TableStatus.free


# ---------- Orders ----------


class Order(SQLModel, table=True):
    __tablename__ = "orders"  # "order" is a reserved SQL keyword

    id: int | None = Field(default=None, primary_key=True)
    table_id: int | None = Field(default=None, foreign_key="dining_table.id", index=True)
    staff_id: int | None = Field(default=None, foreign_key="staff.id", index=True)
    user_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    channel: OrderChannel
    status: OrderStatus = OrderStatus.open
    opened_at: datetime = Field(index=True)
    closed_at: datetime | None = None
    subtotal: Decimal = money(Decimal(0))
    discount: Decimal = money(Decimal(0))
    discount_reason: str | None = None
    total: Decimal = money(Decimal(0))  # subtotal - discount; VAT included, tip and fee not
    source: OrderSource = OrderSource.in_store
    guest_count: int | None = None  # covers at the table (dine-in)
    tip: Decimal = money(Decimal(0))
    tax: Decimal = money(Decimal(0))  # VAT contained in total
    delivery_fee: Decimal = money(Decimal(0))  # charged to the guest on top of total
    commission: Decimal = money(Decimal(0))  # kept by the marketplace the order came from
    delivery_zone: str | None = None
    courier_id: int | None = Field(default=None, foreign_key="staff.id")
    delivered_at: datetime | None = None

    items: list["OrderItem"] = Relationship(back_populates="order")
    payments: list["Payment"] = Relationship(back_populates="order")


class OrderItem(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders.id", index=True)
    menu_item_id: int = Field(foreign_key="menuitem.id", index=True)
    quantity: int = 1
    unit_price: Decimal = money()  # snapshot incl. modifiers
    modifiers: str = ""  # human-readable, e.g. "Not Spicy, 1.5 Portion"
    note: str = ""
    status: OrderItemStatus = OrderItemStatus.active
    void_reason: str | None = None
    unit_cost: Decimal = money(Decimal(0))  # ingredient cost of one unit, snapshot
    ordered_at: datetime | None = None  # sent to the kitchen
    ready_at: datetime | None = None  # the kitchen finished it
    served_at: datetime | None = None  # reached the guest (table, counter or door)

    order: Order = Relationship(back_populates="items")


class Payment(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders.id", index=True)
    method: PaymentMethod
    amount: Decimal = money()
    paid_at: datetime

    order: Order = Relationship(back_populates="payments")


class Refund(SQLModel, table=True):
    """Money given back after an order was paid (a complaint, a missing item)."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders.id", index=True)
    amount: Decimal = money()
    reason: str = ""
    created_at: datetime = Field(index=True)


class Review(SQLModel, table=True):
    """A guest's rating of one order (1-5), from the app, a marketplace or a table card."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders.id", index=True)
    rating: int
    comment: str = ""
    created_at: datetime = Field(index=True)


# ---------- Reservations ----------


class Reservation(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    table_id: int = Field(foreign_key="dining_table.id", index=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    guest_name: str
    party_size: int
    reserved_for: datetime = Field(index=True)
    status: ReservationStatus = ReservationStatus.booked
    source: str = "phone"  # phone, online, walk_in
    created_at: datetime
    order_id: int | None = Field(default=None, foreign_key="orders.id")  # once seated
    note: str = ""


# ---------- Costs ----------


class Expense(SQLModel, table=True):
    """Running costs that are not ingredients or wages: rent, utilities, marketing..."""

    id: int | None = Field(default=None, primary_key=True)
    day: date = Field(index=True)
    category: ExpenseCategory
    amount: Decimal = money()
    note: str = ""


# ---------- Audit ----------


class AuditLog(SQLModel, table=True):
    """Every write performed through the MCP server is recorded here."""

    id: int | None = Field(default=None, primary_key=True)
    actor: str  # e.g. "mcp:claude-desktop"
    action: str  # e.g. "create_order"
    payload: str  # JSON
    created_at: datetime = Field(index=True)


# ---------- About the data itself ----------


class DataInfo(SQLModel, table=True):
    """One row about this database. Kept in it, because every way to start the project
    (web chat, MCP server, API) may refresh the demo data and must respect the choice."""

    __tablename__ = "data_info"

    id: int | None = Field(default=None, primary_key=True)
    days: int | None = None  # days of history the demo data was made with
    created_at: datetime | None = None
    auto_refresh: bool = True  # make new demo data on start when the newest order is old


class ImportInfo(SQLModel, table=True):
    """One row if this is the restaurant's own data. Such data is never refreshed."""

    __tablename__ = "import_info"

    id: int | None = Field(default=None, primary_key=True)
    not_recorded: str = ""  # names of services/recorded.py GAPS, comma-separated
