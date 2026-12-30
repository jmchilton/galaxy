"""Fill an open tool form by parameter path, under Selenium or Playwright."""

from collections.abc import (
    Callable,
    Mapping,
)
from functools import cached_property
from typing import (
    Any,
    TYPE_CHECKING,
)

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By

from .has_driver import (
    exception_indicates_playwright_timeout,
    SeleniumTimeoutException,
)
from .tool_form import repeat_instance_candidates
from .web_element_protocol import WebElementProtocol

if TYPE_CHECKING:
    from .navigates_galaxy import NavigatesGalaxy
    from .smart_components import SmartTarget


DataSelection = int | str | list[int | str]
"""What to pick for a data parameter: an hid, an option label such as ``"3: reads.fq"``, or a list of either."""


def _exception_indicates_parameter_not_shown(e: Exception) -> bool:
    """True if setting a tool form parameter failed because the form doesn't show it (yet), on either backend."""
    return isinstance(e, (NoSuchElementException, SeleniumTimeoutException, AssertionError)) or (
        exception_indicates_playwright_timeout(e)
    )


def _as_hid(value: int | str) -> int | None:
    """The hid ``value`` gives, as an integer or a digit-only string; None for an option label."""
    return int(value) if isinstance(value, int) or value.isdecimal() else None


def _is_option_label(shown: str, label: str) -> bool:
    """True if ``shown`` is ``label``, alone or with the "(as ...)" Galaxy appends for a conversion or another source."""
    return shown == label or (shown.startswith(f"{label} (as ") and shown.endswith(")"))


def _button_is_pressed(button: WebElementProtocol) -> bool:
    """True if a toggle button shows as pressed: g-pressed on GButton, active on older servers' BButton."""
    return bool({"g-pressed", "active"} & set((button.get_attribute("class") or "").split()))


