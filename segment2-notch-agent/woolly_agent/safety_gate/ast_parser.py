"""Recursive-descent POSIX/Bash shell lexer & AST parser for security inspection.

Handles:
- Pipelines (`|`, `|&`)
- Command lists (`;`, `&&`, `||`, `&`, newlines)
- Subshells (`(...)`) and brace groups (`{ ...; }`)
- Nested command substitutions (`$(...)` and backticks `` `...` ``), including inside double quotes
- Process substitutions (`<(...)` and `>(...)`)
- Redirections (`>`, `>>`, `>|`, `2>`, `&>`, `<`)
- Shell wrappers (`sh -c`, `bash -c`, `env`, `xargs`, `sudo`, `pkexec`, `doas`, `su`, `nice`, `timeout`)
"""

from __future__ import annotations

from dataclasses import dataclass, field


class ParseError(ValueError):
    """Raised when shell syntax is malformed or unclosed (fails closed to Tier 2)."""


@dataclass(slots=True)
class Redirection:
    op: str
    target: str


@dataclass(slots=True)
class ParsedCommand:
    argv: list[str] = field(default_factory=list)
    redirections: list[Redirection] = field(default_factory=list)
    embedded_commands: list["ParsedPipeline"] = field(default_factory=list)


@dataclass(slots=True)
class ParsedPipeline:
    """Represents a pipeline or compound list of commands."""
    commands: list[ParsedCommand] = field(default_factory=list)
    operators: list[str] = field(default_factory=list)  # '|', '&&', '||', ';', '&'


@dataclass(slots=True)
class _Token:
    kind: str   # "WORD" | "OP" | "EOF"
    value: str
    embedded: list[str] = field(default_factory=list)


