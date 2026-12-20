"""A patch collection directory: path-keyed index, lazy parsing, digests and codes."""

import hashlib
import logging
import os
import re
import stat
import threading
from collections.abc import Hashable
from dataclasses import dataclass
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
)

import yaml
from pydantic import (
    ConfigDict,
    StrictInt,
    StrictStr,
    ValidationError,
)

from .keys import (
    is_shed_key,
    is_valid_segment,
    LOCAL,
    LOST_AND_FOUND,
    PatchKey,
)
from .model import (
    _StrEnum,
    CodeEntry,
    CodesFile,
    FormatModel,
    PatchCheck,
    PatchFile,
    PatchProblem,
    PatchValidation,
    ScriptGuard,
    standalone_checks,
    validate_patch_data,
)

log = logging.getLogger(__name__)

FORMAT_VERSION = 1
# the directory of a collection holding its patch files
PATCHES_DIR = "patches"
PATCH_SUFFIX = ".yml"
# a reserved name next to version files: a collection keeps its per-version exclusions there, not a patch
EXCLUSIONS_SUFFIX = ".exclusions.yml"
SCRIPT_GUARD_FIELD = b"script_sha256"
REFUSED_LOCAL_PREFIXES = ("CONVERTER_", "__")
_OVERRIDE_NAMES = "override names are @<12 or 40 hex digits>.yml"
_OVERRIDE_NAME = re.compile(r"^@([0-9a-f]{12}|[0-9a-f]{40})\.yml$")
# collection.yml keys Galaxy knows but doesn't read: the collection's own digest, which a collection computes with
# collection_digest (Galaxy computes its own)
_UNREAD_COLLECTION_KEYS = frozenset({"digest"})


class CollectionError(Exception):
    """The collection can't be used at all."""


class CollectionMetadata(FormatModel):
    model_config = ConfigDict(extra="ignore")

    name: StrictStr
    version: str = ""
    format_version: StrictInt


@dataclass(frozen=True)
class SkippedPath:
    """A path under a collection's ``patches`` directory that its walk doesn't index."""

    # relative to the collection root, with "/" separators
    path: str
    reason: str
    # True when the walk refuses it (and logs an error), False when it skips it as not a patch file
    refused: bool


@dataclass(frozen=True)
class LoadedPatch:
    patch: PatchFile
    path: str
    sha256: str


@dataclass(frozen=True)
class UnloadedPatch:
    """A patch file that was read but fails to load: what Galaxy still reads from it."""

    sha256: str
    # its checks this Galaxy reads, when they validate on their own and the file's kind and ops allow checks
    checks: Optional[List[PatchCheck]]
    # the content an override is for, from the file's advisory
    expanded_sha256: Optional[str]
    # the labels of its checks this Galaxy can't read, when the others validate
    unreadable_checks: List[str]

    @classmethod
    def read(cls, data: Any, sha256: str) -> "UnloadedPatch":
        advisory = data.get("advisory") if isinstance(data, dict) else None
        expanded_sha256 = advisory.get("expanded_sha256") if isinstance(advisory, dict) else None
        checks = standalone_checks(data)
        return cls(
            sha256=sha256,
            checks=checks.checks if checks is not None else None,
            expanded_sha256=expanded_sha256 if isinstance(expanded_sha256, str) else None,
            unreadable_checks=checks.unreadable if checks is not None else [],
        )


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe loader that rejects duplicate mapping keys, which plain YAML silently collapses."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> Dict[Any, Any]:
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                # left to the base loader, which refuses it with its own "found unhashable key" error
                continue
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def parse_patch_yaml(data: bytes) -> Any:
    """A patch file's YAML, read safely; duplicate mapping keys are an error."""
    return yaml.load(data, Loader=_UniqueKeyLoader)


def expanded_sha256_problem(patch: PatchFile, *, override: bool) -> Optional[str]:
    """Why ``patch`` is invalid for its place in a collection, as load says it; None when it isn't. ``override``:
    the file is a per-changeset override (``<version>/@<changeset>.yml``)."""
    if patch.advisory and patch.advisory.expanded_sha256 and not override:
        return "expanded_sha256 is only for per-changeset overrides"
    return None