class ToolFormFiller:
    """Sets the open tool form's fields by the paths ``tool_form_parameters`` lists."""

    def __init__(self, navigator: "NavigatesGalaxy"):
        self._navigator = navigator
        self._tool_form = navigator.components.tool_form

    def fill(self, values: dict[str, Any] | None = None, data: Mapping[str, DataSelection] | None = None) -> None:
        """See ``NavigatesGalaxy.tool_form_fill``."""
        values = values or {}
        data = data or {}
        if not values and not data:
            return
        # The header, not the execute button: a workflow editor step's tool form has no execute button.
        self._tool_form.tool_version.wait_for_visible()

        # Shallow parameters first, so conditionals reveal the nested ones; retry what wasn't there yet.
        deferred = []
        for key, value in sorted(values.items(), key=lambda kv: kv[0].count("|")):
            try:
                self._prepare_parameter(key)
                self.set_parameter(key, value)
                # Nothing signals which parameters a change reveals, so give conditionals time to render.
                self._navigator.sleep_for(self._navigator.wait_types.UX_RENDER)
            except Exception as e:
                if not _exception_indicates_parameter_not_shown(e):
                    raise
                deferred.append((key, value))

        if deferred:
            # Parameters that never appear are skipped, so there is no element to wait for here.
            self._navigator.sleep_for(self._navigator.wait_types.UX_RENDER)
            for key, value in deferred:
                self._prepare_parameter(key)
                if self._tool_form.parameter_div(parameter=key).is_absent:
                    continue
                self.set_parameter(key, value)

        for key, selection in data.items():
            self._prepare_parameter(key)
            self._fill_data(key, selection)

    def _fill_data(self, path: str, selection: DataSelection) -> None:
        """Put the data field in the mode ``selection`` needs, then replace what it has selected."""
        if isinstance(selection, list):
            items = selection
            self._enter_data_mode(path, self._tool_form.parameter_data_input_multiple)
        else:
            items = [selection]
            hid = _as_hid(selection)
            if hid is not None and hid in self._collection_hids:
                self.enter_collection_mode(path)
        # Read after the mode switch, which swaps the single select for a multiple one or back.
        multiple = not self._tool_form.parameter_form_selection(parameter=path).is_absent
        if multiple:
            self._clear_multiselect_tags(path)
        elif isinstance(selection, list):
            raise ValueError(f"{path} takes one dataset or collection, not {selection}")
        for item in items:
            self._select_data(path, item, multiple)

    def _select_data(self, path: str, value: int | str, multiple: bool) -> None:
        """Pick ``value``, an hid or an option label; a ``multiple`` select keeps what it already has."""
        hid = _as_hid(value)
        if hid is None:
            self._navigator.tool_set_value(path, value, expected_type="data", multiple=multiple)
            # An unmatched search still picks its first result, so check the label that was picked.
            selected = self._navigator.tool_form_selected_data(path)
            label = str(value)
            assert any(_is_option_label(shown, label) for shown in selected), f"{path} shows {selected}, not {label}"
        else:
            self._select_data_by_hid(path, hid, multiple)

    def _select_data_by_hid(self, path: str, hid: int, multiple: bool) -> None:
        trigger = self._tool_form.parameter_data_select_toggle(parameter=path).wait_for_visible()
        self._navigator.scroll_into_view(trigger)
        trigger.click()
        search = self._tool_form.parameter_data_select_search(parameter=path).wait_for_visible()
        search.clear()
        # An all-digit query lets the server find hids outside the first options page.
        search.send_keys(str(hid))
        # Older clients don't rank exact hids first: 13 can appear before 3. Never use Enter here.
        self._tool_form.parameter_data_option_by_hid(parameter=path, hid=hid).wait_for_and_click()
        if multiple:
            self._navigator.send_escape(search)
        self._tool_form.parameter_data_select(parameter=path).wait_for_visible()
        selected = self._navigator.tool_form_selected_data(path)
        assert any(label.startswith(f"{hid}: ") for label in selected), f"{path} shows {selected}, not hid {hid}"

    @cached_property
    def _collection_hids(self) -> set[int]:
        return {
            item["hid"]
            for item in self._navigator.history_contents()
            if item["history_content_type"] == "dataset_collection"
        }

    def enter_collection_mode(self, path: str) -> None:
        # A dataset field lists collections only in its collection (map over) mode.
        self._enter_data_mode(path, self._tool_form.parameter_data_input_collection)

    def _enter_data_mode(self, path: str, mode_button: "Callable[..., SmartTarget]") -> None:
        """Press the data field's ``mode_button``, if it has that mode."""
        # The mode buttons render with the select, which may not be there yet just after tool_open.
        self._tool_form.parameter_data_select(parameter=path).wait_for_visible()
        mode = mode_button(parameter=path)
        if mode.is_absent:
            return
        button = mode.wait_for_visible()
        button.click()
        # Wait on the button itself: without data-source, its tooltip blanks the title the target matches on.
        self._wait_until(lambda: _button_is_pressed(button), f"{mode.description} to be pressed")

    def _clear_multiselect_tags(self, path: str) -> None:
        tag_close = self._tool_form.parameter_multiselect_tag_close(parameter=path)
        while close_buttons := tag_close.all():
            close_buttons[0].click()
            remaining = len(close_buttons) - 1
            self._wait_until(lambda remaining=remaining: len(tag_close.all()) <= remaining, f"tag removed from {path}")

    def _prepare_parameter(self, path: str) -> None:
        """Expand collapsed sections and add the repeat instances ``path`` needs, outer repeats first."""
        self._expand_collapsed_sections()
        if not self._tool_form.parameter_div(parameter=path).is_absent:
            return
        scope = None
        for repeat_path, index in repeat_instance_candidates(path):
            if self._add_repeat_instances(repeat_path, index, scope):
                scope = f"{repeat_path}_{index}"

    def _add_repeat_instances(self, repeat_path: str, index: int, scope: str | None) -> bool:
        """Add instances of ``repeat_path`` through ``index``, False if ``scope`` shows no such repeat.

        It shows none for a conditional or section named like ``opts_1``, or for a repeat in a conditional case
        not selected yet; setting the parameter then fails, which defers it until the conditional is set.
        """
        count = self._repeat_instance_count(repeat_path)
        if count > index:
            return True
        name = repeat_path.rsplit("|", 1)[-1]
        if scope is None:
            insert = self._tool_form.repeat_insert_top_level(name=name)
        else:
            insert = self._tool_form.repeat_insert_in_instance(instance=scope, name=name)
        if not (buttons := insert.all()):
            return False
        # Same-named repeats in sibling sections or conditionals share a scope; don't guess between them.
        if len(buttons) > 1:
            raise ValueError(f"{len(buttons)} repeat insert buttons match {repeat_path}")
        for n in range(count, index + 1):
            insert.wait_for_and_click()
            self._tool_form.repeat_instance(instance=f"{repeat_path}_{n}").wait_for_present()
        # New instances can hold collapsed sections around the next repeat.
        self._expand_collapsed_sections()
        return True

    def _repeat_instance_count(self, repeat_path: str) -> int:
        count = 0
        while not self._tool_form.repeat_instance(instance=f"{repeat_path}_{count}").is_absent:
            count += 1
        return count

    def _expand_collapsed_sections(self) -> None:
        # Expanding one section can reveal collapsed sections nested in it.
        for _ in range(100):
            if not (headers := self._tool_form.section_header_collapsed.all()):
                return
            content = headers[0].find_element(By.XPATH, self._tool_form.section_header_content.selector)
            headers[0].click()
            self._wait_until(
                lambda content=content: "display: none" not in (content.get_attribute("style") or ""),
                "tool form section expanded",
            )
        # Not an AssertionError, which would read as a parameter not shown yet and defer it.
        raise RuntimeError("tool form sections still collapsed after 100 clicks")

    def _wait_until(self, condition: Callable[..., Any], message: str) -> None:
        self._navigator._wait_on(condition, message, wait_type=self._navigator.wait_types.UX_RENDER)

    def set_parameter(self, path: str, value: Any) -> None:
        """See ``NavigatesGalaxy.tool_form_set_parameter``."""
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        self._navigator.form_element_set_value(path, value)
