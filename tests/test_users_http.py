from unittest.mock import patch

from src.modules.users.service import UsersService
from tests.decks_support import DecksAPI


async def test_profile_reuses_authenticated_account_and_onboarding_is_idempotent(
    decks_api: DecksAPI,
) -> None:
    client, headers = decks_api.client, decks_api.owner
    path = "users/me"
    assert (await client.get(path)).status_code == 401
    with patch.object(
        UsersService, "get_account", autospec=True, side_effect=UsersService.get_account
    ) as get_account:
        initial = await client.get(path, headers=headers)
        assert get_account.await_count == 1
    assert initial.status_code == 200
    assert initial.json()["onboarding_completed"] is False
    expected = initial.json() | {"onboarding_completed": True}
    for _ in range(2):
        response = await client.post(f"{path}/onboarding", headers=headers)
        assert response.status_code == 200
        assert response.json() == expected
    assert (await client.get(path, headers=headers)).json() == expected


async def test_profile_patch_preserves_omitted_fields_and_rejects_invalid_settings(
    decks_api: DecksAPI,
) -> None:
    client, headers = decks_api.client, decks_api.owner
    path = "users/me"
    schema = (await client.get("openapi.json")).json()["components"]["schemas"][
        "UpdateProfileRequest"
    ]
    assert schema["properties"]["reminders_enabled"]["type"] == "boolean"
    assert "reminders_enabled" not in schema.get("required", [])
    settings = {"timezone": "Europe/Minsk", "reminder_time": "09:00:00", "reminders_enabled": True}
    assert (await client.patch(path, headers=headers, json=settings)).status_code == 200
    updated = await client.patch(path, headers=headers, json={"reminder_time": "10:00:00"})
    assert updated.status_code == 200
    assert updated.json()["reminders_enabled"] is True
    assert updated.json()["timezone"] == settings["timezone"]
    assert updated.json()["reminder_time"] == "10:00:00"
    for invalid in (
        {"reminders_enabled": None},
        {"timezone": None},
        {"timezone": "Not/AZone"},
        {"reminder_time": None},
        {"reminder_time": "10:00:00+03:00"},
    ):
        assert (await client.patch(path, headers=headers, json=invalid)).status_code == 422
    assert (await client.get(path, headers=headers)).json() == updated.json()
    cleared = {"reminders_enabled": False, "timezone": None, "reminder_time": None}
    response = await client.patch(path, headers=headers, json=cleared)
    assert response.status_code == 200
    assert response.json() == updated.json() | cleared