class ShellASTParser:
    """Parses arbitrary shell strings into structured ASTs including embedded substitutions."""

    OPERATORS = ("&&", "||", "|&", ">>", ">|", "&>", "|", ";", "&", "(", ")", "<", ">", "\n")

    def parse(self, command_text: str) -> ParsedPipeline:
        if not command_text or not command_text.strip():
            raise ParseError("Empty shell command")
        tokens = self._tokenize(command_text)
        pos = 0
        pipeline = ParsedPipeline()

        def peek() -> _Token:
            return tokens[pos]

        def advance() -> _Token:
            nonlocal pos
            tok = tokens[pos]
            pos += 1
            return tok

        def parse_group(close_op: str) -> ParsedCommand:
            inner_cmds: list[ParsedCommand] = []
            inner_ops: list[str] = []
            while peek().kind != "EOF":
                if peek().kind == "OP" and peek().value == close_op:
                    advance()
                    return ParsedCommand(
                        argv=["__subshell__"] if close_op == ")" else ["__group__"],
                        embedded_commands=[ParsedPipeline(commands=inner_cmds, operators=inner_ops)],
                    )
                if peek().kind == "OP" and peek().value in (";", "\n", "&&", "||", "|", "|&", "&"):
                    inner_ops.append(advance().value)
                    continue
                inner_cmds.append(parse_simple_or_compound())
            raise ParseError(f"Unclosed compound group expecting '{close_op}'")

        def parse_simple_or_compound() -> ParsedCommand:
            tok = peek()
            if tok.kind == "OP" and tok.value == "(":
                advance()
                return parse_group(")")
            if tok.kind == "WORD" and tok.value == "{":
                advance()
                return parse_group("}")

            cmd = ParsedCommand()
            while peek().kind != "EOF":
                t = peek()
                if t.kind == "OP":
                    if t.value in ("|", "|&", "&&", "||", ";", "&", "\n", ")"):
                        break
                    if t.value in (">", ">>", ">|", "&>", "<"):
                        op = advance().value
                        nxt = peek()
                        if nxt.kind != "WORD":
                            raise ParseError(f"Missing redirection target after '{op}'")
                        tgt = advance()
                        cmd.redirections.append(Redirection(op=op, target=tgt.value))
                        for sub_src in tgt.embedded:
                            cmd.embedded_commands.append(self.parse(sub_src))
                        continue
                    raise ParseError(f"Unexpected operator '{t.value}'")
                if t.kind == "WORD" and t.value == "}" and not cmd.argv:
                    break
                word_tok = advance()
                # Handle fd-prefixed redirection like `2>/tmp/x` or `2>&1`
                if any(word_tok.value.startswith(p) for p in ("2>", "1>", "&>", "2>>")):
                    for op in ("2>>", "2>", "1>", "&>"):
                        if word_tok.value.startswith(op):
                            rest = word_tok.value[len(op) :]
                            if not rest and peek().kind == "WORD":
                                rest = advance().value
                            cmd.redirections.append(Redirection(op=op, target=rest))
                            break
                else:
                    cmd.argv.append(word_tok.value)
                for sub_src in word_tok.embedded:
                    cmd.embedded_commands.append(self.parse(sub_src))

            if not cmd.argv and not cmd.redirections and not cmd.embedded_commands:
                raise ParseError("Empty command segment")
            return cmd

        while peek().kind != "EOF":
            tok = peek()
            if tok.kind == "OP" and tok.value in (";", "\n", "&", "&&", "||", "|", "|&"):
                pipeline.operators.append(advance().value)
                continue
            pipeline.commands.append(parse_simple_or_compound())

        return pipeline

    def _tokenize(self, src: str) -> list[_Token]:
        tokens: list[_Token] = []
        n = len(src)
        i = 0

        def read_balanced_paren(start_idx: int) -> tuple[str, int]:
            depth = 1
            j = start_idx
            in_sq = False
            in_dq = False
            while j < n and depth > 0:
                ch = src[j]
                if ch == "\\" and not in_sq and j + 1 < n:
                    j += 2
                    continue
                if ch == "'" and not in_dq:
                    in_sq = not in_sq
                elif ch == '"' and not in_sq:
                    in_dq = not in_dq
                elif not in_sq and not in_dq:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            return src[start_idx:j], j + 1
                j += 1
            raise ParseError("Unclosed $(...) or process substitution")

        def read_backticks(start_idx: int) -> tuple[str, int]:
            j = start_idx
            while j < n:
                ch = src[j]
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == "`":
                    return src[start_idx:j], j + 1
                j += 1
            raise ParseError("Unclosed backtick command substitution")

        while i < n:
            ch = src[i]
            if ch in (" ", "\t", "\r"):
                i += 1
                continue
            if ch == "#":
                while i < n and src[i] != "\n":
                    i += 1
                continue

            # Check multi/single-char operators
            matched_op = None
            for op in self.OPERATORS:
                if src.startswith(op, i):
                    # Do not treat `<(` or `>(` as plain `<` / `>` — those are process substitutions!
                    if op in ("<", ">") and i + 1 < n and src[i + 1] == "(":
                        continue
                    matched_op = op
                    break
            if matched_op is not None:
                tokens.append(_Token("OP", matched_op))
                i += len(matched_op)
                continue

            # Read WORD (handling quotes, escapes, $(...), <(...), >(...), backticks)
            buf: list[str] = []
            embedded: list[str] = []
            while i < n:
                c = src[i]
                if c in (" ", "\t", "\r", "#"):
                    break
                if any(src.startswith(op, i) and not (op in ("<", ">") and i + 1 < n and src[i + 1] == "(") for op in self.OPERATORS):
                    break

                if c == "\\":
                    if i + 1 < n:
                        buf.append(src[i + 1])
                        i += 2
                    else:
                        raise ParseError("Trailing backslash")
                elif c == "'":
                    i += 1
                    closed = False
                    while i < n:
                        if src[i] == "'":
                            i += 1
                            closed = True
                            break
                        buf.append(src[i])
                        i += 1
                    if not closed:
                        raise ParseError("Unclosed single quote")
                elif c == '"':
                    i += 1
                    closed = False
                    while i < n:
                        dc = src[i]
                        if dc == '"':
                            i += 1
                            closed = True
                            break
                        if dc == "\\" and i + 1 < n:
                            buf.append(src[i + 1])
                            i += 2
                            continue
                        if src.startswith("$(", i):
                            inner, next_i = read_balanced_paren(i + 2)
                            embedded.append(inner)
                            buf.append(f"$({inner})")
                            i = next_i
                            continue
                        if dc == "`":
                            inner, next_i = read_backticks(i + 1)
                            embedded.append(inner)
                            buf.append(f"`{inner}`")
                            i = next_i
                            continue
                        buf.append(dc)
                        i += 1
                    if not closed:
                        raise ParseError("Unclosed double quote")
                elif src.startswith("$(", i):
                    inner, next_i = read_balanced_paren(i + 2)
                    embedded.append(inner)
                    buf.append(f"$({inner})")
                    i = next_i
                elif src.startswith("<(", i) or src.startswith(">(", i):
                    inner, next_i = read_balanced_paren(i + 2)
                    embedded.append(inner)
                    buf.append(f"{c}({inner})")
                    i = next_i
                elif c == "`":
                    inner, next_i = read_backticks(i + 1)
                    embedded.append(inner)
                    buf.append(f"`{inner}`")
                    i = next_i
                else:
                    buf.append(c)
                    i += 1

            tokens.append(_Token("WORD", "".join(buf), embedded=embedded))

        tokens.append(_Token("EOF", ""))
        return tokens
