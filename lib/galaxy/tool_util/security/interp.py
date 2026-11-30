"""Follow user-controlled values through a compiled template to the places they are written.

An abstract interpreter over the Python code Cheetah generates. It does not run the template:
it walks every branch, keeps for each variable the characters a user could put into it
(:class:`~.model.AV`), and at each write asks the shell lexer where the text lands.
"""

from __future__ import annotations

import ast
import builtins
import dataclasses
import operator
import re
from dataclasses import (
    dataclass,
    field,
)
from typing import (
    Any,
    Callable,
    FrozenSet,
)

from Cheetah.Template import Template

from . import (
    charsets,
    sed,
    shell,
)
from .charsets import Verdict
from .model import (
    Model,
)
from .nodes import (
    Collection,
    Data,
    dataset_content,
    file_content,
    Special,
    Value,
)
from .report import (
    Finding,
    OPAQUE,
    QUOTE_CLOSERS,
    Report,
    source_refs,
    SourceRef,
    VULNERABILITY,
)
from .template import (
    CompiledTemplate,
    constant as _const,
    import_bindings_of,
    literal_rewrite_call,
    Method,
    name_lookup,
    NAMESPACE_LOOKUPS,
    rebound_names,
)
from .validators import regex_constraint
from .values import (
    attribute,
    AV,
    BoundCall,
    CLEAN,
    concat,
    CONDITIONAL,
    contents,
    DICT_METHODS,
    element,
    Group,
    GROUP_DICT_METHODS,
    introduced,
    join,
    joins_arguments,
    MUTATORS,
    raw,
    recording,
    REORDERS,
    REPR_PUNCTUATION,
    shell_escaping,
    stringify,
)

_MAX_STATES = 64
_MAX_DEPTH = 8
# Statements one template may cost. The largest template in tools-iuc needs about 4,200; a template
# built to explode (helpers calling helpers in loops) is cut off here and reported as not analysed.
_MAX_STEPS = 50_000
# The prefix of a name the review reads as no function it knows: one a `<% %>` block can bind to anything.
REBOUND = "<rebound>."
_TRY_STATEMENTS = (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)


class _BudgetExceeded(Exception):
    pass


# Mutators whose argument is a collection of the new items.
_EXTENDERS = frozenset(
    ("extend", "update", "extendleft", "symmetric_difference_update", "__iadd__", "__ior__", "__ixor__")
)
_CLEAN_FUNCTIONS = frozenset(
    (
        "int float len bool abs round ord hex oct bin sum any all isinstance hasattr callable id hash range"
        " divmod pow type varExists hasVar __get_data_table_entry__ os.path.exists os.path.isfile"
        " os.path.isdir os.path.getsize os.path.isabs math.ceil math.floor math.log math.sqrt"
    ).split()
)
# Functions that run for what they do in the Galaxy server and return None.
_NONE_FUNCTIONS = frozenset(
    (
        "galaxy.util.send_mail os.makedirs os.mkdir os.remove os.unlink os.rmdir os.removedirs os.rename os.chmod"
        " os.symlink os.utime os.chdir shutil.rmtree time.sleep random.seed"
    ).split()
)
# Python that starts a process, evaluates code or opens a file: a sink inside the Galaxy server process.
_SERVER_SINK = re.compile(
    r"^(os\.(system|popen\w*|exec\w*|spawn\w*)|subprocess\.\w+|commands\.\w+|eval|exec|execfile|__import__|open)$"
)
# Functions of os that change files or the state of the process (the review flags each call as a capability).
OS_WRITE = re.compile(
    r"^(remove|unlink|rename|renames|replace|rmdir|removedirs|chmod|chown|lchown|symlink|link|truncate|write"
    r"|open|mkfifo|mknod|utime|makedirs|mkdir|chdir|chroot|setuid|setgid|umask|putenv|unsetenv)$"
)
_SHUTIL_WRITE = frozenset("rmtree move copy copy2 copyfile copytree copymode copystat chown".split())


def _changes_the_server(name: str) -> bool:
    """A function whose arguments name a file the server changes, or what it changes in its own state. What
    `os.write` writes is data, into a file the template opened."""
    module, _, function = name.rpartition(".")
    if module == "os":
        return function != "write" and bool(OS_WRITE.match(function))
    return module == "shutil" and function in _SHUTIL_WRITE


# Functions that turn harmless-looking text into arbitrary characters.
_DECODERS = re.compile(
    r"^(base64\.\w*decode\w*|binascii\.(unhexlify|a2b_\w+)|bytes\.fromhex|bytearray\.fromhex|codecs\.decode"
    r"|urllib\.parse\.unquote\w*|html\.unescape|json\.loads|ast\.literal_eval|zlib\.decompress)$"
)
_ENCODERS = re.compile(
    r"^(base64\.(\w*b64encode|b32encode|b16encode|encodebytes)|binascii\.(hexlify|b2a_hex)|hashlib\.\w+)$"
)
# What json.dumps writes around the strings of a list or a dict.
_JSON_PUNCTUATION: charsets.Chars = frozenset('"\\[]{},: ')
# What repr() writes around or into a string: its quotes, and the backslashes of its escapes.
_PYSTR_QUOTING: charsets.Chars = frozenset("'\"\\")
# What escaping a value for a syntax writes around or into it, whatever the value holds.
_ESCAPING_ADDS: dict[str, charsets.Chars] = {
    # shlex.quote("a'b") is 'a'"'"'b'.
    "shlex": frozenset("'\""),
    "json": _JSON_PUNCTUATION,
    "pyrepr": REPR_PUNCTUATION,
}
# repr() of a list or of a string writes a Python literal.
_PYTHON_LITERALS = frozenset(("pyrepr", "pystr"))
# Escapings that write a string literal of their own, with the value's quotes and backslashes escaped.
_LITERALS = _PYTHON_LITERALS | {"json"}


def _literal_chars(value: AV) -> charsets.Chars:
    """The probe characters of the literal text in a value and its elements."""
    chars = frozenset().union(*(charsets.probe(p) for p in value.parts or () if isinstance(p, str)))
    for inner in (*(value.items or ()), *((value.elem,) if value.elem is not None else ()), *value.alts):
        chars = chars | _literal_chars(inner)
    return chars


def _template_chars(value: AV) -> charsets.Chars:
    """The probe characters a value no user controls can write: none for a path Galaxy sets or a number, those
    of its texts for a boolean or an option the tool lists, any for one whose text the analysis does not know
    (`"x".strip()`, `chr(92)`)."""
    chars: set[str] = set()
    for node in value.nodes:
        if isinstance(node, Value) and node.listed is not None:
            chars.update(node.listed)
        elif not isinstance(node, (Data, Collection, Special)) and not (
            isinstance(node, Value) and node.type in ("integer", "float")
        ):
            return charsets.PROBE
    return frozenset(chars) if value.nodes else charsets.PROBE


def _namespace_key(node: Any, dotted: bool = False) -> str | None:
    """The name a `$name` lookup reads in the namespace; with ``dotted``, also `$name.attr` and the like."""
    if not (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in NAMESPACE_LOOKUPS
        and len(node.args) > 1
        and isinstance(node.args[1], ast.Constant)
        and isinstance(node.args[1].value, str)
    ):
        return None
    key = node.args[1].value
    return key if dotted or "." not in key else None


def _is_tool_path(node: Any) -> bool:
    """A path the tool controls: one of its configfiles, or its directory."""
    return isinstance(node, Special) and (node.path == "__tool_directory__" or node.path.startswith("configfile:"))


def _matched_chars(old: Any) -> charsets.Chars:
    """Characters a value holds where str.replace(old, new) puts new text: the job check sees them.

    The job check counts a carriage return as a newline, which replace("\\r", "\\n") makes of it.
    """
    if not isinstance(old, str) or not old:
        return charsets.NONE
    return charsets.probe(old) | (frozenset("\n") if "\r" in old else charsets.NONE)


# How a quote character moves the quote state of shell text: none (""), single or double quotes.
_QUOTE_MOVES = {("", "'"): "'", ("", '"'): '"', ("'", "'"): "", ('"', '"'): ""}


def _after_text(states: frozenset[str], text: str) -> frozenset[str]:
    after = set()
    for state in states:
        for char in text:
            state = _QUOTE_MOVES.get((state, char), state)
        after.add(state)
    return frozenset(after)


def _kept_literal_chars(item: AV, separator: AV) -> charsets.Chars:
    """The literal text each element of a join writes around its own value (`"'%s'" % x`).

    The join is written as two elements and the separator between them. That shows every quote
    state a longer join reaches when a third element can only start in a quote state the first or
    the second started in, from wherever the join is written. An element can be one of several
    strings; its values move no quotes (their own quotes are theirs to be checked for).
    """
    if not item.tainted or separator.parts is None or separator.tainted:
        return charsets.NONE
    texts = ["".join(part for part in string.parts or () if isinstance(part, str)) for string in item.alts or (item,)]
    between = "".join(part for part in separator.parts if isinstance(part, str))
    literal = "".join(texts) + between
    if set(literal) & set("\\`$"):
        return charsets.NONE

    def next_starts(starts: frozenset[str]) -> frozenset[str]:
        return _after_text(frozenset().union(*(_after_text(starts, text) for text in texts)), between)

    for state in ("", "'", '"'):
        first = frozenset((state,))
        second = next_starts(first)
        if not next_starts(second) <= first | second:
            return charsets.NONE
    return charsets.probe(literal)


def _ansi_quoted(chars: charsets.Chars, script: bool = False) -> Verdict | None:
    """A value in $'...', where a backslash can escape the closing quote, which is as good as a quote."""
    verdict = charsets.single_quoted(chars | {"'"} if "\\" in chars else chars, script)
    if verdict is not None and "\\" in chars:
        verdict = verdict._replace(breakout=_verdict_breakout(verdict) | {"\\"})
    return verdict


def _quoting_verdict(quote: str, chars: charsets.Chars, words: charsets.Chars | None, script: bool) -> Verdict | None:
    """What a value can do in the shell where it is written unquoted (``quote`` empty) or inside ``quote``."""
    if quote == "'":
        return charsets.single_quoted(chars, script)
    if quote == '"':
        return charsets.double_quoted(chars, script)
    if quote == shell.ANSI:
        return _ansi_quoted(chars, script)
    return charsets.unquoted(chars, words, script)


def _escaped_here(text: AV, quote: str, state: shell.ShellState | None = None) -> charsets.Chars:
    """The characters of a value its escaping keeps literal where the shell reads it unquoted or inside ``quote``,
    written from ``state``."""
    escaping = shell_escaping(text.quoted, text.escaped)
    if escaping is None or quote not in escaping.quotes:
        return charsets.NONE
    if state is not None and (
        state.esc
        or state.backslash
        or (quote and state.escaped == quote)
        or (not escaping.backticks and shell.in_backticks(state))
    ):
        # A backslash of the template or of another value just before it escapes the value's first backslash.
        return charsets.NONE
    return escaping.literal


def _repr_verdicts(quote: str, chars: charsets.Chars, words: charsets.Chars | None, script: bool) -> list[Verdict]:
    """What repr() of a string with ``chars`` can do in the shell, written unquoted or inside ``quote``.

    repr() writes the value between single quotes, escaping its backslashes and single quotes, or between
    double quotes when the value holds a single quote and no double quote.
    """
    single = "'" in chars
    if quote in ("'", shell.ANSI):
        # repr()'s quote ends the shell's, or the value's own single quote does: the value is unquoted.
        verdicts = [charsets.unquoted(chars, words, script)]
    elif quote == '"':
        verdicts = [charsets.double_quoted(chars - {"\\"}, script)]
        if single:
            # repr()'s double quote ends the shell's.
            verdicts.append(charsets.unquoted(chars, words, script))
    elif single:
        # Inside repr()'s double quotes the shell expands the value; with both quotes, the \' repr()
        # writes ends its single quotes.
        verdicts = [charsets.double_quoted(chars - {"\\", '"'}, script), charsets.single_quoted(chars, script)]
    else:
        # One word, inside repr()'s single quotes.
        verdicts = []
    return [verdict for verdict in verdicts if verdict]


def _verdict_breakout(verdict: Verdict) -> charsets.Chars:
    return verdict.chars if verdict.breakout is None else verdict.breakout


def _unquoted_harm(chars: charsets.Chars, language: str, script: bool) -> charsets.Chars:
    """The characters that run code when a value with these characters is outside any quotes."""
    if language != "shell" and language not in shell.CODE_LANGUAGES:
        # A data file: nothing in it runs.
        return charsets.NONE
    after = charsets.unquoted(chars, script=script) if language == "shell" else charsets.code(language, chars, "")
    return after.chars if after is not None and after.severity in (charsets.HIGH, charsets.CRITICAL) else charsets.NONE


def _breakout(
    verdict: Verdict, text: AV, language: str, escaped: charsets.Chars, script: bool
) -> tuple[charsets.Chars, charsets.Chars, charsets.Chars]:
    """The characters of the user's value, before any escaping the template applies, that a finding needs.

    Returns ``(breakout, requires, closes)``: a value must contain one of ``breakout`` and, when
    ``requires`` is not empty, one of ``requires``; ``closes`` are its characters that close or open
    quotes where it is written. Escaping writes quotes whatever the value holds (shlex.quote,
    json.dumps, repr): when one of them is a breakout character, the escaping itself leaves the
    place, the value must bring what is dangerous after it, and any quote of its own that the
    escaping leaves as it is (repr writes `'` raw inside "...") then opens new quotes.
    """
    breakout = _verdict_breakout(verdict)
    added = _ESCAPING_ADDS.get(text.quoted, charsets.NONE) | escaped
    if not breakout & added:
        return breakout, verdict.requires, breakout & QUOTE_CLOSERS
    rest = text.chars - added
    return (breakout - added) | _unquoted_harm(rest, language, script), charsets.NONE, text.chars & QUOTE_CLOSERS


