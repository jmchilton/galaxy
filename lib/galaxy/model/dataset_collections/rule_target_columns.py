"""Map user-supplied workbook column headers onto Galaxy's column target types.

Headers are matched by their words, so that "MD5 Sum", "MD5" and "Hash MD5" all
reach ``hash_md5``, and "Urine" or "Genotype" reach nothing. The accepted titles are in
``rule_targets.yml``. ``columnTitleToTargetType`` in
``client/src/components/Collections/wizard/fetchWorkbooks.ts`` is a copy of this rule for
the workflow editor, so change both. ``rule_target_column_specification.yml`` tests both.
"""

import re
from collections.abc import Container
from dataclasses import dataclass

from pydantic import BaseModel

from galaxy.model.dataset_collections.rule_target_models import (
    ColumnTarget,
    RuleBuilderMappingTargetKey,
    target_model_by_type,
    target_models,
)


def _column_title_words(column_title: str) -> list[str]:
    """Split a header into lower case words without their plural "s" or "(s)".

    Letters and digits are separate words, and so are the letters a to z and any
    others. A capital after a small letter starts a new word too. So "url1",
    "fastqURL" and "文件URL" all have the word "url".
    """
    spaced_title = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", column_title).lower().replace("(s)", "")
    words = re.findall(r"[a-z]+|[0-9]+|[^\W0-9_a-z]+", spaced_title)
    return [re.sub(r"(.)s$", r"\1", word) for word in words]


_TARGETS = target_models()

TARGET_TYPES_BY_TITLE: dict[str, RuleBuilderMappingTargetKey] = {
    "".join(_column_title_words(title)): target_type
    for target_type, target in _TARGETS.items()
    for title in target.column_titles
}
TARGET_TYPES_BY_TERM: dict[str, RuleBuilderMappingTargetKey] = {
    "".join(_column_title_words(term)): target_type
    for target_type, target in _TARGETS.items()
    for term in target.column_title_terms
}
# No term is longer, so a very long header needs no more lookups than a short one.
MAX_TERM_WORDS = max(
    len(_column_title_words(term)) for target in _TARGETS.values() for term in target.column_title_terms
)


def _with_and_without_last_number(words: list[str]) -> list[list[str]]:
    """A last number can be part of a name, as in "SHA-256", or count columns, as in "URI 2"."""
    return [words, words[:-1]] if words and re.match("[0-9]", words[-1]) else [words]


def _first_target_type(
    candidates: list[list[str]], target_types: dict[str, RuleBuilderMappingTargetKey]
) -> RuleBuilderMappingTargetKey | None:
    for words in candidates:
        target_type = target_types.get("".join(words))
        if target_type:
            return target_type
    return None


def column_title_to_target_type(column_title: str) -> RuleBuilderMappingTargetKey | None:
    """Map a raw workbook header to a target type, or None if unrecognized.

    Case, punctuation, a number at the end and the word "optional" don't matter.

    >>> column_title_to_target_type("Name")
    'name'
    >>> column_title_to_target_type("MD5 Sum")
    'hash_md5'
    >>> column_title_to_target_type("URI 1 (Forward)")
    'url'
    >>> column_title_to_target_type("Genome Build")
    'dbkey'
    >>> column_title_to_target_type("Genome size") is None
    True
    """
    words = [word for word in _column_title_words(column_title) if word != "optional"]
    titles = _with_and_without_last_number(words)
    # "FASTQ URL (forward)" ends with a term too. This is only for terms, a "Forward tag" is a barcode.
    words_for_terms = [word for word in words if word not in ("forward", "reverse")]
    # A header is about its last words, "MD5 URL" is a link. Longer terms go first, so that
    # "FASTQ deferred URL" isn't a plain link.
    lengths = range(MAX_TERM_WORDS, 0, -1)
    endings = [title[-length:] for title in _with_and_without_last_number(words_for_terms) for length in lengths]
    beginnings = [words_for_terms[:length] for length in lengths]
    terms = endings + beginnings
    return _first_target_type(titles, TARGET_TYPES_BY_TITLE) or _first_target_type(terms, TARGET_TYPES_BY_TERM)


