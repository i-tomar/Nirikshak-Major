"""Small security helpers shared by export and object-authorization code."""

from fastapi import HTTPException


def neutralize_spreadsheet_formula(value: object) -> str:
    """Prefix formula-leading CSV cells so spreadsheet software treats them as text."""
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def require_case_access(
    user_id: str,
    owner_id: str,
    assigned_user_ids: set[str] | frozenset[str],
) -> None:
    """Enforce case ownership/assignment before Phase 10 adds case persistence."""
    if user_id != owner_id and user_id not in assigned_user_ids:
        raise HTTPException(status_code=404, detail="Case not found")
