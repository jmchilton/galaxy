"""What the tool author made the tool able to do, beyond turning inputs into outputs.

These findings are not vulnerabilities a user can exploit. They answer the question an admin
asks before installing a tool from the Tool Shed: what does this tool do on my server?

Three places are inspected:

* Python that runs **inside the Galaxy server process**: Cheetah directives and expressions
  of ``<command>`` and ``<configfile>``, output ``<filter>`` expressions, ``<code>`` files,
  ``dynamic_options``. A job runs with the job's permissions; this code runs with Galaxy's.
* The literal text of the command line: programs it starts and paths and URLs it names.
* Declarations in the tool XML: API key injection, containers, tool type.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import importlib.util
import re
import sys
import warnings
from functools import (
    partial,
)
from types import ModuleType
from typing import (
    Any,
    Callable,
)

from galaxy.tool_util.parser.interface import ToolSource
from . import shell
from .charsets import (
    CRITICAL,
    HIGH,
    INFO,
    literal_rewrite,
    LOW,
    MEDIUM,
    plain_text,
)
from .interp import (
    ANSWERED_NAMES,
    OS_WRITE,
    TEMPLATE_NAMES,
)
from .lambdas import (
    import_bindings,
    imported_names,
    impurity,
    local_reads,
    method_locals,
    nested_lambdas,
    top_level_names,
    unbound_lookups,
    unfollowed_changes,
)
from .model import (
    Model,
    SAFE_SPECIALS,
)
from .report import (
    CAPABILITY,
    Finding,
    Report,
    SANITIZE_OFF,
)
from .template import (
    answered_before_namespace,
    class_scope_imports,
    CompiledTemplate,
    import_bindings_of,
    INCLUDE,
    include_options,
    is_include,
    literal_rewrite_call,
    name_lookup,
    NAME_MAPPER,
    NAMESPACE_LOOKUPS,
    rebound_names,
    template_attributes,
    template_object_names,
)

SERVER = "runs in the Galaxy server process"
_MISSING = object()

# Modules a template may import without a finding: they compute, they do not act.
_HARMLESS_MODULES = frozenset(
    (
        "re json math string itertools collections shlex functools operator textwrap datetime decimal fractions"
        " statistics random copy numbers os os.path posixpath time locale unicodedata"
    ).split()
)
_EXEC_MODULES = frozenset("subprocess commands pty popen2 multiprocessing ctypes cffi importlib imp runpy code".split())
_NETWORK_MODULES = frozenset(
    "socket urllib urllib2 urllib3 requests http httplib ftplib smtplib telnetlib xmlrpc paramiko ssl".split()
)
_STATE_MODULES = frozenset(
    "pickle cPickle marshal shelve shutil tempfile glob pathlib sys builtins __builtin__ gc inspect".split()
)
# Modules that open, read or write files by name.
_FILE_MODULES = frozenset("io codecs linecache tokenize fileinput".split())
# Of the packages a template may import, the submodules the package itself loads that are as harmless as it.
_HARMLESS_SUBMODULES = frozenset("json.decoder json.encoder json.scanner collections.abc".split())

_OS_EXEC = re.compile(r"^(system|popen\w*|exec\w*|spawn\w*|fork\w*|kill\w*|posix_spawn\w*|startfile)$")
_OS_ENV = frozenset(("environ", "environb", "getenv", "getenvb"))
_OS_HARMLESS = frozenset(("path", "sep", "linesep", "pathsep", "curdir", "pardir", "extsep", "devnull", "name"))

_EXEC_BUILTINS = frozenset(("eval", "exec", "execfile", "compile", "__import__"))
_REFLECTION_BUILTINS = frozenset(
    ("getattr", "setattr", "delattr", "globals", "locals", "vars", "builtin", "builtins", "__builtins__", "dir")
)
_FILE_BUILTINS = frozenset(("open",))
# Exact `$__app__` reads that are harmless: numbers the admin sets, passed on by stock tools.
_HARMLESS_APP_READS = frozenset({("config", "output_size_limit")})
_GENERATED_SELF = frozenset(("_CHEETAH__globalSetVars", "_CHEETAH__isBuffering", "getVar", "varExists", "hasVar"))
# Modules that act when passed around as a value (`#set $o = $os`): the call on them cannot be followed.
_MODULE_VALUES = frozenset(("os", "sys", "builtins", "__builtins__", "builtin"))
_GENERATED_NAMES = frozenset(("trans", "SL", "KWS", "write", "_filter", "_dummyTrans", "Template", "types"))
# The modules among the globals of the module Cheetah compiles a template to, by the name a template reads each as.
CHEETAH_MODULE_GLOBALS = {
    "os": "os",
    "sys": "sys",
    "time": "time",
    "types": "types",
    "builtin": "builtins",
    "logging": "logging",
    "Filters": "Cheetah.Filters",
    "ErrorCatchers": "Cheetah.ErrorCatchers",
}
# Modules the rules for the root of a chain judge (`os.system`, `sys.modules`, `subprocess.call`): one reached through
# attributes of another needs no finding of its own.
_JUDGED_MODULES = _EXEC_MODULES | _NETWORK_MODULES | {"os", "sys", "builtins"}
# Names a `#set` or a loop variable does not hide by itself: an assignment the template never runs (`#if False`)
# leaves the builtin in place when the name is read as `$name`. A read that can only give the local is one of
# `PythonAudit.local_reads`.
NEVER_SHADOWED = (
    _EXEC_BUILTINS
    | _REFLECTION_BUILTINS
    | _FILE_BUILTINS
    | _EXEC_MODULES
    | _NETWORK_MODULES
    | _MODULE_VALUES
    | CHEETAH_MODULE_GLOBALS.keys()
) - {"dir", "vars", "code", "http", "imp", "time"}
# The names of the frame locals the method Cheetah generates sets up before the template's code (the template object,
# its search list, the transaction and the writer and filter of the output): what is done with one used as a value
# is not followed.
_CHEETAH_LOCALS = frozenset(("self", "SL", "trans", "write", "_filter", "KWS", "_dummyTrans"))
# The globals of the module Galaxy evaluates output filters in (``galaxy.tools.execution_helpers``; a test of Galaxy's
# tool actions pins them): a filter reads one of these where the job's parameters lack the name.
FILTER_MODULE_NAMES = frozenset(
    "logging log Optional consecutive_groups ToolExecutionCache filter_output on_text_for_names"
    " on_text_for_numeric_ids on_text_for_dataset_and_collections".split()
)
# Methods of the template object that compile template code, and that read a file.
_SELF_EXEC = frozenset(("compile", "subclass", "_compile"))
# The template classes among the globals of a compiled template: read like the template object.
_TEMPLATE_CLASSES = frozenset(("Template", "DynamicallyCompiledCheetahTemplate", "templateAPIClass"))
_SELF_FILE = frozenset(("getFileContents",))
_FRAME_DICT_NAMES = frozenset(name for name in dir({}) if not name.startswith("_"))
_SELF_REFLECTION = frozenset(("searchList",))
# Builtins the `site` module adds, which Python run without it lacks.
_SITE_BUILTINS = frozenset("exit quit help copyright credits license".split())
_REFLECTION_ATTRS = re.compile(
    r"^(__(class|globals|dict|subclasses|mro|bases|base|init|code|builtins|reduce|reduce_ex|getattribute|import"
    r"|loader|spec|module|closure|func|self|wrapped)__|func_globals|gi_frame|f_globals|f_locals|f_back|f_builtins)$"
)
_MODEL_ATTRS = frozenset("unsanitized sa_session api_keys object_store galaxy_session security creating_job".split())
# Calls whose result can hold characters that the value they read did not: a plain value can come
# out of them unsafe.
_REWRITE_CALLS = frozenset(
    "chr unichr fromhex unhexlify translate unquote unquote_plus unquote_to_bytes b64decode b32decode b16decode"
    " b85decode a85decode urlsafe_b64decode standard_b64decode decodebytes a2b_base64 a2b_hex a2b_qp".split()
)
# What `getVar` finds on the template object before the namespace.
_VFN = frozenset(("VFN",))
# `getattr(x, "name")` has the shape of a NameMapper call: the name is its second argument.
_GETATTR = frozenset(("getattr",))
# Codecs whose decode() keeps the characters of the text that encode() was given.
_KEEPING_CODECS = frozenset(("utf-8", "utf8", "utf_8", "ascii"))


def root_module(name: str) -> ModuleType | None:
    """The module a chain rooted at ``name`` starts at, where the review reads the attributes of that module: one a
    template may import without a finding, or one of the module globals of a compiled template. Either is loaded
    in any Python that runs Galaxy, and is the module a template reads by that name unless something hides it."""
    if name in CHEETAH_MODULE_GLOBALS:
        return importlib.import_module(CHEETAH_MODULE_GLOBALS[name])
    if name in _HARMLESS_MODULES:
        return importlib.import_module(name)
    # Another module of Python's own that this process has loaded: never imported here, so the review runs nothing.
    if name in getattr(sys, "stdlib_module_names", ()):
        return sys.modules.get(name)
    return None


def _is_harmless_module(name: str) -> bool:
    return name in _HARMLESS_MODULES or name in _HARMLESS_SUBMODULES


def _import_finding(module: str) -> tuple[str, str, str] | None:
    """The rule, severity and reason of a finding for importing ``module``; None for a module a template may import."""
    root = module.split(".")[0]
    if _is_harmless_module(module):
        return None
    if root in _EXEC_MODULES or module == "logging.config":
        return "template-exec", CRITICAL, "which can start processes or load code"
    if root in _NETWORK_MODULES or module == "logging.handlers":
        return "template-network", HIGH, "which can open network connections"
    if root in _STATE_MODULES:
        return "template-import", HIGH, "which can read or change server state"
    if root in _FILE_MODULES:
        return "template-file-io", HIGH, "which can read or write files"
    return "template-import", MEDIUM, ""


def _submodule(package: ModuleType, name: str) -> str | None:
    """The full name of the submodule ``name`` of ``package`` that is not loaded, None if it has none of that name."""
    if not hasattr(package, "__path__") or not name.isidentifier():
        return None
    full = f"{package.__name__}.{name}"
    try:
        return full if importlib.util.find_spec(full) is not None else None
    except (ImportError, ValueError):
        return None


_ANY_MODULE = _EXEC_MODULES | _NETWORK_MODULES | _STATE_MODULES | _FILE_MODULES | _MODULE_VALUES


def _root_name(node: ast.AST) -> str | None:
    """The name a chain of ``node`` starts at, before aliases: `o` of `o.system` and of `$o.system`."""
    while True:
        if lookup := name_lookup(node, NAMESPACE_LOOKUPS):
            return lookup[1].split(".")[0]
        if name_lookup(node, _VFN) and isinstance(node, ast.Call):
            node = node.args[0]
        elif isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Name):
            return node.id
        else:
            return None


_NAME_MAPPER_FUNCTIONS = NAME_MAPPER | {"valueForName", "valueFromSearchList", "valueFromFrameOrSearchList"}


def _generated_use(node: ast.Name, parents: dict[int, ast.AST]) -> bool:
    """A use of a name of Cheetah's own code in a shape its generated code has: the receiver of an attribute, a
    function called, the search list of a NameMapper call with a literal name, the filter or transaction it saves
    to restore, and the template object given to a filter or error catcher it sets up or to `super`."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.Attribute) and parent.value is node:
        return True
    if isinstance(parent, ast.Call):
        if parent.func is node:
            if node.id == "super":
                # Bare `super()` gives the template object; Cheetah's own code names the class and the object.
                return len(parent.args) == 2 and isinstance(parent.args[1], ast.Name) and parent.args[1].id == "self"
            return node.id not in _CHEETAH_LOCALS or name_lookup(parent) is not None or node.id == "_filter"
        func = parent.func
        if isinstance(func, ast.Name) and func.id in NAME_MAPPER and parent.args and parent.args[0] is node:
            return name_lookup(parent) is not None
        if node.id == "self" and parent.args == [node] and not parent.keywords:
            # `getattr(self._CHEETAH__filtersLib, filterName)(self)`, which `#filter` sets up.
            if (
                isinstance(func, ast.Call)
                and isinstance(func.func, ast.Name)
                and func.func.id == "getattr"
                and func.args
                and ast.unparse(func.args[0]) == "self._CHEETAH__filtersLib"
            ):
                return True
    if isinstance(parent, ast.Assign) and parent.value is node and node.id == "_filter":
        return all(isinstance(t, ast.Name) and t.id.startswith("_orig_filter") for t in parent.targets)
    return False