@dataclass
class HeaderColumn:
    type: RuleBuilderMappingTargetKey
    title: str  # user facing
    # e.g. for paired data will have two columns of URIs, record types maybe have any number
    # and after dataset hash may have multiples of those also
    type_index: int

    @property
    def width(self):
        if self.type in ["url", "url_deferred", "ftp_path"]:
            return 50
        else:
            return 20

    @property
    def name(self):
        """Internal key for this column - "url", then "url_1", "url_2" for repeats."""
        if self.type_index == 0:
            return self.type
        else:
            return f"{self.type}_{self.type_index}"

    @property
    def help(self) -> str:
        column_target = _column_header_to_column_target(self)
        return column_target.help if column_target.help else ""

    @property
    def parsed_column(self) -> "ParsedColumn":
        """Return a ParsedColumn representation of this header."""
        return ParsedColumn(
            type=self.type,
            type_index=self.type_index,
            title=self.title,
        )


def _column_header_to_column_target(column_header: HeaderColumn) -> ColumnTarget:
    return target_model_by_type(column_header.type)


class ParsedColumn(BaseModel):
    """Serializable form of a recognized workbook column."""

    type: RuleBuilderMappingTargetKey
    type_index: int
    title: str

    @property
    def name(self):
        if self.type_index == 0:
            return self.type
        else:
            return f"{self.type}_{self.type_index}"


class InferredColumnMapping(BaseModel):
    """Parse-log entry recording how one workbook column was interpreted."""

    column_index: int
    column_title: str
    parsed_column: ParsedColumn


class IgnoredColumn(BaseModel):
    """Parse-log entry recording a workbook column that Galaxy doesn't use."""

    column_index: int
    ignored_column_title: str


def column_titles_to_headers(
    column_titles: list[str],
    column_offset: int = 0,
    allowed_types: Container[RuleBuilderMappingTargetKey] | None = None,
) -> tuple[list[HeaderColumn], list[InferredColumnMapping], list[IgnoredColumn]]:
    """Read the headers that Galaxy knows and ignore the others.

    ``allowed_types`` limits which target types the headers can have.
    """
    headers: list[HeaderColumn] = []
    headers_of_type_seen: dict[RuleBuilderMappingTargetKey, int] = {}
    inferred_columns: list[InferredColumnMapping] = []
    ignored_columns: list[IgnoredColumn] = []

    for column_index, column_title in enumerate(column_titles):
        column_type_: RuleBuilderMappingTargetKey | None = column_title_to_target_type(column_title)
        if not column_type_ or (allowed_types is not None and column_type_ not in allowed_types):
            # Trailing delimiters of a text file make columns without a header.
            if column_title.strip():
                ignored_columns.append(
                    IgnoredColumn(column_index=column_index + column_offset, ignored_column_title=column_title)
                )
            continue
        column_type: RuleBuilderMappingTargetKey = column_type_
        if column_type in headers_of_type_seen:
            type_index = headers_of_type_seen[column_type]
            headers_of_type_seen[column_type] += 1
        else:
            type_index = 0
            headers_of_type_seen[column_type] = 1
        header_column = HeaderColumn(
            type=column_type,
            type_index=type_index,
            title=column_title,
        )
        if header_column.type == "paired_identifier" and implied_paired_or_unpaired_column_header(header_column):
            header_column.type = "paired_or_unpaired_identifier"
        headers.append(header_column)
        inferred_columns.append(
            InferredColumnMapping(
                column_index=column_index + column_offset,
                column_title=column_title,
                parsed_column=header_column.parsed_column,
            )
        )
    return headers, inferred_columns, ignored_columns


def implied_paired_or_unpaired_column_header(column_header: HeaderColumn) -> bool:
    # URI 2 - Reverse (Optional), Optional URI 2, Optional Paired Identifier all
    # imply paired_or_unpaired lists using this logic.
    return "optional" in column_header.title.lower()
