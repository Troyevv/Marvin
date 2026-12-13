"""Single, locally reviewed command. Only the summary is durable."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .config import Model
from .file_plan import Hash, Identifier

Shell = Literal["cmd", "powershell"]
Command = Annotated[str, Field(min_length=1, max_length=4000)]
Directory = Annotated[str, Field(min_length=3, max_length=512)]
Timeout = Annotated[int, Field(strict=True, ge=1, le=120)]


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

    @model_validator(mode="after")
    def match_privilege(self):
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
