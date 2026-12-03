from typing import Any


class AgentPluginError(Exception):
    """Base structured error with i18n error code and parameters."""

    def __init__(self, message: str, *, code: str = "internal_error", **params: Any) -> None:
        super().__init__(message)
        self.code = code
        self.params = params


class ApprovalNotFoundError(AgentPluginError):
    def __init__(self, approval_id: str) -> None:
        super().__init__(
            f"Approval '{approval_id}' not found",
            code="approval_not_found",
            approval_id=approval_id,
        )


class ApprovalAlreadyResolvedError(AgentPluginError):
    def __init__(self, approval_id: str, status: str) -> None:
        super().__init__(
            f"Approval '{approval_id}' is already {status}",
            code="approval_already_resolved",
            approval_id=approval_id,
            status=status,
        )


class ApprovalExpiredError(AgentPluginError):
    def __init__(self, approval_id: str) -> None:
        super().__init__(
            f"Approval '{approval_id}' has expired",
            code="approval_expired",
            approval_id=approval_id,
        )


class ApprovalScopeDeniedError(AgentPluginError):
    def __init__(self, approval_id: str) -> None:
        super().__init__(
            f"Cross-session approval '{approval_id}' requires uniagent.admin",
            code="approval_scope_denied",
            approval_id=approval_id,
        )


class ResumableAgentMissingError(AgentPluginError):
    def __init__(self, approval_id: str, key: str) -> None:
        super().__init__(
            f"Cannot resolve agent '{key}' for approval '{approval_id}'",
            code="resumable_agent_missing",
            approval_id=approval_id,
            key=key,
        )


class FileTooLargeError(AgentPluginError):
    def __init__(self, size: int, limit: int) -> None:
        super().__init__(
            f"File size ({size} bytes) exceeds limit ({limit} bytes)",
            code="file_too_large",
            size=size,
            limit=limit,
        )


class StdioMCPForbiddenError(AgentPluginError):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"Adding stdio MCP server '{name}' requires SUPERUSER permission",
            code="stdio_mcp_forbidden",
            name=name,
        )


class InvalidCommandArgError(AgentPluginError):
    def __init__(self, detail: str) -> None:
        super().__init__(
            detail,
            code="invalid_command_arg",
            detail=detail,
        )
