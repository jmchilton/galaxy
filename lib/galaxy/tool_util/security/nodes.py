"""The objects Galaxy puts into a template's namespace, as the analysis sees them.

The semantics mirror the wrappers in ``galaxy.tools.wrappers``: the same parameter gives a
sanitized string when written as ``$param`` and the raw submitted value through ``$param.value``
or a string method; a dataset gives its path, its name, its metadata.
"""

from __future__ import annotations

import ast
from dataclasses import (
    dataclass,
    field,
    replace,
)
from typing import Iterator

from .charsets import (
    Chars,
    default_chars,
    DEFAULT_SANITIZED,
    PROBE,
)
from .report import (
    DATASET_ATTRIBUTE,
    DATASET_CONTENT,
    ELEMENT_IDENTIFIER,
    GROUP_TAGS,
    METADATA,
    OPAQUE,
    RAW_DATASET_ATTRIBUTE,
    RAW_METADATA,
    source_refs,
    SourceRef,
    SPECIAL,
    USER_PREFERENCE,
)
from .values import (
    AV,
    CLEAN,
    contents,
    join,
    MUTATORS,
    Node,
    returns_receiver,
    source,
    stringify,
    tainted,
)

_STR_ATTRIBUTES = frozenset(dir(str))


@dataclass(eq=False)
class Value(Node):
    """A parameter whose value is text: text, select, column, tag, number, boolean..."""

    path: str
    type: str
    as_text: AV = CLEAN
    as_raw: AV = CLEAN
    as_element: AV | None = None
    text_like: bool = False  # unknown attributes are string methods of the raw value
    # A select that takes only these values, each rendered as it is: options fixed in the tool, no sanitizer.
    options: tuple[str, ...] | None = None
    # A boolean, or a select whose options the tool lists: the probe characters of every text it can render.
    listed: Chars | None = None
    # False for a string Galaxy writes without a parameter wrapper, through SafeStringWrapper: its string
    # methods give the sanitized text, `.unsanitized` the value as submitted (as_raw), and nothing else exists.
    wrapped: bool = True
    # A text value written through the default sanitizer, or none: when its text is a string with no `X` and
    # no `__`, which the default sanitizer writes for the characters it replaces, `.value` is that string too.
    raw_as_plain_text: bool = False

    def text(self) -> AV:
        return self.as_text

    def raw(self) -> AV:
        return self.as_raw if self.wrapped else self.as_text

    def attr(self, name: str) -> AV | None:
        if not self.wrapped:
            if name == "unsanitized":
                return self.as_raw
            # Elsewhere the template fails.
            return AV(bound=(self.as_text, name)) if name in _STR_ATTRIBUTES else CLEAN
        if name == "value":
            return self.as_raw
        if name == "fields":
            return AV(nodes=(Opaque(f"{self.path}.fields", self.as_raw),))
        if name == "value_label":
            return self.as_raw
        if self.text_like:
            return AV(bound=(self.as_raw, name))
        # Any other attribute of a select wrapper is an attribute of the parameter definition.
        return CLEAN

    def element(self) -> AV | None:
        return self.as_element if self.as_element is not None else self.as_text

    def sources(self, names: frozenset[str]) -> Iterator[SourceRef]:
        for value in (self.as_text, self.as_raw, self.as_element or CLEAN):
            yield from source_refs(value.sources)


@dataclass(eq=False)
class Opaque(Node):
    """An object whose every attribute, item and call result is the same kind of value."""

    path: str
    value: AV = CLEAN

    def text(self) -> AV:
        # The object is not the value it holds: its text is not the string the job check reads.
        return replace(self.value, verbatim=False)

    def attr(self, name: str) -> AV | None:
        return AV(chars=self.value.chars, sources=self.value.sources, nodes=(self,))

    def element(self) -> AV | None:
        return AV(chars=self.value.chars, sources=self.value.sources, nodes=(self,))

    def _beyond(self, name: str) -> AV:
        """An attribute that reaches other objects: opaque, whatever this node knows of its own."""
        return AV(
            chars=self.value.chars, sources=self.value.sources, nodes=(Opaque(f"{self.path}.{name}", self.value),)
        )


