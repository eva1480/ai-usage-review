"""The shape of a classification answer."""
from __future__ import annotations

ENUMS = {
    "work": ("implement", "investigate", "design", "review", "document",
             "coordinate", "tooling", "other"),
    "instructed_by": ("self", "claude"),
    "condition": ("explicit", "partial", "none"),
    "condition_via": ("prompt", "file", "issue", "skill"),
    "what": ("misread", "approach", "defect", "unverified"),
    "noticed_by": ("self", "claude", "reviewer", "system", "other"),
    "outcome": ("done", "partial", "not_done", "carried_over"),
}

# What an answer can say disagreed with the facts. It goes into the data file, so no free text
MISMATCH_KEYS = ("work", "condition_via", "deviations", "outcome")


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def _array(items: dict) -> dict:
    return {"type": "array", "items": items}


def _enum(values: tuple) -> dict:
    return {"type": "string", "enum": list(values)}


_INT = {"type": "integer"}

ANSWER_SCHEMA = _object({
    "requests": _array(_object({
        "first_turn": _INT,
        "last_turn": _INT,
        "work": _enum(ENUMS["work"]),
        "condition": _enum(ENUMS["condition"]),
        "condition_via": _array(_enum(ENUMS["condition_via"])),
        "deviations": _array(_object({
            "what": _enum(ENUMS["what"]),
            "noticed_by": _enum(ENUMS["noticed_by"]),
        })),
        "course_changes": _INT,
        "wording_fixes": _INT,
        "judgments": _object({
            "asked_reason": _INT,
            "asked_evidence": _INT,
            "added_own": _INT,
            "accepted": _INT,
        }),
        "outcome": _enum(ENUMS["outcome"]),
        "mismatches": _array(_enum(MISMATCH_KEYS)),
        "mismatch_reasons": _array({"type": "string"}),
    })),
})
