"""Deterministic privacy filtering for outbound agent messages."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from app.negotiation_engine.events import log_event

_PHONE_RE = re.compile(r"(\+?1?\s?)?(\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4})")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
# Do not strip if '@' is part of a larger token (e.g. foo@bar inside text token).
_SOCIAL_RE = re.compile(r"(?<!\w)@[a-zA-Z0-9_]{2,30}")
_ADDRESS_RE = re.compile(
    r"\d+\s+[A-Z][a-zA-Z\s]+(Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Boulevard|Blvd|Lane|Ln|Court|Ct)\b"
)
_FULL_NAME_RE = re.compile(r"\b([A-Z][a-z]+)\s+([A-Z][a-z]+)\b")

_LOCATION_LAST_NAME_EXCEPTIONS = {
    "Houston",
    "Memorial",
    "Hermann",
    "Park",
    "Heights",
    "Downtown",
    "Midtown",
    "Montrose",
}


class PrivacyGate:
    """Apply mandatory privacy stripping rules and emit full audit decisions."""

    def filter(self, message: str, thread_id: str, role: str, **event_context: Any) -> tuple[str, list[dict]]:
        started = time.perf_counter()
        filtered = message or ""
        decisions: list[dict] = []
        db = event_context.get("db")
        safe_event_context = {
            key: value
            for key, value in event_context.items()
            if key != "db"
        }

        filtered, changed = self._apply_regex_rule(
            filtered,
            _PHONE_RE,
            replacement="[contact withheld]",
        )
        decisions.append(self._decision(rule="phone", changed=changed, field="phone_number"))

        filtered, changed = self._apply_regex_rule(filtered, _EMAIL_RE, replacement="")
        decisions.append(self._decision(rule="email", changed=changed, field="email_address"))

        filtered, changed = self._apply_regex_rule(filtered, _SOCIAL_RE, replacement="")
        decisions.append(self._decision(rule="social_handle", changed=changed, field="social_handle"))

        filtered, changed = self._strip_full_last_names(filtered)
        decisions.append(self._decision(rule="full_last_name", changed=changed, field="last_name"))

        filtered, changed = self._apply_regex_rule(
            filtered,
            _ADDRESS_RE,
            replacement="[location withheld until connected]",
        )
        decisions.append(self._decision(rule="street_address", changed=changed, field="street_address"))

        for decision in decisions:
            log_event(
                "privacy_gate_rule",
                {
                    "thread_id": thread_id,
                    "role": role,
                    "rule": decision["rule"],
                    "action": decision["action"],
                    "field_stripped": decision["field_stripped"],
                    "raw_value_type": "text",
                    **safe_event_context,
                },
                db=db,
                level="debug",
            )
            log_event(
                "privacy_gate_event",
                {
                    "thread_id": thread_id,
                    "message_role": role,
                    "rule_applied": decision["rule"],
                    "action": decision["action"],
                    "field_stripped": decision["field_stripped"],
                    **safe_event_context,
                },
                db=db,
                level="debug",
            )

        # Normalize extra spaces introduced by strips.
        filtered = re.sub(r"\s{2,}", " ", filtered).strip()
        log_event(
            "privacy_gate_summary",
            {
                "thread_id": thread_id,
                "role": role,
                "rules_checked": len(decisions),
                "fields_stripped": [
                    decision["field_stripped"]
                    for decision in decisions
                    if decision["action"] == "strip" and decision["field_stripped"]
                ],
                "strip_count": sum(1 for decision in decisions if decision["action"] == "strip"),
                "latency_ms": int((time.perf_counter() - started) * 1000),
                **safe_event_context,
            },
            db=db,
            level="debug",
        )
        return filtered, decisions

    def semantic_scan(
        self,
        message: str,
        thread_id: str,
        role: str,
        **event_context: Any,
    ) -> tuple[str, bool]:
        """Run the optional semantic privacy scan and redact the message when it flags contact info."""

        from anthropic import Anthropic

        db = event_context.get("db")
        safe_event_context = {
            key: value
            for key, value in event_context.items()
            if key != "db"
        }
        client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=50,
            system=(
                'You are a contact-info detector. Respond ONLY with JSON: '
                '{"contains_contact_info": true, "reason": "brief"} or '
                '{"contains_contact_info": false}'
            ),
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Does this message contain contact info - phone (including spelled out), "
                        "email, social handle, URL, or personal identifier? "
                        f"Message: {str(message or '')[:500]}"
                    ),
                }
            ],
        )
        result = json.loads(getattr(response.content[0], "text", "{}"))
        if result.get("contains_contact_info"):
            cleaned = "[Message redacted: potential contact information detected]"
            log_event(
                "privacy_gate_event",
                {
                    "thread_id": thread_id,
                    "message_role": role,
                    "rule_applied": "semantic_scan",
                    "action": "semantic_strip",
                    "field_stripped": "potential_contact_info",
                    "reason": result.get("reason", "unknown"),
                    **safe_event_context,
                },
                db=db,
                level="warning",
            )
            return cleaned, True
        return message, False

    @staticmethod
    def _apply_regex_rule(message: str, pattern: re.Pattern[str], replacement: str) -> tuple[str, bool]:
        updated, count = pattern.subn(replacement, message)
        return updated, count > 0

    def _strip_full_last_names(self, message: str) -> tuple[str, bool]:
        changed = False

        def _replace(match: re.Match[str]) -> str:
            nonlocal changed
            first, last = match.group(1), match.group(2)
            if last in _LOCATION_LAST_NAME_EXCEPTIONS:
                return match.group(0)
            changed = True
            return first

        updated = _FULL_NAME_RE.sub(_replace, message)
        return updated, changed

    @staticmethod
    def _decision(rule: str, changed: bool, field: str) -> dict:
        return {
            "rule": rule,
            "action": "strip" if changed else "pass",
            "field_stripped": field if changed else None,
        }


privacy_gate = PrivacyGate()
