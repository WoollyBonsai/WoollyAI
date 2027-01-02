"""OS-agnostic Virtual Secretary / Intern system action adapters (screenshots, apps, docs, CUPS print, power)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .screen import ScreenCaptureAdapter, create_screen_adapter


@dataclass(slots=True)
class ActionOutcome:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class SystemActionsAdapter(ABC):
    @abstractmethod
    def capture_screenshot(
        self,
        copy_to_clipboard: bool = True,
        save_dir: Path | None = None,
        max_width: int = 2048,
    ) -> ActionOutcome:
        raise NotImplementedError

    @abstractmethod
    def open_item(self, target: str, kind: str = "auto") -> ActionOutcome:
        raise NotImplementedError

    @abstractmethod
    def read_document(self, path: Path, max_chars: int = 8000) -> ActionOutcome:
        raise NotImplementedError

    @abstractmethod
    def print_manage(
        self,
        action: str,
        file_path: Path | None = None,
        printer: str = "",
        copies: int = 1,
        page_range: str = "",
        job_id: str = "",
    ) -> ActionOutcome:
        raise NotImplementedError

    @abstractmethod
    def power_manage(self, action: str, profile: str = "") -> ActionOutcome:
        raise NotImplementedError


def extract_docx_text(path: Path, max_chars: int = 8000) -> str:
    """Extract paragraph text from a `.docx` archive cleanly using stdlib XML."""
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
            if texts:
                paragraphs.append("".join(texts))
    return "\n".join(paragraphs)[:max_chars]


class FedoraKDEActionsAdapter(SystemActionsAdapter):
    """Fedora Linux + KDE Plasma 6 concrete implementation for desktop secretary tasks."""

    DESKTOP_ALIASES = {
        "vscode": "com.microsoft.VSCode",
        "code": "com.microsoft.VSCode",
        "chrome": "google-chrome",
        "firefox": "org.mozilla.firefox",
        "dolphin": "org.kde.dolphin",
        "konsole": "org.kde.konsole",
        "terminal": "org.kde.konsole",
        "settings": "systemsettings",
        "virt-manager": "virt-manager",
        "vlc": "vlc",
        "discord": "discord",
        "gmail": "https://mail.google.com",
        "whatsapp": "https://web.whatsapp.com",
    }

    def __init__(self, screen_adapter: ScreenCaptureAdapter | None = None) -> None:
        self.screen = screen_adapter or create_screen_adapter("kwin_dbus")

    def capture_screenshot(
        self,
        copy_to_clipboard: bool = True,
        save_dir: Path | None = None,
        max_width: int = 2048,
    ) -> ActionOutcome:
        target_dir = save_dir or (Path.home() / "Pictures" / "WoollyCaptures")
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = target_dir / f"woolly_shot_{stamp}.png"

        frame = self.screen.capture_screen(max_width=max_width)
        png_bytes = frame.ensure_png_bytes()
        out_path.write_bytes(png_bytes)

        copied = False
        wl_copy = shutil.which("wl-copy")
        if copy_to_clipboard and wl_copy:
            proc = subprocess.run(
                [wl_copy, "--type", "image/png"],
                input=png_bytes,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=False,
            )
            copied = proc.returncode == 0

        return ActionOutcome(
            ok=True,
            exit_code=0,
            stdout=f"Saved screenshot ({frame.width}x{frame.height}) to {out_path}"
            + (" and copied PNG to clipboard (ready to Ctrl+V)." if copied else "."),
            metadata={"path": str(out_path), "copied_to_clipboard": copied, "width": frame.width, "height": frame.height},
        )

    @staticmethod
    def _find_desktop_id(query: str) -> str | None:
        low = query.strip().lower()
        if low in FedoraKDEActionsAdapter.DESKTOP_ALIASES and not FedoraKDEActionsAdapter.DESKTOP_ALIASES[low].startswith("http"):
            return FedoraKDEActionsAdapter.DESKTOP_ALIASES[low]
        search_dirs = [Path("/usr/share/applications"), Path.home() / ".local" / "share" / "applications"]
        for d in search_dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.desktop")):
                if low == p.stem.lower() or low in p.stem.lower():
                    return p.stem
        return None

    def open_item(self, target: str, kind: str = "auto") -> ActionOutcome:
        raw = target.strip()
        low = raw.lower()
        if low in self.DESKTOP_ALIASES and self.DESKTOP_ALIASES[low].startswith("http"):
            raw = self.DESKTOP_ALIASES[low]
            kind = "url"

        if kind == "url" or raw.startswith(("http://", "https://", "mailto:")):
            opener = shutil.which("xdg-open") or shutil.which("kioclient")
            if not opener:
                return ActionOutcome(False, 1, "", "Neither xdg-open nor kioclient found.")
            cmd = [opener, "exec", raw] if Path(opener).name == "kioclient" else [opener, raw]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return ActionOutcome(True, 0, f"Opened URL: {raw}")

        expanded = Path(os.path.expanduser(raw))
        if kind in ("path", "auto") and expanded.exists():
            opener = shutil.which("xdg-open") or shutil.which("kioclient")
            if not opener:
                return ActionOutcome(False, 1, "", "No file opener found.")
            cmd = [opener, "exec", str(expanded)] if Path(opener).name == "kioclient" else [opener, str(expanded)]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return ActionOutcome(True, 0, f"Opened path: {expanded}")

        desktop_id = self._find_desktop_id(raw)
        gtk_launch = shutil.which("gtk-launch")
        if desktop_id and gtk_launch:
            subprocess.Popen([gtk_launch, desktop_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return ActionOutcome(True, 0, f"Launched app: {desktop_id}")

        exe = shutil.which(raw)
        if exe:
            subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return ActionOutcome(True, 0, f"Launched binary: {exe}")

        return ActionOutcome(False, 1, "", f"Could not resolve app, file, or URL: '{target}'")

    def read_document(self, path: Path, max_chars: int = 8000) -> ActionOutcome:
        if not path.is_file():
            return ActionOutcome(False, 1, "", f"File not found: {path}")
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            pdftotext = shutil.which("pdftotext")
            if not pdftotext:
                return ActionOutcome(False, 1, "", "pdftotext not found to parse PDF files.")
            proc = subprocess.run([pdftotext, "-layout", str(path), "-"], capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                return ActionOutcome(False, proc.returncode, "", proc.stderr.strip() or "pdftotext failed")
            txt = proc.stdout.strip()[:max_chars]
            return ActionOutcome(True, 0, txt or "(PDF contained no selectable text; try OCR via desktop_observe)")
        if suffix == ".docx":
            try:
                txt = extract_docx_text(path, max_chars=max_chars)
                return ActionOutcome(True, 0, txt or "(Empty .docx document)")
            except Exception as exc:
                return ActionOutcome(False, 1, "", f"Failed reading .docx: {exc}")

        txt = path.read_text(encoding="utf-8", errors="replace")[:max_chars]
        return ActionOutcome(True, 0, txt)

    def print_manage(
        self,
        action: str,
        file_path: Path | None = None,
        printer: str = "",
        copies: int = 1,
        page_range: str = "",
        job_id: str = "",
    ) -> ActionOutcome:
        if action == "status":
            lpstat = shutil.which("lpstat")
            if not lpstat:
                return ActionOutcome(False, 1, "", "CUPS lpstat not found.")
            proc = subprocess.run([lpstat, "-p", "-d"], capture_output=True, text=True, check=False)
            return ActionOutcome(proc.returncode == 0, proc.returncode, proc.stdout.strip() or "No printers.", proc.stderr.strip())

        if action == "list_jobs":
            lpstat = shutil.which("lpstat")
            if not lpstat:
                return ActionOutcome(False, 1, "", "CUPS lpstat not found.")
            proc = subprocess.run([lpstat, "-o"], capture_output=True, text=True, check=False)
            return ActionOutcome(proc.returncode == 0, proc.returncode, proc.stdout.strip() or "No active print jobs.", proc.stderr.strip())

        if action == "print_file":
            lp_bin = shutil.which("lp")
            if not lp_bin:
                return ActionOutcome(False, 1, "", "CUPS lp binary not found.")
            if file_path is None or not file_path.is_file():
                return ActionOutcome(False, 1, "", f"Printable file not found: {file_path}")
            cmd = [lp_bin]
            if printer.strip():
                cmd.extend(["-d", printer.strip()])
            if copies > 1:
                cmd.extend(["-n", str(max(1, min(50, copies)))])
            if page_range.strip() and re.match(r"^[0-9,\-]+$", page_range.strip()):
                cmd.extend(["-P", page_range.strip()])
            cmd.append(str(file_path))
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            return ActionOutcome(proc.returncode == 0, proc.returncode, proc.stdout.strip(), proc.stderr.strip())

        if action == "cancel_job":
            cancel_bin = shutil.which("cancel")
            if not cancel_bin:
                return ActionOutcome(False, 1, "", "CUPS cancel binary not found.")
            if not job_id.strip():
                return ActionOutcome(False, 1, "", "job_id is required to cancel a print job.")
            proc = subprocess.run([cancel_bin, job_id.strip()], capture_output=True, text=True, check=False)
            return ActionOutcome(proc.returncode == 0, proc.returncode, proc.stdout.strip() or f"Cancelled job {job_id}", proc.stderr.strip())

        return ActionOutcome(False, 1, "", f"Unsupported print action: {action}")

    def power_manage(self, action: str, profile: str = "") -> ActionOutcome:
        gdbus = shutil.which("gdbus")
        if action == "get":
            active = "unknown"
            if gdbus:
                proc = subprocess.run(
                    [
                        gdbus, "call", "--system",
                        "--dest", "net.hadess.PowerProfiles",
                        "--object-path", "/net/hadess/PowerProfiles",
                        "--method", "org.freedesktop.DBus.Properties.Get",
                        "net.hadess.PowerProfiles", "ActiveProfile",
                    ],
                    capture_output=True, text=True, check=False,
                )
                if proc.returncode == 0:
                    active = proc.stdout.strip()
            return ActionOutcome(True, 0, f"Active power profile: {active}")

        if action == "set_profile":
            clean = profile.strip().lower()
            if clean not in ("power-saver", "balanced", "performance"):
                return ActionOutcome(False, 1, "", "Profile must be power-saver, balanced, or performance.")
            if not gdbus:
                return ActionOutcome(False, 1, "", "gdbus not available to set power profile.")
            proc = subprocess.run(
                [
                    gdbus, "call", "--system",
                    "--dest", "net.hadess.PowerProfiles",
                    "--object-path", "/net/hadess/PowerProfiles",
                    "--method", "org.freedesktop.DBus.Properties.Set",
                    "net.hadess.PowerProfiles", "ActiveProfile", f"<'{clean}'>",
                ],
                capture_output=True, text=True, check=False,
            )
            if proc.returncode != 0:
                return ActionOutcome(False, proc.returncode, "", proc.stderr.strip() or "Failed switching profile")
            return ActionOutcome(True, 0, f"Switched Fedora power profile to '{clean}'.")

        if action == "lock_screen":
            loginctl = shutil.which("loginctl")
            if not loginctl:
                return ActionOutcome(False, 1, "", "loginctl not found.")
            proc = subprocess.run([loginctl, "lock-session"], capture_output=True, text=True, check=False)
            return ActionOutcome(proc.returncode == 0, proc.returncode, "Session screen locked." if proc.returncode == 0 else "", proc.stderr.strip())

        return ActionOutcome(False, 1, "", f"Unsupported power action: {action}")


class MockSystemActionsAdapter(SystemActionsAdapter):
    """Deterministic Secretary / Intern adapter for headless automated tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.power_profile = "balanced"

    def capture_screenshot(
        self,
        copy_to_clipboard: bool = True,
        save_dir: Path | None = None,
        max_width: int = 2048,
    ) -> ActionOutcome:
        target = (save_dir or Path("/tmp")) / "mock_shot.png"
        self.calls.append(("screenshot", {"copy": copy_to_clipboard, "max_width": max_width}))
        return ActionOutcome(True, 0, f"Saved screenshot to {target}", metadata={"path": str(target), "copied_to_clipboard": copy_to_clipboard})

    def open_item(self, target: str, kind: str = "auto") -> ActionOutcome:
        self.calls.append(("open_item", {"target": target, "kind": kind}))
        return ActionOutcome(True, 0, f"Opened ({kind}): {target}")

    def read_document(self, path: Path, max_chars: int = 8000) -> ActionOutcome:
        self.calls.append(("read_document", {"path": str(path)}))
        if path.suffix.lower() == ".docx" and path.is_file():
            return ActionOutcome(True, 0, extract_docx_text(path, max_chars=max_chars))
        if path.is_file():
            return ActionOutcome(True, 0, path.read_text(encoding="utf-8", errors="replace")[:max_chars])
        return ActionOutcome(False, 1, "", f"Missing file: {path}")

    def print_manage(
        self,
        action: str,
        file_path: Path | None = None,
        printer: str = "",
        copies: int = 1,
        page_range: str = "",
        job_id: str = "",
    ) -> ActionOutcome:
        self.calls.append(("print_manage", {"action": action, "file": str(file_path), "printer": printer, "copies": copies, "job_id": job_id}))
        if action == "status":
            return ActionOutcome(True, 0, "printer HP_LaserJet_1020 idle")
        if action == "list_jobs":
            return ActionOutcome(True, 0, "HP_LaserJet_1020-42 woolly 1024")
        if action == "print_file":
            return ActionOutcome(True, 0, f"Queued {file_path} on {printer or 'HP_LaserJet_1020'} ({copies}x)")
        if action == "cancel_job":
            return ActionOutcome(True, 0, f"Cancelled job {job_id}")
        return ActionOutcome(False, 1, "", "Unknown print action")

    def power_manage(self, action: str, profile: str = "") -> ActionOutcome:
        self.calls.append(("power_manage", {"action": action, "profile": profile}))
        if action == "get":
            return ActionOutcome(True, 0, f"Active power profile: {self.power_profile}")
        if action == "set_profile":
            if profile not in ("power-saver", "balanced", "performance"):
                return ActionOutcome(False, 1, "", "Invalid profile")
            self.power_profile = profile
            return ActionOutcome(True, 0, f"Switched Fedora power profile to '{profile}'.")
        if action == "lock_screen":
            return ActionOutcome(True, 0, "Session screen locked.")
        return ActionOutcome(False, 1, "", "Unknown power action")
