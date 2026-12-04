import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from google.genai import types

from app.agent.agent import answer_message
from app.clients.operations import OperationsClient


def dashboard_call(role, tool, args, routes):
    seen = []
    token = "test-user-token"

    def respond(request):
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {token}"
        path = request.url.path
        params, status, data = routes[path]
        assert dict(request.url.params) == params
        seen.append(path)
        return httpx.Response(status, json=data)

    async def run():
        model = Mock()
        model.aio.models.generate_content = AsyncMock(return_value=Mock(
            function_calls=[types.FunctionCall(name=tool, args=args)],
        ))
        async with httpx.AsyncClient(
            base_url="http://gateway", transport=httpx.MockTransport(respond),
        ) as http:
            return await answer_message(
                "Show the requested dashboard data", token, model, AsyncMock(), AsyncMock(),
                role=role, operations_client=OperationsClient(http),
            )

    result = asyncio.run(run())
    assert sorted(seen) == sorted(routes)
    return result


@pytest.mark.parametrize("role,tool", [
    ("CUSTOMER", "get_delivery_report"),
    ("DISPATCHER", "get_pending_approvals"),
    ("COURIER", "get_delivery_zone"),
    ("MERCHANT", "get_account_count"),
    ("ADMIN", "get_my_business_status"),
    ("CUSTOMER", "get_my_merchant_orders"),
    ("COURIER", "list_waiting_parcels"),
])
def test_unauthorized_selection_never_calls_gateway(role, tool):
    assert "cannot perform" in dashboard_call(role, tool, {}, {})


@pytest.mark.parametrize("role", ["DISPATCHER", "ADMIN"])
def test_waiting_parcel_list_filters_and_pages(role):
    reply = dashboard_call(role, "list_waiting_parcels", {
        "pickup_area": "Kandy", "dropoff_area": "Colombo", "page": 2,
    }, {"/api/dispatch/parcels/unassigned": (
        {"page": "1", "pageSize": "5", "pickupArea": "Kandy", "dropoffArea": "Colombo"}, 200,
        {"totalElements": 6, "totalPages": 2, "content": [{
            "parcelId": "00000000-0000-0000-0000-000000000001", "trackingNumber": "SD-001",
            "pickupArea": "Kandy", "dropoffArea": "Colombo", "deliveryAddress": "PRIVATE",
        }]},
    )})
    assert "Page 2 of 2" in reply and "SD-001: Kandy → Colombo" in reply
    assert "PRIVATE" not in reply


@pytest.mark.parametrize("code,expected", [(200, "No parcels"), (503, "could not provide")])
def test_waiting_parcel_empty_list_and_error(code, expected):
    reply = dashboard_call("DISPATCHER", "list_waiting_parcels", {}, {
        "/api/dispatch/parcels/unassigned": ({"page": "0", "pageSize": "5"}, code,
                                            {"totalElements": 0, "totalPages": 0, "content": []}),
    })
    assert expected in reply


def test_recent_merchant_orders_use_full_total_and_exclude_customer_details():
    reply = dashboard_call("MERCHANT", "get_my_merchant_orders", {}, {
        "/api/parcels/merchant": ({"page": "0", "size": "5"}, 200, {
            "totalElements": 83,
            "content": [{"trackingNumber": "SD-123", "status": "IN_TRANSIT", "receiverName": "PRIVATE"}],
        }),
    })
    assert "83 orders" in reply and "SD-123: IN_TRANSIT" in reply
    assert "PRIVATE" not in reply


@pytest.mark.parametrize("code,expected", [(200, "no merchant orders"), (503, "could not provide")])
def test_empty_merchant_orders_and_service_failure(code, expected):
    reply = dashboard_call("MERCHANT", "get_my_merchant_orders", {}, {
        "/api/parcels/merchant": ({"page": "0", "size": "5"}, code, {"content": [], "totalElements": 0}),
    })
    assert expected in reply


@pytest.mark.parametrize("status", ["PENDING", "APPROVED", "REJECTED"])
def test_merchant_can_read_own_business_status(status):
    reply = dashboard_call("MERCHANT", "get_my_business_status", {}, {
        "/api/merchants/me": ({}, 200, {"status": status, "registrationNumber": "PRIVATE"}),
    })
    assert reply == f"Your business approval status is {status}."


def test_approvals_keep_partial_result_private():
    reply = dashboard_call("ADMIN", "get_pending_approvals", {}, {
        "/api/merchants/admin": ({"status": "PENDING"}, 200, [{"email": "PRIVATE"}]),
        "/api/couriers/admin/applications": ({"status": "PENDING"}, 503, {}),
    })
    assert "merchant applications: 1" in reply
    assert "courier applications: unavailable" in reply
    assert "PRIVATE" not in reply


def test_workload_uses_total_and_excludes_courier_contact_details():
    reply = dashboard_call("DISPATCHER", "get_dispatch_workload", {}, {
        "/api/dispatch/parcels/unassigned": ({"pageSize": "1"}, 200, {"totalElements": 42}),
        "/api/dispatch/couriers": ({}, 200, [
            {"courierId": 7, "activeParcelCount": 4, "phone": "PRIVATE"},
        ]),
    })
    assert "Waiting parcels: 42" in reply and "Courier #7: 4" in reply
    assert "PRIVATE" not in reply


