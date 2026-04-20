"""Generate Voyage AI embeddings for all seeded activity listings and interest profiles.

Uses the Voyage AI batch API — all texts are sent in one request per field,
so the total number of API calls is:
    - Step 1: 2 calls  (all listing.about in one batch, all listing.activity in one batch)
    - Step 2: 2 calls  (all profile query_text in one batch, all profile.activity in one batch)
    - Total: 4 API calls regardless of how many rows exist

Run from project root:
    python -m app.db.seeds.generate_embeddings

Requires in .env:
    DATABASE_URL
    VOYAGE_API_KEY
"""

from __future__ import annotations

import os
import time

import httpx
from dotenv import load_dotenv
from sqlalchemy.orm import Session

load_dotenv()

from app.db.base import SessionLocal, engine  # noqa: E402 — must be after load_dotenv
from app.db.models import ActivityListing, InterestProfile  # noqa: E402

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "voyage-3-large")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1024"))

# Voyage AI batch limit — maximum texts per single API call
VOYAGE_BATCH_LIMIT = 128


def _require_db() -> Session:
    """Return a live database session or raise if DATABASE_URL is not set."""
    if SessionLocal is None or engine is None:
        raise RuntimeError(
            "DATABASE_URL is not set — cannot generate embeddings without a database connection."
        )
    return SessionLocal()


def _voyage_headers() -> dict[str, str]:
    """Build Voyage AI authorization headers from VOYAGE_API_KEY."""
    api_key = os.getenv("VOYAGE_API_KEY")
    if not api_key:
        raise RuntimeError("VOYAGE_API_KEY is required to generate embeddings")
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def embed_batch(texts: list[str], *, context: str = "") -> list[list[float]]:
    """Embed a list of texts in a single Voyage AI batch request.

    Splits into chunks of VOYAGE_BATCH_LIMIT if the list exceeds that size.
    Returns a list of 1024-dim float vectors in the same order as the input.

    Retries up to 4 times on 429 with exponential backoff (5s, 10s, 20s, 40s).
    """
    all_vectors: list[list[float]] = []

    # Chunk if over the batch limit
    for chunk_start in range(0, len(texts), VOYAGE_BATCH_LIMIT):
        chunk = texts[chunk_start : chunk_start + VOYAGE_BATCH_LIMIT]
        chunk_end = chunk_start + len(chunk)
        print(f"    >> batch API call: texts {chunk_start + 1}-{chunk_end} [{context}]", flush=True)

        max_retries = 4
        delay = 5.0
        last_exc: Exception | None = None

        for attempt in range(max_retries + 1):
            try:
                with httpx.Client(timeout=60.0) as client:
                    response = client.post(
                        "https://api.voyageai.com/v1/embeddings",
                        headers=_voyage_headers(),
                        json={"model": EMBEDDING_MODEL, "input": chunk},
                    )
                    if response.status_code == 429:
                        if attempt < max_retries:
                            print(f"    >> 429 rate limit, waiting {delay:.0f}s (attempt {attempt + 1}/{max_retries})", flush=True)
                            time.sleep(delay)
                            delay *= 2
                            continue
                        response.raise_for_status()
                    response.raise_for_status()
                    payload = response.json()

                # Voyage response: {"data": [{"embedding": [...], "index": N}, ...]}
                # Sort by index to preserve input order
                items = sorted(payload["data"], key=lambda x: x["index"])
                vectors = [item["embedding"] for item in items]

                # Validate all dimensions
                for j, vec in enumerate(vectors):
                    if len(vec) != EMBEDDING_DIM:
                        raise RuntimeError(
                            f"Unexpected embedding dim={len(vec)} at index {j}, "
                            f"expected {EMBEDDING_DIM}"
                        )

                all_vectors.extend(vectors)
                break  # success — exit retry loop

            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code != 429 or attempt >= max_retries:
                    raise
        else:
            raise last_exc  # type: ignore[misc]

    return all_vectors


# ---------------------------------------------------------------------------
# Step 1 — Embed activity listings
# ---------------------------------------------------------------------------

def embed_listings(db: Session) -> int:
    """Embed every listing whose about_embedding is NULL or that is not open.

    Batches all about texts and all activity texts into one API call each.
    Sets about_embedding, activity_embedding, and is_open = TRUE for each row.
    Returns the number of listings processed.
    """
    listings = (
        db.query(ActivityListing)
        .filter(
            (ActivityListing.about_embedding == None) | (ActivityListing.is_open == False)  # noqa: E711,E712
        )
        .order_by(ActivityListing.created_at)
        .all()
    )

    total = len(listings)
    if total == 0:
        print("  All listings already have embeddings — nothing to do.")
        return 0

    print(f"  {total} listing(s) need embeddings.")

    # Batch 1: embed all about texts
    about_texts = [listing.about for listing in listings]
    print(f"\n  Embedding {total} listing.about texts in batch...")
    about_vectors = embed_batch(about_texts, context="listing.about")

    # Brief pause between batch calls
    time.sleep(3.0)

    # Batch 2: embed all activity name texts
    activity_texts = [listing.activity for listing in listings]
    print(f"\n  Embedding {total} listing.activity texts in batch...")
    activity_vectors = embed_batch(activity_texts, context="listing.activity")

    # Write results back to DB
    print()
    for i, (listing, about_vec, activity_vec) in enumerate(
        zip(listings, about_vectors, activity_vectors), 1
    ):
        listing.about_embedding = about_vec
        listing.activity_embedding = activity_vec
        listing.is_open = True
        db.commit()
        print(f"  [listing {i:02d}/{total}] ...{str(listing.owner_id)[:8]} — {listing.activity} — saved")

    return total


