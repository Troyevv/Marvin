"""Local, versioned presentation preferences. Never stores session grants or secrets."""

from typing import Literal
from pydantic import Field
from marvin.core.config import Model


class Preferences(Model):
    version: Literal[1] = 1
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
