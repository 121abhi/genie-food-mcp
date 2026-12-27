from typing import Any


class DomainError(Exception):
    """A business-rule failure with a stable machine-readable code.

    REST turns it into {"error": {...}} with `status`; MCP tools (Day 2) return the same
    object as a structured tool error so the agent can branch on `code`.
    """

    def __init__(self, code: str, message: str, status: int = 400, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}
