import asyncio
import base64
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from google import genai
from google.genai import types

from app.agent.agent import answer_message
from app.agent.operations import OPERATIONS
from app.agent.tools import TOOLS


@pytest.mark.parametrize("role", ["ADMIN", "DISPATCHER", "CUSTOMER", "MERCHANT", "COURIER"])
def test_role_introduction_is_grounded_in_permitted_lookups(role):
    gemini = Mock()
    gemini.aio.models.generate_content = AsyncMock(return_value=Mock(function_calls=[], text="Overview"))
    asyncio.run(answer_message(
        "for that role, what i can know about you?", "jwt", gemini, AsyncMock(), AsyncMock(), role=role,
    ))
    gemini.aio.models.generate_content.assert_awaited_once()
    prompt = gemini.aio.models.generate_content.await_args.kwargs["config"].system_instruction
    assert f"Website guide for {role}" in prompt
    for tool in OPERATIONS.values():
        assert (tool.description in prompt) == (role in tool.roles)


@pytest.mark.parametrize(("role", "menu"), [
    ("CUSTOMER", "Confirm Delivery"),
    ("MERCHANT", "Generate New API Key"),
    ("COURIER", "Open Delivery"),
    ("DISPATCHER", "Waiting parcels"),
    ("ADMIN", "Merchant Approvals"),
])
def test_site_help_supplies_the_signed_in_roles_guide(role, menu):
    gemini = Mock()
    gemini.aio.models.generate_content = AsyncMock(return_value=Mock(
        function_calls=[], text=f"Select {menu}.",
    ))
    parcel, pricing = AsyncMock(), AsyncMock()
    reply = asyncio.run(answer_message(
        "Can I know how to make a new delivery in this site?", "jwt", gemini,
        parcel, pricing, role=role,
    ))
    gemini.aio.models.generate_content.assert_awaited_once()
    prompt = gemini.aio.models.generate_content.await_args.kwargs["config"].system_instruction
    assert menu in prompt
    assert ("Confirm Delivery" in prompt) == (role == "CUSTOMER")
    assert ("Merchant Approvals" in prompt) == (role == "ADMIN")
    assert reply == f"Select {menu}."
    parcel.track_parcel.assert_not_awaited()
    pricing.estimate_fee.assert_not_awaited()


def test_quote_survives_failure_to_generate_final_reply():
    call = types.FunctionCall(name="estimate_fee", args={
        "pickup_city": "Kandy", "delivery_city": "Colombo", "weight": 1,
        "service_type": "STANDARD", "size": "SMALL",
    })
    selection = types.Content(role="model", parts=[types.Part(function_call=call)])
    gemini = Mock()
    gemini.aio.models.generate_content = AsyncMock(side_effect=[
        Mock(function_calls=[call], candidates=[Mock(content=selection)]),
        httpx.ReadTimeout("Model unavailable"),
    ])
    pricing = AsyncMock()
    pricing.estimate_fee.return_value = {"currency": "LKR", "amount": 700}
    reply = asyncio.run(answer_message(
        "kandy,colombo,1kg,standard,small", "user-jwt", gemini, AsyncMock(), pricing,
        role="CUSTOMER",
    ))
    assert reply == "Estimated delivery fee: LKR 700.00."
    pricing.estimate_fee.assert_awaited_once()


def test_route_only_quote_asks_for_details_before_contacting_pricing():
    model = Mock()
    model.aio.models.generate_content = AsyncMock(return_value=Mock(
        function_calls=[types.FunctionCall(name="estimate_fee", args={
            "pickup_city": "Colombo", "delivery_city": "Kandy",
        })]
    ))
    pricing = AsyncMock()
    reply = asyncio.run(answer_message(
        "How much from Colombo to Kandy?", "user-jwt", model, AsyncMock(), pricing,
        role="CUSTOMER",
    ))
    assert "weight" in reply and "service type" in reply and "size" in reply
    assert "city" not in reply
    pricing.estimate_fee.assert_not_awaited()


def test_gemini_selects_parcel_tool():
    function_call = types.FunctionCall(
        name="track_parcel",
        args={"tracking_number": "SD123"},
    )

    first_response = Mock()
    first_response.function_calls = [function_call]
    first_response.candidates = [
        Mock(
            content=types.Content(
                role="model",
                parts=[types.Part(function_call=function_call)],
            )
        )
    ]

    final_response = Mock()
    final_response.text = "Your parcel SD123 is in transit."

    gemini = Mock()
    gemini.aio.models.generate_content = AsyncMock(
        side_effect=[first_response, final_response]
    )

    parcel = Mock()
    parcel.track_parcel = AsyncMock(
        return_value={
            "trackingNumber": "SD123",
            "status": "IN_TRANSIT",
            "phoneNumber": "PRIVATE",
        }
    )

    pricing = Mock()
    pricing.estimate_fee = AsyncMock()

    answer = asyncio.run(
        answer_message(
            message="Where is my parcel SD123?",
            access_token="user-jwt",
            role="CUSTOMER",
            gemini_client=gemini,
            parcel_client=parcel,
            pricing_client=pricing,
        )
    )

    assert answer == "Your parcel SD123 is in transit."

    parcel.track_parcel.assert_awaited_once_with(
        tracking_number="SD123",
        access_token="user-jwt",
    )

    pricing.estimate_fee.assert_not_awaited()

    second_call = gemini.aio.models.generate_content.call_args_list[1]
    tool_part = second_call.kwargs["contents"][2].parts[0]

    assert tool_part.function_response.response == {
        "result": {
            "trackingNumber": "SD123",
            "status": "IN_TRANSIT",
        }
    }


