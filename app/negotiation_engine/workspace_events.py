"""Workspace event builders for real-time client notifications.

Builds structured event dicts that are published via publish_sync() to
connected clients whenever a negotiation message is written or a thread
state changes.
"""

from __future__ import annotations

from typing import Any


def build_transcript_message_event(
    *,
    owner_id: str,
    thread_id: str,
    message_id: str,
    role: str,
    content: str,
    message_type: str,
    created_at: str,
) -> dict[str, Any]:
    """Build a structured event payload for a new transcript message.

    Called after each ConnectionMessage is written so the client can append
    the message to the conversation view without polling.

    Args:
        owner_id:     UUID string of the user receiving the event.
        thread_id:    UUID string of the ConnectionThread.
        message_id:   UUID string of the ConnectionMessage row.
        role:         Message role (seeker_agent, match_agent, etc.).
        content:      Filtered message text.
        message_type: Message type label (introduction, response, etc.).
        created_at:   ISO-8601 timestamp string.

    Returns:
        Dict suitable for passing to publish_sync().
    """
    return {
        "event": "transcript_message",
        "owner_id": owner_id,
        "thread_id": thread_id,
        "message_id": message_id,
        "role": role,
        "content": content,
        "message_type": message_type,
        "created_at": created_at,
    }
