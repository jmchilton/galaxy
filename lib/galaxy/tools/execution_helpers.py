"""Helpers meant to assist tool execution.

Lower-level things that prevent interwoven dependencies between tool code,
tool execution code, and tool action code.
"""

import logging
from collections.abc import (
    Iterable,
    Iterator,
    Mapping,
    Set as AbstractSet,
)
from enum import Enum
from typing import (
    Any,
    NoReturn,
    TYPE_CHECKING,
)

from more_itertools import consecutive_groups

from galaxy.datatypes.data import Data
from galaxy.managers.context import ProvidesUserContext
from galaxy.model import (
    DatasetInstance,
    History,
)
from galaxy.tool_util.parser.output_actions import (
    FormatToolOutputAction,
    ToolOutputActionConditional,
    ToolOutputActionGroup,
)
from galaxy.tool_util.parser.output_objects import ToolOutput
from galaxy.tools.parameters.grouping import (
    Conditional,
    Repeat,
    Section,
    UploadDataset,
)

if TYPE_CHECKING:
    from galaxy.tool_util.parser.output_objects import ToolOutputBase
    from galaxy.tools import Tool
    from galaxy.tools.parameters import ToolInputsT

log = logging.getLogger(__name__)

# Datatypes of datasets whose upload has not determined their datatype yet.
UNRESOLVED_EXTENSIONS = ("auto", "_sniff_")


class ToolExecutionCache:
    """An object meant to cache calculation caused by repeatedly evaluting
    the same tool by the same user with slightly different parameters.
    """

    def __init__(self, trans: ProvidesUserContext):
        self.trans = trans
        self.current_user_roles = trans.get_current_user_roles()
        self.chrom_info: dict[str, Any] = {}
        self.cached_collection_elements: dict[Any, Any] = {}

    def get_chrom_info(self, tool_id, input_dbkey):
        genome_builds = self.trans.app.genome_builds
        custom_build_hack_get_len_from_fasta_conversion = tool_id != "CONVERTER_fasta_to_len"
        if custom_build_hack_get_len_from_fasta_conversion and input_dbkey in self.chrom_info:
            return self.chrom_info[input_dbkey]

        chrom_info_pair = genome_builds.get_chrom_info(
            input_dbkey,
            trans=self.trans,
            custom_build_hack_get_len_from_fasta_conversion=custom_build_hack_get_len_from_fasta_conversion,
        )
        if custom_build_hack_get_len_from_fasta_conversion:
            self.chrom_info[input_dbkey] = chrom_info_pair

        return chrom_info_pair


def implicitly_converted_dataset(
    trans: ProvidesUserContext,
    data: DatasetInstance,
    formats: Iterable[str | Data],
    target_context: dict[str, Any],
    history: History | None,
    use_cached_job: bool = False,
) -> DatasetInstance:
    """Return the dataset a job uses for input ``data``.

    That is ``data`` itself if it matches one of ``formats``, else its implicit
    conversion. The conversion is started if it does not exist yet.
    """
    direct_match, target_ext, converted_dataset = data.find_conversion_destination(formats)
    if not direct_match and target_ext:
        element_identifier = getattr(data, "element_identifier", None)
        if converted_dataset:
            data = converted_dataset
        else:
            data = data.get_converted_dataset(
                trans,
                target_ext,
                target_context=target_context,
                history=history,
                use_cached_job=use_cached_job,
            )
        if element_identifier is not None:
            # Set on the instance, not an attribute of the model class.
            data.element_identifier = element_identifier  # type: ignore[attr-defined]
    return data


class OutputFilterDecision(Enum):
    """What the filters of a tool output decide about creating it."""

    KEEP = "keep"
    DROP = "drop"
    # The filters read an input whose value is known only when a job runs, so each job decides.
    RUNTIME = "runtime"


class _UnknownValueRead(Exception):
    """An output filter read an input whose value is not known yet."""