def _plain_name(node: ast.expr) -> bool:
    """A name with no attribute: a local, or a lookup of one in the namespace."""
    lookup = name_lookup(node)
    return isinstance(node, ast.Name) or (lookup is not None and "." not in lookup[1])


class PythonAudit:
    """Flag Python in a template (or an expression) that acts on the server instead of computing text."""

    def __init__(
        self,
        report: Report,
        location: str,
        model: Model | None = None,
        assigned: set[str] | None = None,
        analysed: bool = False,
        eval_locals: frozenset[str] = frozenset(),
    ):
        self.report = report
        self.location = location
        # With ``analysed``, the template analysis follows: literal rewrites (call id -> name) are left
        # to it, which judges those of a value as the job carries it per job and flags the others.
        self.analysed = analysed
        self.literal_rewrites: dict[int, str] = {}
        # The names the template mentions: which attributes, metadata and account values it reads.
        self.names: set[str] = set()
        # Keys the template stores into dicts, and the first names of what it looks up in the namespace.
        self.stored_keys: set[str] = set()
        self.namespace_reads: set[str] = set()
        # The first names of what it looks up where no local of the frame holds them, and of the names it passes
        # to `getVar`: what the #set global store, the template object or the namespace answers for.
        self.unbound_lookups: set[str] = set()
        # Names of `#set global` values, which `getVar` finds first, and of the template's own methods and
        # attributes (#def, #block, #attr), which it finds next.
        self.global_names: set[str] = set()
        self.members: set[str] = set()
        self.model = model
        self.assigned = assigned or set()
        # The names the module or Python answer for when the namespace lacks them (see :meth:`is_input`).
        self.answered: frozenset[str] = ANSWERED_NAMES
        # Local name -> dotted origin, from `import os as o` and `from os import system` of the module.
        self.aliases: dict[str, str] = {}
        # The dotted origins the imports in the code of methods bind each name to: `import os as o` binds "o" to "os".
        self.bindings: dict[str, set[str]] = {}
        self.never_shadowed = NEVER_SHADOWED
        # The names Python finds in the locals of an expression before the module and the builtins, where it reads
        # them at the top level of it (not in a lambda or a comprehension): the job parameters of an output filter.
        # The reads (by id) of these, or of the method being walked, that give a local where the name is that of a
        # module or builtin (:func:`~.lambdas.local_reads`).
        self.eval_locals = eval_locals
        self.local_reads: set[int] = set()
        # The names the method being walked binds, and what its lambdas can reach of the template.
        self.method_locals: frozenset[str] = frozenset()
        self.imported: frozenset[str] | None = frozenset()
        # The `$` names whose value can change before a lambda's call: #set global values, members.
        self.changing: frozenset[str] = frozenset()
        self.judged_lambdas: set[int] = set()
        # The lambdas (by id) the review reads as functions of their arguments, nested ones included.
        self.pure_lambdas: set[int] = set()

    def add(self, rule: str, severity: str, message: str, expr: str, line: int | None = None) -> None:
        self.report.add(
            Finding(
                rule=rule,
                kind=CAPABILITY,
                severity=severity,
                message=f"{message} ({SERVER}).",
                location=self.location,
                line=line,
                expr=expr,
            )
        )

    def template(self, template: CompiledTemplate) -> None:
        bound = import_bindings(template.imports)
        self.answered = ANSWERED_NAMES | (bound if bound is not None else TEMPLATE_NAMES)
        for imported in template.imports:
            self.import_(imported, template.template_line(imported))
        for method in [template.main, *template.helpers.values()]:
            for stmt in method.body:
                for node in ast.walk(stmt):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        line = template.template_line(node) or template.template_line(stmt)
                        self.import_(node, line, module_level=False)
                    elif isinstance(node, ast.ClassDef):
                        for imported in class_scope_imports(node):
                            self.add(
                                "template-reflection",
                                HIGH,
                                "Imports into the body of a class: what is read of what it binds there is not followed",
                                ast.unparse(imported),
                                template.template_line(imported) or template.template_line(stmt),
                            )
        self.assigned.update(template.helpers)
        self.members.update(template.helpers)
        self.members.update(
            target.id
            for stmt in template.attrs
            if isinstance(stmt, ast.Assign)
            for target in stmt.targets
            if isinstance(target, ast.Name)
        )
        for method in [template.main, *template.helpers.values()]:
            self.assigned.update(method.args)
            for stmt in method.body:
                for node in ast.walk(stmt):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                        # Loop and #set variables shadow builtins of the same name ($file, $input, $dir).
                        self.assigned.add(node.id)
                    elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
                        key = node.slice
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            self.stored_keys.add(key.value)
                            if isinstance(node.value, ast.Attribute) and node.value.attr == "_CHEETAH__globalSetVars":
                                self.global_names.add(key.value)
                    elif lookup := name_lookup(node, NAMESPACE_LOOKUPS):
                        self.namespace_reads.add(lookup[1].split(".")[0])
        self.imported = imported_names(template.imports)
        if self.imported is not None:
            # A name the code of a method can bind to something else is no builtin a lambda can rely on.
            self.imported |= rebound_names([template.main, *template.helpers.values()], self.aliases)
        self.changing = frozenset(self.global_names | self.members)
        for method in [template.main, *template.helpers.values()]:
            self.unbound_lookups.update(unbound_lookups(method))
            self.method_locals = method_locals(method)
            self.local_reads = local_reads(
                method,
                self.never_shadowed | template_object_names() | _FRAME_DICT_NAMES,
                import_bindings(template.imports),
                self.changing,
                self.is_input,
            )
            for stmt in method.body:
                self.walk(stmt, template)
            for _, message in unfollowed_changes(method, self.method_locals):
                self.unanalysed(f"{message}, what it changes was not followed")
            # Argument defaults and decorators run when the template class is created.
            self.method_locals = frozenset()
            self.local_reads = set()
            for expression in method.at_definition:
                self.walk(expression, template)
        for stmt in template.attrs:
            self.walk(stmt, template)

    def job_parameter_names(self) -> set[str]:
        """The names of :attr:`unbound_lookups` that nothing before the namespace answers for, the #set global
        store aside: a job parameter of such a name can be what the template reads."""
        return {
            name
            for name in self.unbound_lookups
            if name not in self.members and name not in answered_before_namespace()
        }

    def expression(self, source: str) -> None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(source.strip(), mode="eval")
        except SyntaxError:
            return
        # The names its comprehensions and lambdas bind are their own.
        self.assigned.update(
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        )
        self.assigned.update(node.arg for node in ast.walk(tree) if isinstance(node, ast.arg))
        if self.eval_locals:
            self.local_reads = {
                id(node)
                for node in top_level_names(tree)
                if isinstance(node.ctx, ast.Load) and node.id in self.eval_locals
            }
        self.walk(tree, None)
        self.local_reads = set()

    def import_(self, node: ast.stmt, line: int | None, module_level: bool = True) -> None:
        """An import of the template: ``module_level`` for one of the module (``#import``, ``#from``), which binds
        its names before any code of the template runs; else one in the code of a method (a ``<% %>`` block),
        which binds them only once it runs and only in its own scope (see :attr:`bindings`)."""
        modules = (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [getattr(node, "module", "") or ""]
        )
        text = ast.unparse(node)
        for alias in node.names if isinstance(node, (ast.Import, ast.ImportFrom)) else []:
            if not module_level and alias.name == "*":
                continue  # Python refuses it in a function
            if isinstance(node, ast.ImportFrom) and alias.name == "*" and (star := root_module(node.module or "")):
                # Each name it binds, of `__all__` or else public, is judged where the template uses it.
                for name in getattr(star, "__all__", None) or [n for n in vars(star) if not n.startswith("_")]:
                    self.aliases[name] = f"{node.module}.{name}"
            elif isinstance(node, ast.ImportFrom):
                origin = f"{node.module or ''}.{alias.name}"
                if module_level:
                    self.aliases[alias.asname or alias.name] = origin
                # `from os import system` is a use of os.system.
                self.judge(origin.split("."), line, imported=True)
            elif alias.asname and module_level:
                self.aliases[alias.asname] = alias.name
        if not module_level and isinstance(node, (ast.Import, ast.ImportFrom)):
            for name, origin in import_bindings_of(node):
                self.bindings.setdefault(name, set()).add(origin)
        for module in modules:
            if found := _import_finding(module):
                rule, severity, reason = found
                self.add(rule, severity, f"Imports `{module}`{', ' + reason if reason else ''}", text, line)

    def walk(self, tree: ast.AST, template: CompiledTemplate | None) -> None:
        line: int | None = None
        seen: set[int] = set()
        parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            self.note_names(node)
            if rewrite := self.rewrite(node):
                rewrite_name, literal = rewrite
                if literal and self.analysed:
                    self.literal_rewrites[id(node)] = rewrite_name
                else:
                    self.report.add_rewrite(self.location, rewrite_name)
            if template is not None and isinstance(node, ast.stmt):
                line = template.template_line(node) or line
            if isinstance(node, ast.Store) or id(node) in seen:
                continue
            if template is not None:
                self.cheetah_value(node, parents, line)
            if template is not None and isinstance(node, ast.Lambda):
                self.lambda_(node, line)
            if isinstance(node, ast.Call) and is_include(node.func):
                seen.update(id(part) for part in ast.walk(node.func))
                self.include(node, line)
            elif isinstance(node, ast.Call) and self.is_get_var(node.func):
                name = node.args[0] if node.args else None
                if isinstance(name, ast.Constant) and isinstance(name.value, str):
                    if (chain := self.get_var_chain(name.value)) is not None:
                        self.unbound_lookups.add(name.value.replace("$", "").split(".")[0])
                        self.judge(chain, line)
                    else:
                        self.add(
                            "template-reflection",
                            MEDIUM,
                            f"Reaches the template object with `getVar('{name.value}')`",
                            "getVar",
                            line,
                        )
                else:
                    self.add(
                        "template-reflection",
                        MEDIUM,
                        "Looks up a variable by a computed name with `getVar`",
                        "getVar",
                        line,
                    )
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self.attribute_store(node, line)
            chains = self.readings(node, seen)
            for chain in chains:
                self.judge(chain, line)
            if not chains and isinstance(node, ast.Attribute) and _REFLECTION_ATTRS.match(node.attr):
                self.add(
                    "template-reflection", HIGH, f"Reaches Python internals through `.{node.attr}`", node.attr, line
                )

    def attribute_store(self, node: ast.Attribute, line: int | None) -> None:
        """An attribute the template sets or deletes: of a module, that changes it for the whole server process (every
        later job of any tool); of anything else but a value of the template's own, what it changes is not followed."""
        for chain in self.readings(node, set()):
            if chain[0] == "$" or (chain[0] == "self" and len(chain) == 2 and chain[1].startswith("_CHEETAH_")):
                # A value of the template's own, or the state of the template object Cheetah's code keeps.
                continue
            dotted = ".".join(chain)
            if chain[0] not in TEMPLATE_NAMES and chain[0] not in _ANY_MODULE and root_module(chain[0]) is None:
                # Cheetah writes `#set $a.b = v` as `a.b = v`: a name no scope of the code binds raises.
                continue
            if root_module(chain[0]) is not None or chain[0] in _ANY_MODULE:
                self.add("template-exec", CRITICAL, f"Changes `{dotted}`: a module of the server process", dotted, line)
            else:
                self.add(
                    "template-reflection",
                    HIGH,
                    f"Changes `{dotted}`: what the change reaches is not followed",
                    dotted,
                    line,
                )

    def cheetah_value(self, node: ast.AST, parents: dict[int, ast.AST], line: int | None) -> None:
        """Flag what the template reads of Cheetah's own machinery as a value: a frame local of the generated method
        (the template object, its search list, the output filter), and NameMapper's functions, which read attributes
        by a name they are given. Cheetah's generated code uses them in fixed shapes only (:func:`_generated_use`)."""
        if (lookup := name_lookup(node, NAMESPACE_LOOKUPS)) and id(node) not in self.local_reads:
            first = lookup[1].split(".")[0]
            # `$self.x` is judged as what it reads of the template object; the transaction and the writer reach it
            # only through `_` attributes.
            if first in _CHEETAH_LOCALS - {"trans", "write", "KWS", "_dummyTrans"} and (
                first != "self" or lookup[1] == "self"
            ):
                self.add(
                    "template-reflection",
                    HIGH,
                    f"Uses `${first}` of Cheetah's own code as a value: what is read of it is not followed",
                    f"${first}",
                    line,
                )
            elif first in _NAME_MAPPER_FUNCTIONS:
                self.add("template-reflection", HIGH, f"Uses `${first}`: reads attributes by name", f"${first}", line)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and not _generated_use(node, parents):
            if node.id == "super":
                self.add(
                    "template-reflection",
                    HIGH,
                    "Uses `super`, which gives the template object: what is read of it is not followed",
                    "super",
                    line,
                )
            elif node.id in _CHEETAH_LOCALS - {"trans", "write", "KWS", "_dummyTrans"}:
                self.add(
                    "template-reflection",
                    HIGH,
                    f"Uses `{node.id}` of Cheetah's own code as a value: what is read of it is not followed",
                    node.id,
                    line,
                )
            elif node.id in _NAME_MAPPER_FUNCTIONS:
                self.add("template-reflection", HIGH, f"Uses `{node.id}`: reads attributes by name", node.id, line)

    def unanalysed(self, message: str) -> None:
        note = f"{self.location}: {message}"
        if note not in self.report.unanalyzed:
            self.report.unanalyzed.append(note)

    def add_include(self, severity: str, message: str, expr: str, line: int | None) -> None:
        self.add("template-include", severity, message, expr, line)
        self.unanalysed("what `#include` reads in was not analysed")

    def lambda_(self, node: ast.Lambda, line: int | None) -> None:
        """A lambda of the template, judged with the lambdas in its body: pure, or code the review does not follow."""
        if id(node) in self.judged_lambdas:
            return
        nested = {id(nested) for nested in nested_lambdas(node)}
        self.judged_lambdas.update(nested)
        reason = impurity(
            node,
            self.method_locals,
            self.imported,
            self.changing,
            self.is_input,
        )
        if reason is not None:
            self.add("template-lambda", HIGH, f"Uses a lambda the review does not follow: it {reason}", "lambda", line)
            self.unanalysed("what a lambda does was not analysed")
        else:
            self.pure_lambdas.update(nested | {id(node)})

    def include(self, call: ast.Call, line: int | None) -> None:
        """An ``#include``: a file, or text with ``source=``, that Cheetah reads in as template code (``raw``: text)."""
        text, raw = include_options(call)
        expr = "#include raw" if raw else "#include"
        if call.args and isinstance(call.args[0], ast.Constant):
            what = (
                "fixed text, as template code the review does not follow"
                if text
                else "a fixed file the review does not see"
            )
            self.add_include(HIGH, f"Uses `{expr}` of {what}", expr, line)
        elif raw:
            self.add_include(HIGH, "Uses `#include raw` of a value: reads the file a job value names", expr, line)
        else:
            self.add_include(
                CRITICAL,
                "Uses `#include` of a value: runs what a job sends as template code",
                expr,
                line,
            )

    def readings(self, node: ast.AST, seen: set[int]) -> list[list[str]]:
        """The chains a node can be: :meth:`chain` as the template's module imports bind names, and as each import in
        the code of a method binds its name instead. Such an import binds it in its scope only once it runs, and with
        `global` for every method, so each reading is judged wherever the template uses the name."""
        chains = []
        if (chain := self.chain(node, seen)) is not None:
            chains.append(chain)
        root = _root_name(node) if self.bindings else None
        if root is None:
            return chains
        for origin in sorted(self.bindings.get(root, ())):
            module_level = self.aliases
            self.aliases = {**module_level, root: origin}
            try:
                other = self.chain(node, set())
            finally:
                self.aliases = module_level
            if other is not None and other not in chains:
                chains.append(other)
        return chains

    def chain(self, node: ast.AST, seen: set[int]) -> list[str] | None:
        """A dotted reference rooted at a name: `os.path.join`, or the NameMapper form `$os.path.join`."""
        if lookup := name_lookup(node, NAMESPACE_LOOKUPS):
            parts = lookup[1].split(".")
            if parts[0] in self.aliases:
                return self.aliases[parts[0]].split(".") + parts[1:]
            if id(node) not in self.local_reads:
                # Before the namespace, Cheetah finds the frame's locals (Cheetah's own among them) and the attributes
                # of their dict (which holds the template object), then those of the template object.
                if parts[0] in _CHEETAH_LOCALS:
                    return parts
                if parts[0] in _FRAME_DICT_NAMES:
                    return ["locals"] + parts
                if parts[0] in template_object_names() and parts[0] not in self.members:
                    return ["self"] + parts
            if id(node) in self.local_reads or self.is_template_name(parts[0]):
                # A tool input or a template variable; only its attributes are of interest.
                return ["$"] + parts[1:]
            return parts
        if (lookup := name_lookup(node, _VFN)) and isinstance(node, ast.Call):
            # Cheetah splits `$os.system('id')` into VFN(VFFSL(SL, "os"), "system"): put it back together.
            base = self.chain(node.args[0], seen)
            if base is not None:
                seen.add(id(node.args[0]))
                return base + lookup[1].split(".")
            return ["$"] + lookup[1].split(".")
        attrs: list[str] = []
        current = node
        while isinstance(current, ast.Attribute):
            seen.add(id(current))
            attrs.append(current.attr)
            current = current.value
        if (
            isinstance(current, ast.Call)
            and isinstance(current.func, ast.Name)
            and current.func.id == "super"
            and attrs
        ):
            # `super().x`: an attribute of the template object.
            return ["self"] + attrs[::-1]
        if isinstance(current, ast.Name) and isinstance(current.ctx, ast.Load):
            seen.add(id(current))
            if current.id in self.aliases:
                return self.aliases[current.id].split(".") + attrs[::-1]
            if (current.id in self.assigned and current.id not in self.never_shadowed) or id(
                current
            ) in self.local_reads:
                return ["$"] + attrs[::-1] if attrs else None
            return [current.id] + attrs[::-1]
        if attrs and isinstance(node, ast.Attribute):
            return ["$"] + attrs[::-1]
        return None

    def rewrite(self, node: ast.AST) -> tuple[str, bool] | None:
        """The name of the rewrite a node is, when it can turn a plain value into one that is not, and whether
        its text is literal (see :func:`~.charsets.literal_rewrite`)."""
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if isinstance(node.left, ast.Constant) and isinstance(node.left.value, str) and "%c" in node.left.value:
                return "%c", False
            return None
        if not isinstance(node, ast.Call):
            return None
        for chain in self.readings(node.func, set()):
            if found := self.chain_rewrite(node, chain):
                return found
        return None

    def chain_rewrite(self, node: ast.Call, chain: list[str]) -> tuple[str, bool] | None:
        """:meth:`rewrite` of a call of what ``chain`` reads."""
        if not chain:
            return None
        name = chain[-1]
        if name in _REWRITE_CALLS:
            return name, False
        if name in ("sub", "subn") and (chain[0] == "re" or chain[:1] == ["$"]):
            old, new = literal_rewrite_call(node, regex=True)
            if old is None and len(node.args) == 3 and _plain_name(node.args[0]):
                # A pattern kept in a local: the analysis judges the rewrite where it knows the local's text.
                return f"re.{name}", True
            return f"re.{name}", literal_rewrite(old, new, regex=True) is not None
        if name == "decode":
            codec = node.args[0] if node.args else None
            keeps = codec is None or (isinstance(codec, ast.Constant) and str(codec.value).lower() in _KEEPING_CODECS)
            return None if keeps and chain[0] != "codecs" else ("decode", False)
        if name == "replace":
            if chain == ["str", "replace"] or len(node.args) < 2:
                return ".replace", False
            old, new = literal_rewrite_call(node, regex=False)
            if isinstance(new, str) and plain_text(new):
                return None
            return ".replace", literal_rewrite(old, new, regex=False) is not None
        return None

    def note_names(self, node: ast.AST) -> None:
        """Record the names a template mentions: which attributes, metadata and account values it can read."""
        names: list[str] = []
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        elif lookup := name_lookup(node):
            names.extend(lookup[1].split("."))
        elif lookup := name_lookup(node, _GETATTR):
            names.append(lookup[1])
        self.names.update(names)

    @staticmethod
    def is_get_var(func: ast.expr) -> bool:
        if isinstance(func, ast.Name):
            return func.id == "getVar"
        if isinstance(func, ast.Attribute):
            return func.attr == "getVar"
        if (lookup := name_lookup(func, NAMESPACE_LOOKUPS)) is not None:
            return lookup[1] in ("getVar", "self.getVar")
        # `$self.getVar(...)`: VFN(VFFSL(SL, "self", True), "getVar", False)
        lookup = name_lookup(func, _VFN)
        return (
            lookup is not None
            and lookup[1] == "getVar"
            and isinstance(func, ast.Call)
            and (receiver := name_lookup(func.args[0], NAMESPACE_LOOKUPS)) is not None
            and receiver[1] == "self"
        )

    def get_var_chain(self, name: str) -> list[str] | None:
        """What `getVar(name)` reaches, as a chain to judge; None for the template object (a method or
        attribute of it). Its search list is the `#set global` values, the template object, then the
        namespace: never the locals of the template."""
        parts = name.replace("$", "").split(".")
        root = parts[0]
        if root in _SELF_EXEC | _SELF_FILE | _SELF_REFLECTION and root not in self.members:
            return ["self"] + parts
        # A dict attribute is found on the #set global store; a #set global of a member may not have run yet.
        if (
            root in self.members
            or root in template_attributes()
            or (root.startswith("_") and root not in ("__app__", "__user__") and not self.is_special(root))
        ):
            return None
        # A #set global of these may run after the read, or never.
        if root in ("__app__", "__user__"):
            return parts
        if root in self.global_names:
            return ["$"] + parts[1:]
        if self.model is not None and self.model.lookup(root) is not None:
            return ["$"] + parts[1:]
        return parts

    def is_special(self, name: str) -> bool:
        """A name Galaxy puts in the namespace of every job (`__tool_directory__`, `__user_email__`)."""
        return name in SAFE_SPECIALS or (self.model is not None and name in self.model.specials)

    def is_input(self, name: str) -> bool:
        """Whether a lookup of the name that nothing before the namespace answers gives a tool input. Of a name the
        module or Python also have (`$types`, `$str`, a name the template imports), only an input at the top level
        is in the namespace."""
        if self.model is None:
            return False
        if name in self.answered:
            return self.in_namespace(name)
        return self.model.lookup(name) is not None

    def in_namespace(self, name: str) -> bool:
        """Whether the namespace always holds a tool input of the name: one at the top level. Galaxy adds a nested
        dataset input there by its bare name only for job records of old Galaxy releases."""
        return self.model is not None and name in self.model.root.children

    def is_template_name(self, name: str) -> bool:
        if name in ("__app__", "__user__"):
            return False
        if name in self.aliases:
            return False
        if name in self.never_shadowed:
            return self.in_namespace(name)
        if name in self.assigned:
            return True
        return self.is_input(name)

    def module_reach(self, chain: list[str], dotted: str, line: int | None) -> tuple[list[str], str | None]:
        """The chain re-rooted at the last module it reaches through attributes of modules (`os.path.os.system` is
        `os.system`), and the name of the module it ends at, if it does.

        The attributes are those of the modules of the Python the review runs in, read from their dicts. A module
        reached that the rules for the root of a chain do not judge reads as an import of it. Flagged: an attribute
        that starts with `_`, a submodule the review did not load read further, and a module that answers for names
        it lacks. Past the last module the chain reads attributes of a function, a class or a value, none of which
        is a module or reaches one by a name that does not start with `_` (a test pins this for the modules of
        :func:`root_module`)."""
        module = root_module(chain[0])
        if module is None:
            return chain, None
        root, rest = [chain[0]], chain[1:]
        if any(part.startswith("_") for part in rest):
            self.add(
                "template-reflection",
                HIGH,
                f"Reaches `{dotted}`: an attribute that starts with `_` of a module or of what it holds",
                dotted,
                line,
            )
        for i, part in enumerate(rest):
            value = vars(module).get(part, _MISSING)
            if value is _MISSING:
                unloaded = _submodule(module, part)
                if unloaded is None:
                    # Python's own modules differ between versions (`datetime.sys` until 3.12), and a module can
                    # answer for names it lacks.
                    self.add(
                        "template-reflection",
                        HIGH,
                        f"Reaches `{dotted}`: what `{part}` is of the `{module.__name__}` module, which lacks it in the "
                        "Python the review runs in, was not checked",
                        dotted,
                        line,
                    )
                    return root + rest[i:], None
                self.reached(unloaded, dotted, line)
                if rest[i + 1 :]:
                    self.add(
                        "template-reflection",
                        HIGH,
                        f"Reaches `{dotted}`: the attributes of `{unloaded}`, a module the review did not load, were "
                        "not checked",
                        dotted,
                        line,
                    )
                    return unloaded.split(".") + rest[i + 1 :], None
                return unloaded.split("."), unloaded
            if not isinstance(value, ModuleType):
                return root + rest[i:], None
            module = value
            root = module.__name__.split(".")
            self.reached(module.__name__, dotted, line)
        return root, module.__name__

    def reached(self, module: str, dotted: str, line: int | None) -> None:
        """A module a chain reaches through an attribute of another, which reads as an import of it."""
        if module.split(".")[0] in _JUDGED_MODULES:
            return
        if found := _import_finding(module):
            rule, severity, reason = found
            self.add(
                rule, severity, f"Reaches `{module}` through `{dotted}`{', ' + reason if reason else ''}", dotted, line
            )

    def judge(self, chain: list[str], line: int | None, imported: bool = False) -> None:
        """Flag what a chain reaches; ``imported``: it is what a ``from ... import`` binds, not a use of it."""
        dotted = ".".join(chain).replace("$.", "$")
        read = chain[1:]
        chain, ends_at = self.module_reach(chain, dotted, line)
        root, rest = chain[0], chain[1:]
        first = rest[0] if rest else ""
        # A module a `from ... import` binds is judged where the template uses the name.
        if imported and ends_at is not None:
            pass
        elif root in _MODULE_VALUES and not rest:
            self.add(
                "template-reflection",
                HIGH,
                f"Uses the `{root}` module as a value: what is called on it cannot be followed",
                dotted,
                line,
            )
        elif ends_at is not None:
            self.add(
                "template-reflection",
                HIGH,
                f"Uses the `{ends_at}` module as a value through `{dotted}`: what is read of it cannot be followed",
                dotted,
                line,
            )
        if (root == "operator" and first in ("attrgetter", "methodcaller")) or (
            root == "string" and first == "Formatter"
        ):
            self.add("template-reflection", HIGH, f"Uses `{dotted}`: can reach any attribute by name", dotted, line)
        elif root == "types" and first in ("CodeType", "FunctionType", "LambdaType"):
            self.add("template-exec", CRITICAL, f"Uses `{dotted}`: builds code that runs", dotted, line)
        elif root == "logging" and rest:
            self.add("template-file-io", MEDIUM, f"Uses `{dotted}`: writes the server's logs or files", dotted, line)
        elif root == "os" and rest:
            if _OS_EXEC.match(first):
                self.add("template-exec", CRITICAL, f"Calls `{dotted}`: starts a process", dotted, line)
            elif first in _OS_ENV:
                self.add("template-env", HIGH, f"Reads the server's environment through `{dotted}`", dotted, line)
            elif OS_WRITE.match(first):
                self.add("template-file-io", HIGH, f"Calls `{dotted}`: changes files or process state", dotted, line)
            elif first not in _OS_HARMLESS:
                self.add("template-file-io", MEDIUM, f"Calls `{dotted}`: inspects the server", dotted, line)
        elif root in _EXEC_BUILTINS:
            self.add("template-exec", CRITICAL, f"Uses `{root}`: runs arbitrary Python", dotted, line)
        elif root in _EXEC_MODULES:
            self.add("template-exec", CRITICAL, f"Uses `{dotted}`: can start processes or load code", dotted, line)
        elif root in _NETWORK_MODULES:
            self.add("template-network", HIGH, f"Uses `{dotted}`: can open network connections", dotted, line)
        elif root in _FILE_BUILTINS:
            self.add("template-file-io", HIGH, f"Uses `{root}()`: reads or writes files on the server", dotted, line)
        elif root in _REFLECTION_BUILTINS:
            self.add("template-reflection", HIGH, f"Uses `{root}`: can reach any Python object", dotted, line)
            if root in ("builtins", "builtin", "__builtins__") and rest:
                # `builtins.eval` is `eval`.
                self.judge(rest, line)
        elif root == "sys":
            self.add("template-reflection", HIGH, f"Uses `{dotted}`: reaches interpreter state", dotted, line)
        elif root == "__app__" and tuple(rest) in _HARMLESS_APP_READS:
            pass
        elif root == "__app__":
            self.add(
                "template-app-access",
                HIGH,
                f"Reads Galaxy's application object through `${dotted}` (its config holds secrets)",
                dotted,
                line,
            )
        elif root == "__user__" and rest:
            self.add("template-app-access", MEDIUM, f"Reads the user object through `${dotted}`", dotted, line)
        elif root == INCLUDE or (root == "self" and first == INCLUDE):
            self.add_include(CRITICAL, "Calls the method of `#include` on a value", dotted, line)
        elif root in ("SL", "_filter") and rest:
            self.add(
                "template-reflection",
                HIGH,
                f"Uses `{dotted}`: Cheetah's search list and output filter hold the template object",
                dotted,
                line,
            )
        elif root in _TEMPLATE_CLASSES:
            if rest:
                self.judge(["self", *rest], line)
            else:
                self.add(
                    "template-reflection",
                    HIGH,
                    f"Uses the template class `{root}` as a value: what is read of it is not followed",
                    dotted,
                    line,
                )
        elif root == "self" and first in _SELF_EXEC:
            self.add("template-exec", CRITICAL, f"Uses `{dotted}`: compiles template code that runs", dotted, line)
        elif root == "self" and first in _SELF_FILE:
            self.add("template-file-io", HIGH, f"Uses `{dotted}`: reads a file on the server", dotted, line)
        elif root == "self" and first in _SELF_REFLECTION:
            self.add("template-reflection", HIGH, f"Uses `{dotted}`: reaches the template's namespace", dotted, line)
        elif root == "self" and rest:
            if first not in _GENERATED_SELF and first not in self.members:
                self.add("template-reflection", MEDIUM, f"Uses the template object through `{dotted}`", dotted, line)
        elif root == "trans" and first == "response":
            pass  # the writer Cheetah restores after `#capture`
        elif root in _GENERATED_NAMES and rest:
            self.add("template-reflection", MEDIUM, f"Uses Cheetah internals through `{dotted}`", dotted, line)
        elif root == "time" and first == "sleep":
            self.add("template-file-io", MEDIUM, "Calls `time.sleep`: blocks a job handler", dotted, line)
        for part in read:
            if _REFLECTION_ATTRS.match(part):
                self.add("template-reflection", HIGH, f"Reaches Python internals through `{dotted}`", dotted, line)
                break
            if part in _MODEL_ATTRS:
                self.add(
                    "template-model-access",
                    MEDIUM,
                    f"Reaches Galaxy's database objects through `{dotted}`",
                    dotted,
                    line,
                )
                break


