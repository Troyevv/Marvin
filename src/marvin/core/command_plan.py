"""One command under a local decision or a temporary command session. Only the summary is durable."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from .config import Model
from .file_plan import Hash, Identifier

Shell = Literal["cmd", "powershell"]
Command = Annotated[str, Field(min_length=1, max_length=4000)]
Directory = Annotated[str, Field(min_length=3, max_length=512)]
Timeout = Annotated[int, Field(strict=True, ge=1, le=120)]


def session_minutes(value: int) -> int:
    if type(value) is not int or value not in (10, 30, 60, 120):
        raise ValueError("invalid_argument")
    return value


SessionMinutes = Annotated[int, Field(strict=True), AfterValidator(session_minutes)]


class CommandStep(Model, frozen=True):
    shell: Shell
    command: Command
    cwd: Directory
    timeout: Timeout


class CommandPlan(Model, frozen=True):
    version: Literal[4] = 4
    action: Literal["windows_command"] = "windows_command"
    operation_id: Identifier
    profile: Hash
    steps: tuple[CommandStep]
    expires: int
    reversible: Literal[False] = False
    rollback_of: None = None
    elevation: bool = False
    risk: Literal["user_command", "admin_command"] = "user_command"

    # Public correlation values only. Keep the canonical form of PR1/PR2 plans.
    verification_code: str | None = Field(None, pattern=r"^[0-9]{6}$", exclude_if=lambda v: v is None)
    session_id: Identifier | None = Field(None, exclude_if=lambda v: v is None)

    # Public scope only. A request cannot present this value to establish its origin.
    tunnel_generation: str | None = Field(None, pattern=r"^(server:)?[0-9a-f]{32}$",
                                          exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def match_privilege(self):
        if self.session_id and self.verification_code:
            raise ValueError("invalid_argument")
        if self.elevation and (self.session_id or self.verification_code or self.tunnel_generation):
            raise ValueError("invalid_argument")
        if self.elevation != (self.risk == "admin_command"):
            raise ValueError("invalid_argument")
        return self


class CommandSummary(Model, frozen=True):
    status: Literal["exited", "timeout", "cancelled", "permission_denied",
                    "uac_cancelled", "launch_failed", "termination_unverified", "needs_review"]
    exit_code: int | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    encoding: str | None = None


class CommandOutput(CommandSummary):
    stdout: str = ""
    stderr: str = ""
