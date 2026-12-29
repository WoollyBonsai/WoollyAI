"""Factory for selecting the appropriate OS AudioBackend."""

from __future__ import annotations

from .base import AudioBackend
from .mock_backend import MockAudioBackend
from .pipewire_backend import PipeWireNativeBackend
from .sounddevice_backend import SoundDeviceBackend


def create_audio_backend(preference: str = "auto") -> AudioBackend:
    pref = preference.lower().strip()
    if pref == "mock":
        return MockAudioBackend()
    if pref == "pipewire":
        if PipeWireNativeBackend.is_available():
            return PipeWireNativeBackend()
        raise RuntimeError("PipeWire audio backend requested but pw-record/arecord not found.")
    if pref == "sounddevice":
        if SoundDeviceBackend.is_available():
            return SoundDeviceBackend()
        raise RuntimeError("sounddevice audio backend requested but package is not installed.")
    # auto: prefer PipeWire native on Linux if available, else sounddevice, else mock
    if PipeWireNativeBackend.is_available():
        return PipeWireNativeBackend()
    if SoundDeviceBackend.is_available():
        return SoundDeviceBackend()
    return MockAudioBackend()