_STRING_FUNCTIONS = frozenset(("str", "unicode", "repr", "format", "basestring"))
_CONTAINER_FUNCTIONS = frozenset(("list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "next"))
_NONE_METHODS = frozenset(("reverse", "sort", "clear", "remove"))
# str methods whose result keeps the escaping of the text when their literal arguments hold no quote.
_ESCAPE_KEEPING_METHODS = frozenset(
    ("strip", "lstrip", "rstrip", "replace", "lower", "upper", "title", "capitalize", "casefold")
)
_CASE_METHODS = frozenset(("lower", "upper", "casefold"))
# str methods whose result holds only characters of the value and of their literal arguments.
_PRESERVING_METHODS = frozenset(
    (
        "strip lstrip rstrip lower upper casefold title capitalize swapcase zfill center ljust rjust"
        " removeprefix removesuffix __str__"
    ).split()
)


_CLEAN_METHODS = frozenset(
    (
        "startswith endswith find rfind index rindex count isdigit isalpha isalnum isspace islower isupper"
        " isnumeric isdecimal istitle isidentifier is_of_type element_is_set"
    ).split()
)

# How a configfile's language is recognised: the command that reads it, or its content.
_CONTENT_LANGUAGES = (
    ("sh", re.compile(r"^\s*#!\s*/\S*(ba|z|da)?sh\b")),
    ("python", re.compile(r"^\s*#!.*python|^\s*(import \w+|from \w+ import|def \w+\()", re.MULTILINE)),
    ("R", re.compile(r"^\s*#!.*Rscript|\blibrary\(|<-\s|\bsuppressMessages\(", re.MULTILINE)),
    ("perl", re.compile(r"^\s*#!.*perl|^\s*use strict", re.MULTILINE)),
)


def configfile_language(content: str, reader: str | None) -> str:
    """The language of a configfile, "data" when it is not a program."""
    if reader in ("source", "."):
        return "sh"
    if reader and (language := shell.language_of(reader)):
        return language
    for language, pattern in _CONTENT_LANGUAGES:
        if pattern.search(content):
            return language
    return "data"


# Prefixes of Env keys set by #if tests. "=x.y": the narrowed value of exactly this template name;
# its attributes (`.value`, string methods) still give the raw value. "~cond": a conditional
# restricted to some <when> blocks; the parameters below it are looked up in the restricted group.
NARROWED = "="
RESTRICTED = "~"


def _narrowing_key(key: str) -> bool:
    return key[:1] in (NARROWED, RESTRICTED)


def _keys_of(local: dict[str, AV], name: str) -> list[str]:
    """The narrowing keys about a name and its attributes."""
    return [k for k in local if _narrowing_key(k) and (k[1:] == name or k[1:].startswith(f"{name}."))]


@dataclass
class Env:
    local: dict[str, AV] = field(default_factory=dict)
    shared: dict[str, AV] = field(default_factory=dict)  # #set global
    # Locals that a `$name` lookup may not find in the frame it runs in, where it reads the namespace.
    hidden: frozenset[str] = frozenset()
    # `#set global` names that every path to here has set; another may still be unset on some path.
    assured: frozenset[str] = frozenset()

    def copy(self) -> Env:
        return Env(dict(self.local), self.shared, self.hidden, self.assured)

    def nested(self) -> Env:
        """The env of a lambda, generator expression or comprehension, which runs in a frame of its own.

        Cheetah looks `$name` up in the locals of the running frame. That frame holds what the nested
        code binds, and the locals it reads as Python names, so for the method's other locals the lookup
        reads the namespace. Python 3.12 runs a comprehension in the method's frame, older versions do not.
        """
        hidden = frozenset(name for name in self.local if not _narrowing_key(name))
        return Env(dict(self.local), self.shared, hidden, self.assured)

    def outside(self) -> Env:
        """The namespace past the frame's locals: the `#set global` store, as this path has set it."""
        return Env(shared=self.shared, assured=self.assured)

    def rejoin(self, inner: Env, own: set[str]) -> None:
        """Keep what nested code changed in the method's locals, other than the names it binds itself.

        A walrus in a comprehension binds in the method, and a list or dict of the method's can be
        changed in place. The nested code may not run, so a local can also keep its value, and a name it
        binds may stay unbound, where `$name` reads the namespace.
        """
        for name, value in inner.local.items():
            if name not in own and not _narrowing_key(name) and self.local.get(name) is not value:
                if name not in self.local:
                    self.hidden = self.hidden | {name}
                self.assign(name, value, weak=True)

    def merge(self, others: list[Env]) -> None:
        names = set(self.local)
        for other in others:
            names.update(other.local)
        for name in names:
            envs = [self] + others
            if _narrowing_key(name) and any(name not in o.local for o in others):
                # Narrowed on one path only: elsewhere the name has its full value again.
                self.local.pop(name, None)
                continue
            self.local[name] = join(*(o.local.get(name) for o in envs))
        # A name one path does not bind is unbound there, where `$name` reads the namespace.
        unbound = {n for n in names if not _narrowing_key(n) and any(n not in o.local for o in others)}
        self.hidden = frozenset(unbound).union(*(o.hidden for o in others))
        self.assured = frozenset.intersection(*(o.assured for o in others))

    def assign(self, name: str, value: AV, weak: bool = False) -> None:
        self.local[name] = join(self.local.get(name), value) if weak else value
        if not weak:
            self.hidden = self.hidden - {name}
        # What a test showed about the old value, or its attributes, does not hold for the new one.
        for key in _keys_of(self.local, name):
            del self.local[key]


@dataclass(frozen=True)
class _Text:
    """Lexer state of a configfile: only string literals are tracked."""

    quote: str = ""
    esc: bool = False
    escaped: str = ""  # as ShellState.escaped
    evaluated: bool = False  # the current string is code the script runs: eval('...'), parse(text = '...')
    fstring: bool = False  # the current string is a Python f-string: {...} in it is code
    # The current string is a command a shell runs (os.system('...')): the shell's state in it.
    command: shell.ShellState | None = None
    raw: bool = False  # the current string is a raw Python string: a backslash in it escapes nothing
    # Outside strings: a string that starts here is one the script runs, or an f-string.
    opens_evaluated: bool = False
    opens_fstring: bool = False


# What opens a string that the script itself runs as code, by configfile language: the text before the quote.
_EVALUATED_STRING = {
    "python": re.compile(r"(?<![\w.])(eval|exec|compile)\s*\(\s*[rRbBuUfF]{0,2}$"),
    "R": re.compile(r"(?<![\w.])(parse\s*\(\s*text\s*=|str2lang\s*\(|str2expression\s*\()\s*$"),
    "sh": re.compile(r"(?<![\w.-])(eval|(ba|da|z)?sh\s+-c)\s+$"),
    "perl": re.compile(r"(?<![\w$])eval\s*\(?\s*$"),
}

_FSTRING_PREFIX = re.compile(r"(?<![\w.])([fF][rR]?|[rR][fF])$")
_RAW_PREFIX = re.compile(r"(?<![\w.])([rR][bBfF]?|[bBfF][rR])$")
# What opens a Python string that a shell runs as a command, the text before the quote. subprocess runs a
# string as the program unless shell=True follows it, and a string with more than the program in it only then.
_SHELL_SINK = re.compile(
    r"(?<![\w.])(os\.(system|popen)|commands\.(getoutput|getstatusoutput)"
    r"|subprocess\.(getoutput|getstatusoutput|run|call|check_call|check_output|Popen))"
    r"\s*\(\s*(args\s*=\s*)?[rRbBuUfF]{0,2}$"
)
_PYTHON_ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|[0-7]{1,3}|.)", re.DOTALL)
# What the escapes of a Python string write; any other backslash stays.
_PYTHON_ESCAPES = {"\\": "\\", "'": "'", '"': '"', "n": "\n", "t": "\t", "r": "\r", "\n": ""}


def _python_unescape(text: str) -> str:
    """The text a non-raw Python string literal writes for ``text``, its content."""

    def unescape(match: re.Match[str]) -> str:
        escape = match.group(1)
        if escape[0] == "x" and len(escape) == 3:
            return chr(int(escape[1:], 16))
        if escape[0] in "01234567":
            return chr(int(escape, 8))
        return _PYTHON_ESCAPES.get(escape, match.group(0))

    return _PYTHON_ESCAPE.sub(unescape, text)


States = FrozenSet[Any]
_COLLECTOR = "_captureCollector_"

_PERCENT = re.compile(r"%(\(\w+\))?[-+ #0]*\d*(?:\.\d+)?([sdrifgGeExXc%])")
_BRACES = re.compile(r"\{\{|\}\}|\{(\d*)\}|[{}]")


def _percent_format(text: str, values: list[AV]) -> AV | None:
    """`text % values` as an ordered mix of literal text and values, None when the format is not simple."""
    parts: list[str | AV] = []
    position = used = 0
    for match in _PERCENT.finditer(text):
        parts.append(text[position : match.start()])
        position = match.end()
        if match.group(2) == "%":
            parts.append("%")
        elif match.group(1) or used >= len(values):
            return None
        else:
            parts.append(values[used])
            used += 1
    if used != len(values):
        return None
    parts.append(text[position:])
    return concat(parts)


def _brace_format(text: str, values: list[AV]) -> AV | None:
    parts: list[str | AV] = []
    position = automatic = 0
    for match in _BRACES.finditer(text):
        parts.append(text[position : match.start()])
        position = match.end()
        token = match.group(0)
        if token in ("{{", "}}"):
            parts.append(token[0])
        elif match.group(1) is None:
            return None
        else:
            index = int(match.group(1)) if match.group(1) else automatic
            automatic += 1
            if index >= len(values):
                return None
            parts.append(values[index])
    parts.append(text[position:])
    return concat(parts)


def _unwrap_str(node: ast.expr) -> ast.expr:
    """``str(x)`` is ``x`` as the template writes it."""
    while (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str" and len(node.args) == 1
    ):
        node = node.args[0]
    return node


def _target_names(target: ast.expr) -> set[str]:
    """The names an assignment to ``target`` binds: not those of an attribute or a subscript."""
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, (ast.Tuple, ast.List)):
        return {name for elt in target.elts for name in _target_names(elt)}
    return set()


def _walrus_targets(node: ast.AST) -> set[str]:
    """The names a walrus binds in the scope of ``node``, outside the lambdas in it."""
    if isinstance(node, ast.Lambda):
        return set()
    names = {node.target.id} if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name) else set()
    for child in ast.iter_child_nodes(node):
        names |= _walrus_targets(child)
    return names


def _template_path(node: ast.expr) -> str | None:
    """The dotted name of a ``$name`` placeholder, as Cheetah compiles it: ``$c['sel']`` is ``c.sel``, and
    ``$c.input['forward']`` the name ``input`` of ``$c`` (`VFN`) and its item."""
    if isinstance(node, ast.Call) and (lookup := name_lookup(node)):
        function, path = lookup
        if function != "VFN":
            return path
        receiver = _template_path(node.args[0])
        return f"{receiver}.{path}" if receiver is not None else None
    if isinstance(node, ast.Subscript):
        key = _const(node.slice)
        receiver = _template_path(node.value)
        return f"{receiver}.{key}" if isinstance(key, str) and key.isidentifier() and receiver is not None else None
    if isinstance(node, ast.Name):
        return node.id
    return None