# Attributes of a dataset wrapper that Galaxy computes itself.
_DATA_CLEAN = frozenset(
    (
        "ext extension file_ext id hid is_collection is_of_type is_deferred has_single_item extra_files_path"
        " files_path file_name path safe_element_identifier uuid state datatype all_metadata_files size"
        " get_size has_data serialize is_input_supplied"
    ).split()
)
# Members of a dataset that hold or reach text a user, the dataset's content or another job set: its strings,
# the methods that return them and the objects it links to. Galaxy sets the others (its type, ids, paths,
# sizes and state), and on any name a dataset does not have the template fails.
DATA_TEXT = frozenset(
    (
        "name info dbkey created_from_basename designation blurb peek display_name display_info display_peek"
        " get_display_name get_dbkey get_created_from_basename deferred_source_uri validated_state_message"
        " as_display_type to_dict tags auto_propagated_tags make_tag_string_list annotations get_item_annotation_obj"
        " get_item_annotation_str ratings history user creating_job creating_job_associations dependent_jobs copy"
        " tool_version to_library_dataset_dataset_association to_dataset_instances"
        " copied_from_history_dataset_association copied_from_library_dataset_dataset_association"
        " copied_to_history_dataset_associations copied_to_library_dataset_dataset_associations"
        " source_library_dataset source_dataset_chain hidden_beneath_collection_instance extended_metadata sources"
        " hashes get_datasources get_access_roles get_metadata get_metadata_dataset get_converted_dataset"
        " get_converted_dataset_deps get_converted_files_by_type implicitly_converted_datasets"
        " implicitly_converted_parent_datasets find_conversion_destination get_display_applications"
        " tool_evaluator compute_environment"
    ).split()
)
# Names of the wrapper's own that Galaxy sets: whether it is an input or an output, and its path.
_DATA_PRIVATE_CLEAN = frozenset(("_DatasetFilenameWrapper__io_type", "_path_or_uri"))
_METADATA_CLEAN = frozenset(
    "columns data_lines comment_lines sequences column_types delimiter blocks bases number_of_models".split()
)
# Metadata elements that are files Galaxy writes, besides the indexes (`*_index`).
_FILE_METADATA = frozenset(("offsets", "hyper_params", "species_chromosomes"))


def galaxy_metadata(name: str) -> bool:
    """Whether a metadata element of this name is a number, a column or a file Galaxy sets."""
    return name in _METADATA_CLEAN or name in _FILE_METADATA or name.endswith(("_index", "Col"))


# Dataset attributes a template reads by name, which hold text a user chose.
_NAMED_ATTRIBUTES = ("info", "created_from_basename", "dbkey")


def dataset_sources(path: str, names: frozenset[str]) -> Iterator[SourceRef]:
    """What a template can read of the datasets of an input: identifiers and names always, other
    attributes, group tags and metadata when it names them (``key=None``: any metadata element)."""
    yield SourceRef(ELEMENT_IDENTIFIER, path)
    yield SourceRef(DATASET_ATTRIBUTE, path, "name")
    for attribute in _NAMED_ATTRIBUTES:
        if attribute in names:
            yield SourceRef(DATASET_ATTRIBUTE, path, attribute)
    if names & {"groups", "group", "group_tags"}:
        yield SourceRef(GROUP_TAGS, path)
    if "metadata" in names:
        yield SourceRef(METADATA, path)


