"""Courier dashboard response fields used by the assistant."""

from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field


class Availability(BaseModel):
    availability: Literal["AVAILABLE", "BUSY", "OFFLINE"]


class Assignment(BaseModel):
    id: UUID
    active: bool


class Parcel(BaseModel):
    id: UUID
    trackingNumber: str | None
    status: str

    @property
    def reference(self):
        return self.trackingNumber or str(self.id)


class Delivery(BaseModel):
    assignment: Assignment
    parcel: Parcel

    @property
    def pending(self):
        return self.assignment.active and self.parcel.status not in {"DELIVERED", "FAILED", "CANCELLED"}


class DeliveryPage(BaseModel):
    page: int = Field(ge=0)
    totalPages: int = Field(ge=0)
    totalElements: int = Field(ge=0)
    content: list[Delivery]


class HistoryEntry(BaseModel):
    status: str
    recordedAt: AwareDatetime


class ParcelWithHistory(Parcel):
    history: list[HistoryEntry]


class DeliveryDetail(Delivery):
    parcel: ParcelWithHistory

    def describe(self):
        parcel = self.parcel
        lines = [f"{parcel.reference} is {parcel.status}."]
        if parcel.history:
            last = max(parcel.history, key=lambda item: item.recordedAt)
            recorded: datetime = last.recordedAt.astimezone(ZoneInfo("Asia/Colombo"))
            lines.append(f"Last recorded update: {last.status} at {recorded:%Y-%m-%d %H:%M} (Sri Lanka time).")
        else:
            lines.append("There are no recorded status updates yet.")
        if self.pending:
            actions = {
                "CREATED": "Once you collect the parcel, select Picked up.",
                "PICKED_UP": "Once the parcel is on its way, select In transit.",
                "IN_TRANSIT": "When you start the final delivery, select Out for delivery.",
                "OUT_FOR_DELIVERY": "Select Delivered with a recipient name or proof photo, or Failed with a reason.",
            }
            lines.append("In Deliveries, select Open Delivery. " + actions.get(
                parcel.status, "Check the actions available for this delivery."))
        else:
            lines.append("There is no further courier action on this assignment.")
        return "\n".join(lines)
