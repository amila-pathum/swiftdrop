"""Role-scoped Gemini tools for live dashboard questions."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.clients.operations import OperationsClient


class NoFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReportPeriod(NoFilters):
    start_date: date = Field(description="Inclusive first UTC date (YYYY-MM-DD)")
    end_date: date = Field(description="Inclusive last UTC date (YYYY-MM-DD)")


class AccountFilters(NoFilters):
    role: Literal["CUSTOMER", "MERCHANT", "COURIER", "DISPATCHER", "ADMIN"] | None = None
    status: Literal["ACTIVE", "PENDING_APPROVAL", "SUSPENDED", "DISABLED"] | None = None


class City(NoFilters):
    city: str = Field(min_length=1, max_length=100)


class WaitingParcelFilters(NoFilters):
    pickup_area: str | None = Field(default=None, min_length=1, max_length=100)
    dropoff_area: str | None = Field(default=None, min_length=1, max_length=100)
    page: int = Field(default=1, ge=1, le=2147483647)


class MyParcel(NoFilters):
    reference: str = Field(min_length=1, max_length=100, description="Tracking number or parcel UUID")


@dataclass(frozen=True)
class OperationsTool:
    roles: frozenset[str]
    description: str
    arguments: type[BaseModel]
    read: Callable


ADMIN = frozenset({"ADMIN"})
DISPATCH = frozenset({"ADMIN", "DISPATCHER"})
COURIER = frozenset({"COURIER"})
MERCHANT = frozenset({"MERCHANT"})

OPERATIONS = {
    "get_my_merchant_orders": OperationsTool(
        MERCHANT, "Get the signed-in business's total order count and up to five most recent "
        "orders with their tracking numbers and delivery statuses.",
        NoFilters, OperationsClient.my_merchant_orders,
    ),
    "get_my_business_status": OperationsTool(
        MERCHANT, "Check the approval status of my own merchant business.",
        NoFilters, OperationsClient.my_business_status,
    ),
    "get_my_deliveries": OperationsTool(
        COURIER, "Show my assigned deliveries for today, with remaining, delivered and failed counts.",
        NoFilters, OperationsClient.my_deliveries,
    ),
    "get_my_availability": OperationsTool(
        COURIER, "Read my current courier availability for assignments.",
        NoFilters, OperationsClient.my_availability,
    ),
    "get_my_delivery_detail": OperationsTool(
        COURIER, "Get my assigned parcel's latest recorded update, current status and next dashboard action. "
        "Ask which tracking number or parcel ID if the conversation does not identify one.",
        MyParcel, OperationsClient.my_delivery_detail,
    ),
    "get_pending_approvals": OperationsTool(
        ADMIN, "Count pending merchant and courier applications awaiting admin review.",
        NoFilters, OperationsClient.pending_approvals,
    ),
    "get_delivery_report": OperationsTool(
        DISPATCH, "Get delivered and failed counts and success rate for an inclusive UTC date range.",
        ReportPeriod, OperationsClient.delivery_report,
    ),
    "get_dispatch_workload": OperationsTool(
        DISPATCH, "Get the number of unassigned waiting parcels and active delivery counts per courier.",
        NoFilters, OperationsClient.dispatch_workload,
    ),
    "list_waiting_parcels": OperationsTool(
        DISPATCH, "List parcels waiting for courier assignment, oldest first. Use pickup or dropoff area "
        "only when requested. Return five per page; for follow-ups retain filters and use the requested page.",
        WaitingParcelFilters, OperationsClient.list_waiting_parcels,
    ),
    "get_account_count": OperationsTool(
        ADMIN, "Count registered accounts, optionally filtered by role and account status.",
        AccountFilters, OperationsClient.account_count,
    ),
    "get_delivery_zone": OperationsTool(
        ADMIN, "Find delivery zones covering a city, including their active or inactive status.",
        City, OperationsClient.delivery_zone,
    ),
}