def script_sha256_problem(patch: PatchFile, data: bytes) -> Optional[str]:
    """Why ``patch``, validated from the file content ``data``, is invalid for how it writes ``script_sha256``, as load
    says it; None when it isn't. Digests find a guard by these bytes without parsing the file, so they must be
    there."""
    if patch.script_sha256 is not None and SCRIPT_GUARD_FIELD not in data:
        return "script_sha256 must be written as a plain key"
    return None


def validate_patch_bytes(data: bytes, *, override: bool) -> PatchValidation:
    """Validate one patch file's content as Galaxy does when a collection loads it, returning every problem.

    Parses with ``parse_patch_yaml``, validates the result (``validate_patch_data``), then runs the rules that need
    the file's place and bytes (``expanded_sha256_problem``, ``script_sha256_problem``) on a file that validates.
    ``override``: the file is a per-changeset override, ``patches/<owner>/<repo>/<tool>/<version>/@<changeset>.yml``;
    ``PatchCollection`` passes True for a file whose name starts with ``@``. Logs nothing; ``PatchCollection`` loads
    each file with it and logs ``error``.
    """
    try:
        raw = parse_patch_yaml(data)
    except (yaml.YAMLError, ValueError) as e:
        return PatchValidation(data=None, patch=None, problems=(PatchProblem("", str(e)),), error=str(e))
    validation = validate_patch_data(raw)
    if validation.patch is None:
        return validation
    problems = tuple(
        PatchProblem(location, message)
        for location, message in (
            ("advisory.expanded_sha256", expanded_sha256_problem(validation.patch, override=override)),
            ("script_sha256", script_sha256_problem(validation.patch, data)),
        )
        if message is not None
    )
    if problems:
        return PatchValidation(data=raw, patch=None, problems=problems, error=problems[0].message)
    return validation


def _read_yaml(path: str) -> Any:
    with open(path, "rb") as f:
        return yaml.load(f, Loader=_UniqueKeyLoader)


def _segment_problem(name: str) -> Optional[str]:
    """Why a directory or file name can't be a key segment; None when it can."""
    return None if is_valid_segment(name) else f"{name!r} is not a key segment"


def _local_tool_problem(tool_id: str) -> Optional[str]:
    """Why a local tool id is refused; None when it isn't."""
    if tool_id.startswith(REFUSED_LOCAL_PREFIXES):
        return "tool ids starting with CONVERTER_ or __ are reserved for Galaxy's internal tools"
    return None


def _not_a_version_file(name: str) -> Optional[str]:
    """Why a file beside a tool's version files is skipped, not read as one; None for a version file's name."""
    if name.endswith(EXCLUSIONS_SUFFIX):
        return "an exclusions file, not a patch file"
    if not name.endswith(PATCH_SUFFIX):
        return "not a patch file"
    return None


def _override_changeset(name: str) -> Optional[str]:
    """The changeset an override's file name is for; None when it isn't an override's name."""
    match = _OVERRIDE_NAME.match(name)
    return match.group(1) if match else None


class NotAKeyReason(_StrEnum):
    """Why a collection's walk gives a path no key (:class:`PathKeyInfo`)."""

    # not under the collection's patches directory
    OUTSIDE_PATCHES = "outside_patches"
    # under patches/_lost_and_found, which Galaxy never reads
    LOST_AND_FOUND = "lost_and_found"
    # a patch file (.yml) above a tool's directory, where the walk reads directories; or a path below an override's
    # name (the walk refuses a directory named as an override, as not a regular file)
    WRONG_DEPTH = "wrong_depth"
    # a directory or file name that can't be a key segment (empty or hidden)
    NOT_A_SEGMENT = "not_a_segment"
    # a local tool id Galaxy keeps for the tools it bundles (CONVERTER_..., __...): there are no keys for them
    BUNDLED_TOOL = "bundled_tool"
    # a version's exclusions file (<version>.exclusions.yml), not a patch file
    EXCLUSIONS_FILE = "exclusions_file"
    # a file the walk passes over: one whose name doesn't end in .yml (where it reads directories or version files),
    # or a file in a version's directory not named .yml
    NOT_A_PATCH_FILE = "not_a_patch_file"
    # a per-changeset override of a local tool: overrides need a Tool Shed key
    LOCAL_OVERRIDE = "local_override"
    # in a version's directory, a patch file or a directory whose name isn't @<12 or 40 hex digits>.yml
    OVERRIDE_NAME = "override_name"