# Comparisons of literals that an #if test can fold: their result does not depend on how Python stores the values.
_FOLDED_COMPARISONS: dict[type, Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


def _folded_test(test: ast.expr) -> bool | None:
    """Whether an #if test that compares literals alone is true; None for any other test.

    Cheetah writes no placeholder in a string literal of a directive: `#if '$p' == 'x'` compares the text `$p`.
    """
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = _folded_test(test.operand)
        return None if inner is None else not inner
    if not isinstance(test, ast.Compare):
        return None
    try:
        operands = [ast.literal_eval(node) for node in (test.left, *test.comparators)]
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    for op, left, right in zip(test.ops, operands, operands[1:]):
        compare = _FOLDED_COMPARISONS.get(type(op))
        if compare is None:
            return None
        try:
            if not compare(left, right):
                return False
        except TypeError:
            return None
    return True


def _either(sides: list[list[tuple[ast.expr, Any]]]) -> list[tuple[ast.expr, Any]]:
    """What a test `a or b` that is true, or `a and b` that is false, says: for a value every side narrows, what
    any side narrows it to.

    Each side's narrowings of one value apply in turn, as they do for a test that is true.
    """
    by_side: list[dict[str, tuple[ast.expr, list[Any]]]] = []
    for side in sides:
        by_target: dict[str, tuple[ast.expr, list[Any]]] = {}
        for target, narrow in side:
            by_target.setdefault(ast.dump(_unwrap_str(target)), (target, []))[1].append(narrow)
        by_side.append(by_target)
    either: list[tuple[ast.expr, Any]] = []
    for key, (target, _) in by_side[0].items():
        if all(key in by_target for by_target in by_side):
            chains = [by_target[key][1] for by_target in by_side]
            either.append((target, lambda v, chains=chains: join(*(_in_turn(v, chain) for chain in chains))))
    return either


def _in_turn(value: AV, narrows: list[Any]) -> AV:
    for narrow in narrows:
        value = narrow(value)
    return value


def _constrained(value: AV, constraint: Any) -> AV:
    """A value a test showed to be accepted by a regular expression."""
    text = stringify(value)
    if not text.tainted:
        return text
    chars = text.chars & constraint.chars
    lead = (text.chars if text.lead is None else text.lead) & constraint.lead & chars
    return AV(
        chars=chars,
        sources=text.sources,
        quoted=text.quoted,
        escaped=text.escaped,
        whole=text.whole,
        lead=lead,
        words=(text.words if text.words is not None else chars) & constraint.word_first(),
    )


def _without_removed(value: AV, removed: charsets.Removed) -> AV:
    text = stringify(value)
    if not text.tainted:
        return text
    chars = text.chars - removed.everywhere
    lead = (text.chars if text.lead is None else text.lead) - removed.everywhere - removed.start
    quoted, escaped = text.quoted, text.escaped
    if quoted == "bs-escaped" and (removed.everywhere | removed.start) & (escaped | {"\\"}):
        # Taking away a backslash or the character after it undoes the escape.
        quoted, escaped = "", charsets.NONE
    return AV(
        chars=chars, sources=text.sources, quoted=quoted, escaped=escaped, whole=text.whole, lead=lead, words=text.words
    )


# What int() and float() accept besides digits and letters (inf, nan, 1e5); int() of a parameter
# wrapper converts through float(). Whitespace is accepted at either end only, where it cannot split
# the value into several words, and in a command a newline becomes a space. Only digits, a sign
# and a dot are left to the user, so the whitespace is not tracked.
_NUMBER_CHARS = {"int": frozenset("+-_."), "float": frozenset("+-_.")}


def _number(value: AV, function: str) -> AV:
    text = stringify(value)
    if not text.tainted:
        return text
    chars = text.chars & _NUMBER_CHARS[function]
    return AV(chars=chars, sources=text.sources, whole=text.whole, lead=chars, words=chars)


@dataclasses.dataclass(frozen=True)
class ArgumentSubstitution:
    """How a call of a pure lambda ``lambda x: re.sub('<pattern>', '<text>', x)`` reads: what it gives is its one
    argument with the substitution made, as the same call outside a lambda gives it
    (:meth:`TemplateAnalysis._argument_substitution`). Called in any other way (no argument, more than one,
    keywords), it gives its body joined with its arguments, as any lambda does (:func:`~.values.joins_arguments`)."""

    # The analysis that judges the call, as it judges the call where it is written: every bound value of the lambda
    # refers back to it.
    analysis: TemplateAnalysis
    call: ast.Call
    # The literal replacement as the analysis reads it, which the call gives.
    replacement: AV = dataclasses.field(compare=False)

    def __call__(self, receiver: AV, args: list[AV], keywords: list[AV], nodes: list[ast.expr]) -> AV:
        if len(args) != 1 or keywords:
            return joins_arguments(receiver, args, keywords, nodes)
        return join(receiver, self.analysis.substitute(self.call, self.replacement, stringify(args[0])))


class TemplateAnalysis:
    def __init__(
        self,
        model: Model,
        template: CompiledTemplate,
        report: Report,
        location: str = "command",
        language: str = "shell",
        literal_rewrites: dict[int, str] | None = None,
        sandbox: bool = False,
        pure_lambdas: set[int] | None = None,
    ):
        """``sandbox``: the template is a sed program that only a sed under --sandbox runs. ``pure_lambdas``: the
        lambdas (by id) PythonAudit reads as functions of their arguments."""
        self.model = model
        self.template = template
        self.report = report
        self.location = location
        self.language = language
        self.sandbox = sandbox
        # Calls (by id) of rewrites with literal text, see PythonAudit: a call this analysis does not
        # judge per job on every visit is a rewrite like any other.
        self.literal_rewrites = literal_rewrites or {}
        self.pure_lambdas = pure_lambdas or set()
        self._judged: set[int] = set()
        self._not_judged: set[int] = set()
        # A shell script keeps its lines; Galaxy writes the command on one line.
        self.script = language == "shell" and location != "command"
        self.events: set[shell.Event] = set()
        # configfile name -> commands that take it as an argument
        self.readers: dict[str, set[str]] = {}
        # configfile name -> whether every place the template writes its path is the program file of a sed
        # under --sandbox (shell.Context.sandboxed_file), and the `$name` placeholders (by id) it was written by.
        self._sandboxed: dict[str, bool] = {}
        self._placed: dict[str, set[int]] = {}
        self._placeholder: tuple[int, str] | None = None  # the `$name` placeholder being written: id, name
        # Input datasets whose paths a command substitution may read, by the key the shell lexer gets.
        self._substitution_datasets: dict[str, tuple[Data, ...]] = {}
        self._capture: list[list[AV]] = []
        self._returns: list[list[AV]] = []
        self._pending: ast.expr | None = None  # expression of the placeholder about to be written
        self._depth = 0
        self._steps = 0
        # Characters template code, not the user, can bring into the value of a source, as plain
        # text (str.replace, a decoder, an unknown function) or as the quotes of an escaping.
        self._introduced: dict[SourceRef, charsets.Chars] = {}
        self._escapes: dict[SourceRef, charsets.Chars] = {}
        # Literal rewrites of a source's own value: (trigger, added), see Report.rewritten.
        self._rewritten: dict[SourceRef, set[tuple[charsets.Chars, charsets.Chars]]] = {}
        # Every source of a user value the template writes, with what does harm in it unquoted.
        self._written: dict[SourceRef, charsets.Chars] = {}
        # Quote characters of values that an escaping's own quote leaves outside their string.
        self._closers: dict[SourceRef, charsets.Chars] = {}
        # Writes so far, and the last one of template text with a command character inside quotes.
        self._writes = 0
        self._quoted_operators = -1
        # Findings of plain words with quotes, by key: the first write they were seen at, and their
        # message as a low finding. And the keys of the other findings of words that split.
        self._regroups: dict[tuple[Any, ...], tuple[int, str]] = {}
        self._splits: set[tuple[Any, ...]] = set()
        self._in_capture_region = 0
        self._noted: set[str] = set()
        self._line: int | None = None
        # Above zero while evaluating code that may not run (one arm of `a if c else b`, a #try body):
        # a conversion there that would fail says nothing about the value.
        self._speculative = 0
        self._in_try = 0  # inside a #try body, where a #raise may be caught
        # Names the template imports (`#from os.path import splitext`), by their full name.
        self._imported: dict[str, str] = {}
        for node in template.imports:
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    self._imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        self._imported[alias.asname] = alias.name
                    else:
                        top = alias.name.split(".")[0]
                        self._imported[top] = top
        # Names the code of a method can bind to something else (a `<% %>` block): not known to be any function.
        # Only those the analysis would read as a known function or module: any other stays a job parameter.
        self._rebound = rebound_names([template.main, *template.helpers.values()], self._imported) & (
            frozenset(self._imported) | TEMPLATE_NAMES
        )
        for name in self._rebound:
            self._imported.pop(name, None)

    # -- entry ---------------------------------------------------------------------------------

    def run(self) -> None:
        if self.language == "shell":
            initial: shell.ShellState | _Text = shell.INITIAL if self.location == "command" else shell.SCRIPT
        else:
            initial = _Text()
        try:
            with recording(self._record):
                states = self.block(self.template.main.body, frozenset((initial,)), Env())
        except _BudgetExceeded:
            self.note("template is too expensive to analyse, the review of it is incomplete")
            return
        finally:
            self._mark_unchecked()
        if self.language == "shell":
            for state in states:
                shell.finish(state, self.events)

    def _record_escape_closer(self, text: AV, quotes: tuple[str, ...]) -> None:
        """An escaping that writes the quote of the string the value is in closes it: the value's own
        quotes, which the escaping writes as they are when they differ from its own, open new ones."""
        refs = source_refs(text.sources)
        escaped = _ESCAPING_ADDS.get(text.quoted, charsets.NONE).union(
            *(self._escapes.get(ref, charsets.NONE) for ref in refs)
        )
        closing = {"'" if quote == shell.ANSI else quote for quote in quotes if quote}
        own = text.chars & QUOTE_CLOSERS
        if own and closing & escaped:
            for ref in refs:
                self._closers[ref] = self._closers.get(ref, charsets.NONE) | own

    def _record_closers(self, text: AV, closers: charsets.Chars) -> None:
        """Characters of the value that change how the text after it is quoted.

        A backslash at the end escapes the closing quote of the value's string, which then closes
        the string of the next value instead; outside quotes, a quote opens a string.
        """
        for ref in source_refs(text.sources):
            self._closers[ref] = self._closers.get(ref, charsets.NONE) | closers

    def _record_write(self, text: AV) -> None:
        refs = source_refs(text.sources)
        escaped = frozenset().union(*(self._escapes.get(ref, charsets.NONE) for ref in refs))
        harm = _unquoted_harm(
            text.chars - _ESCAPING_ADDS.get(text.quoted, charsets.NONE) - escaped, self.language, self.script
        )
        for ref in refs:
            self._written[ref] = self._written.get(ref, charsets.NONE) | harm

    def _record(self, sources: frozenset[str], chars: charsets.Chars, escape: bool) -> None:
        into = self._escapes if escape else self._introduced
        for ref in source_refs(sources):
            into[ref] = into.get(ref, charsets.NONE) | chars

    def _introduce(self, value: AV, chars: charsets.Chars = charsets.PROBE) -> None:
        introduced(stringify(value) if value.nodes else value, chars)

    def _judge_rewrite(self, call: ast.AST | None, text: AV, old: object, new: object, regex: bool) -> bool:
        """Whether the job check judges this rewrite of ``text``: one with literal text of a value as the job
        carries it, whose characters it then adds to a job value holding what it replaces (Report.rewritten).
        Any other is a rewrite, unless the call has no literal text (PythonAudit flagged it then)."""
        if call is None or id(call) not in self.literal_rewrites:
            return False
        rule = charsets.literal_rewrite(old, new, regex)
        if text.tainted and (rule is None or not text.verbatim):
            self._not_judged.add(id(call))
            return False
        self._judged.add(id(call))
        if rule is not None:
            for ref in source_refs(text.sources):
                self._rewritten.setdefault(ref, set()).add((rule.trigger, rule.added))
        return True

    def _unchecked(self, refs: tuple[SourceRef, ...], needed: charsets.Chars) -> tuple[SourceRef, ...]:
        return tuple(ref for ref in refs if self._introduced.get(ref, charsets.NONE) & needed)

    def _mark_unchecked(self) -> None:
        """Decide, for the whole template, which findings a character test on job values can judge.

        One value can change how everything after it is quoted: a stray quote flips the quoting of
        the rest of the line, so a quote from one value and a command character from another are
        enough. So:

        * a source the template rewrites is not checkable, wherever it is written (also when the
          rewrite comes after a finding, in a later loop pass);
        * when any finding of the template has a source that is not checkable or opaque, or a
          written source is opaque or rewritten so that it can gain a quote or a character that
          does harm unquoted, it can bring the quote that lets the other values out: no finding
          of the template is checkable, and its writes are not recorded;
        * otherwise the template's writes go into Report.writes: when the job check sees a value
          close its quotes (a finding with a quote in ``breakout``, at any severity), the harmful
          characters of every written value count, also of values that have no finding.
        """
        indexes = [
            i for i, f in enumerate(self.report.findings) if f.location == self.location and f.kind == VULNERABILITY
        ]
        for i in indexes:
            finding = self.report.findings[i]
            needed = finding.breakout | finding.requires | finding.closes
            unchecked = set(finding.unchecked) | set(self._unchecked(finding.refs, needed))
            self.report.findings[i] = dataclasses.replace(finding, unchecked=tuple(sorted(unchecked, key=repr)))
        poisoned = any(
            f.unchecked or any(ref.accessor == OPAQUE for ref in f.refs)
            for f in (self.report.findings[i] for i in indexes)
        ) or any(
            ref.accessor == OPAQUE or self._introduced.get(ref, charsets.NONE) & (QUOTE_CLOSERS | harm)
            for ref, harm in self._written.items()
        )
        reads = self.report.reads.setdefault(self.location, [])
        reads.extend(ref for ref in self._written if ref.accessor != OPAQUE and ref not in reads)
        for ref, rules in self._rewritten.items():
            known = self.report.rewritten.setdefault(ref, [])
            known.extend(rule for rule in sorted(rules, key=repr) if rule not in known)
        for call, name in self.literal_rewrites.items():
            # Also a call the analysis never reached: past its depth or its budget.
            if call in self._not_judged or call not in self._judged:
                self.report.add_rewrite(self.location, name)
        if not poisoned:
            for recorded, into in ((self._written, self.report.writes), (self._closers, self.report.closers)):
                if recorded:
                    by_ref = into.setdefault(self.location, {})
                    for ref, chars in recorded.items():
                        by_ref[ref] = by_ref.get(ref, charsets.NONE) | chars
        for i in indexes:
            finding = self.report.findings[i]
            if poisoned and finding.refs:
                finding = self.report.findings[i] = dataclasses.replace(finding, unchecked=finding.refs)
            regroups = self._regroups.get(finding.key())
            if (
                regroups is not None
                and finding.severity == charsets.MEDIUM
                and finding.key() not in self._splits
                and not finding.unchecked
                and self._quoted_operators <= regroups[0]
            ):
                # No template text after it holds a quoted command character for its quotes to flip, and the
                # job check sees its quotes: the words are plain.
                self.report.findings[i] = dataclasses.replace(
                    finding,
                    severity=charsets.LOW,
                    message=regroups[1],
                    level=charsets.level_of(charsets.LOW),
                    data_requires=frozenset(),
                )

    def note(self, message: str) -> None:
        if message not in self._noted:
            self._noted.add(message)
            self.report.unanalyzed.append(f"{self.location}: {message}")

    # -- statements ----------------------------------------------------------------------------

    def block(self, stmts: list[ast.stmt], states: States, env: Env) -> States:
        for stmt in stmts:
            states = self.statement(stmt, states, env)
            if len(states) > _MAX_STATES:
                states = frozenset(sorted(states, key=repr)[:_MAX_STATES])
                self.report.unanalyzed.append(f"{self.location}: too many shell contexts to follow, some dropped")
        return states

    def statement(self, stmt: ast.stmt, states: States, env: Env) -> States:
        self._steps += 1
        if self._steps > _MAX_STEPS:
            raise _BudgetExceeded()
        line = self.template.template_line(stmt)
        if line is not None:
            self._line = line
        if isinstance(stmt, ast.Expr):
            return self.expression_statement(stmt.value, states, env)
        if isinstance(stmt, ast.Assign):
            # `#capture name` ... `#end capture`: Cheetah swaps the writer for a collector, then reads it.
            if any(isinstance(t, ast.Name) and t.id.startswith(_COLLECTOR) for t in stmt.targets):
                self._capture.append([])
                self._in_capture_region += 1
                return states
            source = ast.unparse(stmt.value)
            if self._in_capture_region and source.startswith(_COLLECTOR) and source.endswith(".getvalue()"):
                written = self._capture.pop()
                self._in_capture_region -= 1
                text = join(*written) if written else CLEAN
                for target in stmt.targets:
                    self.bind(target, AV(chars=text.chars, sources=text.sources, whole=False), env)
                return states
            if len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "_v":
                # Cheetah writes a placeholder as `_v = <expr>` followed by `if _v is not None: write(...)`.
                self._pending = stmt.value
                return states
            value = self.ev(stmt.value, env)
            for target in stmt.targets:
                self.bind(target, value, env)
            return states
        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                self.bind(stmt.target, self.ev(stmt.value, env), env)
            return states
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            # An import in the code of a method (a `<% %>` block) binds its names like an assignment.
            for name, origin in import_bindings_of(stmt):
                env.assign(name, AV(py=origin))
            return states
        if isinstance(stmt, ast.Match):
            # Like the arms of an #if: any case, or none, renders.
            self.ev(stmt.subject, env)
            envs = [env.copy()]
            out = states
            for case in stmt.cases:
                case_env = env.copy()
                if case.guard is not None:
                    self.ev(case.guard, case_env)
                out = out | self.block(case.body, states, case_env)
                envs.append(case_env)
            env.local = {}
            env.merge(envs)
            return out
        if isinstance(stmt, ast.AugAssign):
            value = self.ev(stmt.value, env)
            if isinstance(stmt.target, ast.Name):
                env.assign(stmt.target.id, stringify(value) if value.nodes else value, weak=True)
            else:
                self.bind(stmt.target, value, env, weak=True)
            return states
        if isinstance(stmt, ast.If):
            if self._is_placeholder_write(stmt):
                pending, self._pending = self._pending, None
                return self.write_placeholder(pending, self._raw_expr(stmt), states, env)
            if (folded := _folded_test(stmt.test)) is not None:
                # Only one side of the #if ever renders.
                return self.block(stmt.body if folded else stmt.orelse, states, env)
            self.ev(stmt.test, env)
            then_env, else_env = env.copy(), env.copy()
            when_true, when_false = self.narrowing(stmt.test, env)
            for target, narrow in when_true:
                self.apply_narrowing(target, narrow, then_env)
            for target, narrow in when_false:
                self.apply_narrowing(target, narrow, else_env)
            out = self.block(stmt.body, states, then_env) | self.block(stmt.orelse, states, else_env)
            # A branch that ends in #continue, #break or #return does not reach the code after the #if.
            then_leaves, else_leaves = self._leaves(stmt.body), self._leaves(stmt.orelse)
            env.local = {}
            if then_leaves and not else_leaves:
                env.merge([else_env])
            elif else_leaves and not then_leaves:
                env.merge([then_env])
            else:
                env.merge([then_env, else_env])
            return out
        if isinstance(stmt, (ast.For, ast.While)):
            before = dict(env.local)
            hidden_before, assured_before = env.hidden, env.assured
            out = states
            current = states
            for _ in range(3):
                if isinstance(stmt, ast.For):
                    self.bind(stmt.target, element(self.ev(stmt.iter, env)), env, weak=True)
                    # In the body the targets are bound, whatever value they had.
                    env.hidden = env.hidden - _target_names(stmt.target)
                else:
                    self.ev(stmt.test, env)
                current = self.block(stmt.body, current, env)
                if current <= out:
                    break
                out = current = out | current
            # The body may run zero times, or leave early (#continue, #break): after the loop a name can
            # still have its value from before, or none, and what an iteration narrowed does not hold.
            env.hidden = (
                hidden_before | env.hidden | {k for k in env.local if k not in before and not _narrowing_key(k)}
            )
            env.assured = assured_before
            for key, value in list(env.local.items()):
                if value is before.get(key):
                    continue
                if _narrowing_key(key):
                    del env.local[key]
                elif key in before:
                    env.local[key] = join(before[key], value)
            return self.block(stmt.orelse, out, env)
        if isinstance(stmt, _TRY_STATEMENTS):
            self._speculative += 1
            self._in_try += 1
            try:
                body_env = env.copy()
                out = self.block(stmt.body, states, body_env)
                # A handler starts wherever the body stopped: from before it, or from after it.
                handler_envs = []
                for handler in stmt.handlers:
                    handler_env = env.outside()
                    handler_env.merge([env.copy(), body_env])
                    out = out | self.block(handler.body, states | out, handler_env)
                    handler_envs.append(handler_env)
                out = self.block(stmt.orelse, out, body_env)
            finally:
                self._speculative -= 1
                self._in_try -= 1
            env.local = {}
            env.merge([body_env, *handler_envs])
            return self.block(stmt.finalbody, out, env)
        if isinstance(stmt, ast.With):
            return self.block(stmt.body, states, env)
        if isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                if isinstance(target, ast.Subscript):
                    # `#del a[0]` is `a.__delitem__(0)`.
                    attribute(self.ev(target.value, env), "__delitem__")
                    self._unorder(target.value, env)
            return states
        if isinstance(stmt, ast.Return) and stmt.value is not None and self._returns:
            self._returns[-1].append(self.ev(stmt.value, env))
        return states

    # -- narrowing by #if tests ---------------------------------------------------------------

    def _leaves(self, stmts: list[ast.stmt]) -> bool:
        """The block ends in a statement after which the code that follows the #if does not run."""
        if not stmts:
            return False
        last = stmts[-1]
        if isinstance(last, ast.Raise):
            return not self._in_try
        return isinstance(last, (ast.Continue, ast.Break, ast.Return))

    def narrowing(self, test: ast.expr, env: Env) -> tuple[list[tuple[ast.expr, Any]], list[tuple[ast.expr, Any]]]:
        """What a test that is true, or false, says about the values it looks at.

        Each entry pairs the expression of the value (a template name or a local variable) with
        a function from its abstract value to the narrowed one. Tests that are not recognised
        say nothing.
        """
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            when_true, when_false = self.narrowing(test.operand, env)
            return when_false, when_true
        if isinstance(test, ast.BoolOp):
            parts = [self.narrowing(value, env) for value in test.values]
            if isinstance(test.op, ast.And):
                return [n for when_true, _ in parts for n in when_true], _either([f for _, f in parts])
            return _either([when_true for when_true, _ in parts]), [n for _, when_false in parts for n in when_false]
        if isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute):
            name = ast.unparse(test.func)
            pattern = _const(test.args[0]) if test.args else None
            if name in ("re.match", "re.search", "re.fullmatch") and len(test.args) == 2 and not test.keywords:
                if isinstance(pattern, str) and (name != "re.search" or charsets.regex_anchored_start(pattern)):
                    if name == "re.fullmatch":
                        pattern = f"(?:{pattern})\\Z"
                    constraint = regex_constraint(pattern)
                    return [(test.args[1], lambda v, c=constraint: _constrained(v, c))], []
            return [], []
        if isinstance(test, ast.Compare) and len(test.ops) == 1:
            left, op, right = test.left, test.ops[0], test.comparators[0]
            found: tuple[list[tuple[ast.expr, Any]], list[tuple[ast.expr, Any]]] = ([], [])
            if isinstance(op, (ast.Eq, ast.NotEq)):
                found = self._equal_narrowing(left, right, env) or self._equal_narrowing(right, left, env) or ([], [])
            elif isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, (ast.List, ast.Tuple, ast.Set)):
                literals = [_const(elt) for elt in right.elts]
                if literals and all(isinstance(literal, str) for literal in literals):
                    found = self._literal_narrowing(left, [str(literal) for literal in literals], env)
            return found if isinstance(op, (ast.Eq, ast.In)) else (found[1], found[0])
        return [], []

    def _equal_narrowing(
        self, target: ast.expr, other: ast.expr, env: Env
    ) -> tuple[list[tuple[ast.expr, Any]], list[tuple[ast.expr, Any]]] | None:
        """Narrowings when `target == other` is true, and when it is false; None when there are none."""
        literal = _const(other)
        if isinstance(literal, str):
            found = self._literal_narrowing(target, [literal], env)
            return found if found != ([], []) else None
        # `x == re.sub(pattern, '_', x)`: the value holds no character the pattern replaces, except
        # those of the replacement itself.
        replacement = _const(other.args[1]) if isinstance(other, ast.Call) and len(other.args) == 3 else None
        pattern = self._literal(other.args[0], env) if isinstance(other, ast.Call) and other.args else None
        if (
            isinstance(other, ast.Call)
            and ast.unparse(other.func) in ("re.sub", "re.subn")
            and len(other.args) == 3
            and not other.keywords
            and isinstance(pattern, str)
            and isinstance(replacement, str)
            and "\\" not in replacement
            and ast.unparse(_unwrap_str(other.args[2])) == ast.unparse(_unwrap_str(target))
        ):
            removed = charsets.regex_removed(pattern)
            if removed is not None:
                kept = charsets.probe(replacement)
                removed = charsets.Removed(removed.everywhere - kept, removed.start - kept, removed.start_repeats)
                return [(target, lambda v, r=removed: _without_removed(v, r))], []
        return None

    def _literal_narrowing(
        self, target: ast.expr, literals: list[str], env: Env
    ) -> tuple[list[tuple[ast.expr, Any]], list[tuple[ast.expr, Any]]]:
        """Narrowings when the target is one of the literals, and when it is none of them."""
        groups = self._conditional_groups(target, env)
        if groups is not None:
            # `$cond.selector == 'a'`: only the parameters of the <when value="a"> block exist.
            prefix = _template_path(_unwrap_str(target))
            if prefix is None:
                return [], []
            group_target = ast.Constant(value=prefix.rsplit(".", 1)[0])
            sides: list[list[tuple[ast.expr, Any]]] = []
            for values in (set(literals), None):
                restricted = [
                    group.restrict(values if values is not None else set(group.case_values) - set(literals))
                    for group in groups
                ]
                if any(r is None for r in restricted):
                    sides.append([])
                else:
                    sides.append([(group_target, lambda v, r=restricted: AV(nodes=tuple(r)))])
            return sides[0], sides[1]
        value = join(*(AV(parts=(literal,)) if literal else CLEAN for literal in literals))
        narrowed: list[tuple[ast.expr, Any]] = [(target, lambda v, value=value: value)]
        bare = _unwrap_str(target)
        path = _template_path(bare)
        if path is not None and not any("X" in literal or "__" in literal for literal in literals):
            # The default sanitizer writes `X` or a `__name__` token for each character it replaces, so a text
            # without them is the raw value as well.
            found = self.resolve(path, env, False, exact=False)
            if (
                found.nodes
                and not found.tainted
                and all(isinstance(n, Value) and n.raw_as_plain_text for n in found.nodes)
            ):
                raw_value = ast.Subscript(value=bare, slice=ast.Constant(value="value"), ctx=ast.Load())
                narrowed.append((raw_value, lambda v, value=value: value))
        return narrowed, []

    def _conditional_groups(self, target: ast.expr, env: Env) -> list[Group] | None:
        """The conditionals whose selector the expression is, None when it is not a selector."""
        path = _template_path(_unwrap_str(target))
        if path is None or "." not in path:
            return None
        parent, selector = path.rsplit(".", 1)
        owner = self.resolve(parent, env, False)
        groups = [node for node in owner.nodes if isinstance(node, Group)]
        if not groups or len(groups) != len(owner.nodes) or any(g.selector != selector for g in groups):
            return None
        return groups

    def apply_narrowing(self, target: ast.expr, narrow: Any, env: Env) -> None:
        target = _unwrap_str(target)
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            # A dotted template name given directly (the conditional that owns a selector).
            env.local[RESTRICTED + target.value] = narrow(self.resolve(target.value, env, False))
            return
        if isinstance(target, ast.Name) and target.id in env.local:
            current = env.local[target.id]
            if not current.nodes:
                env.local[target.id] = narrow(current)
            return
        path = _template_path(target)
        if path is None:
            return
        first = path.split(".")[0]
        if first not in env.local and first in env.shared:
            # `#set global` names can change in any #def the template calls.
            return
        if "." not in path and path in env.local:
            if not env.local[path].nodes:
                env.local[path] = narrow(env.local[path])
            # A local holding a parameter: `$p.value` and the like stay raw, so nothing is narrowed.
            return
        env.local[NARROWED + path] = narrow(stringify(self.resolve(path, env, True)))

    @staticmethod
    def _is_placeholder_write(stmt: ast.If) -> bool:
        test = stmt.test
        return (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "_v"
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.IsNot)
        )

    @staticmethod
    def _raw_expr(stmt: ast.If) -> str | None:
        for node in ast.walk(stmt):
            if isinstance(node, ast.keyword) and node.arg == "rawExpr":
                value = _const(node.value)
                return value if isinstance(value, str) else None
        return None

    def expression_statement(self, node: ast.expr, states: States, env: Env) -> States:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "write" and node.args:
            arg = node.args[0]
            text = _const(arg)
            if isinstance(text, str):
                return self.write_literal(text, states)
            if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "_filter" and arg.args:
                return self.write_value(self.ev(arg.args[0], env), None, states, env)
            return self.write_value(self.ev(arg, env), None, states, env)
        if block := self._block_call(node):
            return self.inline(block, [], states, env)
        self.ev(node, env)
        return states

    def _block_call(self, node: ast.expr) -> str | None:
        """The name of a `#block` called as ``self.name(trans=trans)``: its method writes its text in place."""
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
            and node.func.attr in self.template.helpers
            and not node.args
            and [(k.arg, getattr(k.value, "id", None)) for k in node.keywords] == [("trans", "trans")]
        ):
            return node.func.attr
        return None

    def bind(self, target: ast.expr, value: AV, env: Env, weak: bool = False) -> None:
        if isinstance(target, ast.Name):
            env.assign(target.id, value, weak)
        elif isinstance(target, (ast.Tuple, ast.List)):
            if value.items is not None and len(value.items) == len(target.elts):
                for elt, item in zip(target.elts, value.items):
                    self.bind(elt, item, env, weak)
            else:
                for elt in target.elts:
                    self.bind(elt.value if isinstance(elt, ast.Starred) else elt, element(value), env, weak)
        elif isinstance(target, ast.Subscript):
            base = target.value
            # self._CHEETAH__globalSetVars["name"] = value, from `#set global`
            key = _const(target.slice)
            if isinstance(base, ast.Attribute) and base.attr == "_CHEETAH__globalSetVars" and isinstance(key, str):
                # One store for every path and #def: it holds what any of them set.
                env.shared[key] = join(env.shared.get(key), value)
                env.assured = env.assured | {key}
                for narrowed in _keys_of(env.local, key):
                    del env.local[narrowed]
            else:
                # `#set a[k] = v` is `a.__setitem__(k, v)`.
                attribute(self.ev(base, env), "__setitem__")
                if name := self._local_name(base, env):
                    env.assign(name, AV(elem=join(value, self.ev(target.slice, env)), values=value), weak=True)

    # -- writes --------------------------------------------------------------------------------

    def write_literal(self, text: str, states: States) -> States:
        if self._capture:
            return states
        self._writes += 1
        if self.language == "shell":
            if any(shell.quotes_operators(state, text) for state in states):
                self._quoted_operators = self._writes
            return frozenset(shell.feed(state, text, self.events, self._judge_substitution) for state in states)
        return frozenset(self._feed_text(state, text, self.language) for state in states)

    @staticmethod
    def _feed_text(state: _Text, text: str, language: str = "") -> _Text:
        quote, esc, escaped, evaluated, fstring = state.quote, state.esc, state.escaped, state.evaluated, state.fstring
        opens_evaluated, opens_fstring = state.opens_evaluated, state.opens_fstring
        command, raw = state.command, state.raw
        opener = _EVALUATED_STRING.get(language)
        code = ""  # program text of this chunk before the current position, outside strings
        written = ""  # the text of the current string of a command in this chunk, its escapes as written
        for c in text:
            if c == "\n" and not esc:
                # Only a value on the same line is taken to follow the escaped quote: a Python string
                # ends with its line, and elsewhere every later quote of the script would be off by
                # one, which rarely still parses.
                escaped = ""
            if esc:
                esc = False
                if quote and command is not None:
                    written += "\\" + c
            elif c == "\\":
                esc = True
            elif quote:
                if c == quote or c == "\n":
                    quote = ""
                    evaluated = fstring = False
                    command, written = None, ""
                elif command is not None:
                    written += c
            elif c in "'\"":
                quote = c
                evaluated = bool(opener and opener.search(code[-40:]))
                fstring = language == "python" and bool(_FSTRING_PREFIX.search(code[-3:]))
                command = shell.SCRIPT if language == "python" and _SHELL_SINK.search(code[-60:]) else None
                raw = language == "python" and bool(_RAW_PREFIX.search(code[-3:]))
            if not quote:
                # A call's arguments can start on the next line.
                code = "" if c == "\n" and not code.rstrip().endswith("(") else code + c
        if command is not None and written:
            command = shell.feed(command, written if raw else _python_unescape(written))
        if quote:
            opens_evaluated = opens_fstring = False
        elif text:
            opens_evaluated = bool(opener and opener.search(code[-40:]))
            opens_fstring = language == "python" and bool(_FSTRING_PREFIX.search(code[-3:]))
        return _Text(quote, esc, escaped, evaluated, fstring, command, raw, opens_evaluated, opens_fstring)

    def write_placeholder(self, node: ast.expr | None, raw_expr: str | None, states: States, env: Env) -> States:
        if isinstance(node, ast.Call) and not self._capture:
            callee = self.ev(node.func, env)
            if callee.helper and not self._returns_value(callee.helper):
                # `$helper(...)` written directly: its text continues the surrounding command.
                args = [self.ev(arg, env) for arg in node.args]
                keywords = {k.arg: self.ev(k.value, env) for k in node.keywords if k.arg}
                return self.inline(callee.helper, args, states, env, keywords)
            if callee.py in _NONE_FUNCTIONS:
                # Cheetah writes nothing for a placeholder whose value is None.
                self.ev(node, env)
                return states
        datasets = self._dataset_path(node, env) if node is not None and self.language == "shell" else ()
        outer = self._placeholder
        name = _namespace_key(node)
        self._placeholder = (id(node), name) if name is not None and not self._capture else None
        try:
            return self.write_value(self.ev(node, env), raw_expr, states, env, datasets)
        finally:
            self._placeholder = outer

    def _returns_value(self, name: str) -> bool:
        """A helper with `#return value` is a function: its result is written, not what it wrote."""
        method = self.template.helpers.get(name)
        return method is not None and any(
            isinstance(node, ast.Return) and node.value is not None for stmt in method.body for node in ast.walk(stmt)
        )

    def write_value(
        self, value: AV, raw_expr: str | None, states: States, env: Env, datasets: tuple[Data, ...] = ()
    ) -> States:
        """``datasets``: the value is the path of these input datasets."""
        if value.helper and not self._capture:
            if self._returns_value(value.helper):
                return self.write_value(self.call_helper(value.helper, [], env), raw_expr, states, env)
            return self.inline(value.helper, [], states, env)
        text = stringify(value)
        if text.tainted:
            self._record_write(text)
        if self._capture:
            for node in value.nodes:
                if isinstance(node, Special) and node.path.startswith("configfile:"):
                    # Captured text can be changed before it is written, the --sandbox before the path too.
                    self._sandboxed[node.path[len("configfile:") :]] = False
            self._capture[-1].append(text)
            return states
        if text.alts:
            # One of several strings: each is written from here, with the quotes of its own literal text.
            after_any: States = frozenset()
            for alternative in text.alts:
                after_any = after_any | self.write_value(alternative, raw_expr, states, env)
            return after_any
        if text.parts is not None and (len(text.parts) != 1 or isinstance(text.parts[0], str)):
            # A string assembled in Python: its literal text is command text like any other.
            for part in text.parts:
                if isinstance(part, str):
                    states = self.write_literal(part, states)
                else:
                    states = self.write_value(part, raw_expr, states, env)
            return states
        if self.language != "shell":
            after_config: set[_Text] = set()
            for state in states:
                command = None
                if state.command is not None:
                    command, after_value = shell.placeholder(state.command)
                    state = dataclasses.replace(state, command=after_value)
                if not text.tainted:
                    after_config.add(state)
                    continue
                escaped = bool(state.quote) and state.escaped == state.quote
                evaluated, fstring = state.evaluated, state.fstring
                if not state.quote and text.quoted in _LITERALS:
                    # json.dumps() or repr() writes a string of its own: one the code before it runs, or an
                    # f-string.
                    evaluated, fstring = state.opens_evaluated, state.opens_fstring
                self.judge_config(text, state.quote, raw_expr, escaped, evaluated, fstring, command, state.raw)
                self._record_escape_closer(text, (state.quote,))
                if self._can_escape_config_quote(text, state.quote):
                    self._record_closers(text, frozenset("\\"))
                    state = dataclasses.replace(state, escaped=state.quote)
                after_config.add(state)
            return frozenset(after_config)
        out = set()
        tool_path = bool(value.nodes) and not text.tainted and all(map(_is_tool_path, value.nodes))
        dataset = self._substitution_key(value, text, datasets)
        written = charsets.NONE if text.tainted else _template_chars(value)
        if written:
            self._writes += 1
        for state in states:
            context, after = shell.placeholder(state, tool_path, dataset)
            if context.comment:
                out.add(after)
                continue
            self.note_reader(value, context)
            if written & shell.inert_operators(context.quote, state.script):
                # Template text too: a stray quote of an earlier value flips it.
                self._quoted_operators = self._writes
            if "\\" in written and context.quote in ("", '"'):
                # A backslash at its end escapes the first character of what follows.
                after = after._replace(backslash=True)
            if text.tainted:
                escaped = bool(context.quote) and state.escaped == context.quote
                self.judge_shell(text, context, raw_expr, escaped, state=state)
                self._record_escape_closer(text, (context.quote, context.inner))
                own_escapes = "\\" in _escaped_here(text, context.quote, state)
                if context.quote in ('"', shell.ANSI) and not context.lang and "\\" in text.chars and not own_escapes:
                    self._record_closers(text, frozenset("\\"))
                    after = after._replace(escaped=context.quote)
                literal = _escaped_here(text, "", state)
                if (
                    not context.quote
                    and text.quoted != "shlex"
                    and (opening := (text.chars - literal) & frozenset("'\"\\"))
                ):
                    # shlex.quote balances the quotes it writes; any other quote here opens a string.
                    self._record_closers(text, opening)
                    if "\\" in opening:
                        after = after._replace(backslash=True)
            out.add(after)
        return frozenset(out)

    def _substitution_key(self, value: AV, text: AV, datasets: tuple[Data, ...]) -> str:
        """The key the shell lexer gets for a value that is the path of input datasets, "" for other values."""
        if text.tainted:
            return ""
        if not datasets:
            datasets = tuple(n for n in value.nodes if isinstance(n, Data) and not n.output)
            if not datasets or len(datasets) != len(value.nodes):
                return ""
        key = ",".join(data.path for data in datasets)
        self._substitution_datasets[key] = datasets
        return key

    def _judge_substitution(self, read: tuple[tuple[str, str], ...], context: shell.Context | None) -> None:
        """A command substitution writes the content of the datasets it reads; ``context``: where."""
        for key, reader in dict.fromkeys(read):
            text = stringify(dataset_content(self._substitution_datasets[key]))
            if reader in shell.DECOMPRESSORS:
                # The job check reads the dataset's file, not what decompressing it writes.
                self._record(text.sources, charsets.PROBE, False)
            for ref in source_refs(text.sources):
                # Its output reads no quotes: it does no harm once another value flips the quoting.
                self._written.setdefault(ref, charsets.NONE)
            if context is not None:
                self.judge_shell(text, context, f"$({reader} ${key})", substitution=True)

    def _can_escape_config_quote(self, text: AV, quote: str) -> bool:
        """The value can end in a backslash that escapes the closing quote of a string in a program."""
        if not quote or "\\" not in text.chars or self.language not in shell.CODE_LANGUAGES:
            return False
        if text.quoted == "json" or (text.quoted in _PYTHON_LITERALS and self.language == "python"):
            return False
        # In sh only double quotes treat a backslash as an escape.
        return self.language != "sh" or quote == '"'

    def sandboxed(self, name: str) -> bool:
        """Whether the template only ever writes the path of configfile ``name`` as the program file of a sed
        under --sandbox.

        The analysis follows values, and a value made from the path (``str()``, a method, a format, a capture)
        no longer is it: so every mention of the name in the template must be a `$name` placeholder that the
        analysis saw written there, and the template must look nothing up by a computed name.
        """
        if not self._sandboxed.get(name) or any(
            f.rule == "template-reflection" and f.location == self.location for f in self.report.findings
        ):
            return False
        placed = self._placed.get(name, set())
        methods = [self.template.main, *self.template.helpers.values()]
        statements: list[ast.AST] = [*self.template.imports, *self.template.attrs]
        statements += [node for m in methods for node in (*m.body, *m.defaults.values(), *m.at_definition)]
        # The literal text a template writes, how it wrote each placeholder and the names it looks up are no
        # mention of a name; any other string can be one (`getVar('name')`).
        written: set[int] = set()
        for statement in statements:
            for node in ast.walk(statement):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "write":
                    written.update(id(arg) for arg in node.args)
                elif isinstance(node, ast.keyword) and node.arg == "rawExpr":
                    written.add(id(node.value))
                elif isinstance(node, ast.Call) and _namespace_key(node, dotted=True) is not None:
                    written.add(id(node.args[1]))
        word = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
        for statement in statements:
            for node in ast.walk(statement):
                key = _namespace_key(node, dotted=True)
                if key is not None and key.split(".")[0] == name and id(node) not in placed:
                    return False
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in written
                    and word.search(node.value)
                ):
                    return False
        return True

    def note_reader(self, value: AV, context: shell.Context) -> None:
        names = [
            node.path[len("configfile:") :]
            for node in value.nodes
            if isinstance(node, Special) and node.path.startswith("configfile:")
        ]
        for name in names:
            # Any other place of its path, on any path through the template, can hand the file to a command
            # that runs it without the sandbox.
            placeholder = self._placeholder if self._placeholder and self._placeholder[1] == name else None
            self._sandboxed[name] = self._sandboxed.get(name, True) and context.sandboxed_file and bool(placeholder)
            if placeholder:
                self._placed.setdefault(name, set()).add(placeholder[0])
        # `Rscript '$script'`, `R --vanilla < '$script'`, `awk -f '$script'`: the program the command runs.
        if not (context.cmd and (context.first_arg or context.role in ("stdin", "scriptfile"))):
            return
        if context.cmd in shell.PROGRAM_IS_ARGUMENT and context.role != "scriptfile":
            # awk and sed take their program as an argument or with -f: any other file is data.
            return
        for name in names:
            self.readers.setdefault(name, set()).add(context.cmd)

    def judge_shell(
        self,
        text: AV,
        context: shell.Context,
        raw_expr: str | None,
        escaped: bool = False,
        substitution: bool = False,
        state: shell.ShellState | None = None,
    ) -> None:
        """``escaped``: an earlier user value in the same kind of quotes can end in a backslash.
        ``substitution``: the value is the output of a command substitution, which the shell only splits and
        globs, and only unquoted. ``state``: the shell state the value is written from."""
        chars = text.chars
        verdicts: list[Verdict] = []
        script = self.script
        if context.call and context.role == "cmd" and not chars & shell.SEPARATORS:
            # `tool --start int(VALUE)`: bash fails to parse the line at the `(`. Where the word could still be
            # a function's name (`int() { ...; }; int`), a value needs a separator to run a command after it;
            # one without is a word of that text.
            context = dataclasses.replace(context, role="arg", first_arg=False)
        if escaped and (verdict := charsets.unquoted(chars, text.words, script)):
            # The earlier value escaped its closing quote, so the quote that opens this value closes
            # that string instead, and this value is written unquoted.
            self.finding(
                verdict._replace(why=f"{verdict.why}, once an earlier value escapes the closing quote"),
                text,
                f"{context.describe()}, after a value that can end in a backslash",
                raw_expr,
                needs_closer="'" if context.quote == shell.ANSI else context.quote,
            )
        if context.role == "cmd" and context.lead and text.whole:
            verdicts.append(
                Verdict("command-position", charsets.HIGH, chars, "chooses the program that is run", charsets.NONE)
            )
        if context.assign == "name":
            why = "names the variable that is set, such as BASH_ENV, PATH or LD_PRELOAD"
            verdicts.append(Verdict("variable-name", charsets.HIGH, chars, why, charsets.NONE))
        elif context.assign and not context.quote and (split := chars & charsets.WHITESPACE):
            if context.assign in ("env", "split"):
                why = "can split into more words, which set other variables or run a command"
                verdicts.append(Verdict("argument-injection", charsets.HIGH, split, why))
            else:
                # bash and dash from 0.5.11 take a declaration's operand whole; older dash splits it.
                why = "can split into more operands where the shell splits them, which set other variables"
                verdicts.append(
                    Verdict("argument-injection", charsets.MEDIUM, split, why, data_requires=frozenset("="))
                )
        quoted_for_here = text.quoted == "shlex" and not context.quote and not context.lang
        # Verdicts that read the quotes the escaping writes themselves.
        own_quotes: list[Verdict] = []
        if not quoted_for_here:
            if text.quoted == "shlex":
                chars = chars | {"'"}
            elif text.quoted == "pyrepr" and text.tainted:
                chars = chars | (REPR_PUNCTUATION if "'" in chars else REPR_PUNCTUATION - {'"'})
            # What the shell reads of the word. A program inside it still gets the quote.
            outer = chars - _escaped_here(text, context.quote, state)
            if not context.lang:
                chars = outer
            if substitution:
                verdict = None if context.quote else charsets.substituted(outer)
            elif text.quoted == "pystr":
                verdict = None
                own_quotes = _repr_verdicts(context.quote, outer, text.words, script)
            else:
                verdict = _quoting_verdict(context.quote, outer, text.words, script)
            if verdict:
                verdicts.append(verdict)
            if context.lang == "sh":
                if text.quoted == "pystr":
                    nested = _repr_verdicts(context.inner, chars, text.words, script)
                    own_quotes.extend(
                        v._replace(rule="nested-interpreter", why=f"in the nested shell, {v.why}") for v in nested
                    )
                elif verdict := _quoting_verdict(context.inner, chars, text.words, script):
                    verdicts.append(
                        verdict._replace(rule="nested-interpreter", why=f"in the nested shell, {verdict.why}")
                    )
            elif context.lang == "sed" and context.sed is not None:
                # With --sandbox, GNU sed refuses a program with e, r, w or the e and w flags of s.
                if not context.sandbox and (verdict := sed.verdict(chars, context.sed)):
                    verdicts.append(verdict)
            elif context.lang:
                if verdict := charsets.code(context.lang, chars, context.inner):
                    verdicts.append(verdict)
        # Also where the value can leave its place otherwise: a check that refuses only data finds these alone.
        if "/" in chars:
            if context.role in ("redir", "stdin") or (context.role == "arg" and context.cmd in shell.FILE_COMMANDS):
                verdicts.append(
                    Verdict(
                        "path-traversal",
                        charsets.MEDIUM,
                        frozenset("/"),
                        "can name a file outside the job directory",
                    )
                )
        first = chars if text.lead is None else text.lead
        if "-" in chars and "-" in first and context.option_position:
            verdicts.append(
                Verdict(
                    "option-injection",
                    charsets.LOW,
                    frozenset("-"),
                    "can begin with a dash and be read as an option",
                    frozenset((charsets.LEADING_DASH,)),
                    level=charsets.DATA,
                )
            )
        where = context.describe() + (", as the output of a command substitution" if substitution else "")
        for verdict in verdicts:
            self.finding(verdict, text, where, raw_expr)
        for verdict in own_quotes:
            self.finding(verdict, text, f"{where}, between the quotes repr() writes", raw_expr, escaping=False)

    def judge_config(
        self,
        text: AV,
        quote: str,
        raw_expr: str | None,
        escaped: bool = False,
        evaluated: bool = False,
        fstring: bool = False,
        command: shell.Context | None = None,
        raw_string: bool = False,
    ) -> None:
        """``escaped``: an earlier user value in the same kind of string can end in a backslash.
        ``evaluated``: the string is code that the script runs (``eval('...')``).
        ``fstring``: the string is a Python f-string.
        ``command``: the string is a command a shell runs (``os.system('...')``), the value's place in it.
        ``raw_string``: the string is a raw Python string, where a backslash escapes nothing."""
        if self.sandbox:
            # As for a sed -e program after --sandbox: GNU sed refuses e, r, w and the e and w flags of s.
            return
        chars = text.chars
        if fstring and "{" in chars:
            # {...} in an f-string is an expression; with parentheses it can call anything. json.dumps() and
            # repr() keep braces.
            severity = charsets.HIGH if "(" in chars else charsets.MEDIUM
            self.finding(
                Verdict(
                    "configfile-injection",
                    severity,
                    chars & frozenset("{}()"),
                    "can open an f-string expression",
                    frozenset("{"),
                ),
                text,
                (
                    f"inside an f-string {quote}...{quote} of a python script"
                    if quote
                    else "as an f-string of a python script"
                ),
                raw_expr,
            )
        if evaluated and self.language in shell.CODE_LANGUAGES:
            # Escaping only keeps the value inside the string; the script then runs the string.
            verdict = charsets.code(self.language, chars, "")
            if verdict:
                self.finding(
                    verdict._replace(rule="configfile-injection", why=f"{verdict.why} when it runs the string"),
                    text,
                    (
                        f"inside a {quote}...{quote} string that the {self.language} script evaluates as code"
                        if quote
                        else f"as a string that the {self.language} script evaluates as code"
                    ),
                    raw_expr,
                )
                return
        if not quote and (text.quoted == "json" or (text.quoted in _PYTHON_LITERALS and self.language == "python")):
            # A literal written as code: JSON from json.dumps, or a Python list or string from repr().
            return
        if quote and text.quoted in _LITERALS:
            # json.dumps() and repr() escape the value's backslashes: it cannot escape the closing quote.
            chars = chars - {"\\"}
        if quote and text.quoted == "pystr":
            # Inside a string, the quotes repr() writes end it: ', and " for a value with a '.
            chars = chars | (frozenset("'\"") if "'" in chars else frozenset("'"))
        if command is not None and not command.comment and not (text.quoted == "shlex" and not command.quote):
            # The string keeps the value inside it; the shell that runs the string then reads it.
            # An escape the value brings into the string (\x3b) writes any character there.
            escapes = "\\" in chars and not raw_string
            read, words = (chars | charsets.PROBE, None) if escapes else (chars, text.words)
            if verdict := _quoting_verdict(command.quote, read, words, False):
                if escapes:
                    verdict = verdict._replace(
                        breakout=_verdict_breakout(verdict) | {charsets.ESCAPE},
                        requires=verdict.requires | {charsets.ESCAPE} if verdict.requires else verdict.requires,
                    )
                self.finding(
                    verdict._replace(rule="configfile-injection", why=f"{verdict.why} in the shell that runs it"),
                    text,
                    f"inside a {quote}...{quote} string that the {self.language} script runs in a shell,"
                    f" {command.describe()}",
                    raw_expr,
                )
        if escaped and self.language in shell.CODE_LANGUAGES:
            # The earlier value escaped the closing quote of its string; the quote that opens this
            # value's string closes it instead, so this value is program text.
            verdict = charsets.code(self.language, chars, "")
            if verdict:
                why = f"{verdict.why}, once an earlier value on the line escapes the closing quote"
                self.finding(
                    verdict._replace(rule="configfile-injection", why=why),
                    text,
                    f"inside a {quote}...{quote} string of a {self.language} script, after a value that can end"
                    " in a backslash",
                    raw_expr,
                    needs_closer=quote,
                )
                return
        where = f"inside a {quote}...{quote} string" if quote else "outside any string"
        if self.language in shell.CODE_LANGUAGES:
            verdict = charsets.code(self.language, chars, quote)
            if verdict:
                verdict = verdict._replace(rule="configfile-injection")
                self.finding(verdict, text, f"{where} of a {self.language} script", raw_expr)
            return
        hit = chars & frozenset(quote + "\n")
        if hit:
            # Nothing runs a data file; what a changed line does depends on the program that reads it.
            why = "can end the string or add lines to the file"
            self.finding(
                Verdict("configfile-injection", charsets.LOW, hit, why, level=charsets.DATA),
                text,
                f"{where} of a data file",
                raw_expr,
            )

    def server_sink(self, name: str, text: AV) -> None:
        """A user-controlled value passed to Python that runs a command, or opens or changes a file, while rendering."""
        if not text.tainted:
            return
        changes = _changes_the_server(name)
        executes = not name.startswith("open") and not changes
        verdict = Verdict(
            "server-injection",
            charsets.CRITICAL if executes else charsets.HIGH,
            text.chars,
            "decides what the Galaxy server process "
            + ("executes" if executes else "changes in its files or state" if changes else "opens"),
            charsets.NONE,
        )
        self.finding(verdict, text, f"into `{name}(...)` in template Python", name)

    def finding(
        self,
        verdict: Verdict,
        text: AV,
        where: str,
        raw_expr: str | None,
        needs_closer: str | None = None,
        escaping: bool = True,
    ) -> None:
        """``needs_closer``: the quote of the value's string, when the finding holds only once another
        value has escaped the closing quote; until then only that quote or a backslash closes it.
        ``escaping``: the verdict does not read what an escaping writes, see _breakout."""
        refs = source_refs(text.sources)
        escaped = (
            frozenset().union(*(self._escapes.get(ref, charsets.NONE) for ref in refs)) if escaping else charsets.NONE
        )
        breakout, requires, closes = _breakout(verdict, text, self.language, escaped, self.script)
        source = "; ".join(sorted(text.sources)[:3])
        expr = f" (`{raw_expr}`)" if raw_expr else ""

        def message(verdict: Verdict) -> str:
            return f"{source} is written {where}{expr} and {verdict.why}. Characters that get through: {charsets.show(verdict.chars)}"

        regroups = verdict if charsets.regroups(verdict) else None
        if regroups is not None:
            # Medium unless the end of the template shows that its quotes can only regroup words.
            verdict = charsets.split_words(verdict.chars)
        severity = verdict.severity
        if all(CONDITIONAL in s for s in text.sources) and severity != charsets.LOW:
            severity = charsets.SEVERITIES[charsets.SEVERITIES.index(severity) - 1]
        finding = Finding(
            rule=verdict.rule,
            kind=VULNERABILITY,
            severity=severity,
            message=message(verdict),
            location=self.location,
            line=self._line,
            expr=raw_expr,
            source=source,
            context=where,
            chars=charsets.show(verdict.chars),
            refs=refs,
            breakout=breakout,
            requires=requires,
            closes=closes if needs_closer is None else text.chars & frozenset(needs_closer + "\\"),
            needs_closer=needs_closer is not None,
            unchecked=self._unchecked(refs, breakout | requires | closes),
            level=verdict.level or charsets.level_of(severity),
            data_requires=verdict.data_requires,
        )
        self.report.add(finding)
        key = finding.key()
        if regroups is not None:
            first = self._regroups.get(key, (self._writes, message(regroups)))
            self._regroups[key] = (min(first[0], self._writes), first[1])
        elif verdict.rule == "argument-injection" and severity != charsets.LOW:
            self._splits.add(key)

    # -- helpers (#def) ------------------------------------------------------------------------

    def _helper_env(self, method: Method, args: list[AV], env: Env, keywords: dict[str, AV] | None = None) -> Env:
        helper_env = env.outside()
        for i, name in enumerate(method.args):
            if i < len(args):
                helper_env.local[name] = args[i]
            elif keywords and name in keywords:
                helper_env.local[name] = keywords[name]
            else:
                helper_env.local[name] = self.ev(method.defaults.get(name), env)
        return helper_env

    def _too_deep(self, method: Method | None, args: list[AV], keywords: dict[str, AV] | None) -> bool:
        if method is not None and self._depth < _MAX_DEPTH:
            return False
        if method is not None:
            # The helper can read the namespace itself, whatever its arguments hold.
            self.note(f"#def calls nest deeper than {_MAX_DEPTH}, what the deeper ones read was not followed")
        return True

    def inline(
        self, name: str, args: list[AV], states: States, env: Env, keywords: dict[str, AV] | None = None
    ) -> States:
        method = self.template.helpers.get(name)
        if method is None or self._too_deep(method, args, keywords):
            return states
        self._depth += 1
        try:
            return self.block(method.body, states, self._helper_env(method, args, env, keywords))
        finally:
            self._depth -= 1

    def call_helper(self, name: str, args: list[AV], env: Env, keywords: dict[str, AV] | None = None) -> AV:
        """The text a helper produces, when it is used as a value rather than written in place."""
        method = self.template.helpers.get(name)
        if method is None or self._too_deep(method, args, keywords):
            for value in [*args, *(keywords or {}).values()]:
                self._introduce(contents(value))
            return join(*(contents(a) for a in [*args, *(keywords or {}).values()]))
        self._depth += 1
        self._capture.append([])
        self._returns.append([])
        try:
            self.block(method.body, frozenset(), self._helper_env(method, args, env, keywords))
        finally:
            written = self._capture.pop()
            returned = self._returns.pop()
            self._depth -= 1
        if returned:
            # `#return value`: the helper is a function, what it wrote is discarded.
            return join(*returned)
        text = join(*written) if written else CLEAN
        return AV(chars=text.chars, sources=text.sources, whole=len(written) == 1 and written[0].whole)

    # -- expressions ---------------------------------------------------------------------------

    def _unnarrowed(self, node: ast.expr, env: Env) -> AV:
        path = _template_path(node)
        if isinstance(node, ast.Call) and path is not None:
            autocall = bool(_const(node.args[2])) if len(node.args) > 2 else False
            return self.resolve(path, env, autocall, exact=False)
        return self.ev(node, env)

    def resolve(self, path: str, env: Env, autocall: bool, exact: bool = True) -> AV:
        """The value of a dotted template name; ``exact=False`` ignores what tests showed about it."""
        first = path.split(".")[0]
        if first in env.hidden:
            # The local, where the frame has it after all, else what the namespace holds under its name.
            local = self._resolve(path, env, autocall, exact)
            if not self._in_namespace(first, env):
                # Nothing of that name reaches the template: where the local is missing, the template fails.
                return local
            return join(local, self._resolve(path, env.outside(), autocall, exact=False))
        return self._resolve(path, env, autocall, exact)

    def _in_namespace(self, name: str, env: Env) -> bool:
        """Whether Cheetah's lookup of ``name`` can find something past the frame's locals.

        The names Galaxy sets that the model does not know (`output_file`, `paramfile`, ...) are left
        out: their values are paths of Galaxy's or tool text. A name read outside a missing local is
        still a job parameter where nothing else holds it, which over-reports at worst.
        """
        return (
            name in env.shared
            or name in self.template.helpers
            or self.model.lookup(name) is not None
            or name in self._imported
            or name in TEMPLATE_NAMES
            or self.model.can_be_job_parameter(name)
        )

    def _resolve(self, path: str, env: Env, autocall: bool, exact: bool) -> AV:
        parts = path.split(".")
        narrowed = env.local.get(NARROWED + path) if exact else None
        if narrowed is not None:
            return narrowed
        if any(key.startswith(RESTRICTED) for key in env.local):
            for i in range(len(parts), 0, -1):
                key = RESTRICTED + ".".join(parts[:i])
                if key in env.local:
                    value = env.local[key]
                    for part in parts[i:]:
                        value = self._autocall(value, env) if autocall else value
                        value = attribute(value, part)
                    return self._autocall(value, env) if autocall else value
        first = parts[0]
        if first in env.local:
            value = env.local[first]
        elif first in env.shared:
            value = env.shared[first]
            if first not in env.assured and self._in_namespace(first, Env()):
                # A #set global that may not have run leaves the name to the rest of the namespace.
                value = join(value, self._resolve(first, Env(), False, exact=False))
        elif first in self.template.helpers:
            value = AV(helper=first)
        else:
            found = self.model.lookup(first)
            if found is not None:
                value = found
            elif first in self._rebound:
                value = AV(py=REBOUND + first)
            elif first in self._imported or first in TEMPLATE_NAMES:
                value = AV(py=self._imported.get(first, first))
            else:
                value = self.model.job_parameter(first)
        for part in parts[1:]:
            value = self._autocall(value, env) if autocall else value
            value = attribute(value, part)
        return self._autocall(value, env) if autocall else value

    def _namespace(self, path: str, env: Env) -> AV:
        """What a dotted name finds in the tool namespace alone: a tool input, else a job parameter of that name."""
        parts = path.split(".")
        value = self.model.lookup(parts[0])
        if value is None:
            value = self.model.job_parameter(parts[0])
        for part in parts[1:]:
            value = attribute(self._autocall(value, env), part)
        return self._autocall(value, env)

    def _autocall(self, value: AV, env: Env) -> AV:
        # Cheetah calls a callable it meets while resolving a dotted name.
        if value.bound is not None:
            return self.call_bound(value.bound[0], value.bound[1], [], [], env)
        if value.helper:
            return value
        return value

    def _literal(self, node: ast.expr, env: Env) -> object:
        """The constant an expression is: a literal, or a local that holds one string literal on every path."""
        literal = _const(node)
        name = self._local_name(node, env) if literal is None else None
        if name is None or name in env.hidden:
            return literal
        value = env.local[name]
        if value.parts is not None and len(value.parts) == 1 and value == AV(parts=value.parts):
            return value.parts[0]
        return None

    def _local_name(self, node: ast.AST, env: Env) -> str | None:
        if isinstance(node, ast.Name) and node.id in env.local:
            return node.id
        if (lookup := name_lookup(node)) and "." not in lookup[1] and lookup[1] in env.local:
            return lookup[1]
        return None

    def ev(self, node: ast.AST | None, env: Env) -> AV:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return AV(parts=(node.value,)) if node.value else CLEAN
        if node is None or isinstance(node, ast.Constant):
            return CLEAN
        if isinstance(node, ast.Name):
            if node.id in env.local:
                return env.local[node.id]
            if node.id in self.template.helpers:
                return AV(helper=node.id)
            if node.id in self._rebound:
                return AV(py=REBOUND + node.id)
            return AV(py=self._imported.get(node.id, node.id))
        if isinstance(node, ast.Call):
            return self.ev_call(node, env)
        if isinstance(node, ast.Attribute):
            return attribute(self.ev(node.value, env), node.attr)
        if isinstance(node, ast.Subscript):
            base = self.ev(node.value, env)
            index = _const(node.slice)
            self.ev(node.slice, env)
            if base.items is not None and isinstance(index, int) and -len(base.items) <= index < len(base.items):
                return base.items[index]
            if base.nodes and isinstance(index, str):
                return attribute(base, index)
            if base.values is not None and not base.nodes:
                return base.values
            if isinstance(node.slice, ast.Slice) and base.elem is None and base.items is None and not base.nodes:
                # A slice can cut off the quotes or the escapes of an escaping.
                return dataclasses.replace(base, quoted="", escaped=charsets.NONE)
            return element(base)
        if isinstance(node, ast.BinOp):
            left, right = self.ev(node.left, env), self.ev(node.right, env)
            if self._numeric(node, left, right):
                return CLEAN
            if isinstance(node.op, ast.Add):
                if left.items is not None and right.items is not None:
                    return AV(items=left.items + right.items)
                if left.elem is not None or right.elem is not None or left.items is not None or right.items is not None:
                    return AV(elem=join(element(left, strict=True), element(right, strict=True)))
                return concat([left, right])
            template = _const(node.left)
            if isinstance(node.op, ast.Mod) and isinstance(template, str):
                values = list(right.items) if right.items is not None else [right]
                if (formatted := _percent_format(template, values)) is not None:
                    return formatted
            mixed = join(stringify(left), stringify(right))
            self._introduce(stringify(left), stringify(right).chars | charsets.probe(str(_const(node.right) or "")))
            self._introduce(stringify(right), stringify(left).chars | charsets.probe(str(template or "")))
            return AV(chars=mixed.chars, sources=mixed.sources, whole=False)
        if isinstance(node, ast.JoinedStr):
            return concat([self.ev(v, env) for v in node.values])
        if isinstance(node, ast.FormattedValue):
            return stringify(self.ev(node.value, env))
        if isinstance(node, ast.IfExp):
            self.ev(node.test, env)
            self._speculative += 1
            try:
                return join(self.ev(node.body, env), self.ev(node.orelse, env))
            finally:
                self._speculative -= 1
        if isinstance(node, ast.BoolOp):
            first = self.ev(node.values[0], env)
            self._speculative += 1
            try:
                return join(first, *(self.ev(v, env) for v in node.values[1:]))
            finally:
                self._speculative -= 1
        if isinstance(node, ast.Compare):
            self.ev(node.left, env)
            self.ev(node.comparators[0], env)
            # `a < b < c` evaluates c only when a < b holds.
            self._speculative += 1
            try:
                for comparator in node.comparators[1:]:
                    self.ev(comparator, env)
            finally:
                self._speculative -= 1
            return CLEAN
        if isinstance(node, ast.UnaryOp):
            value = self.ev(node.operand, env)
            return CLEAN if isinstance(node.op, ast.Not) else value
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return AV(items=tuple(self.ev(elt, env) for elt in node.elts))
        if isinstance(node, ast.Dict):
            values = [self.ev(v, env) for v in node.values]
            keys = [self.ev(k, env) for k in node.keys if k]
            # `{**other}` takes the keys and values of another dict, which are not known apart.
            known = None if None in node.keys else join(*values)
            return AV(elem=join(*values, *keys), values=known)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            self._speculative += 1
            try:
                return self._comprehension(node, env)
            finally:
                self._speculative -= 1
        return self._ev_rest(node, env)

    def _comprehension(self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp, env: Env) -> AV:
        # The first iterable is evaluated where the comprehension is, the rest in its own frame.
        first = element(self.ev(node.generators[0].iter, env))
        inner = env.nested()
        for generator in node.generators:
            iterated = first if generator is node.generators[0] else element(self.ev(generator.iter, inner))
            self.bind(generator.target, iterated, inner)
            for condition in generator.ifs:
                self.ev(condition, inner)
        if isinstance(node, ast.DictComp):
            item = self.ev(node.value, inner)
            value = AV(elem=join(self.ev(node.key, inner), item), values=item)
        else:
            value = AV(elem=self.ev(node.elt, inner))
        targets = {n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)}
        env.rejoin(inner, targets)
        return value

    def _ev_rest(self, node: ast.AST, env: Env) -> AV:
        if isinstance(node, ast.Starred):
            return self.ev(node.value, env)
        if isinstance(node, ast.Lambda):
            arguments = node.args
            positional = [*arguments.posonlyargs, *arguments.args]
            # Defaults are evaluated where the lambda is; an argument the call leaves out has its default.
            defaulted = zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults)
            defaults = {arg.arg: self.ev(default, env) for arg, default in defaulted}
            for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
                if default is not None:
                    defaults[arg.arg] = self.ev(default, env)
            inner = env.nested()
            starred = [a for a in (arguments.vararg, arguments.kwarg) if a is not None]
            names = [arg.arg for arg in [*positional, *arguments.kwonlyargs, *starred]]
            for name in names:
                inner.assign(name, defaults.get(name, CLEAN))
            body = self.ev(node.body, inner)
            substitution = self._argument_substitution(node, inner)
            # A lambda that gives a lambda gives something to call.
            body = body if body.bound is not None else contents(body)
            # What a call does to the method's locals, as if it ran here, as far as it does not depend
            # on the arguments. A walrus in the body binds in the lambda's own frame.
            env.rejoin(inner, set(names) | _walrus_targets(node.body))
            return AV(bound=(body, substitution or joins_arguments))
        if isinstance(node, ast.NamedExpr):
            value = self.ev(node.value, env)
            self.bind(node.target, value, env)
            return value
        if isinstance(node, ast.Slice):
            for part in (node.lower, node.upper, node.step):
                self.ev(part, env)
            return CLEAN
        return CLEAN

    @staticmethod
    def _numeric(node: ast.BinOp, left: AV, right: AV) -> bool:
        """Arithmetic: `x - 1`, `x / 2`, `x + 1` give a number whatever the user wrote, or fail."""
        if any(v.elem is not None or v.items is not None or v.nodes for v in (left, right)):
            # Set difference and list concatenation keep the elements; a parameter wrapper or a
            # pathlib.Path may define the operator for strings.
            return False
        number = (int, float)
        with_number = type(_const(node.left)) in number or type(_const(node.right)) in number
        return with_number and isinstance(node.op, (ast.Add, ast.Sub, ast.Div, ast.FloorDiv, ast.Pow))

    def ev_call(self, node: ast.Call, env: Env) -> AV:
        func = node.func
        if lookup := name_lookup(node):
            function, path = lookup
            autocall = bool(_const(node.args[2])) if len(node.args) > 2 else False
            if function == "VFN":
                # `$x.method()`: an attribute of x, which a test of `$x` itself says nothing about.
                value = self._unnarrowed(node.args[0], env)
                for part in path.split("."):
                    value = attribute(value, part)
                    if autocall:
                        value = self._autocall(value, env)
                return value
            return self.resolve(path, env, autocall)
        callee = self.ev(func, env)
        args = [self.ev(arg, env) for arg in node.args]
        keywords = [self.ev(keyword.value, env) for keyword in node.keywords]
        named = {k.arg: v for k, v in zip(node.keywords, keywords) if k.arg}
        if callee.bound is not None:
            receiver, method = callee.bound
            target = func.args[0] if isinstance(func, ast.Call) and func.args else getattr(func, "value", None)
            if isinstance(method, str) and method in MUTATORS:
                self._grow(target, method, args, keywords, env)
            elif isinstance(method, str) and method in REORDERS:
                self._unorder(target, env)
            return self.call_bound(receiver, method, args, node.args, env, keywords, node)
        if callee.helper:
            return self.call_helper(callee.helper, args, env, named)
        if callee.py:
            return self.call_python(callee.py, args, keywords, node, env)
        for value in args + keywords:
            # A function the analysis does not know can turn the value into anything.
            self._introduce(contents(value))
        if callee.nodes:
            # Calling an attribute of an opaque object: the result is as trustworthy as the object, or what
            # the object says calling it gives.
            results = [node.called() for node in callee.nodes]
            uncalled = dataclasses.replace(callee, nodes=tuple(n for n, r in zip(callee.nodes, results) if r is None))
            return join(stringify(uncalled), *(r for r in results if r is not None), *(contents(a) for a in args))
        return join(*(contents(a) for a in args + keywords))

    def _unorder(self, target: ast.expr | None, env: Env) -> None:
        """A list of the template's that `reverse`, `sort`, `pop`, ... changes in place: its items have no known
        position any more."""
        if (local := self._local_name(target, env) if target is not None else None) is not None:
            value = env.local[local]
            if value.items is not None:
                env.assign(local, dataclasses.replace(value, items=None, elem=element(value)))

    def _grow(self, target: ast.expr | None, method: str, args: list[AV], keywords: list[AV], env: Env) -> None:
        """A list, set or dict of the template's that a mutator (`append`, `update`, ...) changes in place."""
        if local := self._local_name(target, env) if target is not None else None:
            grown = join(
                *(a if method in _EXTENDERS else AV(elem=a) for a in args),
                # `d.update(k=value)`
                *(AV(elem=k) for k in keywords),
            )
            env.assign(local, AV(elem=element(grown, strict=True)), weak=True)

    def call_python(self, name: str, args: list[AV], keywords: list[AV], node: ast.Call, env: Env) -> AV:
        first = args[0] if args else CLEAN
        if _SERVER_SINK.match(name) or _changes_the_server(name):
            self.server_sink(name, join(*(stringify(a) for a in args + keywords)))
        if name == "open":
            if self._galaxy_file(node):
                return CLEAN
            datasets = self._opened_datasets(node, env)
            return dataset_content(datasets) if datasets else file_content()
        if name in ("int", "float") and len(node.args) == 1 and not node.keywords and not self._speculative:
            # Rendering stops when the conversion fails: afterwards the value is a number.
            self.apply_narrowing(node.args[0], lambda v, n=name: _number(v, n), env)
        if name in _CLEAN_FUNCTIONS or name in _NONE_FUNCTIONS:
            return CLEAN
        if name in _STRING_FUNCTIONS:
            if name == "repr":
                return self._repr(first)
            text = stringify(first)
            if name == "format" and len(node.args) > 1:
                spec = _const(node.args[1])
                self._introduce(text, charsets.probe(spec) if isinstance(spec, str) else charsets.PROBE)
                return dataclasses.replace(text, verbatim=False)
            return text
        if name in _CONTAINER_FUNCTIONS:
            # Of a dict, these give its keys.
            if first.items is not None or first.elem is not None:
                return dataclasses.replace(first, values=None)
            return AV(elem=element(first))
        if name == "enumerate":
            return AV(elem=AV(items=(CLEAN, element(first))))
        if name == "zip":
            return AV(elem=AV(items=tuple(element(a) for a in args)))
        if name == "map" and len(args) >= 2:
            mapped = element(args[1])
            function = node.args[0]
            # The builtins themselves, not locals of their names.
            if args[0].py in _STRING_FUNCTIONS:
                mapped = stringify(mapped)
            elif args[0].py in _NUMBER_CHARS:
                mapped = _number(mapped, args[0].py)
            elif args[0].py == "bool":
                mapped = CLEAN
            elif args[0].bound is not None:
                # A lambda or a method: what it gives for the elements.
                receiver, method = args[0].bound
                items = [element(a) for a in args[1:]]
                if isinstance(method, str) and method in MUTATORS and isinstance(function, ast.Attribute):
                    # `map($l.append, values)`
                    self._grow(function.value, method, items, [], env)
                mapped = self.call_bound(receiver, method, items, [], env)
            elif args[0].helper:
                mapped = self.call_helper(args[0].helper, [element(a) for a in args[1:]], env)
            return AV(elem=mapped)
        if name == "filter" and len(args) >= 2:
            return AV(elem=element(args[1]))
        if name == "dict":
            # `dict(a=value)`: the keywords are its values. Another mapping's are not known apart from its keys.
            known = None if node.args or any(k.arg is None for k in node.keywords) else join(*keywords)
            return AV(elem=join(*(element(a, strict=True) for a in args), *keywords), values=known)
        if name in ("getVar", "self.getVar"):
            variable = _const(node.args[0]) if node.args else None
            default = args[1] if len(args) > 1 else CLEAN
            if isinstance(variable, str):
                variable = variable.replace("$", "")
                root = variable.split(".")[0]
                if id(node) in self.template.namespace_get_vars:
                    return join(self._namespace(variable, env), default) if root else default
                if self.model.lookup(root) is not None or root in env.shared:
                    # getVar reads the namespace, the #set global store first, never the method's locals.
                    # A test of `$name` may have been about a local of that name, so none applies here.
                    return join(self.resolve(variable, env.outside(), True), default)
                if root and root not in self.template.helpers and self.model.can_be_job_parameter(root):
                    # A job parameter of that name, where one reaches the templates.
                    return join(self._namespace(variable, env), default)
            return default
        if _DECODERS.match(name):
            text = contents(first)
            self._introduce(text)
            return AV(chars=charsets.PROBE, sources=text.sources, whole=False) if text.tainted else CLEAN
        if name in ("re.sub", "re.subn") and len(args) >= 3:
            # With a count, or a replacement that is not plain text, some matches are left in place.
            every_match = len(node.args) == 3 and not node.keywords
            pattern = self._literal(node.args[0], env)
            return self._substitute(node, pattern, args[1], node.args[1], stringify(args[2]), every_match)
        if name == "re.escape":
            text = stringify(first)
            self._introduce(text, frozenset("\\"))
            return AV(chars=text.chars | ({"\\"} if text.tainted else set()), sources=text.sources)
        if name in ("re.findall", "re.split", "re.finditer") and len(args) >= 2:
            return AV(elem=stringify(args[1]))
        if name in ("re.match", "re.search", "re.fullmatch") and len(args) >= 2:
            text = stringify(args[1])
            return AV(chars=text.chars, sources=text.sources, elem=text)
        if name in ("shlex.quote", "pipes.quote", "shlex.join"):
            text = stringify(first)
            introduced(text, _ESCAPING_ADDS["shlex"], escape=True)
            return AV(chars=text.chars, sources=text.sources, quoted="shlex")
        if name == "json.dumps":
            container = first.elem is not None or first.items is not None
            text = contents(first) if container and not first.nodes else stringify(first)
            # What `default=` gives for the objects JSON has no form of is written too.
            text = join(text, *(contents(k) for k in keywords))
            extra = (_JSON_PUNCTUATION if container else frozenset('"\\')) if text.tainted else frozenset()
            introduced(text, extra, escape=True)
            return AV(chars=text.chars | extra, sources=text.sources, quoted="json")
        if _ENCODERS.match(name):
            # The encoded text is made of letters, digits and the few symbols of the encoding.
            text = contents(first)
            alphabet = frozenset("+/=-_\n") if "encodebytes" in name else frozenset("+/=-_")
            self._introduce(text, alphabet)
            return AV(chars=alphabet, sources=text.sources, whole=False) if text.tainted else CLEAN
        if name == "os.path.basename":
            text = stringify(first)
            return AV(chars=text.chars - {"/"}, sources=text.sources)
        if name in ("os.path.dirname", "os.path.normpath"):
            # Parts of the path, and the separators between them.
            text = stringify(first)
            return AV(chars=text.chars | ({"/"} if text.tainted else set()), sources=text.sources)
        if name == "os.path.join" and args and not keywords:
            parts = [stringify(a) for a in args]
            if not any(_literal_chars(part) & QUOTE_CLOSERS for part in parts):
                # The parts in order, with a separator between them. An absolute part drops the
                # parts before it, which only takes text away.
                joined: list[str | AV] = []
                for i, part in enumerate(parts):
                    joined.extend(("/", part) if i else (part,))
                return concat(joined)
        if name == "os.path.splitext":
            text = stringify(first)
            return AV(items=(text, text))
        for value in args + keywords:
            self._introduce(contents(value))
        return join(*(contents(a) for a in args + keywords))

    @staticmethod
    def _repr(value: AV) -> AV:
        """repr() puts a string between quotes and escapes backslashes and that quote."""
        text = stringify(value)
        introduced(text, _PYSTR_QUOTING, escape=True)
        if not text.tainted or text.quoted == "pyrepr":
            return dataclasses.replace(text, verbatim=False)
        if text.parts is not None or text.alts:
            # One string: repr() escapes the quotes of its literal text as it does the value's.
            text = AV(chars=text.chars | _literal_chars(text), sources=text.sources, whole=False)
        # A Python string literal of the value.
        return dataclasses.replace(text, verbatim=False, quoted="pystr")

    def _opened_datasets(self, node: ast.Call, env: Env) -> tuple[Data, ...]:
        """The input datasets ``open()`` reads."""
        if len(node.args) != 1 or node.keywords:
            return ()
        return self._dataset_path(node.args[0], env)

    def _dataset_path(self, argument: ast.expr, env: Env) -> tuple[Data, ...]:
        """The input datasets an expression is the path of: `$x`, `str($x)`, `$x.__str__`, `$x.file_name`."""
        if (
            isinstance(argument, ast.Call)
            and isinstance(argument.func, ast.Name)
            and argument.func.id in ("str", "unicode")
            and len(argument.args) == 1
        ):
            argument = argument.args[0]
        if isinstance(argument, ast.Call) and not argument.args and not argument.keywords:
            # `$x.get_file_name()`: the call of a name the template looks up.
            argument = argument.func
        path = self._looked_up_path(argument)
        if path is None:
            return ()
        parts = path.split(".")
        while len(parts) > 1 and parts[-1] in ("__str__", "file_name", "get_file_name", "path"):
            parts.pop()
        value = self.resolve(".".join(parts), env, False)
        datasets = tuple(n for n in value.nodes if isinstance(n, Data) and not n.output)
        if not datasets or len(datasets) != len(value.nodes) or value.tainted:
            return ()
        return datasets

    @staticmethod
    def _looked_up_path(node: ast.expr) -> str | None:
        """The dotted name a Cheetah lookup reads: `VFFSL(SL, "a.b")`, `VFN(VFFSL(SL, "a"), "b")`."""
        lookup = name_lookup(node)
        if lookup is None:
            return None
        function, name = lookup
        if function in NAMESPACE_LOOKUPS:
            return name
        if function == "VFN":
            assert isinstance(node, ast.Call)
            inner = TemplateAnalysis._looked_up_path(node.args[0])
            return f"{inner}.{name}" if inner is not None else None
        return None

    def _galaxy_file(self, node: ast.Call) -> bool:
        """``open()`` of a file that is not a dataset: a constant path, or one under a directory of Galaxy."""
        if not node.args or isinstance(node.args[0], ast.Constant):
            return True
        for inner in ast.walk(node.args[0]):
            if (lookup := name_lookup(inner)) and self.model.galaxy_path(lookup[1].split(".")[0]):
                return True
        return False

    def _argument_substitution(self, node: ast.Lambda, inner: Env) -> ArgumentSubstitution | None:
        """The substitution a pure lambda makes in its one argument: ``lambda x: re.sub('<pattern>', '<text>', x)``,
        with ``str(x)`` as well, where both are literals, as the same call outside a lambda judges them. None for
        any other lambda: a call of it gives its body joined with its arguments.

        ``inner``: the lambda's frame, as its body was evaluated in."""
        arguments = node.args
        if id(node) not in self.pure_lambdas or len(arguments.args) != 1 or arguments.defaults:
            return None
        if arguments.posonlyargs or arguments.kwonlyargs or arguments.vararg or arguments.kwarg:
            return None
        call = node.body
        if not isinstance(call, ast.Call) or len(call.args) != 3 or call.keywords:
            return None
        if not all(isinstance(_const(part), str) for part in call.args[:2]):
            return None
        text = call.args[2]
        converted = isinstance(text, ast.Call) and len(text.args) == 1 and not text.keywords
        argument = text.args[0] if isinstance(text, ast.Call) and converted else text
        if not (isinstance(argument, ast.Name) and argument.id == arguments.args[0].arg):
            return None
        # What the names are in the lambda's frame, as the analysis reads them where the body is evaluated.
        if isinstance(text, ast.Call) and self.ev(text.func, inner).py != "str":
            return None
        if self.ev(call.func, inner).py != "re.sub":
            return None
        return ArgumentSubstitution(self, call, self.ev(call.args[1], inner))

    def substitute(self, call: ast.Call, replacement: AV, text: AV) -> AV:
        """What ``re.sub(<literal>, <literal>, text)`` gives, as the call ``call`` is judged where it is written."""
        return self._substitute(call, _const(call.args[0]), replacement, call.args[1], text, True)

    def _substitute(
        self, call: ast.Call, pattern: object, replacement: AV, replacement_node: ast.AST, text: AV, every_match: bool
    ) -> AV:
        replaced = stringify(replacement)
        literal = _const(replacement_node)
        plain = isinstance(literal, str) and "\\" not in literal
        added = replaced.chars | (charsets.probe(literal) if isinstance(literal, str) and text.tainted else set())
        old, new = literal_rewrite_call(call, regex=True)
        if len(call.args) == 3 and not call.keywords:
            old = pattern
        if not self._judge_rewrite(call, text, old, new, regex=True):
            self._introduce(text, frozenset(added) if isinstance(literal, str) and plain else charsets.PROBE)
        removed = charsets.regex_removed(pattern) if isinstance(pattern, str) and plain and every_match else None
        if removed is None or not isinstance(literal, str):
            return AV(chars=text.chars | added, sources=text.sources | replaced.sources)
        kept = text.chars - removed.everywhere
        before = (text.chars if text.lead is None else text.lead) - removed.everywhere
        lead: charsets.Chars | None = None
        if literal:
            # A replaced character at the start leaves the replacement there.
            lead = (before - removed.start) | charsets.probe(literal[0])
        elif removed.start_repeats and not removed.everywhere:
            # `^-+` deleted: the value now starts with whatever followed the dashes.
            lead = kept - removed.start
        return AV(chars=kept | added, sources=text.sources | replaced.sources, lead=lead)

    def call_bound(
        self,
        receiver: AV,
        method: str | BoundCall,
        args: list[AV],
        arg_nodes: list[ast.expr],
        env: Env,
        keywords: list[AV] | None = None,
        node: ast.Call | None = None,
    ) -> AV:
        keywords = keywords or []
        if callable(method):
            if (result := method(receiver, args, keywords, arg_nodes)) is not None:
                # What a lambda gives is not called again: `${f()}` writes a lambda that f returns as it is.
                lambda_ = method is joins_arguments or isinstance(method, ArgumentSubstitution)
                return result if lambda_ else self._autocall(result, env)
            method = getattr(method, "__name__", "")
        name = method
        if name in _CLEAN_METHODS:
            return CLEAN
        if name == "__repr__" and not args and not keywords:
            return self._repr(receiver)
        if receiver.helper:
            return self.call_helper(receiver.helper, args, env)
        if name in ("group", "groups", "groupdict") and receiver.elem is not None:
            # A match object of re.match(pattern, value): its groups are pieces of the value.
            return receiver.elem
        if receiver.elem is not None or receiver.items is not None:
            if name in _NONE_METHODS:
                # list.reverse(), list.sort()...: they change the list in place and return None.
                return CLEAN
            # A dict's values, where they are known apart from its keys.
            value = receiver.values if receiver.values is not None else element(receiver)
            if name in ("pop", "get", "copy", "setdefault"):
                # Or the default given.
                return receiver if name == "copy" else join(value, *args[1:2])
            if name in ("keys", "values", "items"):
                item = element(receiver)
                return AV(elem={"keys": item, "values": value, "items": AV(items=(item, value))}[name])
            if name in ("__iadd__", "__ior__", "__ixor__"):
                # The receiver itself, grown.
                return join(receiver, *args)
            if name in MUTATORS:
                return CLEAN
            return dataclasses.replace(receiver, values=None)
        if name in GROUP_DICT_METHODS and receiver.nodes and all(isinstance(n, Group) for n in receiver.nodes):
            # The dict of a conditional or a section: by a literal key, else any of its parameters.
            groups = [n for n in receiver.nodes if isinstance(n, Group)]
            children = AV(nodes=tuple(n for group in groups for nodes in group.children.values() for n in nodes))
            if name == "values":
                return AV(elem=children)
            if name == "keys":
                return AV(elem=CLEAN)
            if name == "items":
                return AV(elem=AV(items=(CLEAN, children)))
            default = args[1] if len(args) > 1 else CLEAN
            key = _const(arg_nodes[0]) if arg_nodes else None
            if not isinstance(key, str) or keywords:
                return join(children, default)
            return join(attribute(receiver, key), default)
        if name in DICT_METHODS and receiver.nodes and any(isinstance(n, Group) for n in receiver.nodes):
            # A conditional or a section changed or copied: what its parameters hold is not followed.
            note = f"{self.location}: `.{name}()` of a conditional or section, its values were not followed"
            if note not in self.report.unanalyzed:
                self.report.unanalyzed.append(note)
            groups = [n for n in receiver.nodes if isinstance(n, Group)]
            children = AV(nodes=tuple(n for group in groups for nodes in group.children.values() for n in nodes))
            return join(receiver, children, *args)
        text = raw(receiver) if receiver.nodes else stringify(receiver)
        first_literal = _const(arg_nodes[0]) if arg_nodes else None
        if name in ("split", "rsplit", "splitlines", "partition", "rpartition"):
            if name == "splitlines":
                removed = {"\n"}
            elif not arg_nodes:
                removed = set(" \t\n")
            elif isinstance(first_literal, str) and len(first_literal) == 1:
                removed = {first_literal}
            else:
                removed = set()
            return AV(elem=AV(chars=text.chars - removed, sources=text.sources))
        if name == "replace" and len(args) >= 2:
            # str.replace(old, new, count) leaves the occurrences after the first `count`.
            every = len(args) == 2 and not keywords
            removed = {first_literal} if every and isinstance(first_literal, str) and len(first_literal) == 1 else set()
            second = _const(arg_nodes[1]) if len(arg_nodes) > 1 else None
            replacement = stringify(args[1])
            # What the template writes in: its literal text, and values no user controls. A user value
            # brings its own characters under its own source, which the job check reads too.
            written = _literal_chars(replacement) | (
                charsets.probe(second) if isinstance(second, str) else charsets.NONE
            )
            if not replacement.tainted:
                written = written | replacement.chars
            judged = self._judge_rewrite(node, text, first_literal, second, regex=False)
            if text.tainted or replacement.tainted:
                introduced = frozenset(written) - _matched_chars(first_literal)
                if not judged:
                    self._introduce(text, introduced)
                self._introduce(replacement, introduced)
            else:
                written = charsets.NONE
            escaped = every and first_literal == '"' and second == '\\"' and "\\" not in text.chars
            # Written between single quotes, '\'' and '"'"' end them, write a quote and start them again.
            sq_escaped = every and first_literal == "'" and second in charsets.SINGLE_QUOTE_ESCAPES
            kept = self._kept_escaping(text, name, arg_nodes, keywords) if not replacement.tainted else ""
            quoted = "dq-escaped" if escaped else "sq-escaped" if sq_escaped else kept
            return AV(
                chars=(text.chars - removed) | replacement.chars | written,
                sources=text.sources | replacement.sources,
                quoted=quoted,
                escaped=text.escaped if quoted == "bs-escaped" else charsets.NONE,
            )
        if name == "lstrip" and isinstance(first_literal, str) and len(args) == 1:
            return AV(chars=text.chars, sources=text.sources, lead=text.chars - charsets.probe(first_literal))
        if name == "join" and args:
            item = stringify(element(args[0]))
            # Literal elements joined with a user value (`''.join(["'", x])`) put their text next to it,
            # in an order the element no longer shows.
            self._introduce(item, _literal_chars(args[0]) - _kept_literal_chars(item, receiver))
            if receiver.parts is not None or not receiver.tainted:
                # Two elements show the separator between values once.
                return concat([item, receiver, item])
            return join(text, item)
        if name in ("format", "format_map"):
            template = receiver.parts[0] if receiver.parts and len(receiver.parts) == 1 else None
            if isinstance(template, str) and not keywords and (formatted := _brace_format(template, args)) is not None:
                return formatted
            mixed = join(text, *(stringify(a) for a in args + keywords))
            for value in args + keywords:
                self._introduce(stringify(value), text.chars | charsets.probe(str(template or "")))
            return AV(chars=mixed.chars, sources=mixed.sources, whole=False)
        passed = join(*(contents(a) for a in args + keywords))
        if passed.tainted:
            # An unmodelled method given a user value (string.Template(...).substitute(x=value)).
            self._introduce(text)
            self._introduce(passed)
            return AV(chars=text.chars | passed.chars, sources=text.sources | passed.sources, whole=False)
        if name in ("encode", "decode") and not keywords and len(arg_nodes) <= 1:
            codec = _const(arg_nodes[0]) if arg_nodes else "utf-8"
            if isinstance(codec, str) and codec.lower().replace("_", "-") in ("utf-8", "utf8", "ascii"):
                # The bytes of the text in UTF-8, or the text of such bytes: the same characters.
                return AV(
                    chars=text.chars, sources=text.sources, whole=text.whole, quoted=text.quoted, escaped=text.escaped
                )
        # strip, lower, encode... keep whatever the value could contain.
        if name not in _PRESERVING_METHODS:
            self._introduce(text)
        else:
            literals = [_const(node) for node in arg_nodes]
            self._introduce(text, charsets.probe("".join(lit for lit in literals if isinstance(lit, str))))
        quoted = self._kept_escaping(text, name, arg_nodes, keywords)
        return AV(
            chars=text.chars,
            sources=text.sources,
            whole=text.whole and text.parts is None,
            quoted=quoted,
            escaped=text.escaped if quoted == "bs-escaped" else charsets.NONE,
        )

    @staticmethod
    def _kept_escaping(text: AV, name: str, arg_nodes: list[ast.expr], keywords: list[AV]) -> str:
        """The escaping a str method leaves in place: none of its arguments can add or take away a quote."""
        if not text.quoted or name not in _ESCAPE_KEEPING_METHODS or keywords:
            return ""
        escaping = shell_escaping(text.quoted, text.escaped)
        if escaping is None:
            # shlex, JSON and repr escaping depend on characters a replacement can add or remove
            # (shlex leaves `,` unquoted; JSON writes a newline as \n).
            return text.quoted if name in _CASE_METHODS or (name == "strip" and not arg_nodes) else ""
        quoting = escaping.methods
        if name in ("strip", "lstrip", "rstrip") and not arg_nodes and any(c.isspace() for c in quoting):
            # Stripping an escaped space at the end leaves the backslash before it.
            return ""
        literals = [_const(node) for node in arg_nodes]
        if text.quoted == "sq-escaped" and name == "replace" and literals[:1] == ["\\"]:
            # It replaces the backslash of a '\''.
            return ""
        if all(isinstance(literal, str) and not quoting.intersection(literal) for literal in literals):
            return text.quoted
        return ""