@dataclass(eq=False)
class Data(Node):
    path: str
    multiple: bool = False
    sanitize: bool = True
    output: bool = False

    def _safe_string(self, what: str, accessor: str = DATASET_ATTRIBUTE, key: str | None = None) -> AV:
        # Attributes of the dataset go through SafeStringWrapper: Galaxy's default sanitizer.
        return tainted(
            default_chars(self.sanitize),
            source(f"{what} of dataset '{self.path}'", accessor, self.path, key),
        )

    def attr(self, name: str) -> AV | None:
        if self.output:
            return CLEAN
        if name in ("element_identifier", "name_and_ext", "_element_identifier"):
            return tainted(
                PROBE,
                source(f"element identifier of dataset '{self.path}' (not sanitized)", ELEMENT_IDENTIFIER, self.path),
                # name_and_ext adds the extension to the identifier the job check reads, which outside a
                # collection is the name where _element_identifier is None.
                verbatim=name == "element_identifier",
            )
        if name == "groups":
            return AV(
                elem=tainted(
                    PROBE, source(f"group tags of dataset '{self.path}' (not sanitized)", GROUP_TAGS, self.path)
                )
            )
        if name == "get_staging_path":
            staged = source(f"element identifier of dataset '{self.path}'", ELEMENT_IDENTIFIER, self.path)
            return AV(bound=(tainted(PROBE - {"/"}, staged), returns_receiver))
        if name == "metadata":
            return AV(nodes=(Metadata(self.path, self),))
        if name == "unsanitized":
            raw_model = source(f"raw model of dataset '{self.path}'", OPAQUE, self.path)
            return AV(nodes=(RawDataset(f"{self.path}.unsanitized", tainted(PROBE, raw_model), self.path),))
        if name == "dataset":
            return AV(nodes=(DatasetObject(self.path, self),))
        if name == "single_item":
            return AV(nodes=(self,))
        if name == "serialize":
            identifier = source(f"element identifier of dataset '{self.path}'", ELEMENT_IDENTIFIER, self.path)
            serialized = AV(nodes=(StagedDataset(f"{self.path}.serialize()", tainted(PROBE, identifier)),))
            # A list of them for a multiple data input.
            return AV(bound=(AV(elem=serialized) if self.multiple else serialized, returns_receiver))
        if name == "get_datasets_for_group":
            return AV(bound=(AV(elem=AV(nodes=(self,))), returns_receiver))
        if name == "pop":
            return AV(bound=(AV(nodes=(self,)), returns_receiver))
        if name in DATA_TEXT or (name.startswith("__") and name.endswith("__")):
            return self._safe_string("name" if name == "name" else f"attribute '{name}'", key=name)
        if name.startswith("_") and name not in _DATA_PRIVATE_CLEAN:
            # The wrapper's own state, which reaches the datasets as they are.
            private = source(f"'{name}' of dataset '{self.path}' (not sanitized)", OPAQUE, self.path)
            return AV(nodes=(Opaque(f"{self.path}.{name}", tainted(PROBE, private)),))
        return CLEAN

    def element(self) -> AV | None:
        return AV(nodes=(self,))

    def sources(self, names: frozenset[str]) -> Iterator[SourceRef]:
        return iter(()) if self.output else dataset_sources(self.path, names)


@dataclass(eq=False)
class StagedDataset(Opaque):
    """``serialize()`` of a dataset: a dict of its element identifier, its staging path (the identifier without
    slashes), its extension, its path and those of its metadata files, which are staged under the identifier."""

    def attr(self, name: str) -> AV | None:
        if name in ("ext", "source_path"):
            return CLEAN
        if name == "staging_path":
            return AV(chars=self.value.chars - {"/"}, sources=self.value.sources)
        return super().attr(name)


# Attributes of a dataset model that Galaxy sets itself: its type, its id, its paths and state.
_RAW_DATASET_CLEAN = frozenset(
    "ext extension id hid extra_files_path get_file_name file_name get_size has_data state".split()
)


# String attributes of a dataset model that users set: the job check reads them from the model too.
_RAW_DATASET_STRINGS = frozenset(("name", "info", "created_from_basename", "dbkey"))


@dataclass(eq=False)
class RawDataset(Opaque):
    """``$input.unsanitized``: the dataset model itself, whose strings are not sanitized.

    Its own strings and metadata are values of the job; anything else it reaches (its history, its
    tags, the job that made it) stays opaque."""

    data_path: str = ""

    def attr(self, name: str) -> AV | None:
        if name in _RAW_DATASET_CLEAN:
            return CLEAN
        if name == "metadata":
            return AV(nodes=(RawMetadata(f"{self.path}.metadata", self.value, self.data_path),))
        if name in _RAW_DATASET_STRINGS:
            return tainted(
                PROBE,
                source(
                    f"raw {name} of dataset '{self.data_path}' (not sanitized)",
                    RAW_DATASET_ATTRIBUTE,
                    self.data_path,
                    name,
                ),
                verbatim=True,
            )
        return self._beyond(name)