@dataclass(frozen=True)
class PathKeyInfo:
    """What a collection's walk makes of a path (:func:`key_info_for_path`): its key, or why it has none."""

    # the key the walk gives the file; None when it gives none
    key: Optional[PatchKey] = None
    # for a per-changeset override, the changeset its name gives (12 or 40 hex digits, as written); None otherwise
    changeset: Optional[str] = None
    # why the path has no key; None when it has one
    reason: Optional[NotAKeyReason] = None
    # the path segment the reason is about (for not_a_segment the name read as a segment, so a version file's name
    # without .yml); None for outside_patches
    name: Optional[str] = None

    @property
    def override(self) -> bool:
        """Whether the path is a per-changeset override's."""
        return self.changeset is not None


def _not_a_key(reason: NotAKeyReason, name: Optional[str] = None) -> PathKeyInfo:
    return PathKeyInfo(reason=reason, name=name)


def key_info_for_path(rel: str) -> PathKeyInfo:
    """The key a collection's walk gives the patch file at ``rel``, with an override's changeset, or why it gives none.

    ``rel`` is a path relative to the collection root with "/" separators: ``patches/<owner>/<repo>/<tool>/
    <version>.yml``, ``patches/_local/<tool>/<version>.yml``, or an override ``patches/<owner>/<repo>/<tool>/
    <version>/@<changeset>.yml`` (the key of its version, and its changeset). Any other path has no key, and the
    reason (:class:`NotAKeyReason`) and ``name`` are those of the first segment the walk refuses or skips on its way
    down the path (:attr:`PatchCollection.skipped` lists that segment's path); each segment but the last is taken
    for a directory.

    It reads the path only: what the walk also refuses by looking at the files (symbolic links, ones resolving
    outside the collection, files that aren't regular files, a directory where a file is expected) it can't see.
    """
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] != PATCHES_DIR:
        return _not_a_key(NotAKeyReason.OUTSIDE_PATCHES)
    names = parts[1:]

    def misplaced(name: str) -> PathKeyInfo:
        """A file where the walk reads directories."""
        reason = NotAKeyReason.WRONG_DEPTH if name.endswith(PATCH_SUFFIX) else NotAKeyReason.NOT_A_PATCH_FILE
        return _not_a_key(reason, name)

    owner = names[0]
    if len(names) == 1:
        return misplaced(owner)
    if owner == LOST_AND_FOUND:
        return _not_a_key(NotAKeyReason.LOST_AND_FOUND, owner)
    local = owner == LOCAL
    if not local and _segment_problem(owner):
        return _not_a_key(NotAKeyReason.NOT_A_SEGMENT, owner)
    # the key's segments before the version: _local or an owner, then a repository (shed keys) and the tool
    depth = 2 if local else 3
    for i in range(1, depth):
        if len(names) == i + 1:
            return misplaced(names[i])
        if _segment_problem(names[i]):
            return _not_a_key(NotAKeyReason.NOT_A_SEGMENT, names[i])
    prefix: PatchKey = tuple(names[:depth])
    if local and _local_tool_problem(prefix[1]):
        return _not_a_key(NotAKeyReason.BUNDLED_TOOL, prefix[1])
    # in the tool's directory: a version file, or a version's directory of overrides
    rest = names[depth:]
    name = rest[0]
    if len(rest) == 1:
        if name.endswith(EXCLUSIONS_SUFFIX):
            return _not_a_key(NotAKeyReason.EXCLUSIONS_FILE, name)
        if _not_a_version_file(name):
            return _not_a_key(NotAKeyReason.NOT_A_PATCH_FILE, name)
        version = name[: -len(PATCH_SUFFIX)]
        if _segment_problem(version):
            return _not_a_key(NotAKeyReason.NOT_A_SEGMENT, version)
        return PathKeyInfo(key=(*prefix, version))
    if not is_shed_key(prefix):
        return _not_a_key(NotAKeyReason.LOCAL_OVERRIDE, name)
    if _segment_problem(name):
        return _not_a_key(NotAKeyReason.NOT_A_SEGMENT, name)
    entry = rest[1]
    changeset = _override_changeset(entry)
    if changeset is None:
        # a directory, or a patch file not named as an override, is refused; any other file is skipped
        if len(rest) > 2 or entry.endswith(PATCH_SUFFIX):
            return _not_a_key(NotAKeyReason.OVERRIDE_NAME, entry)
        return _not_a_key(NotAKeyReason.NOT_A_PATCH_FILE, entry)
    if len(rest) > 2:
        return _not_a_key(NotAKeyReason.WRONG_DEPTH, entry)
    return PathKeyInfo(key=(*prefix, name), changeset=changeset)


