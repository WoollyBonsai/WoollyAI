"""Three-tier Safety Gate classifier strictly enforcing Tier 0 / Tier 1 / Tier 2 rules."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path

from .ast_parser import ParseError, ParsedCommand, ParsedPipeline, Redirection, ShellASTParser


class SafetyTier(IntEnum):
    TIER_0_AUTO = 0      # Read-only allowlist -> auto-run
    TIER_1_CONFIRM = 1   # Soft confirmation (workspace writes, git commit, user installs)
    TIER_2_CRITICAL = 2  # Mandatory blocking confirmation (sudo, destructive, system mutation, pipe-to-shell)


@dataclass(slots=True)
class SafetyDecision:
    tier: SafetyTier
    command: str
    cwd: str
    reason: str
    risk_label: str
    explanation: str
    requires_elevation: bool = False
    elevated_argv: list[str] = field(default_factory=list)
    parsed_commands: list[str] = field(default_factory=list)

    @property
    def auto_run(self) -> bool:
        return self.tier == SafetyTier.TIER_0_AUTO


# Tier 0 read-only allowlist (base command names)
TIER0_SIMPLE_ALLOWLIST = {
    "ls", "pwd", "cat", "head", "tail", "grep", "egrep", "fgrep", "rg",
    "ps", "df", "free", "uname", "uptime", "nvidia-smi",
    "echo", "printf", "wc", "sort", "uniq", "cut", "tr", "date",
    "which", "command", "whoami", "id", "hostname", "stat", "du", "ss",
    "lscpu", "lsblk", "sensors", "pactl", "file", "basename", "dirname",
    "realpath", "readlink", "true", "false",
}

GIT_TIER0_SUBCOMMANDS = {"status", "diff", "log", "branch", "show", "rev-parse", "remote", "tag", "describe"}
GIT_TIER1_SUBCOMMANDS = {"add", "commit", "switch", "checkout", "restore", "stash", "fetch"}

SYSTEMCTL_TIER0_SUBCOMMANDS = {"status", "is-active", "is-enabled", "list-units", "list-unit-files", "show"}
SYSTEMCTL_TIER2_SUBCOMMANDS = {
    "start", "stop", "restart", "reload", "enable", "disable", "mask", "unmask",
    "daemon-reload", "isolate", "reboot", "poweroff", "halt",
}

PRIVILEGE_WRAPPERS = {"sudo", "su", "pkexec", "doas"}
SHELL_INTERPRETERS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"}
NETWORK_FETCHERS = {"curl", "wget", "fetch", "http", "xh"}

TIER2_DESTRUCTIVE = {
    "rm", "rmdir", "dd", "mkfs", "mkfs.ext4", "mkfs.xfs", "mkfs.btrfs", "mkfs.vfat",
    "fdisk", "parted", "gdisk", "wipefs", "shred", "truncate",
    "kill", "pkill", "killall", "reboot", "shutdown", "poweroff", "halt", "init",
    "firewall-cmd", "ufw", "iptables", "ip6tables", "nft", "crontab",
    "useradd", "userdel", "usermod", "groupadd", "passwd", "visudo",
    "dnf", "yum", "apt", "apt-get", "pacman", "zypper", "rpm",
    "mount", "umount", "losetup", "modprobe", "insmod", "rmmod",
}

PASS_THROUGH_WRAPPERS = {"env", "nohup", "nice", "ionice", "stdbuf", "command", "time"}


class SafetyGate:
    """Deterministic shell command risk evaluator sitting strictly outside the LLM."""

    def __init__(self, allowed_workspaces: list[Path] | None = None) -> None:
        self.parser = ShellASTParser()
        self.allowed_workspaces = [p.resolve() for p in (allowed_workspaces or [Path.cwd().resolve()])]

    def _is_within_workspace(self, raw_path: str, cwd: Path) -> bool:
        if raw_path in ("/dev/null", "-"):
            return True
        if raw_path.startswith("&"):
            return True
        # Expand ~ safely
        expanded = os.path.expanduser(raw_path)
        candidate = Path(expanded)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        try:
            resolved = candidate.resolve()
        except Exception:
            return False
        return any(resolved == ws or ws in resolved.parents for ws in self.allowed_workspaces)

    def evaluate(self, command: str, cwd: str | Path | None = None) -> SafetyDecision:
        cwd_path = Path(cwd).resolve() if cwd else self.allowed_workspaces[0]
        try:
            ast = self.parser.parse(command)
        except ParseError as exc:
            return SafetyDecision(
                tier=SafetyTier.TIER_2_CRITICAL,
                command=command,
                cwd=str(cwd_path),
                reason=f"Shell syntax parse failure (fail-closed): {exc}",
                risk_label="TIER 2 — UNPARSABLE / CRITICAL",
                explanation="Command could not be safely parsed and requires explicit approval or denial.",
            )

        decisions: list[SafetyDecision] = []
        self._inspect_pipeline(ast, cwd_path, decisions)

        if not decisions:
            return SafetyDecision(
                tier=SafetyTier.TIER_2_CRITICAL,
                command=command,
                cwd=str(cwd_path),
                reason="No inspectable command nodes found",
                risk_label="TIER 2 — UNKNOWN COMMAND",
                explanation="Command produced no verifiable AST nodes.",
            )

        worst = max(decisions, key=lambda d: int(d.tier))
        all_cmds = [c for d in decisions for c in d.parsed_commands]
        requires_elev = any(d.requires_elevation for d in decisions)
        elevated_argv = next((d.elevated_argv for d in decisions if d.elevated_argv), [])

        return SafetyDecision(
            tier=worst.tier,
            command=command,
            cwd=str(cwd_path),
            reason=worst.reason,
            risk_label=worst.risk_label,
            explanation=worst.explanation,
            requires_elevation=requires_elev,
            elevated_argv=elevated_argv,
            parsed_commands=all_cmds,
        )

    def _inspect_pipeline(self, pipe: ParsedPipeline, cwd: Path, out: list[SafetyDecision]) -> None:
        # Detect remote pipe-to-shell across pipeline segments (e.g. `curl ... | bash`)
        for idx in range(len(pipe.commands) - 1):
            op = pipe.operators[idx] if idx < len(pipe.operators) else ""
            if op in ("|", "|&"):
                left = self._base_cmd(pipe.commands[idx].argv)
                right = self._base_cmd(pipe.commands[idx + 1].argv)
                if left in NETWORK_FETCHERS and right in (SHELL_INTERPRETERS | {"python", "python3", "perl", "ruby"}):
                    out.append(
                        SafetyDecision(
                            tier=SafetyTier.TIER_2_CRITICAL,
                            command=" ".join(pipe.commands[idx].argv),
                            cwd=str(cwd),
                            reason=f"Remote pipe-to-shell detected ({left} | {right})",
                            risk_label="TIER 2 — REMOTE PIPE-TO-SHELL",
                            explanation=f"Downloads remote content with {left} and executes it directly in {right}.",
                            parsed_commands=[left, right],
                        )
                    )

        for cmd in pipe.commands:
            self._inspect_command(cmd, cwd, out)

    @staticmethod
    def _base_cmd(argv: list[str]) -> str:
        if not argv:
            return ""
        return Path(argv[0]).name

    def _inspect_command(self, cmd: ParsedCommand, cwd: Path, out: list[SafetyDecision]) -> None:
        # First inspect any embedded command/process substitutions
        for sub_pipe in cmd.embedded_commands:
            self._inspect_pipeline(sub_pipe, cwd, out)

        # Inspect redirections
        for redir in cmd.redirections:
            self._inspect_redirection(redir, cwd, out)

        if not cmd.argv or cmd.argv[0] in ("__subshell__", "__group__"):
            return

        argv = cmd.argv
        base = self._base_cmd(argv)

        # Privilege escalation wrappers (`sudo`, `su`, `pkexec`, `doas`)
        if base in PRIVILEGE_WRAPPERS:
            stripped = self._strip_wrapper_flags(argv[1:])
            if stripped:
                # Also recursively classify inner command so full risk reason is clear
                inner_dec = self.evaluate(" ".join(stripped), cwd=cwd)
                reason = f"Privilege escalation via '{base}' wrapping '{' '.join(stripped[:3])}' ({inner_dec.reason})"
            else:
                reason = f"Privilege escalation command '{base}'"
            out.append(
                SafetyDecision(
                    tier=SafetyTier.TIER_2_CRITICAL,
                    command=" ".join(argv),
                    cwd=str(cwd),
                    reason=reason,
                    risk_label="TIER 2 — SUDO / PRIVILEGE ESCALATION",
                    explanation=f"Requests administrator privileges via {base} (executed through native OS elevation if approved).",
                    requires_elevation=True,
                    elevated_argv=stripped if (base == "sudo" and stripped) else argv,
                    parsed_commands=[base],
                )
            )
            return

        # Pass-through wrappers (`env`, `nohup`, `nice`, `timeout`, ...)
        if base in PASS_THROUGH_WRAPPERS:
            inner_argv = self._unwrap_passthrough(base, argv[1:])
            if inner_argv:
                self._inspect_command(ParsedCommand(argv=inner_argv), cwd, out)
                return

        # `xargs <cmd>` wrapper
        if base == "xargs":
            inner_argv = self._strip_wrapper_flags(argv[1:])
            if not inner_argv:
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, "xargs without explicit command"))
            else:
                self._inspect_command(ParsedCommand(argv=inner_argv), cwd, out)
            return

        # Shell `-c` wrappers (`sh -c "..."`, `bash -c "..."`, etc.)
        if base in SHELL_INTERPRETERS:
            script_arg = self._extract_dash_c(argv[1:])
            if script_arg is not None:
                inner = self.evaluate(script_arg, cwd=cwd)
                # Executing bash -c on anything Tier 1+ keeps at least that tier; Tier 0 inside bash -c -> Tier 1
                tier = max(inner.tier, SafetyTier.TIER_1_CONFIRM) if inner.tier > SafetyTier.TIER_0_AUTO else SafetyTier.TIER_0_AUTO
                out.append(
                    SafetyDecision(
                        tier=tier,
                        command=" ".join(argv),
                        cwd=str(cwd),
                        reason=f"Shell '{base} -c' wrapper: {inner.reason}",
                        risk_label=self._label_for_tier(tier),
                        explanation=inner.explanation,
                        requires_elevation=inner.requires_elevation,
                        elevated_argv=inner.elevated_argv,
                        parsed_commands=[base, *inner.parsed_commands],
                    )
                )
                return
            out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Interactive/scripted shell '{base}'"))
            return

        # Inline script execution (`python -c`, `perl -e`, `node -e`)
        if base in ("python", "python3", "perl", "ruby", "node") and any(a in ("-c", "-e") for a in argv[1:]):
            out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Inline code execution via '{base}'"))
            return

        # Destructive / system-altering commands
        if base in TIER2_DESTRUCTIVE:
            out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Destructive or system-altering command '{base}'"))
            return

        if base in ("chmod", "chown", "chgrp"):
            if "-R" in argv[1:] or "--recursive" in argv[1:]:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Recursive permission/ownership change '{base} -R'"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, f"Permission change '{base}'"))
            return

        if base == "mv":
            # Moving files can overwrite targets or escape workspace -> Tier 2 if outside workspace or -f
            targets = [a for a in argv[1:] if not a.startswith("-")]
            if targets and all(self._is_within_workspace(t, cwd) for t in targets) and "-f" not in argv[1:]:
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, "Workspace file move/rename"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, "Potentially destructive/external 'mv'"))
            return

        # `find` — Tier 0 ONLY without -delete/-exec/-execdir/-ok/-okdir
        if base == "find":
            dangerous_find = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls", "-fprint", "-fprintf"}
            hit = [a for a in argv[1:] if a in dangerous_find]
            if hit:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"'find' uses dangerous action {hit[0]}"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, "Read-only directory traversal via 'find'"))
            return

        # `ip` — Tier 0 only for addr/link/route inspection
        if base == "ip":
            args_no_flags = [a for a in argv[1:] if not a.startswith("-")]
            sub = args_no_flags[0] if args_no_flags else "addr"
            if sub in ("addr", "a", "address", "route", "r", "link", "neigh"):
                if any(mut in args_no_flags for mut in ("add", "del", "delete", "set", "flush", "change")):
                    out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Network configuration change 'ip {' '.join(args_no_flags)}'"))
                else:
                    out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, "Read-only network interface inspection"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Network subcommand 'ip {sub}'"))
            return

        # `git`
        if base == "git":
            sub = next((a for a in argv[1:] if not a.startswith("-")), "")
            if sub in GIT_TIER0_SUBCOMMANDS:
                out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, f"Read-only git inspection ('git {sub}')"))
            elif sub in GIT_TIER1_SUBCOMMANDS:
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, f"Workspace git write ('git {sub}')"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Potentially destructive/remote git operation ('git {sub}')"))
            return

        # `systemctl`
        if base == "systemctl":
            sub = next((a for a in argv[1:] if not a.startswith("-")), "")
            if sub in SYSTEMCTL_TIER0_SUBCOMMANDS:
                out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, f"Read-only service inspection ('systemctl {sub}')"))
            elif sub in SYSTEMCTL_TIER2_SUBCOMMANDS:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"System service mutation ('systemctl {sub}')"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Unallowlisted systemctl action ('{sub}')"))
            return

        # Workspace write commands (`mkdir`, `touch`, `cp`, `tee`)
        if base in ("mkdir", "touch", "cp", "tee"):
            paths = [a for a in argv[1:] if not a.startswith("-")]
            if paths and all(self._is_within_workspace(p, cwd) for p in paths):
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, f"Workspace file write via '{base}'"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Write outside allowed workspace via '{base}'"))
            return

        # User-local package installs (`pip`, `uv`)
        if base in ("pip", "pip3", "uv"):
            out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, f"User-local package operation '{base}'"))
            return

        # Simple Tier 0 read-only allowlist
        if base in TIER0_SIMPLE_ALLOWLIST:
            # Special case: `sed -i` mutates files
            if base == "sed" and any(a == "-i" or a.startswith("-i") for a in argv[1:]):
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, "In-place file edit via 'sed -i'"))
                return
            out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, f"Read-only allowlisted command '{base}'"))
            return

        if base == "sed":
            if any(a == "-i" or a.startswith("-i") for a in argv[1:]):
                out.append(self._make_decision(SafetyTier.TIER_1_CONFIRM, argv, cwd, "In-place file edit via 'sed -i'"))
            else:
                out.append(self._make_decision(SafetyTier.TIER_0_AUTO, argv, cwd, "Read-only stream filter 'sed'"))
            return

        # Default-deny: any unknown command requires explicit confirmation (Tier 2 if system-looking, Tier 1 otherwise)
        out.append(self._make_decision(SafetyTier.TIER_2_CRITICAL, argv, cwd, f"Command '{base}' is not in the read-only allowlist"))

    def _inspect_redirection(self, redir: Redirection, cwd: Path, out: list[SafetyDecision]) -> None:
        if redir.op == "<":
            return
        if self._is_within_workspace(redir.target, cwd):
            out.append(
                SafetyDecision(
                    tier=SafetyTier.TIER_1_CONFIRM,
                    command=f"{redir.op} {redir.target}",
                    cwd=str(cwd),
                    reason=f"Output redirection writes inside allowed workspace ({redir.target})",
                    risk_label="TIER 1 — WORKSPACE WRITE",
                    explanation=f"Writes command output to {redir.target} inside an allowed workspace.",
                    parsed_commands=[f"redir:{redir.op}"],
                )
            )
        else:
            out.append(
                SafetyDecision(
                    tier=SafetyTier.TIER_2_CRITICAL,
                    command=f"{redir.op} {redir.target}",
                    cwd=str(cwd),
                    reason=f"Output redirection targets path outside allowed workspaces ({redir.target})",
                    risk_label="TIER 2 — EXTERNAL FILE WRITE",
                    explanation=f"Attempts to write to {redir.target} outside your configured workspace directories.",
                    parsed_commands=[f"redir:{redir.op}"],
                )
            )

    @staticmethod
    def _strip_wrapper_flags(args: list[str]) -> list[str]:
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                return args[i + 1 :]
            if a.startswith("-"):
                i += 1
                # flags that take an argument in sudo/xargs/env
                if a in ("-u", "-g", "-C", "-I", "-L", "-n", "-P", "-d") and i < len(args):
                    i += 1
                continue
            return args[i:]
        return []

    @staticmethod
    def _unwrap_passthrough(base: str, args: list[str]) -> list[str]:
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                return args[i + 1 :]
            if base == "env" and "=" in a and not a.startswith("-"):
                i += 1
                continue
            if a.startswith("-"):
                i += 1
                if base in ("timeout", "nice", "ionice", "env") and a in ("-n", "-k", "-s", "-u", "-C") and i < len(args):
                    i += 1
                continue
            if base == "timeout" and a.replace(".", "", 1).rstrip("smhd").isdigit():
                i += 1
                continue
            return args[i:]
        return []

    @staticmethod
    def _extract_dash_c(args: list[str]) -> str | None:
        for idx, a in enumerate(args):
            if a == "-c" or (a.startswith("-") and "c" in a[1:] and not a.startswith("--")):
                if idx + 1 < len(args):
                    return args[idx + 1]
        return None

    @staticmethod
    def _label_for_tier(tier: SafetyTier) -> str:
        if tier == SafetyTier.TIER_0_AUTO:
            return "TIER 0 — SAFE READ-ONLY"
        if tier == SafetyTier.TIER_1_CONFIRM:
            return "TIER 1 — WORKSPACE WRITE"
        return "TIER 2 — SUDO / POTENTIAL HARM"

    def _make_decision(self, tier: SafetyTier, argv: list[str], cwd: Path, reason: str) -> SafetyDecision:
        base = self._base_cmd(argv)
        expl = {
            SafetyTier.TIER_0_AUTO: f"Runs read-only inspection command `{base}` automatically.",
            SafetyTier.TIER_1_CONFIRM: f"Modifies workspace files or local git state via `{base}`.",
            SafetyTier.TIER_2_CRITICAL: f"Executes potentially harmful or system-altering command `{base}`.",
        }[tier]
        return SafetyDecision(
            tier=tier,
            command=" ".join(argv),
            cwd=str(cwd),
            reason=reason,
            risk_label=self._label_for_tier(tier),
            explanation=expl,
            parsed_commands=[base],
        )