@dataclass(eq=False)
class RawMetadata(Opaque):
    """The metadata of a dataset model: Galaxy computes some of it from the file."""

    data_path: str = ""

    def attr(self, name: str) -> AV | None:
        if galaxy_metadata(name):
            return CLEAN
        if name.isidentifier() and not name.startswith("_") and name not in ("spec", "items", "get", "parent"):
            return tainted(
                PROBE,
                source(
                    f"raw metadata '{name}' of dataset '{self.data_path}' (not sanitized)",
                    RAW_METADATA,
                    self.data_path,
                    name,
                ),
            )
        return self._beyond(name)


@dataclass(eq=False)
class DatasetObject(Node):
    """``$input.dataset``: the dataset behind SafeStringWrapper, strings are sanitized, paths are Galaxy's."""

    path: str
    data: Data

    def attr(self, name: str) -> AV | None:
        if name in _DATA_CLEAN or name in ("get_file_name", "dataset", "metadata"):
            return CLEAN if name != "dataset" else AV(nodes=(self,))
        return self.data._safe_string(f"attribute '{name}'", key=name)


@dataclass(eq=False)
class Metadata(Node):
    path: str
    data: Data

    def attr(self, name: str) -> AV | None:
        if galaxy_metadata(name) or name in ("get", "items", "element_is_set"):
            return CLEAN
        return self.data._safe_string(f"metadata '{name}'", METADATA, name)


@dataclass(eq=False)
class Collection(Node):
    path: str
    nested: bool | None = None  # None: the collection type is not declared
    sanitize: bool = True
    output: bool = False

    def _identifier(self) -> AV:
        # `$c.name` of the collection input is its name, of a nested collection its element identifier.
        return tainted(
            PROBE,
            source(f"element identifier of collection '{self.path}' (not sanitized)", ELEMENT_IDENTIFIER, self.path),
        )

    def element(self) -> AV | None:
        if self.output:
            return CLEAN
        nodes: list[Node] = []
        if self.nested is not True:
            nodes.append(Data(self.path, sanitize=self.sanitize))
        if self.nested is not False:
            nodes.append(Collection(self.path, nested=None, sanitize=self.sanitize))
        return AV(nodes=tuple(nodes))

    def attr(self, name: str) -> AV | None:
        if self.output:
            return CLEAN
        if name in ("name", "element_identifier"):
            return self._identifier()
        if name == "keys":
            return AV(bound=(AV(elem=self._identifier()), returns_receiver))
        if name == "items":
            pair = AV(items=(self._identifier(), self.element() or CLEAN))
            return AV(bound=(AV(elem=pair), returns_receiver))
        if name == "values":
            return AV(bound=(AV(elem=self.element()), returns_receiver))
        if name == "get_datasets_for_group":
            # The datasets of the collection, at any depth, whose tags name the group.
            return AV(bound=(AV(elem=AV(nodes=(Data(self.path, sanitize=self.sanitize),))), returns_receiver))
        if name in ("element_identifiers_extensions_paths_and_metadata_files", "sample_sheet_row"):
            return AV(nodes=(Opaque(f"{self.path}.{name}", self._identifier()),))
        if name == "get_all_staging_paths":
            staged = tainted(
                PROBE - {"/"}, source(f"element identifier of collection '{self.path}'", ELEMENT_IDENTIFIER, self.path)
            )
            return AV(bound=(AV(elem=staged), returns_receiver))
        if (
            name
            in (
                "safe_element_identifier is_collection all_paths all_metadata_files has_single_item"
                " is_input_supplied collection serialize paths_as_file"
            ).split()
        ):
            return CLEAN
        # Anything else is an element looked up by its identifier ($pair.forward).
        return self.element()

    def sources(self, names: frozenset[str]) -> Iterator[SourceRef]:
        return iter(()) if self.output else dataset_sources(self.path, names)


@dataclass(eq=False)
class Special(Node):
    """A value Galaxy adds to the namespace itself."""

    path: str
    value: AV = CLEAN
    opaque: AV | None = None

    def text(self) -> AV:
        return self.value

    def attr(self, name: str) -> AV | None:
        if self.opaque is not None:
            return AV(nodes=(Opaque(f"{self.path}.{name}", self.opaque),))
        return CLEAN


