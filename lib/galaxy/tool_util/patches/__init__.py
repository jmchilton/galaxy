"""Declarative patches for installed tool versions, applied to the macro-expanded XML."""

from .checks import (
    check_passes,
    CheckEvaluation,
    CheckHit,
    evaluate_check,
    failed_checks,
)
from .collection import (
    collection_digest,
    collection_files_digest,
    CollectionError,
    expanded_sha256_problem,
    key_for_path,
    parse_patch_yaml,
    PatchCollection,
    script_sha256_problem,
    SkippedPath,
    validate_patch_bytes,
)
from .database import (
    BUILTIN,
    load_tool_patch_database,
    ToolPatchDatabase,
)
from .engine import (
    compare_parameter_models,
    parameter_model_changed,
    ParameterModelComparison,
)
from .keys import (
    key_from_ids,
    patch_key,
    PatchKey,
)
from .model import (
    AdvisoryInfo,
    patches_as_dicts,
    PatchFile,
    PatchPolicy,
    PatchProblem,
    PatchState,
    PatchValidation,
    selector_problems,
    ToolPatchCollectionsSummary,
    ToolPatchInfo,
    validate_patch_data,
)

__all__ = (
    "AdvisoryInfo",
    "BUILTIN",
    "check_passes",
    "CheckEvaluation",
    "CheckHit",
    "collection_digest",
    "collection_files_digest",
    "CollectionError",
    "compare_parameter_models",
    "evaluate_check",
    "expanded_sha256_problem",
    "failed_checks",
    "key_for_path",
    "key_from_ids",
    "load_tool_patch_database",
    "parameter_model_changed",
    "ParameterModelComparison",
    "parse_patch_yaml",
    "patch_key",
    "PatchCollection",
    "PatchFile",
    "PatchKey",
    "patches_as_dicts",
    "PatchPolicy",
    "PatchProblem",
    "PatchState",
    "PatchValidation",
    "script_sha256_problem",
    "selector_problems",
    "SkippedPath",
    "ToolPatchCollectionsSummary",
    "ToolPatchDatabase",
    "ToolPatchInfo",
    "validate_patch_bytes",
    "validate_patch_data",
)
