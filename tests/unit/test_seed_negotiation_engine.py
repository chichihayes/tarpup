from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.db.seeds import seed_negotiation_engine as seed


def test_build_seed_users_includes_poc_accounts_with_env_passwords(monkeypatch):
    monkeypatch.setenv("POC_USER_A_PASSWORD", "AlphaPass123!")
    monkeypatch.setenv("POC_USER_B_PASSWORD", "BetaPass123!")

    users = seed._build_seed_users()

    poc_users = {user["email"]: user for user in users if user["email"].startswith("poc-user-")}
    assert set(poc_users) == {"poc-user-a@tarpspace.dev", "poc-user-b@tarpspace.dev"}
    assert poc_users["poc-user-a@tarpspace.dev"]["password"] == "AlphaPass123!"
    assert poc_users["poc-user-b@tarpspace.dev"]["password"] == "BetaPass123!"


def test_get_or_create_auth_user_updates_existing_user_password():
    existing_user = SimpleNamespace(id="auth-user-1", email="poc-user-a@tarpspace.dev")
    client = MagicMock()
    client.auth.admin.list_users.return_value = SimpleNamespace(users=[existing_user])

    user_id = seed._get_or_create_auth_user(
        client,
        "poc-user-a@tarpspace.dev",
        "POC User A",
        password="SyncedPass123!",
    )

    assert user_id == "auth-user-1"
    client.auth.admin.update_user_by_id.assert_called_once_with(
        "auth-user-1",
        {
            "password": "SyncedPass123!",
            "email_confirm": True,
            "user_metadata": {"full_name": "POC User A"},
        },
    )
    client.auth.admin.create_user.assert_not_called()


def test_get_or_create_auth_user_recovers_from_duplicate_email_on_later_page():
    page_one = SimpleNamespace(users=[SimpleNamespace(id="other-user", email="someone@tarpspace.dev")])
    page_two = SimpleNamespace(users=[SimpleNamespace(id="auth-user-2", email="poc-user-b@tarpspace.dev")])
    empty_page = SimpleNamespace(users=[])
    client = MagicMock()
    client.auth.admin.list_users.side_effect = [page_one, page_one, page_two, empty_page]
    client.auth.admin.create_user.side_effect = RuntimeError(
        "A user with this email address has already been registered"
    )

    user_id = seed._get_or_create_auth_user(
        client,
        "poc-user-b@tarpspace.dev",
        "POC User B",
        password="SyncedPass456!",
    )

    assert user_id == "auth-user-2"
    client.auth.admin.update_user_by_id.assert_called_once_with(
        "auth-user-2",
        {
            "password": "SyncedPass456!",
            "email_confirm": True,
            "user_metadata": {"full_name": "POC User B"},
        },
    )


def test_find_auth_user_by_email_supports_list_return_shape():
    client = MagicMock()
    client.auth.admin.list_users.side_effect = [
        [SimpleNamespace(id="user-1", email="someone@tarpspace.dev")],
        [SimpleNamespace(id="user-2", email="poc-user-a@tarpspace.dev")],
    ]

    user = seed._find_auth_user_by_email(client, "poc-user-a@tarpspace.dev")

    assert user is not None
    assert user.id == "user-2"


def test_build_user_listings_prefers_explicit_seed_listings():
    owner = {
        "activity_categories": ["sports", "fitness", "games"],
        "seed_listings": [
            {"activity": "5-a-side football", "activity_category": "sports"},
            {"activity": "weekend yoga flow", "activity_category": "fitness"},
            {"activity": "board game night", "activity_category": "games"},
        ],
    }

    listings = seed._build_user_listings(owner, defaultdict(int))

    assert listings == owner["seed_listings"]