_NETWORK_COMMANDS = frozenset(
    (
        "curl wget nc ncat netcat ssh scp sftp rsync ftp lftp telnet git svn hg aria2c axel pip pip3 conda mamba"
        " micromamba npm gem cpan cpanm apt apt-get yum dnf apk docker singularity apptainer aws gsutil gcloud az"
        " rclone s3cmd socat ping dig nslookup"
    ).split()
)
_PRIVILEGE_COMMANDS = frozenset("sudo su doas chown chgrp setcap mount umount chroot nsenter unshare".split())
_PERSISTENCE_COMMANDS = frozenset("nohup setsid disown crontab at batch screen tmux systemctl service".split())
_ENVIRONMENT_COMMANDS = frozenset(("printenv",))
_URL = re.compile(r"\b(https?|ftp|sftp|s3|gs)://[^\s'\"]+")
_SENSITIVE_PATH = re.compile(
    r"/etc/(passwd|shadow|sudoers)|(^|/)\.(ssh|aws|kube|gnupg|netrc|pgpass|bash_history|bashrc|profile|docker)\b"
    r"|id_(rsa|ed25519|ecdsa)|authorized_keys|galaxy\.(yml|ini)|/proc/[^/]+/environ|docker\.sock"
)
_REVERSE_SHELL = re.compile(r"/dev/(tcp|udp)/")
_MINER = re.compile(r"xmrig|minerd|stratum\+tcp|cryptonight|nicehash", re.IGNORECASE)
_BLOB = re.compile(r"[A-Za-z0-9+/]{160,}={0,2}|(\\x[0-9a-fA-F]{2}){12,}")