def test_report_for_requested_period():
    period = {"start_date": "2026-11-21", "end_date": "2026-11-27"}
    reply = dashboard_call("ADMIN", "get_delivery_report", period, {
        "/api/dispatch/reports/summary": ({"from": "2026-11-21", "to": "2026-11-27"}, 200, {
            "deliveriesPerDay": [{"delivered": 3, "failed": 1}, {"delivered": 1, "failed": 0}],
            "successRate": 80,
        }),
    })
    assert "4 delivered, 1 failed" in reply and "80%" in reply


def test_filtered_account_count_uses_paged_total():
    reply = dashboard_call("ADMIN", "get_account_count", {"role": "COURIER", "status": "SUSPENDED"}, {
        "/api/admin/users": ({"role": "COURIER", "status": "SUSPENDED", "size": "1"}, 200,
                             {"totalElements": 18, "content": [{"name": "PRIVATE"}]}),
    })
    assert "18 matching accounts (suspended courier)" in reply and "PRIVATE" not in reply


def test_zone_lookup_includes_inactive_locality_matches():
    reply = dashboard_call("ADMIN", "get_delivery_zone", {"city": " kandy "}, {
        "/api/zones": ({"includeInactive": "true"}, 200, [
            {"name": "Hill Country", "active": False, "localities": ["Kandy"]},
            {"name": "Western", "active": True, "localities": ["Colombo"]},
        ]),
    })
    assert "Hill Country (inactive)" in reply and "Western" not in reply


def test_invalid_account_filters_do_not_broaden_query():
    reply = dashboard_call("ADMIN", "get_account_count", {"status": "BANANA"}, {})
    assert "check the filters" in reply


def test_admin_cannot_access_courier_self_lookup():
    assert "cannot perform" in dashboard_call("ADMIN", "get_my_deliveries", {}, {})


@pytest.mark.parametrize("state", ["AVAILABLE", "BUSY", "OFFLINE"])
def test_my_availability_only_returns_availability(state):
    reply = dashboard_call("COURIER", "get_my_availability", {}, {
        "/api/couriers/me/availability": ({}, 200, {"availability": state, "name": "PRIVATE"}),
    })
    assert reply == f"Your courier availability is {state}."


def courier_row(index, status="CREATED", active=True):
    parcel_id = f"00000000-0000-0000-0000-{index:012d}"
    return {
        "assignment": {"id": parcel_id, "active": active},
        "parcel": {"id": parcel_id, "trackingNumber": f"SD-{index}", "status": status,
                   "receiverPhone": "PRIVATE", "history": []},
    }


def test_today_counts_all_pages_and_uses_dashboard_active_rules():
    rows = [courier_row(i) for i in range(1, 100)]
    rows.extend([courier_row(100, active=False), courier_row(101, "DELIVERED"), courier_row(102, "FAILED")])
    requested = []

    def respond(request):
        assert request.url.path == "/api/couriers/me/deliveries"
        assert request.headers["Authorization"] == "Bearer courier-jwt"
        page = int(request.url.params["page"])
        assert dict(request.url.params) == {"page": str(page), "filter": "today", "size": "100"}
        requested.append(page)
        return httpx.Response(200, json={"page": page, "totalPages": 2, "totalElements": 102,
                                         "content": rows[100 * page:100 * (page + 1)]})

    async def run():
        async with httpx.AsyncClient(base_url="http://gateway", transport=httpx.MockTransport(respond)) as http:
            return await OperationsClient(http).my_deliveries("courier-jwt")
    reply = asyncio.run(run())
    assert requested == [0, 1]
    assert "102 assigned, 99 still to do, 1 delivered, 1 failed" in reply
    assert "SD-1: CREATED" in reply and "PRIVATE" not in reply


@pytest.mark.parametrize("status,expected", [(200, "no deliveries assigned"), (503, "could not provide")])
def test_empty_today_is_distinct_from_failure(status, expected):
    reply = dashboard_call("COURIER", "get_my_deliveries", {}, {
        "/api/couriers/me/deliveries": ({"page": "0", "filter": "today", "size": "100"}, status,
                                       {"page": 0, "totalPages": 0, "totalElements": 0, "content": []}),
    })
    assert expected in reply


def test_next_step_resolves_own_tracking_number_and_uses_latest_recorded_update():
    row = courier_row(1, "PICKED_UP")
    row["parcel"]["history"] = [
        {"status": "PICKED_UP", "recordedAt": "2026-11-28T08:04:00Z"},
        {"status": "CREATED", "recordedAt": "2026-11-27T01:00:00Z"},
    ]
    parcel_id = row["parcel"]["id"]
    reply = dashboard_call("COURIER", "get_my_delivery_detail", {"reference": "sd-1"}, {
        "/api/couriers/me/deliveries": ({"page": "0", "filter": "active", "size": "100"}, 200,
                                       {"page": 0, "totalPages": 1, "totalElements": 1, "content": [row]}),
        f"/api/couriers/me/deliveries/{parcel_id}": ({}, 200, row),
    })
    assert "PICKED_UP at 2026-11-28 13:34" in reply and "select In transit" in reply
    assert "PRIVATE" not in reply


def test_inactive_assignment_has_no_next_step_and_foreign_uuid_is_denied():
    row = courier_row(1, active=False)
    args = {"reference": row["parcel"]["id"]}
    path = f"/api/couriers/me/deliveries/{args['reference']}"
    reply = dashboard_call("COURIER", "get_my_delivery_detail", args, {path: ({}, 200, row)})
    assert "no further courier action" in reply
    assert "no recorded status updates" in reply
    denied = dashboard_call("COURIER", "get_my_delivery_detail", args, {path: ({}, 403, {})})
    assert "unavailable to your courier account" in denied
