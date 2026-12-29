"""Abstract TTS provider interface (`disabled` by default until Segment 1 custom TTS is plugged in)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class TTSProvider(ABC):
    name: str = "abstract"

    @property
    @abstractmethod
    def enabled(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def synthesize_and_play(self, text: str) -> Path | None:
        """Synthesize spoken output using custom voice weights and play via OS audio adapter."""
        raise NotImplementedError


class DisabledTTSProvider(TTSProvider):
    name = "disabled"

    @property
    def enabled(self) -> bool:
        return False

    async def synthesize_and_play(self, text: str) -> Path | None:  # noqa: ARG002
        return None
