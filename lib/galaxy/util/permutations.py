"""There is some shared logic between matching/multiplying inputs in workflows
and tools. This module is meant to capture some general permutation logic that
can be applicable for both cases but will only be used in the newer tools case
first.

Maybe this doesn't make sense and maybe much of this stuff could be replaced
with itertools product and permutations. These are open questions.
"""

import copy
from itertools import product
from typing import (
    Any,
)

from galaxy.exceptions import RequestParameterInvalidException
from galaxy.util.bunch import Bunch

input_classification = Bunch(
    SINGLE="single",
    MATCHED="matched",
    MULTIPLIED="multiplied",
)


class InputMatchedException(RequestParameterInvalidException):
    """Indicates problem matching inputs while building up inputs
    permutations."""


def assert_matched_lengths(lengths: dict[str, int]) -> None:
    """Raise InputMatchedException unless all matched inputs have the same length."""
    if not lengths:
        return
    first_key, first_length = next(iter(lengths.items()))
    for key, length in lengths.items():
        if length != first_length:
            raise InputMatchedException(
                f"Received {length} inputs for '{key}' and {first_length} inputs for '{first_key}', these should be of equal length"
            )


def build_combos(single_inputs, multi_input_loops, nested):
    """Build up every combination of inputs to be run together.

    ``multi_input_loops`` are nested loops, the first one outermost. The inputs of a loop advance together:

    {a => 1} and [ {b => {2, 3}}, {c => {4, 5}, d => {6, 7}} ]

    Becomes

    [ {a => 1, b => 2, c => 4, d => 6}, {a => 1, b => 2, c => 5, d => 7},
      {a => 1, b => 3, c => 4, d => 6}, {a => 1, b => 3, c => 5, d => 7} ]

    """
    if not multi_input_loops:
        return [single_inputs]

    for multi_inputs in multi_input_loops:
        assert_matched_lengths({key: len(values) for key, values in multi_inputs.items()})
    loops = [
        [dict(zip(multi_inputs.keys(), values)) for values in zip(*multi_inputs.values())]
        for multi_inputs in multi_input_loops
    ]
    input_combos = []
    for iterations in product(*loops):
        # Only copy single_inputs. The values of multi inputs can be model objects, and copies of those
        # are detached from the session.
        input_combo = state_copy(single_inputs, nested)
        for iteration in iterations:
            for key, value in iteration.items():
                state_set_value(input_combo, key, value, nested)
        input_combos.append(input_combo)
    return input_combos


def state_copy(inputs, nested):
    # Values are set inside of nested state, so copying the outer dictionary isn't enough.
    if nested:
        state_dict_copy = copy.deepcopy(inputs)
    else:
        state_dict_copy = dict(inputs)
    return state_dict_copy


def state_set_value(state_dict: dict, key: str, value: Any, nested: bool) -> None:
    if "|" not in key or not nested:
        state_dict[key] = value
    else:
        first, rest = key.split("|", 1)
        if first not in state_dict and looks_like_flattened_repeat_key(first):
            repeat_name, index = split_flattened_repeat_key(first)
            # Only treat as a flattened repeat key if the repeat list already exists
            # or this is the first element (index 0). This avoids misidentifying
            # conditional names ending in _N (e.g. "inner_options_1") as repeat indices
            # when no repeat list has been started yet.
            if index == 0 or isinstance(state_dict.get(repeat_name), list):
                if repeat_name not in state_dict:
                    state_dict[repeat_name] = []
                repeat_state = state_dict[repeat_name]
                while len(repeat_state) <= index:
                    repeat_state.append({})
                state_set_value(repeat_state[index], rest, value, nested)
                return
        if first not in state_dict:
            state_dict[first] = {}
        state_set_value(state_dict[first], rest, value, nested)


def state_remove_value(state_dict, key, nested):
    if "|" not in key or not nested:
        del state_dict[key]
    else:
        first, rest = key.split("|", 1)
        child_dict = state_dict[first]
        # repeats?
        if "|" in rest:
            state_remove_value(child_dict, rest, nested)
        else:
            del child_dict[rest]
            if len(child_dict) == 0:
                del state_dict[first]


def state_get_value(state_dict, key, nested):
    if "|" not in key or not nested:
        return state_dict[key]
    else:
        first, rest = key.split("|", 1)
        if first not in state_dict and looks_like_flattened_repeat_key(first):
            repeat_name, index = split_flattened_repeat_key(first)
            return state_get_value(state_dict[repeat_name][index], rest, nested)
        else:
            return state_get_value(state_dict[first], rest, nested)


def is_in_state(state_dict: dict | None, key: str, nested: bool) -> bool:
    if not state_dict:
        return False
    if "|" not in key or not nested:
        return key in state_dict
    else:
        first, rest = key.split("|", 1)
        # repeats?
        return is_in_state(state_dict.get(first), rest, nested)


def looks_like_flattened_repeat_key(key: str) -> bool:
    parts = key.rsplit("_", 1)
    return len(parts) == 2 and parts[1].isdigit()


def split_flattened_repeat_key(key: str) -> tuple[str, int]:
    input_name, _index = key.rsplit("_", 1)
    index = int(_index)
    return input_name, index