def key_for_path(rel: str) -> Optional[PatchKey]:
    """The key a collection's walk gives the patch file at ``rel``, a path relative to the collection root with "/"
    separators: ``patches/<owner>/<repo>/<tool>/<version>.yml``, ``patches/_local/<tool>/<version>.yml``, or an
    override ``patches/<owner>/<repo>/<tool>/<version>/@<changeset>.yml`` (the key of its version).

    None for a path the walk doesn't index: outside ``patches``, at the wrong depth, under ``_lost_and_found``, with
    a name that isn't a key segment, a local tool id Galaxy reserves, a file that isn't a patch file (exclusions files
    included), an override of a local tool or with a name that isn't ``@<12 or 40 hex digits>.yml``. It reads the path
    only: what the walk also refuses by looking at the files (symbolic links, ones resolving outside the collection,
    files that aren't regular files, a directory where a file is expected) it can't see.

    :func:`key_info_for_path` also gives an override's changeset, and why a path has no key.
    """
    return key_info_for_path(rel).key


def collection_files_digest(files: Iterable[Tuple[str, Optional[str]]], codes_sha256: str) -> str:
    """Galaxy's collection digest, from its patch files and ``codes.yml``.

    ``files`` are (path relative to the collection root with "/" separators, content sha256 in hex or None when the
    file can't be read) for every file the walk indexes (``PatchCollection.paths``). The digest is the sha256 over,
    for each file in path order, the path in UTF-8, a NUL byte and the content sha256's 32 bytes (none when it can't be
    read), then a NUL byte, ``codes.yml``, a NUL byte and ``codes_sha256`` in ASCII: the hex sha256 of ``codes.yml``,
    '' without one.
    """
    h = hashlib.sha256()
    for rel, sha256 in sorted(files, key=lambda file: file[0]):
        h.update(rel.encode("utf-8") + b"\0" + (bytes.fromhex(sha256) if sha256 else b""))
    h.update(b"\0codes.yml\0" + codes_sha256.encode("ascii"))
    return h.hexdigest()


def collection_digest(root: str) -> str:
    """The digest Galaxy computes for the collection at ``root`` (``PatchCollection.digest``), walking it as Galaxy
    does: what a collection's ``collection.yml`` ``digest`` holds, when present. Galaxy doesn't read that field.

    Raises ``CollectionError`` for a collection Galaxy can't use, and logs what the walk refuses, as a load does.
    """
    return PatchCollection(root).digest