def audit_shell_events(events: set[shell.Event], report: Report, location: str) -> None:
    """Judge the programs, paths and URLs named in the literal text of a command."""

    def add(rule: str, severity: str, message: str, expr: str) -> None:
        report.add(
            Finding(rule=rule, kind=CAPABILITY, severity=severity, message=message, location=location, expr=expr)
        )

    for event in sorted(events):
        if event[0] == "background":
            add("capability-background", INFO, "Starts a process in the background (`&`).", "&")
        elif event[0] == "command":
            name, piped = event[1], event[2]
            if name in shell.SHELLS and piped:
                add(
                    "capability-pipe-to-shell",
                    HIGH,
                    f"Pipes data into `{name}`, which runs it as a script.",
                    f"| {name}",
                )
            elif name in _NETWORK_COMMANDS:
                add("capability-network", LOW, f"Runs `{name}`, which can reach the network.", name)
            elif name in _PRIVILEGE_COMMANDS:
                add("capability-privilege", HIGH, f"Runs `{name}`, which changes privileges or ownership.", name)
            elif name in _PERSISTENCE_COMMANDS:
                add("capability-persistence", MEDIUM, f"Runs `{name}`, which can outlive the job.", name)
            elif name in _ENVIRONMENT_COMMANDS:
                add("capability-environment", LOW, f"Runs `{name}`, which prints the job's environment.", name)
        elif event[0] == "word":
            word = event[1]
            if _REVERSE_SHELL.search(word):
                add("capability-reverse-shell", HIGH, f"Opens a network socket from the shell (`{word}`).", word)
            if match := _SENSITIVE_PATH.search(word):
                add("capability-sensitive-path", HIGH, f"Names a credential or system file (`{word}`).", match.group(0))
            if _MINER.search(word):
                add("capability-miner", HIGH, f"Names cryptocurrency mining software (`{word}`).", word)
            if _BLOB.search(word):
                add("capability-obfuscation", MEDIUM, "Contains a long encoded blob.", word[:40] + "...")
            if match := _URL.search(word):
                add("capability-network", INFO, f"Names the URL `{match.group(0)}`.", match.group(0))


