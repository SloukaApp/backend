from unittest.mock import Mock

from fastapi import FastAPI
from sqlalchemy import Select, event

from src.modules.users.models import User
from src.modules.users.router import router
from tests.decks_support import DecksAPI

REMINDERS = {"timezone": "Europe/Minsk", "reminder_time": "09:00:00", "reminders_enabled": True}


async def test_profile_reuses_authenticated_account_and_onboarding_is_idempotent(
    decks_api: DecksAPI,
) -> None:
    client, headers = decks_api.client, decks_api.owner
    path = "users/me"
    assert (await client.get(path)).status_code == 401
    async with decks_api.sessions() as session:
        engine = session.get_bind()
    queries = Mock()
    event.listen(engine, "before_execute", queries)
    try:
        initial = await client.get(path, headers=headers)
    finally:
        event.remove(engine, "before_execute", queries)
    assert initial.status_code == 200
    statements = (call.args[1] for call in queries.call_args_list)
    assert (
        sum(
            isinstance(stmt, Select) and User.__table__ in stmt.get_final_froms()
            for stmt in statements
        )
        == 1
    )
    assert initial.json()["onboarding_completed"] is False
    expected = initial.json() | {"onboarding_completed": True}
    for _ in range(2):
        response = await client.post(f"{path}/onboarding", headers=headers)
        assert response.status_code == 200
        assert response.json() == expected
    assert (await client.get(path, headers=headers)).json() == expected


def test_profile_patch_documents_optional_non_nullable_reminders_flag() -> None:
    app = FastAPI()
    app.include_router(router)
    spec = app.openapi()
    body = spec["paths"]["/users/me"]["patch"]["requestBody"]
    ref = body["content"]["application/json"]["schema"]["$ref"]
    schema = spec["components"]["schemas"][ref.split("/")[-1]]
    assert schema["properties"]["reminders_enabled"]["type"] == "boolean"
    assert "reminders_enabled" not in schema.get("required", [])


async def test_profile_patch_preserves_omitted_fields_and_allows_clearing_disabled_reminders(
    decks_api: DecksAPI,
) -> None:
    client, headers = decks_api.client, decks_api.owner
    path = "users/me"
    assert (await client.patch(path, headers=headers, json=REMINDERS)).status_code == 200
    updated = await client.patch(path, headers=headers, json={"reminder_time": "10:00:00"})
    assert updated.status_code == 200
    assert updated.json()["reminders_enabled"] is True
    assert updated.json()["timezone"] == REMINDERS["timezone"]
    assert updated.json()["reminder_time"] == "10:00:00"
    cleared = {"reminders_enabled": False, "timezone": None, "reminder_time": None}
    response = await client.patch(path, headers=headers, json=cleared)
    assert response.status_code == 200
    assert response.json() == updated.json() | cleared


async def test_invalid_profile_patch_preserves_enabled_reminders(decks_api: DecksAPI) -> None:
    client, headers = decks_api.client, decks_api.owner
    path = "users/me"
    initial = await client.patch(path, headers=headers, json=REMINDERS)
    assert initial.status_code == 200
    for invalid in (
        {"reminders_enabled": None},
        {"timezone": None},
        {"timezone": "Not/AZone"},
        {"reminder_time": None},
        {"reminder_time": "10:00:00+03:00"},
    ):
        assert (await client.patch(path, headers=headers, json=invalid)).status_code == 422
    assert (await client.get(path, headers=headers)).json() == initial.json()
