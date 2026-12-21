"""Local, versioned presentation preferences. Never stores session grants or secrets."""

from typing import Literal
from pydantic import Field, field_validator, model_validator
from marvin.core.config import Model
from .flight_hotkey import normalize_hotkey


class Preferences(Model):
    version: Literal[1] = 1
    mediaHotkey: str = Field("Ctrl+Alt+P", max_length=64)
    mediaNext: str = Field("Ctrl+Alt+Right", max_length=64)
    mediaPrevious: str = Field("Ctrl+Alt+Left", max_length=64)
    mediaToggle: str = Field("Ctrl+Alt+Space", max_length=64)
    mediaLouder: str = Field("Ctrl+Alt+Up", max_length=64)
    mediaQuieter: str = Field("Ctrl+Alt+Down", max_length=64)
    mediaMute: str = Field("", max_length=64)
    mediaToastAnchor: int = Field(2, ge=0, le=8)
    mediaPlayerAnchor: int = Field(2, ge=0, le=8)
    mediaToastSize: int = Field(100, ge=75, le=150)
    mediaPlayerSize: int = Field(100, ge=75, le=150)
    mediaOpacity: int = Field(92, ge=85, le=100)
    mediaSeconds: Literal[0, 3, 5, 8, 10] = 5
    mediaMotion: bool = True
    mediaPlayerVolumeOSD: bool = True
    mediaSystemVolumeOSD: bool = False

    @model_validator(mode="before")
    @classmethod
    def retire_endpoint_osd_default(cls, values):
        # acceptance.1115 persisted the old system-only switch as True
        # even when the owner had never opted into a second indicator.
        if isinstance(values, dict) and "mediaVolumeOSD" in values:
            return {k: v for k, v in values.items() if k != "mediaVolumeOSD"}
        return values

    mediaGames: bool = True
    mediaPalette: Literal[0, 1, 2] = 0
    mediaScreen: str = Field("", max_length=256)
    exoEnabled: bool = True
    exoScale: int = Field(100, ge=75, le=150, multiple_of=5)
    exoOpacity: int = Field(95, ge=45, le=100, multiple_of=5)
    exoCorner: Literal[0, 1, 2, 3] = 0
    exoSound: bool = False
    gameAssistantRoute: Literal["codex", "dot"] = "codex"
    gameAssistantKey: str = Field("Ctrl+Shift+F8", max_length=64)
    gameAssistantAnchor: int = Field(0, ge=0, le=8)
    gameAssistantScale: int = Field(100, ge=75, le=150, multiple_of=5)
    gameAssistantOpacity: int = Field(78, ge=45, le=100)
    gameAssistantSeconds: Literal[0, 5, 10, 15, 30, 60] = 15
    gameplayEnabled: bool = True
    gameplayQuiet: bool = False
    gameplaySeconds: Literal[3, 5, 10] = 5
    gameplayInherit: bool = True
    gameplayHotkey: str = Field("Ctrl+F10", max_length=64)

    @field_validator("gameAssistantKey")
    @classmethod
    def canonical_assistant_hotkey(cls, value):
        return normalize_hotkey(value, allow_function=True)

    @field_validator("gameplayHotkey")
    @classmethod
    def canonical_gameplay_hotkey(cls, value):
        return normalize_hotkey(value)

    @model_validator(mode="before")
    @classmethod
    def preserve_old_hud_position(cls, values):
        if isinstance(values, dict) and "gameplayInherit" not in values and values.get("gameplayAnchor", 2) != 2:
            return dict(values, gameplayInherit=False)
        return values

    gameplayAnchor: int = Field(2, ge=0, le=8)
    gameplayFuel: int = Field(2, ge=1, le=10)
    gameplayHull: int = Field(40, ge=10, le=90)
    gameplayCategories: list[Literal["missions", "navigation", "warnings", "combat", "inventory", "exploration", "station", "commander"]] = Field(
        default_factory=lambda: ["missions", "navigation", "warnings", "combat", "inventory", "exploration", "station", "commander"], max_length=8)
    petPresentation: Literal["pet", "waveform", "off"] = "pet"
    petCharacter: Literal["koda", "iva", "orbi", "nimi", "sol", "mira", "rin", "sei"] = "koda"
    petSize: Literal[96, 144, 192] = 192
    assistant: Literal["marvin", "covas"] = "marvin"
    effectIntensity: int = Field(100, ge=30, le=150)
    sound: bool = False
    volume: int = Field(60, ge=0, le=100)
    startHidden: bool = False
    dnd: bool = False
    animations: bool = True
    typingEnabled: bool = True
    typingSpeed: int = Field(90, ge=20, le=240)
    duration: int = Field(18, ge=3, le=120)
    heightMode: Literal["auto", "fixed"] = "auto"
    maxHeightPercent: int = Field(60, ge=20, le=90)
    widthMode: Literal["fixed", "adaptive"] = "fixed"
    width: int = Field(490, ge=320, le=800)
    anchor: int = Field(0, ge=0, le=8)
    offset: int = Field(20, ge=0, le=100)
    opacity: int = Field(96, ge=60, le=100)
    font: int = Field(16, ge=15, le=24)
    screen: str = Field("", max_length=256)
    scale: int = Field(100, ge=85, le=150)
    hotkey: Literal["Ctrl+Alt+Pause", "Ctrl+Alt+F12"] = "Ctrl+Alt+Pause"