def dataset_content(datasets: tuple[Data, ...]) -> AV:
    """What ``open()`` of an input dataset gives a template: its content, which the job check can read too."""
    contents = []
    for data in datasets:
        content = tainted(
            PROBE, source(f"content of dataset '{data.path}' (not sanitized)", DATASET_CONTENT, data.path)
        )
        contents.append(AV(nodes=(Opaque(f"{data.path} content", content),)))
    return join(*contents)


_USER_OBJECT = tainted(PROBE, source("attribute of the $__user__ object (not sanitized)", OPAQUE))
# Unless the tool turns the sanitizer off, Galaxy wraps the user object in the default sanitizer.
_SANITIZED_USER_OBJECT = tainted(DEFAULT_SANITIZED, source("attribute of the $__user__ object", OPAQUE))
# Any preference, sanitized: the job check reads each one the user has.
_SANITIZED_PREFERENCES = tainted(DEFAULT_SANITIZED, source("a user preference", USER_PREFERENCE))


# The attributes of the user object that Galaxy also puts into the namespace as account values.
USER_ACCOUNT_ATTRIBUTES = {"email": "__user_email__", "username": "__user_name__"}


@dataclass(eq=False)
class SanitizedObject(Opaque):
    """What the user object reaches when Galaxy wraps it in the default sanitizer: its strings are sanitized, as is
    what its methods give, and `.unsanitized` of anything it reaches is that object as it is stored.

    No value of it is traced to one the job check can read. Once the template adds to it in place, it holds
    what the template added, as it is.
    """

    def attr(self, name: str) -> AV | None:
        if name == "unsanitized":
            return AV(nodes=(Opaque(f"{self.path}.unsanitized", _USER_OBJECT),))
        if name in MUTATORS:
            self.value = _USER_OBJECT
        return self._reach(f"{self.path}.{name}")

    def element(self) -> AV | None:
        return self._reach(self.path)

    def called(self) -> AV | None:
        return self._reach(f"{self.path}()")

    def _reach(self, path: str) -> AV:
        if self.value is _USER_OBJECT:
            return AV(nodes=(Opaque(path, _USER_OBJECT),))
        return sanitized_user_object(path)


def sanitized_user_object(path: str) -> AV:
    return AV(nodes=(SanitizedObject(path, _SANITIZED_USER_OBJECT),))


def _sanitized_user_string(path: str, text: AV) -> AV:
    """A string read from the user object through the default sanitizer: ``text``, and `.unsanitized` the string
    as it is stored."""
    return AV(nodes=(Value(path, "user", as_text=text, as_raw=_USER_OBJECT, wrapped=False),))


def namespace_string(path: str, key: str, sanitize: bool, description: str = "") -> Value:
    """A string Galaxy puts into the namespace before it sanitizes it (``$__user_email__``), which the job check
    reads as the special ``key``.

    Unless the tool turns the sanitizer off, Galaxy wraps it in the default sanitizer: its string methods give the
    sanitized text, and `.unsanitized` the value as it is stored, which no check reads.
    """
    text = tainted(default_chars(sanitize), source(description or f"${key}", SPECIAL, key=key))
    raw = tainted(PROBE, source(f"${key} as it is stored (not sanitized)", OPAQUE)) if sanitize else text
    return Value(path, "user", as_text=text, as_raw=raw, wrapped=False)


@dataclass(eq=False)
class SanitizedOpaque(Opaque):
    """An object Galaxy wraps in the default sanitizer: what it reaches is ``value``, and `.unsanitized` of it the
    object as it is stored, which no check reads."""

    def attr(self, name: str) -> AV | None:
        if name == "unsanitized":
            raw = tainted(PROBE, source(f"{self.path} as it is stored (not sanitized)", OPAQUE))
            return AV(nodes=(Opaque(f"{self.path}.unsanitized", raw),))
        return super().attr(name)