def audit_tool(tool_source: ToolSource, report: Report) -> None:
    """Declarations of the tool that give it more than a command line."""

    def add(rule: str, severity: str, message: str, expr: str, location: str = "tool") -> None:
        report.add(
            Finding(rule=rule, kind=CAPABILITY, severity=severity, message=message, location=location, expr=expr)
        )

    xml_tree = getattr(tool_source, "xml_tree", None)
    if xml_tree is not None:
        _audit_xml_code(xml_tree.getroot(), report, add, _parsed(partial(_filter_locals, tool_source), frozenset()))
    for variable in _parsed(tool_source.parse_environment_variables, []):
        inject = variable.get("inject") or ""
        if inject == "api_key":
            add(
                "capability-api-key",
                HIGH,
                f"Puts the user's Galaxy API key into the job as ${variable.get('name')}.",
                variable.get("name") or "",
            )
        elif inject.startswith("oidc_"):
            add(
                "capability-api-key",
                HIGH,
                f"Puts the user's identity provider token ({inject}) into the job as ${variable.get('name')}.",
                variable.get("name") or "",
            )
    tool_type = _parsed(tool_source.parse_tool_type, None) or ""
    if tool_type.startswith("data_source"):
        add(
            "capability-network",
            LOW,
            "Is a data source tool: fetches data from a URL a remote site provides.",
            tool_type,
        )
    if _parsed(tool_source.parse_interactivetool, []) or tool_type == "interactive":
        add(
            "capability-network",
            LOW,
            "Is an interactive tool: serves a network port for the job's lifetime.",
            tool_type,
        )
    requirements = _parsed(tool_source.parse_requirements, None)
    for container in requirements[1] if requirements else []:
        image = (container.identifier or "").strip()
        add("capability-container", INFO, f"Runs in the container image `{image}`.", image)
    outputs, collections = _parsed(lambda: tool_source.parse_outputs(None), ({}, {}))
    for output in outputs.values():
        path = getattr(output, "from_work_dir", None) or ""
        if _outside_job_directory(path):
            add(
                "output-path", MEDIUM, f"Collects an output from outside the job directory (`{path}`).", path, "outputs"
            )
    for output in (*outputs.values(), *collections.values()):
        # A collection with a static structure raises here: it discovers nothing.
        for description in _parsed(partial(getattr, output, "dataset_collector_descriptions"), []) or []:
            path = description.directory or ""
            if _outside_job_directory(path):
                add("output-path", MEDIUM, f"Discovers outputs outside the job directory (`{path}`).", path, "outputs")
    if _parsed(tool_source.parse_sanitize, True) is False:
        add(SANITIZE_OFF, MEDIUM, "Turns parameter sanitization off for the whole tool.", "sanitize=false")


