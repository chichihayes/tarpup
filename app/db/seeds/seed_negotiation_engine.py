"""Seed runner for Tarpspace manager-clone POC.

Creates 30 Lagos-based users via Supabase Auth Admin API,
which fires the handle_new_user trigger to populate public.users.
Then seeds interest profiles, activity listings and manager
availability rows for all users.

Run from project root:
    python -m app.db.seeds.seed_negotiation_engine

Requires:
    SUPABASE_URL
    SUPABASE_SERVICE_ROLE_KEY
    DATABASE_URL
"""

from __future__ import annotations

import os
import time
from collections import defaultdict

from sqlalchemy import text
from supabase import Client, create_client

from app.db.base import engine
from app.db.seeds.data.listings_seed import CATEGORY_LISTINGS, MAIN_CHARACTER_LISTINGS
from app.db.seeds.data.users_seed import USERS_SEED

SEED_PASSWORD = "TarpLagos2026!"

# -- Main character explicit listings ----------------------------------
MAIN_CHARACTER_USERNAMES = {"jordan", "alex", "sam", "chidi"}


def _build_admin_client() -> Client:
    supabase_url = os.getenv("SUPABASE_URL")
    service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not supabase_url or not service_role_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for seeding"
        )
    return create_client(supabase_url, service_role_key)


def _find_auth_user_by_email(client: Client, email: str):
    """Page through Supabase auth users to find one by email."""
    page = 1
    while True:
        result = client.auth.admin.list_users(page=page, per_page=200)
        users = result if isinstance(result, list) else list(getattr(result, "users", []))
        for user in users:
            if getattr(user, "email", "").lower() == email.lower():
                return user
        if not users:
            return None
        page += 1


def _get_or_create_auth_user(
    client: Client,
    email: str,
    display_name: str,
    location_raw: str,
    autonomy_default: str,
) -> str:
    """Create or reuse a Supabase Auth user. Returns the auth user UUID."""
    existing = _find_auth_user_by_email(client, email)
    if existing is not None:
        client.auth.admin.update_user_by_id(
            str(existing.id),
            {
                "password": SEED_PASSWORD,
                "email_confirm": True,
                "user_metadata": {
                    "display_name": display_name,
                    "location_raw": location_raw,
                    "autonomy_default": autonomy_default,
                },
            },
        )
        print(f"  [auth] exists: {email}")
        return str(existing.id)

    try:
        created = client.auth.admin.create_user(
            {
                "email": email,
                "password": SEED_PASSWORD,
                "email_confirm": True,
                "user_metadata": {
                    "display_name": display_name,
                    "location_raw": location_raw,
                    "autonomy_default": autonomy_default,
                },
            }
        )
    except Exception as exc:
        if "already been registered" not in str(exc).lower():
            raise
        existing = _find_auth_user_by_email(client, email)
        if existing is None:
            raise
        print(f"  [auth] duplicate recovered: {email}")
        return str(existing.id)

    auth_user = getattr(created, "user", None)
    if auth_user is None:
        raise RuntimeError(f"Failed to create auth user for {email}")

    print(f"  [auth] created: {email}")
    # Small pause so the trigger has time to fire before we read public.users
    time.sleep(0.3)
    return str(auth_user.id)


def _lookup_public_user_id(auth_user_id: str) -> str:
    """Read the public.users row created by the handle_new_user trigger."""
    if engine is None:
        raise RuntimeError("DATABASE_URL is required")

    # Retry a few times - the trigger is fast but async
    for attempt in range(5):
        with engine.begin() as conn:
            row = conn.execute(
                text("SELECT id FROM public.users WHERE supabase_user_id = :uid"),
                {"uid": auth_user_id},
            ).fetchone()
        if row is not None:
            return str(row[0])
        time.sleep(0.5)

    raise RuntimeError(
        f"public.users row not found for supabase_user_id={auth_user_id} "
        "after 5 attempts - check that the handle_new_user trigger is active"
    )