@dataclass(eq=False)
class User(Node):
    """``$__user__``: the user's model object. Its preferences are the user's to set.

    Unless the tool turns the sanitizer off (``sanitize``), Galaxy wraps it in the default sanitizer.
    """

    path: str = "__user__"
    sanitize: bool = True

    def text(self) -> AV:
        return CLEAN

    def attr(self, name: str) -> AV | None:
        if name == "extra_preferences":
            path = f"{self.path}.extra_preferences"
            if self.sanitize:
                return AV(nodes=(UserPreferences(path),))
            return AV(nodes=(UserPreferences(path, _USER_OBJECT, sanitize=False),))
        if name in USER_ACCOUNT_ATTRIBUTES:
            return AV(nodes=(namespace_string(f"{self.path}.{name}", USER_ACCOUNT_ATTRIBUTES[name], self.sanitize),))
        if self.sanitize and name != "unsanitized":
            return sanitized_user_object(f"{self.path}.{name}")
        return AV(nodes=(Opaque(f"{self.path}.{name}", _USER_OBJECT),))


_DICT_ATTRIBUTES = frozenset(dir(dict))


@dataclass(eq=False)
class UserPreferences(Opaque):
    """``$__user__.extra_preferences``: ``.get(name)``, ``[name]`` and ``.name`` are one preference.

    Unless the tool turns the sanitizer off (``sanitize``), each preference and each name of one is sanitized.
    """

    value: AV = field(default_factory=lambda: _SANITIZED_PREFERENCES)
    sanitize: bool = True
    # The template added to the preferences in place: what it reads from them is not only what the user set.
    changed: bool = False

    def attr(self, name: str) -> AV | None:
        if name in MUTATORS:
            self.changed = True
        if self.changed:
            return AV(nodes=(Opaque(f"{self.path}.{name}", _USER_OBJECT),))
        if name == "get":
            return AV(bound=(AV(nodes=(self,)), self._get))
        if self.sanitize and name in ("items", "values", "keys"):
            return AV(bound=(AV(nodes=(self,)), self._items if name == "items" else self._values))
        if name not in _DICT_ATTRIBUTES:
            # A subscript, or a Cheetah name that is not a dict method, reads the preference of that name.
            return self.preference(name)
        if name == "copy":
            # A copy holds the same preferences.
            copy = UserPreferences(f"{self.path}.copy()", self.value, sanitize=self.sanitize, changed=self.changed)
            return AV(bound=(AV(nodes=(copy,)), returns_receiver))
        if self.sanitize:
            return sanitized_user_object(f"{self.path}.{name}")
        return super().attr(name)

    def element(self) -> AV | None:
        # A name of a preference, or a preference by a name the template computes.
        return self._any() if self.sanitize and not self.changed else super().element()

    def preference(self, name: str) -> AV:
        if self.changed:
            return AV(nodes=(Opaque(f"{self.path}.{name}", _USER_OBJECT),))
        if not self.sanitize:
            return tainted(PROBE, source(f"user preference '{name}' (not sanitized)", USER_PREFERENCE, key=name))
        text = tainted(DEFAULT_SANITIZED, source(f"user preference '{name}'", USER_PREFERENCE, key=name))
        return _sanitized_user_string(f"{self.path}.{name}", text)

    def _any(self) -> AV:
        if self.changed:
            return AV(nodes=(Opaque(f"{self.path}[]", _USER_OBJECT),))
        return _sanitized_user_string(f"{self.path}[]", self.value)

    def _get(self, receiver: AV, args: list[AV], keywords: list[AV], nodes: list[ast.expr]) -> AV:
        """`$__user__.extra_preferences.get('name', default)`: that preference, or the default."""
        name = nodes[0].value if nodes and isinstance(nodes[0], ast.Constant) else None
        if isinstance(name, str):
            found = self.preference(name)
        else:
            found = self._any() if self.sanitize or self.changed else stringify(receiver)
        return join(found, *(contents(a) for a in args[1:] + keywords))

    def _values(self, receiver: AV, args: list[AV], keywords: list[AV], nodes: list[ast.expr]) -> AV:
        return AV(elem=self._any())

    def _items(self, receiver: AV, args: list[AV], keywords: list[AV], nodes: list[ast.expr]) -> AV:
        return AV(elem=AV(items=(self._any(), self._any())))


def file_content() -> AV:
    """What ``open(path)`` gives a template: the content of a file, which is a dataset unless shown otherwise."""
    content = tainted(PROBE, source("content of a file the template reads with open() (not sanitized)", OPAQUE))
    return AV(nodes=(Opaque("open()", content),))