class _UnknownValue:
    """The value of an input that is not known yet; any use of it raises ``_UnknownValueRead``."""

    def _unknown(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise _UnknownValueRead()

    __bool__ = __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = _unknown
    __contains__ = __getitem__ = __iter__ = __len__ = __str__ = __repr__ = __format__ = __call__ = _unknown
    __hash__ = None  # type: ignore[assignment]

    def __getattr__(self, name: str) -> NoReturn:
        raise _UnknownValueRead()


UNKNOWN_VALUE = _UnknownValue()


class _DeclaredExtensionDataset(_UnknownValue):
    """A dataset of which only the datatype is known, from the format its upstream output declares.

    Reading ``ext`` or ``extension`` gives the datatype, as on a dataset. The dataset exists: its
    upstream output is never null. Any other use raises ``_UnknownValueRead``.
    """

    def __init__(self, ext: str):
        self.ext = self.extension = ext

    def __bool__(self) -> bool:  # type: ignore[override]
        # The dataset exists, as ``is not None`` finds too.
        return True


class _PartiallyKnownValues(dict[str, Any]):
    """Tool state an output filter reads, in which reading an unknown input raises ``_UnknownValueRead``.

    Reading the input raises, not using its value, so that ``flag is True`` depends on ``flag`` like
    ``flag`` does. ``eval`` reads the names of an expression with ``__getitem__`` from a ``dict``
    subclass.
    """

    def __getitem__(self, key: str) -> Any:
        value = super().__getitem__(key)
        if value is UNKNOWN_VALUE:
            raise _UnknownValueRead()
        return value

    def get(self, key: str, default: Any = None) -> Any:
        return self[key] if key in self else default

    def __iter__(self) -> Iterator[str]:
        # Overriding iteration keeps ``dict(state)`` from copying the entries without ``__getitem__``.
        return super().__iter__()

    def _known(self) -> dict[str, Any]:
        """A plain copy, if no value is unknown."""
        known = {key: super(_PartiallyKnownValues, self).__getitem__(key) for key in self.keys()}
        if any(value is UNKNOWN_VALUE for value in known.values()):
            raise _UnknownValueRead()
        return known

    def values(self) -> Any:
        return self._known().values()

    def items(self) -> Any:
        return self._known().items()

    def copy(self) -> "_PartiallyKnownValues":
        return _PartiallyKnownValues(super().items())


class _UnknownValues(dict[str, Any]):
    """A conditional whose selected case is not known yet: any use of it raises.

    The state holds the inputs of a case, which may not be the one selected at runtime.
    """

    def _unknown(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise _UnknownValueRead()

    __getitem__ = __contains__ = __iter__ = __len__ = __bool__ = __eq__ = __ne__ = _unknown
    __repr__ = __str__ = __format__ = _unknown
    get = keys = values = items = copy = _unknown


def _partially_known_state(
    inputs: "ToolInputsT",
    values: dict[str, Any],
    unknown_inputs: AbstractSet[str],
    declared_extensions: Mapping[str, str],
    prefix: str = "",
) -> _PartiallyKnownValues:
    """Copy ``values``, the state of ``inputs``, marking the inputs named in ``unknown_inputs`` unknown.

    An unknown dataset input in ``declared_extensions`` has a known datatype only. Both hold
    prefixed names, as ``visit_input_values`` builds them.
    """
    state = _PartiallyKnownValues(values)
    for input in inputs.values():
        value = values.get(input.name)
        if isinstance(input, (Repeat, UploadDataset)):
            if isinstance(value, list):
                state[input.name] = [
                    (
                        _partially_known_state(
                            input.inputs, item, unknown_inputs, declared_extensions, f"{prefix}{input.name}_{index}|"
                        )
                        if isinstance(item, dict)
                        else item
                    )
                    for index, item in enumerate(value)
                ]
        elif isinstance(input, Conditional):
            if not isinstance(value, dict):
                continue
            conditional_prefix = f"{prefix}{input.name}|"
            test_param = input.test_param
            assert test_param is not None
            if f"{conditional_prefix}{test_param.name}" in unknown_inputs:
                state[input.name] = _UnknownValues(value)
                continue
            current_case = value.get("__current_case__")
            if not isinstance(current_case, int):
                try:
                    current_case = input.get_current_case(value.get(test_param.name))
                except (KeyError, ValueError):
                    current_case = -1
            case_inputs: ToolInputsT = {}
            if 0 <= current_case < len(input.cases):
                case_inputs = input.cases[current_case].inputs or {}
            state[input.name] = _partially_known_state(
                case_inputs, value, unknown_inputs, declared_extensions, conditional_prefix
            )
        elif isinstance(input, Section):
            if isinstance(value, dict):
                state[input.name] = _partially_known_state(
                    input.inputs, value, unknown_inputs, declared_extensions, f"{prefix}{input.name}|"
                )
        elif (prefixed_name := f"{prefix}{input.name}") in unknown_inputs:
            ext = declared_extensions.get(prefixed_name)
            state[input.name] = UNKNOWN_VALUE if ext is None else _DeclaredExtensionDataset(ext)
    return state


def tool_has_output_filters(tool: "Tool") -> bool:
    """Whether any output of ``tool`` has filters, which can drop it."""
    return any(output.filters for output in tool.outputs.values())


def _filter_namespace(
    tool: "Tool",
    incoming: dict[str, Any],
    unknown_inputs: AbstractSet[str],
    declared_extensions: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The tool state output filters are evaluated on, in which reading an input of ``unknown_inputs`` raises.

    Of the unknown dataset inputs in ``declared_extensions``, a filter can read the datatype given there.
    """
    if not unknown_inputs:
        return incoming
    return _partially_known_state(tool.inputs, incoming, unknown_inputs, declared_extensions or {})


def _decide(tool: "Tool", output: "ToolOutputBase", namespace: dict[str, Any]) -> OutputFilterDecision:
    depends_on_runtime = False
    for filter in output.filters:
        try:
            if not eval((filter.text or "").strip(), globals(), namespace):
                return OutputFilterDecision.DROP
        except _UnknownValueRead:
            depends_on_runtime = True
        except Exception as e:
            log.debug(f"Tool {tool.id} output {output.name}: dataset output filter ({filter.text}) failed: {e}")
    return OutputFilterDecision.RUNTIME if depends_on_runtime else OutputFilterDecision.KEEP


def decide_output(
    tool: "Tool",
    output: "ToolOutputBase",
    incoming: dict[str, Any],
    unknown_inputs: AbstractSet[str] = frozenset(),
    declared_extensions: Mapping[str, str] | None = None,
) -> OutputFilterDecision:
    """Decide whether the filters of ``output`` create it for tool state ``incoming``.

    Each filter is evaluated on ``incoming``. ``unknown_inputs`` names the inputs, by prefixed
    name, whose values are known only when a job runs: a filter that reads one of them depends
    on runtime, unless an earlier filter drops the output. A filter that fails keeps the output.

    ``declared_extensions`` gives the datatype of some unknown dataset inputs, by prefixed name:
    a filter can read their ``ext`` (or ``extension``), but nothing else.
    """
    if not output.filters:
        return OutputFilterDecision.KEEP
    return _decide(tool, output, _filter_namespace(tool, incoming, unknown_inputs, declared_extensions))


def decide_outputs(
    tool: "Tool",
    incoming: dict[str, Any],
    unknown_inputs: AbstractSet[str] = frozenset(),
    declared_extensions: Mapping[str, str] | None = None,
) -> dict[str, OutputFilterDecision]:
    """Decide, as ``decide_output`` does, for each output of ``tool``, by output name, in tool order.

    The state the filters read is built once, and only if an output has filters.
    """
    namespace: dict[str, Any] | None = None
    decisions: dict[str, OutputFilterDecision] = {}
    for name, output in tool.outputs.items():
        if not output.filters:
            decisions[name] = OutputFilterDecision.KEEP
            continue
        if namespace is None:
            namespace = _filter_namespace(tool, incoming, unknown_inputs, declared_extensions)
        decisions[name] = _decide(tool, output, namespace)
    return decisions


# Declared formats a job doesn't create its dataset with: they follow an input, or the datatype is
# set when the job finishes.
_UNFIXED_FORMATS = ("input", "data", *UNRESOLVED_EXTENSIONS)


def _actions_may_change_format(group: ToolOutputActionGroup) -> bool:
    for action in group.actions:
        if isinstance(action, FormatToolOutputAction):
            return True
        if isinstance(action, ToolOutputActionConditional) and any(
            _actions_may_change_format(case) for case in action.cases
        ):
            return True
    return False


def fixed_output_format(output: "ToolOutputBase") -> str | None:
    """Return the datatype of every dataset that tool output ``output`` creates, or None if it varies.

    The datatype varies if the output takes it from an input (``format_source``), if
    ``change_format`` or a format ``<action>`` may change it, if a dataset discovered after the job
    becomes the output (``assign_primary_output``), or if it is set when the job finishes. Output
    collections have no single datatype.
    """
    if (
        type(output) is not ToolOutput
        or output.format_source is not None
        or output.change_format
        or any(description.assign_primary_output for description in output.dataset_collector_descriptions)
        or (output.actions is not None and _actions_may_change_format(output.actions))
        or not output.format
        or output.format in _UNFIXED_FORMATS
    ):
        return None
    return str(output.format)


def filter_output(tool: "Tool", output: "ToolOutputBase", incoming: dict[str, Any]) -> bool:
    """Whether the filters of ``output`` drop it for tool state ``incoming``, in which every value is known."""
    return decide_output(tool, output, incoming) is OutputFilterDecision.DROP


def on_text_for_names(names: list[str] | None, prefix: str | None = None) -> str:
    if names is None or len(names) == 0:
        return ""

    # Build name for output datasets based on tool name and input names
    on_text = ""
    if len(names) == 1:
        on_text = f"{names[0]}"
    elif len(names) == 2:
        on_text = f"{names[0]} and {names[1]}"
    elif len(names) == 3:
        on_text = f"{names[0]}, {names[1]}, and {names[2]}"
    else:
        on_text = f"{names[0]}, {names[1]}, and others"

    if prefix:
        on_text = f"{prefix} {on_text}"

    return on_text


def on_text_for_numeric_ids(ids: list[int] | None, prefix: str | None = None) -> str:
    if ids is None or len(ids) == 0:
        return ""
    # ids may contain duplicates... this is because the first value in
    # multiple input dataset parameters will appear twice once as param_name
    # and once as param_name1.
    groups = []
    unique_ids = sorted(set(ids))
    for group_it in consecutive_groups(unique_ids):
        group = list(group_it)
        if len(group) == 1:
            groups.append(str(group[0]))
        elif len(group) == 2:
            groups.extend([str(group[0]), str(group[1])])
        else:
            groups.append(f"{group[0]}-{group[-1]}")

    return on_text_for_names(groups, prefix)


def on_text_for_dataset_and_collections(
    dataset_hids: list[int] | None = None,
    collection_hids: list[int] | None = None,
    element_ids: list[str] | None = None,
) -> str:

    on_text = []
    if on_text_datasets := on_text_for_numeric_ids(dataset_hids, "dataset"):
        on_text.append(on_text_datasets)
    if on_text_collection := on_text_for_numeric_ids(collection_hids, "collection"):
        on_text.append(on_text_collection)
    if on_text_elements := on_text_for_names(element_ids):
        on_text.append(on_text_elements)

    if len(on_text) == 0:
        return ""
    elif len(on_text) == 1:
        return on_text[0]
    else:
        return ", ".join(on_text[:-1]) + " and " + on_text[-1]