def test_model_cannot_invoke_tool_excluded_for_role(monkeypatch):
    # Exercise a narrower tool policy without changing the shared pricing policy.
    quote = next(tool for tool in TOOLS if tool["name"] == "estimate_fee")
    monkeypatch.setitem(quote, "roles", {"MERCHANT"})
    gemini = Mock()
    gemini.aio.models.generate_content = AsyncMock(return_value=Mock(
        function_calls=[types.FunctionCall(name="estimate_fee", args={
            "pickup_city": "Colombo", "delivery_city": "Kandy", "weight": 2,
            "service_type": "STANDARD", "size": "SMALL",
        })]
    ))
    pricing = AsyncMock()
    answer = asyncio.run(answer_message(
        "Estimate this fee", "user-jwt", gemini, AsyncMock(), pricing, role="COURIER",
    ))
    offered = gemini.aio.models.generate_content.await_args.kwargs["config"].tools[0]
    assert "estimate_fee" not in {tool.name for tool in offered.function_declarations}
    assert answer == "I cannot perform that operation."
    pricing.estimate_fee.assert_not_awaited()


@pytest.mark.parametrize("tool_name,arguments,result", [
    ("track_parcel", {"tracking_number": "SD123456"},
     {"trackingNumber": "SD123456", "status": "IN_TRANSIT"}),
    ("estimate_fee", {
        "pickup_city": "Colombo", "delivery_city": "Kandy", "weight": 1,
        "service_type": "STANDARD", "size": "SMALL",
    }, {"amount": 700, "currency": "LKR"}),
])
def test_tool_result_uses_user_role_and_preserves_model_turn(tool_name, arguments, result):
    call = types.FunctionCall(name=tool_name, args=arguments)
    selection = types.Content(role="model", parts=[types.Part(
        function_call=call, thought_signature=b"test-model-signature",
    )])
    first_response = Mock(function_calls=[call], candidates=[Mock(content=selection)])
    gemini = Mock()

    async def generate(**kwargs):
        contents = kwargs["contents"]
        # The deployed Gemini API accepts user/model roles, including tool results.
        assert all(content.role in {"user", "model"} for content in contents)
        if len(contents) == 1:
            return first_response
        assert contents[-2] is selection
        assert contents[-1].role == "user"
        response = contents[-1].parts[0].function_response
        assert response.name == tool_name
        assert response.response == {"result": result}
        return Mock(text="Verified delivery reply.")

    gemini.aio.models.generate_content = AsyncMock(side_effect=generate)
    parcel, pricing = AsyncMock(), AsyncMock()
    parcel.track_parcel.return_value = result
    pricing.estimate_fee.return_value = result

    reply = asyncio.run(answer_message(
        "Look up this delivery information", "test-jwt", gemini, parcel, pricing,
        role="ADMIN",
    ))

    assert reply == "Verified delivery reply."
    assert gemini.aio.models.generate_content.await_count == 2


@pytest.mark.parametrize("tool_name,arguments,result", [
    ("track_parcel", {"tracking_number": "SD123456"},
     {"trackingNumber": "SD123456", "status": "IN_TRANSIT"}),
    ("estimate_fee", {
        "pickup_city": "Colombo", "delivery_city": "Kandy", "weight": 1,
        "service_type": "STANDARD", "size": "SMALL",
    }, {"amount": 700, "currency": "LKR"}),
])
def test_sdk_serializes_tool_result_as_user_content(tool_name, arguments, result):
    """Exercise the real SDK serialization, replacing only its HTTP transport."""
    model_content = {
        "role": "model",
        "parts": [{
            "functionCall": {"name": tool_name, "args": arguments},
            "thoughtSignature": base64.b64encode(b"test-model-signature").decode(),
        }],
    }
    requests = []

    def respond(request):
        assert request.method == "POST"
        body = json.loads(request.content)
        requests.append(body)
        contents = body["contents"]
        assert all(content["role"] in {"user", "model"} for content in contents)
        if len(requests) == 1:
            content = model_content
        else:
            assert len(requests) == 2
            assert contents[-2] == model_content
            assert contents[-1] == {
                "role": "user",
                "parts": [{"functionResponse": {
                    "name": tool_name, "response": {"result": result},
                }}],
            }
            assert body["toolConfig"]["functionCallingConfig"]["mode"] == "NONE"
            content = {"role": "model", "parts": [{"text": "SDK-verified reply."}]}
        return httpx.Response(200, json={
            "candidates": [{"content": content, "finishReason": "STOP"}],
        })

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            with genai.Client(
                api_key="test-api-key",
                http_options=types.HttpOptions(httpx_async_client=http),
            ) as client:
                async with client.aio:
                    parcel, pricing = AsyncMock(), AsyncMock()
                    parcel.track_parcel.return_value = result
                    pricing.estimate_fee.return_value = result
                    return await answer_message(
                        "Look up this delivery information", "test-jwt", client,
                        parcel, pricing, role="ADMIN",
                    )

    assert asyncio.run(scenario()) == "SDK-verified reply."
    assert len(requests) == 2
