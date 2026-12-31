"""Fast local desktop perception pipeline (Layer 0 AT-SPI + Layer 1 RapidOCR + diff cache)."""

from .screen_parser import CascadedDesktopPerception, FastScreenParser, compute_frame_dhash

__all__ = ["CascadedDesktopPerception", "FastScreenParser", "compute_frame_dhash"]
