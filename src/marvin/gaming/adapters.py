"""Only trusted package code may register an executable projection."""

from .x4 import Adapter as X4

BUILTINS = {"x4": X4}
