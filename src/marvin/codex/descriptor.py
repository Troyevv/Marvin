from marvin.core.observations import EventKind, Facts
from marvin.core.contract import Manifest, Permission

from typing import Annotated
from pydantic import Field


class CompletionFacts(Facts):
    duration_seconds: Annotated[float, Field(ge=0,allow_inf_nan=False)] | None = None


SCHEMA = (
        0x4D5605,
        ((
            "CREATE TABLE turns (task TEXT PRIMARY KEY, session TEXT NOT NULL, thread TEXT, account TEXT NOT NULL, model TEXT NOT NULL, image INTEGER NOT NULL, created TEXT NOT NULL, result TEXT)",
            "CREATE INDEX turns_session ON turns(session)",
            "CREATE TABLE preferences (name TEXT PRIMARY KEY, value TEXT)",
        ),),
    )

DESCRIPTOR = Manifest("codex", 1, ("delegate", "single_image"), schema=SCHEMA, provider="marvin.codex.module",
    default_enabled=False, event_kinds=(
        EventKind("codex.task_completed", "development", "codex_observations", ("point",), CompletionFacts),
    ), permissions=(
        Permission("codex_observations", "Читать факты завершения задач Codex", "read"),
        Permission("codex", "Передавать задачи внешней модели OpenAI Codex", "delegate"),
    ), ui=("Codex", "Codex", "Делегирование задач и анализ изображений", "OPENAI", "codex-branch"))