def unresolved_names(template: CompiledTemplate, model: Model, assigned: set[str], read: set[str]) -> set[str]:
    """Names of the template's own machinery that it reads, which the analysis does not follow.

    ``assigned``: the names the template binds itself (helpers, arguments, #set and loop variables,
    stored keys); ``read``: the first names of what it looks up in the namespace.
    """
    assigned = set(assigned)
    for imported in template.imports:
        if isinstance(imported, (ast.Import, ast.ImportFrom)):
            assigned.update((alias.asname or alias.name).split(".")[0] for alias in imported.names)
    return {
        name
        for name in read
        if name not in assigned and model.lookup(name) is None and name not in PY_NAMES and name in TEMPLATE_NAMES
    }


PY_NAMES = frozenset(
    (
        "str int float len bool list tuple set dict sorted reversed enumerate zip map filter range min max sum any"
        " all abs round repr format isinstance hasattr getattr type chr ord open print iter next True False None"
        " re os sys json math shlex time string itertools collections getVar varExists hasVar self unicode"
        " basestring"
    ).split()
) | frozenset(name for name in _CLEAN_FUNCTIONS | _STRING_FUNCTIONS | _CONTAINER_FUNCTIONS if "." not in name)

# Names a template resolves without the job: Python's builtins, the globals of the module Cheetah
# compiles a template into, the attributes of the template object and the locals of its method.
CHEETAH_GLOBALS = frozenset(
    (
        "CacheRegion DummyResponse DummyResponseFailure DummyTransaction ErrorCatchers Filters NotFound Template"
        " DynamicallyCompiledCheetahTemplate RequiredCheetahVersion RequiredCheetahVersionTuple self"
        " TransformerResponse TransformerTransaction VFFSL VFN VFSL builtin currentTime exists getmtime logging"
        " os sys time types unicode valueForName valueFromFrameOrSearchList valueFromSearchList templateAPIClass"
        " SL trans write _filter _v _dummyTrans"
    ).split()
)
# The names something answers for that is not the namespace, whatever the template imports: Python's builtins, the
# template object, and the globals and frame locals of the code Cheetah generates.
ANSWERED_NAMES = frozenset(dir(builtins)) | frozenset(dir(Template)) | CHEETAH_GLOBALS
TEMPLATE_NAMES = PY_NAMES | ANSWERED_NAMES
