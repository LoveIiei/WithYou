"""LangChain tools available to the assistant."""

from tools.general import GENERAL_TOOLS
from tools.desktop_control import DESKTOP_TOOLS

ALL_TOOLS = GENERAL_TOOLS + DESKTOP_TOOLS

__all__ = ["ALL_TOOLS"]