def _file_sha256(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


class PatchCollection:
    """Patch files under ``<root>/patches``, indexed by key without parsing them."""

    def __init__(self, root: str) -> None:
        self.root = os.path.realpath(root)
        if not os.path.isdir(self.root):
            raise CollectionError(f"{root} is not a directory")
        try:
            raw = _read_yaml(os.path.join(self.root, "collection.yml"))
        except (OSError, yaml.YAMLError) as e:
            raise CollectionError(f"can't read collection.yml: {e}")
        found = raw.get("format_version") if isinstance(raw, dict) else None
        # a null goes on to the model, which reports it like any other null on a required key
        null = isinstance(raw, dict) and "format_version" in raw and found is None
        if found != FORMAT_VERSION and not null:
            raise CollectionError(f"unsupported format_version {found!r} (this Galaxy reads {FORMAT_VERSION})")
        # a version is shown as written, any YAML scalar as its text; null fails like any other null
        version = raw.get("version", "")
        try:
            metadata = CollectionMetadata.model_validate(
                {**raw, "version": version if version is None else str(version)}
            )
        except ValidationError as e:
            raise CollectionError(f"invalid collection.yml: {e}")
        self.name = metadata.name
        self.version = metadata.version
        self._warn_ignored(
            "collection.yml",
            [str(k) for k in raw if k not in CollectionMetadata.model_fields and k not in _UNREAD_COLLECTION_KEYS],
        )
        self._codes = self._load_codes()
        # Advisory levels and messages depend on codes.yml, so digests fold it in.
        self.codes_sha256 = _file_sha256(os.path.join(self.root, "codes.yml")) or ""
        self._files: Dict[PatchKey, str] = {}
        self._overrides: Dict[PatchKey, Dict[str, str]] = {}
        self._resolved: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._sha256: Dict[str, Optional[str]] = {}
        self._names_script_guard: Dict[str, bool] = {}
        self._loaded: Dict[str, Optional[LoadedPatch]] = {}
        self._unloaded: Dict[str, UnloadedPatch] = {}
        self._digest: Optional[str] = None
        self._skipped: List[SkippedPath] = []
        self._walk()

    def __repr__(self) -> str:
        return f"PatchCollection({self.name!r}, {self.version!r}, {self.root!r})"

    def _load_codes(self) -> Optional[Dict[str, CodeEntry]]:
        path = os.path.join(self.root, "codes.yml")
        if not os.path.exists(path):
            return None
        try:
            codes = CodesFile.model_validate(_read_yaml(path))
        except (OSError, yaml.YAMLError, ValidationError) as e:
            # codes.yml only gives advisories their level and message, so the patches still load without it
            log.error("tool patches: %s: codes.yml is unusable, read without it: %s", self.name, e)
            return None
        if codes.dropped:
            log.error(
                "tool patches: %s: codes.yml has invalid entries, left out: %s", self.name, ", ".join(codes.dropped)
            )
        self._warn_ignored("codes.yml", codes.ignored)
        return codes.codes

    def _warn_ignored(self, rel: str, ignored: List[str]) -> None:
        """One warning per file naming what it holds that this Galaxy doesn't know or can't read, so leaves out."""
        if ignored:
            log.warning(
                "tool patches: %s: %s has what this Galaxy doesn't know, ignored: %s",
                self.name,
                rel,
                ", ".join(ignored),
            )

    # --- walk ---

    @property
    def skipped(self) -> Tuple[SkippedPath, ...]:
        """Every path under ``patches`` the walk doesn't index, in walk order, with why: those it refuses (each also
        logged as an error) and those it skips as not patch files (``_lost_and_found``, exclusions files, other names).
        A refused or skipped directory is one entry; the walk doesn't look inside it."""
        return tuple(self._skipped)

    def _rel(self, path: str) -> str:
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def _refuse(self, path: str, reason: str) -> None:
        log.error("tool patches: %s: refusing %s: %s", self.name, os.path.relpath(path, self.root), reason)
        self._skipped.append(SkippedPath(self._rel(path), reason, refused=True))

    def _skip(self, path: str, reason: str) -> None:
        self._skipped.append(SkippedPath(self._rel(path), reason, refused=False))

    def _segment(self, entry: "os.DirEntry[str]", name: Optional[str] = None) -> Optional[str]:
        """The key segment a directory or file name stands for: the name itself, as stored."""
        segment = entry.name if name is None else name
        problem = _segment_problem(segment)
        if problem:
            self._refuse(entry.path, problem)
            return None
        return segment

    def _dirs(self, path: str) -> List["os.DirEntry[str]"]:
        out = []
        with os.scandir(path) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if entry.is_dir(follow_symlinks=False):
                    out.append(entry)
                elif entry.is_symlink() and entry.is_dir():
                    self._refuse(entry.path, "directory symlinks are not followed")
                elif entry.name.endswith(PATCH_SUFFIX):
                    self._refuse(entry.path, "patch file at the wrong depth")
                else:
                    self._skip(entry.path, "not a patch file")
        return out

    def _files_in(self, path: str) -> List["os.DirEntry[str]"]:
        with os.scandir(path) as entries:
            return sorted(entries, key=lambda e: e.name)

    def _register(self, entry: "os.DirEntry[str]") -> Optional[str]:
        """Relative path of a patch file whose resolved target is a regular file inside the root."""
        resolved = os.path.realpath(entry.path)
        if os.path.commonpath([resolved, self.root]) != self.root:
            self._refuse(entry.path, "it resolves outside the collection")
            return None
        try:
            if not stat.S_ISREG(os.stat(resolved).st_mode):
                self._refuse(entry.path, "it is not a regular file")
                return None
        except OSError as e:
            self._refuse(entry.path, str(e))
            return None
        rel = self._rel(entry.path)
        self._resolved[rel] = resolved
        return rel

    def _add_version_file(self, prefix: PatchKey, entry: "os.DirEntry[str]") -> None:
        skip = _not_a_version_file(entry.name)
        if skip:
            log.debug("tool patches: ignoring %s", entry.path)
            self._skip(entry.path, skip)
            return
        version = self._segment(entry, entry.name[: -len(PATCH_SUFFIX)])
        if version is not None and (rel := self._register(entry)):
            self._files[(*prefix, version)] = rel

    def _add_overrides(self, key: PatchKey, directory: "os.DirEntry[str]") -> None:
        for entry in self._files_in(directory.path):
            changeset = _override_changeset(entry.name)
            if changeset is None:
                if entry.name.endswith(PATCH_SUFFIX) or entry.is_dir(follow_symlinks=False):
                    self._refuse(entry.path, _OVERRIDE_NAMES)
                else:
                    self._skip(entry.path, "not a patch file")
                continue
            if rel := self._register(entry):
                self._overrides.setdefault(key, {})[changeset] = rel

    def _walk(self) -> None:
        patches = os.path.join(self.root, PATCHES_DIR)
        if not os.path.isdir(patches):
            return
        for owner in self._dirs(patches):
            if owner.name == LOCAL:
                self._walk_local(owner)
            elif owner.name == LOST_AND_FOUND:
                log.debug("tool patches: %s: skipping %s", self.name, os.path.relpath(owner.path, self.root))
                self._skip(owner.path, "Galaxy doesn't read _lost_and_found")
            elif (owner_name := self._segment(owner)) is not None:
                self._walk_shed_owner(owner_name, owner)

    def _walk_local(self, owner: "os.DirEntry[str]") -> None:
        for tool in self._dirs(owner.path):
            tool_id = self._segment(tool)
            if tool_id is None:
                continue
            reserved = _local_tool_problem(tool_id)
            if reserved:
                self._refuse(tool.path, reserved)
                continue
            self._walk_tool((LOCAL, tool_id), tool)

    def _walk_shed_owner(self, owner_name: str, owner: "os.DirEntry[str]") -> None:
        for repo in self._dirs(owner.path):
            repo_name = self._segment(repo)
            if repo_name is None:
                continue
            for tool in self._dirs(repo.path):
                tool_id = self._segment(tool)
                if tool_id is not None:
                    self._walk_tool((owner_name, repo_name, tool_id), tool)

    def _walk_tool(self, prefix: PatchKey, tool: "os.DirEntry[str]") -> None:
        """Version files of one tool, plus per-changeset override directories for shed keys."""
        for entry in self._files_in(tool.path):
            if not entry.is_dir(follow_symlinks=False):
                self._add_version_file(prefix, entry)
            elif not is_shed_key(prefix):
                self._refuse(entry.path, "per-changeset overrides need a Tool Shed key")
            elif (version := self._segment(entry)) is not None:
                self._add_overrides((*prefix, version), entry)

    # --- lookup ---

    @property
    def has_patches(self) -> bool:
        return bool(self._files or self._overrides)

    def has_key(self, key: PatchKey) -> bool:
        return key in self._files or key in self._overrides

    def keys(self) -> Set[PatchKey]:
        """Every key with a version file or a per-changeset override."""
        return set(self._files) | set(self._overrides)

    def version_file(self, key: PatchKey) -> Optional[str]:
        return self._files.get(key)

    def has_overrides(self, key: PatchKey) -> bool:
        return key in self._overrides

    def override_for(self, key: PatchKey, node: Optional[str]) -> Optional[str]:
        """Override whose changeset is the longest prefix of the full hex node."""
        overrides = self._overrides.get(key)
        if not overrides or not node:
            return None
        matches = [cs for cs in overrides if node.startswith(cs)]
        return overrides[max(matches, key=len)] if matches else None

    def paths(self) -> List[str]:
        return sorted(self._resolved)

    # --- content ---

    def _read(self, rel: str) -> Optional[bytes]:
        try:
            with open(self._resolved[rel], "rb") as f:
                return f.read()
        except OSError as e:
            log.error("tool patches: %s: can't read %s: %s", self.name, rel, e)
            return None

    def file_sha256(self, rel: str) -> Optional[str]:
        with self._lock:
            if rel not in self._sha256:
                data = self._read(rel)
                self._sha256[rel] = hashlib.sha256(data).hexdigest() if data is not None else None
                self._names_script_guard[rel] = data is not None and SCRIPT_GUARD_FIELD in data
            return self._sha256[rel]

    def script_guard(self, rel: str) -> Optional[ScriptGuard]:
        """The file's script_sha256 guard. Only files whose bytes name the field are parsed for it."""
        self.file_sha256(rel)
        with self._lock:
            names_guard = self._names_script_guard.get(rel, False)
        if not names_guard:
            return None
        loaded = self.load(rel)
        return loaded.patch.script_sha256 if loaded else None

    def load(self, rel: str) -> Optional[LoadedPatch]:
        """Parse a patch file once; None (logged) when it is invalid."""
        with self._lock:
            if rel not in self._loaded:
                self._loaded[rel] = self._parse(rel)
            return self._loaded[rel]

    def unloaded(self, rel: str) -> Optional[UnloadedPatch]:
        """What Galaxy still reads from a file that fails to load; None when it loads or can't be read."""
        self.load(rel)
        with self._lock:
            return self._unloaded.get(rel)

    def _parse(self, rel: str) -> Optional[LoadedPatch]:
        data = self._read(rel)
        if data is None:
            return None
        sha256 = hashlib.sha256(data).hexdigest()
        self._names_script_guard.setdefault(rel, SCRIPT_GUARD_FIELD in data)
        if self._sha256.setdefault(rel, sha256) != sha256:
            log.error("tool patches: %s: %s changed after it was hashed, skipped", self.name, rel)
            return None
        validation = validate_patch_bytes(data, override=os.path.basename(rel).startswith("@"))
        if validation.patch is None:
            log.error("tool patches: %s: %s is invalid, skipped: %s", self.name, rel, validation.error)
            self._unloaded[rel] = UnloadedPatch.read(validation.data, sha256)
            return None
        self._warn_ignored(rel, [*validation.ignored, *validation.dropped])
        return LoadedPatch(patch=validation.patch, path=rel, sha256=sha256)

    def code(self, code: str) -> Optional[CodeEntry]:
        return self._codes.get(code) if self._codes else None

    @property
    def digest(self) -> str:
        """sha256 over every patch file (path, NUL, resolved content sha256) and ``codes.yml``: see
        ``collection_files_digest``."""
        if self._digest is None:
            self._digest = collection_files_digest(
                [(rel, self.file_sha256(rel)) for rel in self.paths()], self.codes_sha256
            )
        return self._digest