# ---------------------------------------------------------------------------
# Step 2 — Embed interest profiles
# ---------------------------------------------------------------------------

def embed_profiles(db: Session) -> int:
    """Embed every interest profile whose query_embedding is NULL.

    Batches all query texts and all activity texts into one API call each.
    Sets query_embedding, query_activity_embedding, and is_active = TRUE.
    Returns the number of profiles processed.
    """
    profiles = (
        db.query(InterestProfile)
        .filter(InterestProfile.query_embedding == None)  # noqa: E711
        .order_by(InterestProfile.created_at)
        .all()
    )

    total = len(profiles)
    if total == 0:
        print("  All profiles already have embeddings — nothing to do.")
        return 0

    print(f"  {total} profile(s) need embeddings.")

    # Build combined query texts (activity + notes)
    query_texts = [
        f"{p.activity} {(p.notes or '').strip()}".strip()
        for p in profiles
    ]
    activity_texts = [p.activity for p in profiles]

    # Batch 1: full query embedding (activity + notes)
    print(f"\n  Embedding {total} profile query texts in batch...")
    query_vectors = embed_batch(query_texts, context="profile.query")

    time.sleep(3.0)

    # Batch 2: activity-only embedding (mirrors listing activity_embedding space)
    print(f"\n  Embedding {total} profile activity texts in batch...")
    activity_vectors = embed_batch(activity_texts, context="profile.activity")

    # Write results back to DB
    print()
    for profile, q_vec, a_vec in zip(profiles, query_vectors, activity_vectors):
        profile.query_embedding = q_vec
        profile.query_activity_embedding = a_vec
        profile.is_active = True
        db.commit()
        print(f"  [profile] ...{str(profile.owner_id)[:8]} — {profile.activity} — saved")

    return total


# ---------------------------------------------------------------------------
# Step 3 — Verify
# ---------------------------------------------------------------------------

def print_summary(db: Session) -> None:
    """Print counts confirming all embeddings and open/active flags are set."""
    total_listings = db.query(ActivityListing).count()
    listings_with_embeddings = (
        db.query(ActivityListing)
        .filter(ActivityListing.about_embedding != None)  # noqa: E711
        .count()
    )
    open_listings = (
        db.query(ActivityListing)
        .filter(ActivityListing.is_open == True)  # noqa: E712
        .count()
    )

    total_profiles = db.query(InterestProfile).count()
    profiles_with_embeddings = (
        db.query(InterestProfile)
        .filter(InterestProfile.query_embedding != None)  # noqa: E711
        .count()
    )
    active_profiles = (
        db.query(InterestProfile)
        .filter(InterestProfile.is_active == True)  # noqa: E712
        .count()
    )

    print()
    print("=== Verification ===")
    print(f"  Listings with about_embedding : {listings_with_embeddings}/{total_listings}")
    print(f"  Listings with is_open = TRUE  : {open_listings}/{total_listings}")
    print(f"  Profiles with query_embedding : {profiles_with_embeddings}/{total_profiles}")
    print(f"  Profiles with is_active = TRUE: {active_profiles}/{total_profiles}")

    missing_listing_embed = total_listings - listings_with_embeddings
    missing_profile_embed = total_profiles - profiles_with_embeddings
    if missing_listing_embed or missing_profile_embed:
        print()
        if missing_listing_embed:
            print(f"  WARNING: {missing_listing_embed} listing(s) still missing embeddings")
        if missing_profile_embed:
            print(f"  WARNING: {missing_profile_embed} profile(s) still missing embeddings")
    else:
        print()
        print("  All embeddings present. Ready for matching.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run() -> None:
    print("\n=== Generate Embeddings ===\n")

    db = _require_db()
    try:
        print("Step 1 — Embedding activity listings")
        print("--------------------------------------")
        n_listings = embed_listings(db)
        print(f"\n  {n_listings} listing(s) processed.\n")

        print("Step 2 — Embedding interest profiles")
        print("--------------------------------------")
        n_profiles = embed_profiles(db)
        print(f"\n  {n_profiles} profile(s) processed.")

        print_summary(db)
    finally:
        db.close()

    print("\n=== Done ===")


if __name__ == "__main__":
    run()