def _parsed(parse: Callable[[], Any], default: Any) -> Any:
    """What a tool source method gives, or ``default`` for a tool it cannot parse (the review still returns)."""
    try:
        return parse()
    except Exception:
        return default


def _outside_job_directory(path: str) -> bool:
    return path.startswith("/") or ".." in path.split("/")


def _filter_locals(tool_source: ToolSource) -> frozenset[str]:
    """The names an output filter finds in its locals, never in the module or Python's builtins: the names of the
    tool's inputs at the top level that are not those of builtins, nor of the globals of the module Galaxy evaluates
    filters in (:data:`FILTER_MODULE_NAMES`).

    Galaxy evaluates a filter with the job's parameters as its locals (``eval(text, globals(), incoming)``). The
    state it runs a tool with holds every input at the top level; the state of a workflow step it lists outputs
    for can lack one. A name of :data:`NEVER_SHADOWED` then raises, as the module Galaxy evaluates filters in
    binds none of them (a test of Galaxy's tool actions pins that), but a builtin's name would be the builtin: it
    keeps its finding, as does a name that starts with ``_`` (every module's globals hold ``__builtins__``). Only
    a read at the top level of the filter looks in its locals: a lambda's body, and a comprehension's before
    Python 3.12, read the module and the builtins (:func:`~.lambdas.top_level_names`)."""
    names = set()
    for page_source in tool_source.parse_input_pages().page_sources:
        for input_source in page_source.parse_input_sources():
            try:
                names.add(input_source.parse_name())
            except ValueError:
                continue
    return frozenset(
        name
        for name in names
        if not name.startswith("_")
        and name not in vars(builtins)
        and name not in _SITE_BUILTINS
        and name not in FILTER_MODULE_NAMES
    )


def _audit_xml_code(root: Any, report: Report, add: Callable[..., None], filter_locals: frozenset[str]) -> None:
    """Python that only the XML of a tool can carry: code files, dynamic options, expressions, filters."""
    for code in root.findall("code"):
        file_name = code.get("file") or ""
        add("tool-code-file", HIGH, f"Loads the Python file `{file_name}` into the Galaxy server process.", file_name)
    for param in root.iter("param"):
        if expression := param.get("dynamic_options"):
            add(
                "tool-code-file",
                HIGH,
                f"Builds the options of `{param.get('name')}` by evaluating Python ({SERVER}).",
                expression,
                "inputs",
            )
    audit = PythonAudit(report, "inputs")
    for validator in root.iter("validator"):
        if validator.get("type") == "expression" and validator.text:
            audit.expression(validator.text)
    for options in root.iter("options"):
        for attribute in ("from_parameter", "transform_lines"):
            if options.get(attribute):
                PythonAudit(report, "inputs", assigned={"tool", "obj"}).expression(options.get(attribute))
    for output_filter in root.findall("./outputs//filter"):
        if output_filter.text:
            PythonAudit(report, "outputs", eval_locals=filter_locals).expression(output_filter.text)