def _seed_manager_availability(owner_id: str, username: str) -> None:
    """Create one manager_availability row per user - all start as available."""
    if engine is None:
        raise RuntimeError("DATABASE_URL is required")

    with engine.begin() as conn:
        exists = conn.execute(
            text("SELECT owner_id FROM manager_availability WHERE owner_id = :oid"),
            {"oid": owner_id},
        ).fetchone()
        if exists:
            print(f"  [availability] exists: {username}")
            return

        conn.execute(
            text(
                """
                INSERT INTO manager_availability
                    (owner_id, status, active_clone_count)
                VALUES
                    (:owner_id, 'available', 0)
                """
            ),
            {"owner_id": owner_id},
        )
        print(f"  [availability] created: {username} - available")


def _seed_interest_profile(owner_id: str, user: dict) -> None:
    """Seed one interest profile for main characters only.

    Main characters get fully built profiles because they are the
    ones who will trigger searches and manager runs in testing.
    Other users are discoverable via their listings only.
    """
    username = user["username"]
    if username not in MAIN_CHARACTER_USERNAMES:
        return

    if engine is None:
        raise RuntimeError("DATABASE_URL is required")

    with engine.begin() as conn:
        exists = conn.execute(
            text("SELECT id FROM interest_profiles WHERE owner_id = :oid LIMIT 1"),
            {"oid": owner_id},
        ).fetchone()
        if exists:
            print(f"  [profile] exists: {username}")
            return

    # Profile data per main character
    profiles = {
        "jordan": {
            "activity": "5-a-side football",
            "activity_category": "sports",
            "intent": "find_player",
            "skill_level_self": "intermediate",
            "skill_level_wanted": "any",
            "group_size": 1,
            "availability": ["weekends", "sunday_mornings"],
            "location": "Victoria Island, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "notes": "Looking for a regular Sunday morning partner or group around VI or nearby.",
            "autonomy_level": "supervised",
            "completeness_score": 0.90,
            "is_active": True,
        },
        "alex": {
            "activity": "5-a-side football",
            "activity_category": "sports",
            "intent": "find_player",
            "skill_level_self": "intermediate",
            "skill_level_wanted": "any",
            "group_size": 1,
            "availability": ["weekends", "sunday_mornings"],
            "location": "Ikeja, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "notes": "Sunday mornings in Ikeja area. Open to nearby Lagos locations.",
            "autonomy_level": "supervised",
            "completeness_score": 0.88,
            "is_active": True,
        },
        "sam": {
            "activity": "5-a-side football",
            "activity_category": "sports",
            "intent": "find_player",
            "skill_level_self": "beginner",
            "skill_level_wanted": "any",
            "group_size": 1,
            "availability": ["weekends", "saturday_evenings"],
            "location": "Lekki, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "notes": "Saturday evenings work best. Patient partners preferred.",
            "autonomy_level": "supervised",
            "completeness_score": 0.85,
            "is_active": True,
        },
        "chidi": {
            "activity": "5-a-side football",
            "activity_category": "sports",
            "intent": "find_player",
            "skill_level_self": "intermediate",
            "skill_level_wanted": "intermediate",
            "group_size": 1,
            "availability": ["weekends", "saturday_evenings"],
            "location": "Surulere, Lagos",
            "location_type": "in_person",
            "vibe": "competitive",
            "notes": "Serious about the game. Saturday evenings at National Stadium area.",
            "autonomy_level": "supervised",
            "completeness_score": 0.92,
            "is_active": True,
        },
    }

    profile = profiles[username]

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO interest_profiles (
                    owner_id, activity, activity_category, intent,
                    skill_level_self, skill_level_wanted, group_size,
                    availability, location, location_type, vibe, notes,
                    autonomy_level, completeness_score, is_active
                ) VALUES (
                    :owner_id, :activity, :activity_category, :intent,
                    :skill_level_self, :skill_level_wanted, :group_size,
                    :availability, :location, :location_type, :vibe, :notes,
                    :autonomy_level, :completeness_score, :is_active
                )
                """
            ),
            {"owner_id": owner_id, **profile},
        )
        print(f"  [profile] created: {username} - {profile['activity']}")


def _seed_listing(owner_id: str, username: str, listing: dict) -> None:
    """Insert one activity listing if it does not already exist."""
    if engine is None:
        raise RuntimeError("DATABASE_URL is required")

    with engine.begin() as conn:
        exists = conn.execute(
            text(
                """
                SELECT id FROM activity_listings
                WHERE owner_id = :oid AND activity = :activity
                LIMIT 1
                """
            ),
            {"oid": owner_id, "activity": listing["activity"]},
        ).fetchone()
        if exists:
            print(f"  [listing] exists: {username} - {listing['activity']}")
            return

        conn.execute(
            text(
                """
                INSERT INTO activity_listings (
                    owner_id, activity, activity_category, skill_level,
                    availability, location, location_type, vibe, about, is_open
                ) VALUES (
                    :owner_id, :activity, :activity_category, :skill_level,
                    :availability, :location, :location_type, :vibe, :about, TRUE
                )
                """
            ),
            {"owner_id": owner_id, **listing},
        )
        print(f"  [listing] created: {username} - {listing['activity']}")


def _build_user_listings(user: dict, usage_tracker: dict) -> list[dict]:
    """Return one listing per category preference for this user.

    Main characters get their specific designed listing.
    All other users get one listing per activity category preference,
    cycling through the pool to distribute variety.
    """
    username = user["username"]

    # Main characters get their specific designed listing
    if username in MAIN_CHARACTER_USERNAMES:
        return [MAIN_CHARACTER_LISTINGS[username]]

    # All other users get one listing per category preference
    selected = []
    for category in user["activity_categories"]:
        pool = CATEGORY_LISTINGS.get(category, [])
        if not pool:
            continue
        idx = usage_tracker[category] % len(pool)
        usage_tracker[category] += 1
        selected.append(pool[idx])

    return selected[:3]


def run() -> None:
    print("\n=== Tarpspace Seed Runner ===\n")

    client = _build_admin_client()
    usage_tracker: dict = defaultdict(int)

    for i, user in enumerate(USERS_SEED, 1):
        username = user["username"]
        email = user["email"]
        display_name = user["display_name"]
        location_raw = user["location_raw"]
        autonomy_default = user.get("autonomy_default", "supervised")

        print(f"\n[{i:02d}/30] {display_name} ({username})")

        # 1. Create auth user - trigger fires - public.users row created
        auth_user_id = _get_or_create_auth_user(
            client, email, display_name, location_raw, autonomy_default
        )

        # 2. Look up the public.users UUID (created by trigger)
        owner_id = _lookup_public_user_id(auth_user_id)

        # 3. Create manager_availability row
        _seed_manager_availability(owner_id, username)

        # 4. Create interest profile (main characters only)
        _seed_interest_profile(owner_id, user)

        # 5. Create activity listings
        listings = _build_user_listings(user, usage_tracker)
        for listing in listings:
            _seed_listing(owner_id, username, listing)

    print("\n=== Seed complete ===")
    print("30 users created with profiles, listings and availability rows.")
    print("\nMain characters ready for testing:")
    print("  jordan.okafor@tarpspace.dev  - VI, Sunday mornings, football")
    print("  alex.mensah@tarpspace.dev    - Ikeja, Sunday mornings, football")
    print("  sam.adeyemi@tarpspace.dev    - Lekki, Saturday evenings, football")
    print("  chidi.eze@tarpspace.dev      - Surulere, Saturday evenings, football")
    print(f"\nPassword for all seed users: {SEED_PASSWORD}")


if __name__ == "__main__":
    run()
