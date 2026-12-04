"""Read-only operational summaries from the same gateway APIs as the dashboards."""

import asyncio
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from app.clients.courier import Availability, DeliveryDetail, DeliveryPage


class OperationsUnavailable(Exception):
    pass


Count = Annotated[int, Field(strict=True, ge=0)]


class PageTotal(BaseModel):
    totalElements: Count


class WaitingParcel(BaseModel):
    parcelId: UUID
    trackingNumber: str | None
    pickupArea: str | None
    dropoffArea: str | None


class WaitingParcelPage(PageTotal):
    totalPages: Count
    content: list[WaitingParcel]


class MerchantOrder(BaseModel):
    trackingNumber: str
    status: str


class MerchantOrderPage(PageTotal):
    content: list[MerchantOrder]


class MerchantApproval(BaseModel):
    status: Literal["PENDING", "APPROVED", "REJECTED"]


class DeliveryDay(BaseModel):
    delivered: Count
    failed: Count


class DispatchReport(BaseModel):
    deliveriesPerDay: list[DeliveryDay]
    successRate: float = Field(ge=0, le=100)


class CourierLoad(BaseModel):
    courierId: int
    activeParcelCount: Count


class Zone(BaseModel):
    name: str
    localities: list[str]
    active: bool


class OperationsClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def _get(self, path, token, response_type, **params):
        try:
            response = await self.http.get(
                path, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=5,
            )
            response.raise_for_status()
            return TypeAdapter(response_type).validate_json(response.content)
        except (httpx.HTTPError, ValidationError) as exc:
            raise OperationsUnavailable from exc

    async def _my_delivery_pages(self, token, view):
        page_number = 0
        total = None
        while True:
            page = await self._get("/api/couriers/me/deliveries", token, DeliveryPage,
                                   filter=view, page=page_number, size=100)
            if page.page != page_number or (total is not None and page.totalElements != total):
                raise OperationsUnavailable
            total = page.totalElements
            yield page
            page_number += 1
            if page_number >= page.totalPages:
                return

    async def my_deliveries(self, token):
        deliveries = {}
        async for page in self._my_delivery_pages(token, "today"):
            for delivery in page.content:
                deliveries[delivery.assignment.id] = delivery
        if len(deliveries) != page.totalElements:
            return "Your assignment list changed while loading. Please ask again for today's deliveries."
        if not deliveries:
            return "You have no deliveries assigned for today."
        rows = deliveries.values()
        pending = sum(row.pending for row in rows)
        delivered = sum(row.parcel.status == "DELIVERED" for row in rows)
        failed = sum(row.parcel.status == "FAILED" for row in rows)
        lines = [f"Today: {len(rows)} assigned, {pending} still to do, {delivered} delivered, {failed} failed."]
        for row in list(rows)[:10]:
            label = row.parcel.status
            if not row.assignment.active:
                label += " (assignment inactive)"
            lines.append(f"{row.parcel.reference}: {label}")
        if len(rows) > 10:
            lines.append("Open Today to see the full list.")
        return "\n".join(lines)

    async def my_availability(self, token):
        result = await self._get("/api/couriers/me/availability", token, Availability)
        return f"Your courier availability is {result.availability}."

    async def _assigned_parcel_id(self, token, reference):
        try:
            return UUID(reference)
        except ValueError:
            pass
        for view in ("active", "history"):
            async for page in self._my_delivery_pages(token, view):
                for row in page.content:
                    if row.parcel.reference.casefold() == reference.casefold():
                        return row.parcel.id
        return None

    async def my_delivery_detail(self, token, reference):
        parcel_id = await self._assigned_parcel_id(token, reference)
        if parcel_id is None:
            return "I couldn't find that tracking number in your assigned deliveries."
        try:
            detail = await self._get(f"/api/couriers/me/deliveries/{parcel_id}", token, DeliveryDetail)
        except OperationsUnavailable as exc:
            error = exc.__cause__
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {403, 404}:
                return "That delivery is unavailable to your courier account. Check your Deliveries page."
            raise
        return detail.describe()

    async def my_merchant_orders(self, token):
        orders = await self._get("/api/parcels/merchant", token, MerchantOrderPage, page=0, size=5)
        if orders.totalElements == 0:
            return "You have no merchant orders yet."
        lines = [f"Your business has {orders.totalElements} orders. Most recent:"]
        lines.extend(f"{order.trackingNumber}: {order.status}" for order in orders.content)
        return "\n".join(lines)

    async def my_business_status(self, token):
        profile = await self._get("/api/merchants/me", token, MerchantApproval)
        return f"Your business approval status is {profile.status}."

    async def pending_approvals(self, token):
        async def pending_count(path):
            try:
                rows = await self._get(path, token, list[dict], status="PENDING")
                return str(len(rows))
            except OperationsUnavailable:
                return "unavailable"

        merchants, couriers = await asyncio.gather(
            pending_count("/api/merchants/admin"),
            pending_count("/api/couriers/admin/applications"),
        )
        return (f"Pending merchant applications: {merchants} (Merchant Approvals).\n"
                f"Pending courier applications: {couriers} (Courier Approvals).")

    async def delivery_report(self, token, start_date: date, end_date: date):
        if start_date > end_date:
            return "Please give a start date on or before the end date."
        report = await self._get("/api/dispatch/reports/summary", token, DispatchReport,
                                 **{"from": start_date.isoformat(), "to": end_date.isoformat()})
        delivered = sum(day.delivered for day in report.deliveriesPerDay)
        failed = sum(day.failed for day in report.deliveriesPerDay)
        return (f"Dispatch report for {start_date} to {end_date} (UTC): "
                f"{delivered} delivered, {failed} failed. Success rate: {report.successRate:g}%.")

    async def dispatch_workload(self, token):
        try:
            page = await self._get("/api/dispatch/parcels/unassigned", token, PageTotal, pageSize=1)
            waiting = str(page.totalElements)
        except OperationsUnavailable:
            waiting = "unavailable"
        try:
            couriers = await self._get("/api/dispatch/couriers", token, list[CourierLoad])
            workloads = [f"Courier #{c.courierId}: {c.activeParcelCount}" for c in couriers]
            workload = ", ".join(workloads) or "No courier profiles."
        except OperationsUnavailable:
            workload = "unavailable"
        return f"Waiting parcels: {waiting}.\nActive deliveries per courier: {workload}"

    async def list_waiting_parcels(self, token, pickup_area=None, dropoff_area=None, page=1):
        filters = {k: v for k, v in {"pickupArea": pickup_area, "dropoffArea": dropoff_area}.items() if v}
        result = await self._get("/api/dispatch/parcels/unassigned", token, WaitingParcelPage,
                                 page=page - 1, pageSize=5, **filters)
        if result.totalElements == 0:
            return "No parcels are waiting for assignment for this request."
        if page > result.totalPages:
            return f"The waiting list has {result.totalPages} pages. Please choose a page in that range."
        lines = [f"{result.totalElements} parcels waiting for assignment. Page {page} of {result.totalPages}:"]
        for parcel in result.content:
            lines.append(f"{parcel.trackingNumber or parcel.parcelId}: "
                         f"{parcel.pickupArea or 'Pickup area unknown'} → {parcel.dropoffArea or 'Dropoff area unknown'}")
        if page < result.totalPages:
            lines.append("Ask for the next page to see more.")
        return "\n".join(lines)

    async def account_count(self, token, role=None, status=None):
        filters = {k: v for k, v in {"role": role, "status": status}.items() if v}
        page = await self._get("/api/admin/users", token, PageTotal, size=1, **filters)
        description = " ".join(v.lower() for v in (status, role) if v) or "all"
        return f"User Management shows {page.totalElements} matching accounts ({description})."

    async def delivery_zone(self, token, city):
        zones = await self._get("/api/zones", token, list[Zone], includeInactive="true")
        matches = [f"{z.name} ({'active' if z.active else 'inactive'})" for z in zones
                   if any(city.casefold() == locality.strip().casefold() for locality in z.localities)]
        if not matches:
            return f"No delivery zone lists {city} as a covered locality."
        return f"Delivery zones covering {city}: {', '.join(matches)}."

