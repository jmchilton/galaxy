"""A shell lexer that can be paused at a placeholder and resumed, and whose state can be compared.

The analysis walks the template's control flow and carries a *set* of lexer states: after an
``#if``/``#else`` the states of both branches are kept. At each placeholder every state answers
"where would this value land": unquoted, inside single or double quotes, in the program text
of ``sh -c``/``awk``/``python -c``, as the command word, or as a redirection target.

Galaxy joins the rendered lines of a command with spaces before running it, so a newline is
plain whitespace here, a ``#`` comment runs to the end of the command, and here-documents
cannot occur. A shell script configfile keeps its lines (:data:`SCRIPT`): a newline ends a
command and a comment. Scripts with here-documents are not read with this lexer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import (
    Any,
    Callable,
    NamedTuple,
    Optional,
    Tuple,
)

from .charsets import STRING_QUOTES
from .sed import (
    SedState,
    START as SED_START,
    step as sed_step,
)

_WORD_LIMIT = 48
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_WRAPPER_ARG = re.compile(r"^(-.*|[0-9.]+[smhd]?|[A-Za-z_][A-Za-z0-9_]*=.*)$")
# An extglob pattern such as @(a|b), which `shopt -s extglob` makes a word, ends in one of these before its `(`.
_EXTGLOB = frozenset("?*+@!")
# What a value must hold to end a function definition and start a command after it.
SEPARATORS = frozenset(";&|\n\r")

# Words after which the next word is still a command.
KEYWORDS = frozenset(
    ("if", "then", "else", "elif", "fi", "do", "done", "while", "until", "esac", "!", "{", "}", "time")
)
# Commands that run their arguments as another command.
WRAPPERS = frozenset(
    ("env", "nohup", "nice", "ionice", "exec", "command", "xargs", "parallel", "sudo", "stdbuf", "timeout", "setsid")
)
SHELLS = frozenset(("sh", "bash", "dash", "zsh", "ksh"))
# Builtins whose operands are variable assignments: the name an operand starts with is the variable set.
DECLARATIONS = frozenset(("export", "declare", "typeset", "local", "readonly"))
_AWK = frozenset(("awk", "gawk", "mawk", "nawk"))
_SED = frozenset(("sed", "gsed"))
# Commands that take their program as an argument, so that a file they are given is data.
PROGRAM_IS_ARGUMENT = _AWK | _SED
_PYTHON = re.compile(r"^(python|pypy)[0-9.]*$")
# Commands that write the lines of the files they are given, or of what is piped into them: in a command
# substitution, the dataset content they read is its output. grep's first operand is its pattern.
_PASSES_LINES = frozenset(("cat", "tac", "head", "tail", "cut", "sort", "uniq", "grep"))
DECOMPRESSORS = frozenset(("zcat",))
READERS = _PASSES_LINES | DECOMPRESSORS
# grep options after which it writes a count, file names or nothing instead of the lines.
_GREP_NO_LINES = re.compile(r"^(-[A-Za-z]*[cLlq][A-Za-z]*|--(count|files-with(out)?-match(es)?|quiet|silent))$")
# grep options that give the pattern in the next word, and in the same word.
_GREP_PATTERN_NEXT = re.compile(r"^(-[A-Za-z]*[ef]|--regexp|--file)$")
_GREP_PATTERN = re.compile(r"^(-[A-Za-z]*[ef].+|--(regexp|file)=.*)$")
# Commands whose options only change how they write their arguments: -n, -e and -E, or --help alone.
NO_OPTIONS = frozenset(("echo",))
# Commands whose arguments name files to create or replace.
FILE_COMMANDS = frozenset(("ln", "cp", "mv", "mkdir", "touch", "tee", "rm", "rmdir", "install", "rsync"))

_E_FLAG = re.compile(r"^-[A-Za-z0-9]*[eE]$")
_C_FLAG = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
# Shell options: -s reads the script from stdin; -o and -O take the name of an option.
_S_FLAG = re.compile(r"^-[A-Za-z]*s[A-Za-z]*$")
_SHELL_OPTARG = re.compile(r"^[-+][A-Za-z]*[oO]$")
# Script operands that can be the shell's own input.
_STDIN_OPERANDS = re.compile(r"^(-|/dev/.*|/proc/.*)$")
# The language each interpreter runs, by its command name (python and pypy go by _PYTHON).
INTERPRETERS = {
    **dict.fromkeys(SHELLS, "sh"),
    **dict.fromkeys(_AWK, "awk"),
    **dict.fromkeys(_SED, "sed"),
    "Rscript": "R",
    "R": "R",
    "perl": "perl",
    "ruby": "ruby",
    "node": "javascript",
    "nodejs": "javascript",
    "julia": "julia",
    "php": "php",
    "lua": "lua",
}
CODE_LANGUAGES = frozenset(INTERPRETERS.values()) | {"python"}
# The option after which an interpreter takes its program as the next word.
_INLINE_CODE: dict[str, Callable[[str], Any]] = {
    "sh": _C_FLAG.match,
    "python": "-c".__eq__,
    "perl": _E_FLAG.match,
    "ruby": _E_FLAG.match,
    "R": "-e".__eq__,
    "javascript": frozenset(("-e", "-p", "--eval", "--print")).__contains__,
    "julia": "-e".__eq__,
    "lua": "-e".__eq__,
    "php": "-r".__eq__,
}


# A word the shell writes as it is, with nothing it expands.
_PLAIN_WORD = re.compile(r"^[A-Za-z0-9_./:=+,%@-]+$")


def _sed_line_length(text: str) -> bool:
    """Whether the sed option takes the next word as its line length (``-l``, ``-nl``, ``--line-length``).

    GNU sed reads that word as a number without checking it, even when it is ``--sandbox``.
    """
    if text.startswith("--"):
        return len(text) > 2 and "--line-length".startswith(text)
    if not text.startswith("-"):
        return False
    for i, c in enumerate(text[1:], 1):
        if c in "ief":
            # The rest of the word is the suffix of -i, or the program or file of -e and -f.
            return False
        if c == "l":
            return i == len(text) - 1
    return False


def language_of(command: str) -> str | None:
    """The language of the program an interpreter command runs; None for other commands."""
    return "python" if _PYTHON.match(command) else INTERPRETERS.get(command)


# Quote state of $'...': like single quotes, but a backslash escapes the next character.
ANSI = "$'"


class Frame(NamedTuple):
    """One command list: the top level, ``$(...)``, backticks or ``(...)``."""

    kind: str = "top"
    # `(` came straight after a word that is not the command word (`tool --start int(`): bash fails to parse
    # the line there, whatever follows.
    call: bool = False
    quote: str = ""
    inner: str = ""  # quote state inside the program text of a nested interpreter
    sed: Optional[SedState] = None  # where the program text of a sed command has got to
    sandbox: bool = False  # sed --sandbox: the program can neither run commands nor open files
    cmd: str | None = None  # "?" when the command word contains a placeholder
    wrapper: bool = False
    wrapped: bool = False  # the command came after a wrapper: `command export` splits its operands
    piped: bool = False
    expect: str = ""  # role forced on the next word: redir, optarg, code:<lang>
    script: str = ""  # the command still expects a program argument in this language
    code_all: str = ""  # every argument is program text (eval)
    word: str | None = None
    dynamic: bool = False
    role: str = ""
    lead: bool = False  # the current word began with a placeholder
    has_args: bool = False  # the command already has an argument that is not an option
    after_option: bool = False  # the previous word was an option, so this word may be its value
    # The previous word held a value or an expansion, or was an option that takes this word: it can be empty,
    # or an option that takes this word.
    after_value: bool = False
    stdin: bool = False  # a shell data is piped into, whose arguments have not yet given it a script
    tool_path: bool = False  # every value in the current word is a path the tool controls, from its start
    # In a command substitution: (dataset, reader) whose content the current pipeline passes on, and
    # whose content earlier commands of the list wrote to the output.
    content: tuple[tuple[str, str], ...] = ()
    written: tuple[tuple[str, str], ...] = ()
    pending: tuple[tuple[str, str], ...] = ()  # read by the current word, if it is nothing but the dataset's path
    no_lines: bool = False  # the command writes a count, or writes to a file: not the lines it reads
    operands: bool = False  # `--` ended the options of the command
    formatted: bool = False  # printf has its format: it reads no more options


class ShellState(NamedTuple):
    frames: tuple[Frame, ...] = (Frame(),)
    esc: bool = False
    comment: bool = False
    last: str = ""
    amp: bool = False  # saw '&' that is a background operator unless '&' or '>' follows
    # A user value that can end in a backslash was written inside these quotes: it can escape the
    # closing quote, and the next quoted value then lands outside the quotes.
    escaped: str = ""
    # A script with lines of its own, not a command line.
    script: bool = False
    # The text just written is a user value that can end in a backslash, unquoted: it escapes what follows.
    backslash: bool = False


@dataclass(frozen=True)
class Context:
    comment: bool
    quote: str
    role: str
    cmd: str | None
    lang: str
    inner: str
    lead: bool
    nested: bool
    first_arg: bool = False  # the first argument of the command that is not an option
    # The value starts an argument that does not follow an option: a leading dash makes it one.
    option_position: bool = False
    sed: Optional[SedState] = None  # where in a sed program the value lands
    sandbox: bool = False  # the sed program cannot run commands or open files
    # In a variable assignment: "name" of the variable a declaration sets, "value" of a declaration's
    # operand (the shell may split it), "split" one it always splits, "env" an assignment of a wrapper
    # (`env A=$x cmd`), where more words can be assignments or the command.
    assign: str = ""
    call: bool = False  # in the parentheses of a word that is not the command word (Frame.call)
    # The word names the program file of a sed under --sandbox: GNU sed compiles the program of each -f as
    # it reads its options, so only a --sandbox before the -f covers it.
    sandboxed_file: bool = False

    def describe(self) -> str:
        where = {
            "": "unquoted",
            "'": "inside single quotes",
            '"': "inside double quotes",
            ANSI: "inside $'...' quotes",
        }[self.quote]
        if self.lang:
            inner = f", inside a {self.inner}...{self.inner} string of that program" if self.inner else ""
            what = f"in {self.lang} program text{inner}"
        elif self.role == "cmd":
            what = "as the command word"
        elif self.role == "redir":
            what = "as a redirection target"
        elif self.role == "stdin":
            what = "as the file redirected to standard input"
        elif self.cmd and self.cmd != "?":
            what = f"in an argument of `{self.cmd}`"
        elif self.call:
            return f"{where}, in parentheses after a word that is not a command, which the shell cannot parse"
        else:
            what = "in an argument"
        if self.nested:
            what += " within a nested command"
        return f"{where}, {what}"


INITIAL = ShellState()
SCRIPT = ShellState(script=True)

Event = Tuple[str, ...]


# Receives the (dataset, reader) pairs whose content a command substitution writes, and where it lands.
Substituted = Callable[[Tuple[Tuple[str, str], ...], Optional[Context]], None]


class _Lexer:
    def __init__(self, state: ShellState, events: set[Event] | None, substituted: Substituted | None = None):
        self.frames = list(state.frames)
        self.esc = state.esc
        self.comment = state.comment
        self.last = state.last
        self.amp = state.amp
        self.escaped = state.escaped
        self.script = state.script
        self.backslash = state.backslash
        self.events = events
        self.substituted = substituted

    def state(self) -> ShellState:
        return ShellState(
            tuple(self.frames), self.esc, self.comment, self.last, self.amp, self.escaped, self.script, self.backslash
        )

    @property
    def top(self) -> Frame:
        return self.frames[-1]

    def set(self, **changes: Any) -> None:
        self.frames[-1] = self.frames[-1]._replace(**changes)

    def event(self, *event: str) -> None:
        if self.events is not None:
            self.events.add(event)

    # -- words ---------------------------------------------------------------------------------

    def start_word(self, first: str) -> None:
        f = self.top
        if f.word is not None:
            return
        if f.expect:
            role = f.expect
            self.set(expect="")
        elif f.cmd is None:
            role = "cmd"
        elif f.code_all:
            role = f"code:{f.code_all}"
        elif f.script and first != "-":
            role = f"code:{f.script}"
            self.set(script="")
        else:
            role = "arg"
        self.set(
            word="",
            role=role,
            dynamic=False,
            tool_path=False,
            lead=False,
            inner="",
            sed=SED_START if role == "code:sed" else None,
        )

    def add(self, c: str) -> None:
        self.start_word(c)
        f = self.top
        if f.word is not None and len(f.word) < _WORD_LIMIT:
            self.set(word=f.word + c)
        if f.sed is not None:
            # Galaxy turns the newlines of a command line into spaces before it runs.
            self.set(sed=sed_step(f.sed, " " if c == "\n" and not self.script else c))

    def toggle_inner(self, c: str) -> None:
        """A quote in the program text of a nested interpreter starts or ends one of its strings."""
        f = self.top
        if c in STRING_QUOTES.get(f.role[5:], "'\""):
            self.set(inner="" if f.inner == c else c)

    def end_word(self) -> None:
        f = self.top
        if f.word is None:
            return
        text, dynamic, role, tool_path = f.word, f.dynamic, f.role, f.tool_path
        if f.pending:
            self.set(content=f.content + f.pending if text == "" else f.content, pending=())
        self.set(word=None, dynamic=False, tool_path=False, role="", lead=False, inner="", sed=None)
        if not dynamic:
            self.event("word", text)
        if role == "cmd":
            self.end_command_word(text, dynamic)
        elif role == "arg":
            # `--name value`: the word after an option is taken as its value. `--` ends the options.
            self.set(after_option=text.startswith("-") and "=" not in text)
            if not text.startswith("-"):
                # A flag, not a count: a count would keep the states of two #if branches apart for good.
                self.set(has_args=True)
            if self.top.stdin:
                self.shell_argument(text, dynamic, tool_path)
            if not dynamic:
                self.end_argument(text)
        # An expansion, a pattern, or an option the shell unquoted (`"-l"`, which reads as a program here).
        plain = _PLAIN_WORD.match(text) and not _sed_line_length(text)
        self.set(after_value=role != "cmd" and (dynamic or not plain))

    def end_command_word(self, text: str, dynamic: bool) -> None:
        f = self.top
        if _ASSIGNMENT.match(text):
            return
        if not dynamic:
            if text in KEYWORDS:
                return
            if f.wrapper and _WRAPPER_ARG.match(text):
                return
        name = "?" if dynamic else text.rsplit("/", 1)[-1]
        if f.piped and f.content and name not in _PASSES_LINES:
            # The command reads what is piped into it, and writes something else.
            self.set(content=())
        # A shell runs the data piped into it unless its arguments give it a script: see runs_input.
        stdin = f.piped and name in SHELLS
        self.event("command", name, "piped" if f.piped and not stdin else "")
        if name in WRAPPERS:
            self.set(wrapper=True)
            return
        self.set(
            cmd=name, wrapper=False, wrapped=f.wrapper, has_args=False, sandbox=False, stdin=stdin, after_value=False
        )
        if name == "eval":
            self.set(code_all="sh")
        elif name in _AWK:
            self.set(script="awk")
        elif name in _SED:
            self.set(script="sed")

    def end_argument(self, text: str) -> None:
        cmd = self.top.cmd or ""
        if cmd == "grep" and self.top.operands:
            self.set(has_args=True)
        elif cmd == "grep":
            if text == "--":
                self.set(operands=True)
            elif _GREP_PATTERN_NEXT.match(text):
                self.set(expect="optarg", has_args=True)
            elif _GREP_PATTERN.match(text):
                self.set(has_args=True)
            elif _GREP_NO_LINES.match(text):
                self.set(content=(), no_lines=True)
        elif cmd == "sort" and text.startswith(("-o", "--output")):
            self.set(content=(), no_lines=True)
        elif cmd == "printf" and not self.top.formatted:
            # bash's printf reads options until its format: `-v name` sets the variable to what it writes.
            if text == "-v":
                self.set(expect="optarg", after_option=False)
            elif not text.startswith("-"):
                self.set(formatted=True)
        language = language_of(cmd)
        inline = _INLINE_CODE.get(language or "")
        # After its script operand, an interpreter passes every word to the script: `perl x.pl -e 1`.
        if inline and not self.top.has_args and inline(text):
            self.set(expect=f"code:{language}")
        elif cmd in _AWK:
            if text in ("-v", "-F", "--assign", "--field-separator", "-i", "--include"):
                self.set(expect="optarg")
            elif text in ("-f", "--file"):
                self.set(expect="scriptfile", script="")
        elif cmd in _SED:
            if text in ("-e", "--expression"):
                self.set(expect="code:sed", script="")
            elif text in ("-f", "--file"):
                self.set(expect="scriptfile", script="")
            elif _sed_line_length(text):
                self.set(expect="optarg")
            elif text == "--sandbox" and not self.top.after_value:
                # A value before it can be empty, or `-l`, which would take --sandbox as its number.
                self.set(sandbox=True)
        elif cmd == "find" and text in ("-exec", "-execdir", "-ok", "-okdir"):
            # What follows is a command of its own.
            self.set(cmd=None, has_args=False)

    def shell_argument(self, text: str, dynamic: bool, tool_path: bool) -> None:
        """An argument of a shell that data is piped into: a script operand makes the data its input.

        A script the tool ships or writes (a configfile) is taken to read its input as data, like the
        script of `| python script.py`.
        """
        if dynamic:
            # A value can be an option, empty or the user's: only a path the tool controls is its script.
            if tool_path:
                self.set(stdin=False)
            return
        if text[:1] in ("-", "+") and not _STDIN_OPERANDS.match(text):
            if _C_FLAG.match(text) or _S_FLAG.match(text):
                # The program of -c can read the input, and xargs or parallel make the input its program.
                self.runs_input()
            elif _SHELL_OPTARG.match(text) or text in ("--rcfile", "--init-file"):
                self.set(expect="optarg")
            return
        if _STDIN_OPERANDS.match(text):
            self.runs_input()
        else:
            # A script file, the data piped in is its input.
            self.set(stdin=False)

    def runs_input(self) -> None:
        """The shell the data is piped into runs that data as a script."""
        f = self.top
        if f.stdin:
            self.event("command", f.cmd or "", "piped")
            self.set(stdin=False)

    def new_command(self, piped: bool = False) -> None:
        self.end_word()
        self.runs_input()
        f = self.top
        if not piped and f.content:
            self.set(written=f.written + f.content, content=())
        self.set(
            cmd=None,
            wrapper=False,
            piped=piped,
            expect="",
            script="",
            code_all="",
            has_args=False,
            after_option=False,
            after_value=False,
            sandbox=False,
            no_lines=False,
            operands=False,
            formatted=False,
        )

    # -- characters ----------------------------------------------------------------------------

    def push(self, kind: str, call: bool = False) -> None:
        self.frames.append(Frame(kind=kind, call=call))

    def after_argument(self) -> bool:
        """Whether a `(` here comes straight after literal text of a word other than the command word.

        Bash fails to parse the line at such a `(`, except after the name of a function it defines, the
        `=` of an array assignment, an extglob pattern's `@`, `!`, `+`, `*` or `?`, or in a `[[` regex. The
        lexer reads the name of a coprocess and the command of a case arm as arguments of `coproc` and `case`.
        """
        f = self.top
        word = f.word or ""
        if not word or f.dynamic or len(word) >= _WORD_LIMIT or word[-1] in _EXTGLOB or word.endswith("="):
            return False
        if f.role == "cmd":
            return bool(_ASSIGNMENT.match(word))
        return f.cmd not in ("function", "coproc", "case", "[[")

    def pop(self) -> None:
        self.end_word()
        self.runs_input()
        if len(self.frames) > 1:
            frame = self.frames.pop()
            if self.substituted and (read := frame.written + frame.content):
                self.substituted(read, self.substitution(frame.kind))

    def substitution(self, kind: str) -> Context | None:
        """Where the output of the command substitution that just ended lands; None in an assignment, which
        the shell does not split."""
        f = self.top
        word = f.word or ""
        before = word[:-1] if kind == "cs" and word.endswith("$") else word
        if f.role == "cmd" and not f.wrapper and _ASSIGNMENT.match(before):
            return None
        return self.context(not before and not f.dynamic, before)

    def step(self, c: str) -> None:
        self.backslash = False
        if self.comment:
            if self.script and c == "\n":
                self.comment = False
                self.last = ""
                self.new_command()
            return
        last, self.last = self.last, c
        if self.amp:
            self.amp = False
            if c not in "&>":
                self.event("background")
        f = self.top
        if self.esc:
            self.esc = False
            if f.quote == '"' and c == '"' and f.role.startswith("code:"):
                self.toggle_inner(c)
            if f.quote == '"' and c not in '$`"\\\n':
                # Inside double quotes the shell keeps a backslash that escapes nothing.
                self.add("\\")
            self.add(c)
            self.last = ""
            return
        if f.quote == ANSI:
            if c == "\\":
                self.esc = True
            elif c == "'":
                self.set(quote="")
            else:
                self.add(c)
            return
        if f.quote == "'":
            if c == "'":
                self.set(quote="")
            else:
                if c == '"' and f.role.startswith("code:"):
                    self.toggle_inner(c)
                self.add(c)
            return
        if c == "`":
            if f.kind == "bt":
                self.pop()
            else:
                self.start_word(c)
                self.push("bt")
            return
        if f.quote == '"':
            if c == "\\":
                self.esc = True
            elif c == '"':
                self.set(quote="")
            elif c == "(" and last == "$":
                self.push("cs")
            else:
                if c == "'" and f.role.startswith("code:"):
                    self.toggle_inner(c)
                self.add(c)
            return
        # Unquoted.
        if c == "\\":
            self.esc = True
            self.start_word(c)
        elif c in "'\"":
            self.start_word(c)
            self.set(quote=ANSI if c == "'" and last == "$" else c)
        elif c == "\n" and self.script:
            if f.cmd is None and f.word is None:
                # A line after `|` or `&&` continues the command list.
                self.end_word()
            else:
                self.new_command()
        elif c in " \t\n\r":
            self.end_word()
        elif c == "(":
            if last == "$":
                self.push("cs")
            else:
                if last in "<>":
                    self.set(expect="")
                call = self.after_argument()
                self.end_word()
                self.push("sub", call)
        elif c == ")":
            if f.kind in ("cs", "sub") and len(self.frames) > 1:
                self.pop()
            else:
                self.end_word()
        elif c == ";":
            self.new_command()
        elif c == "|":
            self.new_command(piped=last != "|")
        elif c == "&":
            if last in "<>":
                self.add(c)
            else:
                self.new_command()
                self.amp = last != "&"
        elif c in "<>":
            fd = f.word if f.word is not None and f.word.isdigit() and not f.dynamic else None
            if fd is not None:
                self.set(word=None, role="")
            else:
                self.end_word()
            if c == ">" and fd in (None, "1") and last not in "<>":
                # What the command writes goes to a file, not to the output of a substitution.
                self.set(content=(), no_lines=True)
            if c == ">":
                self.set(expect="redir")
            else:
                self.set(expect="optarg" if last == "<" else "stdin")
        elif c == "#" and f.word is None:
            self.comment = True
        else:
            self.add(c)

    def placeholder(self, tool_path: bool = False, dataset: str = "") -> Context:
        if self.comment:
            return Context(True, "", "", None, "", "", False, False)
        self.esc = False
        self.backslash = False
        self.last = ""
        self.amp = False
        f = self.top
        lead = f.word is None or (f.word == "" and not f.dynamic)
        before = f.word or ""
        self.start_word("x")
        f = self.top
        self.set(dynamic=True, tool_path=tool_path and (lead or f.tool_path), lead=f.lead or lead)
        f = self.top
        if not lead:
            # The word is more than a path the lexer was given.
            self.set(pending=())
        elif dataset and f.kind in ("cs", "bt") and not f.no_lines:
            reader = (f.cmd or "cat") if f.role == "stdin" else f.cmd if f.role == "arg" else None
            pattern = reader == "grep" and f.role == "arg" and not f.has_args
            if reader in READERS and not pattern:
                self.set(pending=f.pending + ((dataset, reader),))
        return self.context(f.lead, before)

    def context(self, lead: bool, before: str) -> Context:
        """Where a value written into the current word lands. ``lead``: the word begins with it."""
        f = self.top
        lang = inner = ""
        sed_state = None
        sandbox = False
        for frame in reversed(self.frames):
            if frame.role.startswith("code:"):
                lang, inner, sed_state, sandbox = frame.role[5:], frame.inner, frame.sed, frame.sandbox
                break
        role = f.role
        assign = ""
        if role == "cmd" and _ASSIGNMENT.match(f.word or ""):
            # The value of a `NAME=value` prefix, not the command itself.
            role = "arg"
            if f.wrapper:
                assign = "env"
        elif role == "arg" and f.cmd in DECLARATIONS:
            if "=" not in before:
                assign = "name"
            else:
                assign = "split" if f.wrapped else "value"
        first_arg = role == "arg" and not f.has_args and not (f.word or "").startswith("-")
        # What echo, or printf after its format, writes is text. Inside `$(...)`, backticks or parentheses it can
        # become the arguments of another command, which can read a leading dash.
        written = f.kind == "top" and (f.cmd in NO_OPTIONS or (f.cmd == "printf" and f.formatted))
        option_position = role == "arg" and lead and not f.after_option and bool(f.cmd) and f.cmd != "?" and not written
        return Context(
            False,
            f.quote,
            role,
            f.cmd,
            lang,
            inner,
            lead,
            len(self.frames) > 1,
            first_arg,
            option_position,
            sed_state,
            sandbox,
            assign,
            f.call,
            role == "scriptfile" and f.cmd in _SED and f.sandbox,
        )


def feed(
    state: ShellState, text: str, events: set[Event] | None = None, substituted: Substituted | None = None
) -> ShellState:
    """Advance over literal template text. ``substituted`` receives the datasets whose content a command
    substitution that ends in the text writes, as (dataset, reader), and where it lands."""
    lexer = _Lexer(state, events, substituted)
    for c in text:
        lexer.step(c)
    return lexer.state()


def placeholder(state: ShellState, tool_path: bool = False, dataset: str = "") -> tuple[Context, ShellState]:
    """Where a value written at this point lands, and the state after it. ``tool_path``: a configfile or the
    tool directory. ``dataset``: the value is the path of these input datasets."""
    lexer = _Lexer(state, None)
    context = lexer.placeholder(tool_path, dataset)
    return context, lexer.state()


# Command characters that do nothing inside these quotes, and start a command once a stray quote flips them.
_INERT_OPERATORS = {"'": frozenset(";&|<>$`"), ANSI: frozenset(";&|<>$`"), '"': frozenset(";&|<>")}


def in_backticks(state: ShellState) -> bool:
    """Whether text written from ``state`` is inside backticks, which the shell reads twice."""
    return any(frame.kind == "bt" for frame in state.frames)


def inert_operators(quote: str, script: bool) -> frozenset[str]:
    """The command characters that do nothing inside ``quote`` (none unquoted); in a script, also a newline."""
    operators = _INERT_OPERATORS.get(quote, frozenset())
    return operators | {"\n"} if script and operators else operators


def quotes_operators(state: ShellState, text: str) -> bool:
    """Whether template text written from ``state`` holds a command character inside quotes."""
    quote, esc = state.frames[-1].quote, state.esc
    for c in text:
        if esc:
            esc = False
        elif c == "\\" and quote != "'":
            esc = True
        elif quote:
            if c == ("'" if quote == ANSI else quote):
                quote = ""
            elif c in inert_operators(quote, state.script):
                return True
        elif c in "'\"":
            quote = c
    return False


def finish(state: ShellState, events: set[Event] | None = None) -> ShellState:
    """End of the template: close the last word so its events are reported."""
    lexer = _Lexer(state, events)
    if not lexer.comment:
        if lexer.amp:
            lexer.event("background")
        while len(lexer.frames) > 1:
            lexer.pop()
        lexer.end_word()
    while len(lexer.frames) > 1:
        lexer.pop()
    lexer.runs_input()
    return lexer.state()
