import argparse
import errno
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from io import StringIO
from typing import (
    Any,
    Optional,
)

import bdbag.bdbag_api

from galaxy.datatypes import sniff
from galaxy.datatypes.registry import Registry
from galaxy.datatypes.upload_util import (
    handle_upload,
    UploadProblemException,
)
from galaxy.files.uris import (
    ensure_file_sources,
    stream_to_file,
    stream_url_to_file,
)
from galaxy.util import (
    in_directory,
    safe_contains,
    safe_makedirs,
    safe_relpath,
)
from galaxy.util.bunch import Bunch
from galaxy.util.compression_utils import CompressedFile
from galaxy.util.hash_util import (
    HASH_NAMES,
    HashFunctionNameEnum,
    verify_hash,
)

DESCRIPTION = """Data Import Script"""


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    args = _arg_parser().parse_args(argv)
    registry = Registry()
    registry.load_datatypes(root_dir=args.galaxy_root, config=args.datatypes_registry)
    do_fetch(args.request, working_directory=args.working_directory or os.getcwd(), registry=registry)


def do_fetch(
    request_path: str,
    working_directory: str,
    registry: Registry,
    file_sources_dict: Optional[dict] = None,
):
    assert os.path.exists(request_path)
    with open(request_path) as f:
        request = json.load(f)

    allow_failed_collections = request.get("allow_failed_collections", False)
    upload_config = UploadConfig(
        request,
        registry,
        working_directory,
        allow_failed_collections,
        file_sources_dict,
    )
    galaxy_json = _request_to_galaxy_json(upload_config, request)
    galaxy_json_path = os.path.join(working_directory, "galaxy.json")
    with open(galaxy_json_path, "w") as f:
        json.dump(galaxy_json, f)
    return working_directory


def _request_to_galaxy_json(upload_config: "UploadConfig", request):
    targets = request.get("targets", [])
    fetched_targets = []

    for target in targets:
        fetched_target = _fetch_target(upload_config, target)
        fetched_targets.append(fetched_target)

    return {"__unnamed_outputs": fetched_targets}


def _fetch_target(upload_config: "UploadConfig", target: dict[str, Any]):
    destination = target.get("destination", None)
    assert destination, "No destination defined."

    has_elements = target.get("elements") is not None or target.get("elements_from")
    assert has_elements, f"No element definition found for destination [{destination}]"

    fetched_target = {}
    fetched_target["destination"] = destination
    destination_type = destination["type"]
    is_collection = destination_type == "hdca"

    if "collection_type" in target:
        fetched_target["collection_type"] = target["collection_type"]
    if "column_definitions" in target:
        fetched_target["column_definitions"] = target["column_definitions"]
    if "name" in target:
        fetched_target["name"] = target["name"]

    def _copy_and_validate_simple_attributes(src_item, target_metadata):
        info = src_item.get("info", None)
        created_from_basename = src_item.get("created_from_basename", None)
        tags = src_item.get("tags", [])

        if info is not None:
            target_metadata["info"] = info
        if (object_id := src_item.get("object_id", None)) is not None:
            target_metadata["object_id"] = object_id
        if tags:
            target_metadata["tags"] = tags
        if created_from_basename:
            target_metadata["created_from_basename"] = created_from_basename
        if row := src_item.get("row", None):
            target_metadata["row"] = row
        return target_metadata

    def _resolve_item(item):
        # Might be an archive or directory of items, a dataset or a composite upload.
        if item.get("elements_from"):
            elements = _expand_elements_from(upload_config, item)
            if not elements:
                raise Exception(f"{EXPANSION_ERROR} It holds no files.")
            name = _has_src_to_name(item, "unnamed")
            return {**item, "name": name, "elements": elements_tree_map(_resolve_item_capture_error, elements)}

        requested_ext = item.get("ext", None)
        registry = upload_config.registry
        datatype = registry.get_datatype_by_extension(requested_ext)
        composite = item.pop("composite", None)
        validated_metadata = {}
        if datatype and datatype.composite_type:
            composite_type = datatype.composite_type
            assert composite_type == "auto_primary_file", "basic composite uploads not yet implemented"
            provided_metadata = item.get("metadata")
            if provided_metadata:
                for key, value in provided_metadata.items():
                    metadata_element = datatype.metadata_spec.get(key)
                    if metadata_element and metadata_element.set_in_upload:
                        validated_metadata[key] = value

            # get_composite_dataset_name finds dataset name from basename of contents
            # and such but we're not implementing that here yet. yagni?
            # also need name...
            metadata = item.get("metadata") or {
                composite_file.substitute_name_with_metadata: datatype.metadata_spec[
                    composite_file.substitute_name_with_metadata
                ].default
                for composite_file in datatype.composite_files.values()
                if composite_file.substitute_name_with_metadata
            }
            name = metadata.get("base_name") or item.get("name") or "Composite Dataset"
            metadata["base_name"] = name
            dataset = Bunch(
                name=name,
                metadata=metadata,
            )
            writable_files = datatype.get_writable_files_for_dataset(dataset)
            primary_file = stream_to_file(
                StringIO(datatype.generate_primary_file(dataset)),
                prefix="upload_auto_primary_file",
                dir=upload_config.working_directory,
            )
            extra_files_path = f"{primary_file}_extra"
            os.mkdir(extra_files_path)
            rval: dict[str, Any] = {
                "name": name,
                "filename": primary_file,
                "ext": requested_ext,
                "link_data_only": False,
                "sources": [],
                "hashes": [],
                "extra_files": extra_files_path,
            }
            if validated_metadata:
                rval["metadata"] = validated_metadata
            _copy_and_validate_simple_attributes(item, rval)
            composite_items = composite.get("elements", [])
            keys = list(writable_files.keys())
            composite_item_idx = 0
            for composite_item in composite_items:
                if composite_item_idx >= len(keys):
                    # raise exception - too many files?
                    pass
                key = keys[composite_item_idx]
                writable_file = writable_files[key]
                _, src_target, _ = _has_src_to_path(upload_config, composite_item)
                # do the writing
                sniff.handle_composite_file(
                    datatype,
                    src_target,
                    extra_files_path,
                    key,
                    writable_file.is_binary,
                    upload_config.working_directory,
                    f"{os.path.basename(extra_files_path)}_",
                    composite_item,
                )
                composite_item_idx += 1

            writable_files_idx = composite_item_idx
            while writable_files_idx < len(keys):
                key = keys[writable_files_idx]
                writable_file = writable_files[key]
                if not writable_file.optional:
                    # raise Exception, non-optional file missing
                    pass
                writable_files_idx += 1
            return rval
        else:
            if composite:
                raise Exception(f"Non-composite datatype [{datatype}] attempting to be created with composite data.")
            return _resolve_item_with_primary(item)

    def _resolve_item_with_primary(item):
        error_message = None
        converted_path = None

        deferred = upload_config.get_option(item, "deferred")

        link_data_only = upload_config.link_data_only
        link_data_only_explicit = upload_config.link_data_only_explicit
        if "link_data_only" in item:
            # Allow overriding this on a per file basis.
            link_data_only, link_data_only_explicit = _link_data_only(item)

        name: str
        path: Optional[str]
        default_in_place = False
        if not deferred:
            name, path, is_link = _has_src_to_path(
                upload_config, item, is_dataset=True, link_data_only_explicitly_set=link_data_only_explicit
            )
            if is_link:
                link_data_only = True
                default_in_place = True
        else:
            name, path = _has_src_to_name(item, "Deferred Dataset"), None
        sources = []

        url = item.get("url")
        source_dict = {"source_uri": url}
        if url:
            sources.append(source_dict)
        hashes = _item_hashes(item)
        if path:
            for hash_dict in hashes:
                try:
                    _handle_hash_validation(hash_dict["hash_function"], hash_dict["hash_value"], path)
                except Exception as e:
                    error_message = str(e)

        dbkey = item.get("dbkey", "?")

        ext = "data"
        staged_extra_files = None

        requested_ext = item.get("ext", "auto")
        to_posix_lines = upload_config.get_option(item, "to_posix_lines")
        space_to_tab = upload_config.get_option(item, "space_to_tab")
        auto_decompress = upload_config.get_option(item, "auto_decompress")

        requested_transform = [{"action": "datatype_groom"}]
        if space_to_tab:
            requested_transform.append({"action": "spaces_to_tabs"})
        if to_posix_lines:
            requested_transform.append({"action": "to_posix_lines"})
        source_dict["requested_transform"] = requested_transform
        effective_state = "ok"
        stdout: Optional[str] = None
        if not deferred and not error_message:
            in_place = item.get("in_place", default_in_place)
            purge_source = item.get("purge_source", True)

            registry = upload_config.registry
            check_content = upload_config.check_content
            assert path  # if deferred won't be in this branch.
            stdout, ext, datatype, is_binary, converted_path, converted_newlines, converted_spaces = handle_upload(
                registry=registry,
                path=path,
                requested_ext=requested_ext,
                name=name,
                tmp_prefix="data_fetch_upload_",
                tmp_dir=upload_config.working_directory,
                check_content=check_content,
                link_data_only=link_data_only,
                in_place=in_place,
                auto_decompress=auto_decompress,
                convert_to_posix_lines=to_posix_lines,
                convert_spaces_to_tabs=space_to_tab,
            )
            transform = []
            if converted_newlines:
                transform.append({"action": "to_posix_lines"})
            if converted_spaces:
                transform.append({"action": "spaces_to_tabs"})
            if link_data_only:
                # Never alter a file that will not be copied to Galaxy's local file store.
                if datatype.dataset_content_needs_grooming(path):
                    err_msg = (
                        "The uploaded files need grooming, so change your <b>Copy data into Galaxy?</b> selection to be "
                        "<b>Copy files into Galaxy</b> instead of <b>Link to files without copying into Galaxy</b> so grooming can be performed."
                    )
                    raise UploadProblemException(err_msg)

            # If this file is not in the workdir make sure it gets there.
            if not link_data_only and converted_path:
                path = upload_config.ensure_in_working_directory(converted_path, purge_source, in_place)
            elif not link_data_only:
                path = upload_config.ensure_in_working_directory(path, purge_source, in_place)

            extra_files = item.get("extra_files")
            if extra_files:
                # TODO: optimize to just copy the whole directory to extra files instead.
                assert not upload_config.link_data_only, "linking composite dataset files not yet implemented"
                extra_files_path = f"{path}_extra"
                staged_extra_files = extra_files_path
                os.mkdir(extra_files_path)
                # Names come from the request and may be nested (``a/b``), but must
                # never resolve outside of the extra files directory.
                real_extra_files_path = os.path.realpath(extra_files_path)

                def check_extra_file_name(name):
                    if not name or not safe_relpath(name):
                        raise UploadProblemException(
                            f"Invalid extra file name '{name}'; must be a relative path inside the dataset's extra files directory"
                        )
                    return name

                def walk_extra_files(items, prefix=""):
                    for item in items:
                        if "elements" in item:
                            name = check_extra_file_name(item.get("name"))
                            if not prefix:
                                item_prefix = name
                            else:
                                item_prefix = os.path.join(prefix, name)
                            walk_extra_files(item.get("elements"), prefix=item_prefix)
                        else:
                            src_name, src_path, _ = _has_src_to_path(upload_config, item)
                            check_extra_file_name(src_name)
                            if prefix:
                                rel_path = os.path.join(prefix, src_name)
                            else:
                                rel_path = src_name

                            file_output_path = os.path.join(real_extra_files_path, rel_path)
                            if not safe_contains(real_extra_files_path, file_output_path):
                                raise UploadProblemException(
                                    f"Invalid extra file name '{rel_path}'; must be a relative path inside the dataset's extra files directory"
                                )
                            parent_dir = os.path.dirname(file_output_path)
                            if not os.path.exists(parent_dir):
                                safe_makedirs(parent_dir)
                            shutil.move(src_path, file_output_path)

                if extra_files.get("elements_from"):
                    walk_extra_files(_expand_elements_from(upload_config, extra_files))
                else:
                    walk_extra_files(extra_files.get("elements", []))

            # TODO:
            # in galaxy json add 'extra_files' and point at target derived from extra_files:

            needs_grooming = not link_data_only and datatype and datatype.dataset_content_needs_grooming(path)
            if needs_grooming:
                # Groom the dataset content if necessary
                transform.append(
                    {"action": "datatype_groom", "datatype_ext": ext, "datatype_class": datatype.__class__.__name__}
                )
                assert path
                datatype.groom_dataset_content(path)

            # if length is 0, we should probably persist the empty list? -John
            if len(transform) > 0:
                source_dict["transform"] = transform
        elif not error_message:
            effective_state = "deferred"
            registry = upload_config.registry
            ext = sniff.guess_ext_from_file_name(name, registry=registry, requested_ext=requested_ext)
        info = f"uploaded {ext} file"
        if stdout:
            info = f"{info}\n{stdout}"
        rval = {
            "name": name,
            "dbkey": dbkey,
            "ext": ext,
            "link_data_only": link_data_only,
            "sources": sources,
            "hashes": hashes,
            "info": info,
            "state": effective_state,
        }
        if error_message:
            rval["error_message"] = error_message
        if path:
            rval["filename"] = path
        if staged_extra_files:
            rval["extra_files"] = os.path.abspath(staged_extra_files)
        return _copy_and_validate_simple_attributes(item, rval)

    def _resolve_item_capture_error(item):
        try:
            return _resolve_item(item)
        except Exception as e:
            rval = {"name": _has_src_to_name(item, "Failed Dataset"), "error_message": str(e)}
            if item.get("elements_from"):
                # Tells a nested collection that failed from a dataset that failed.
                rval["elements_from"] = item["elements_from"]
            return _copy_and_validate_simple_attributes(item, rval)

    (resolved_target,) = elements_tree_map(_resolve_item_capture_error, [target])
    # A target that can't be expanded is itself the element in error.
    elements = resolved_target.get("elements", [resolved_target])
    failed_elements = list(_failed_elements(elements)) if is_collection else []
    # A dataset in error can't stand in for a nested collection, so that always fails the whole collection.
    if any("elements_from" in e or not upload_config.allow_failed_collections for _, e in failed_elements):
        details = "\n".join(
            f"- {identifier}: {e['error_message']}" for identifier, e in failed_elements[:MAX_REPORTED_ELEMENTS]
        )
        if (unreported := len(failed_elements) - MAX_REPORTED_ELEMENTS) > 0:
            details += f"\n\nand {unreported} more."
        fetched_target["error_message"] = f"Failed to fetch collection element(s):\n\n{details}"
        elements = []
    fetched_target["elements"] = elements
    return fetched_target


EXPANSION_ERROR = "Error expanding elements/items for upload destination."
# The message of a failed collection is part of every history listing it's in.
MAX_REPORTED_ELEMENTS = 20


def _expand_elements_from(upload_config: "UploadConfig", item: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the items in the archive or directory that ``item`` points at."""
    elements_from = item["elements_from"]
    try:
        if elements_from == "archive":
            return _directory_to_items(_decompress_target(upload_config, item))
        elif elements_from == "bagit_archive":
            return _bagit_to_items(_decompress_target(upload_config, item))
        elif elements_from in ("bagit", "directory"):
            _, path, _ = _has_src_to_path(upload_config, item, is_dataset=False)
            return _bagit_to_items(path) if elements_from == "bagit" else _directory_to_items(path)
        raise Exception(f"Unknown elements from type encountered [{elements_from}]")
    except Exception as e:
        raise Exception(f"{EXPANSION_ERROR} {e}") from e


def _bagit_to_items(directory):
    bdbag.bdbag_api.resolve_fetch(directory)
    bdbag.bdbag_api.validate_bag(directory)
    items = _directory_to_items(os.path.join(directory, "data"))
    return items


def _decompress_target(upload_config: "UploadConfig", target: dict[str, Any]):
    elements_from_name, elements_from_path, _ = _has_src_to_path(upload_config, target, is_dataset=False)
    # by default Galaxy will check for a directory with a single file and interpret that
    # as the new root for expansion, this is a good user experience for uploading single
    # files in a archive but not great from an API perspective. Allow disabling by setting
    # fuzzy_root to False to literally interpret the target.
    fuzzy_root = target.get("fuzzy_root", True)
    temp_directory = os.path.abspath(tempfile.mkdtemp(prefix=elements_from_name, dir=upload_config.working_directory))
    with CompressedFile(elements_from_path) as cf:
        result = cf.extract(temp_directory)
    return result if fuzzy_root else temp_directory


def elements_tree_map(f, items):
    new_items = []
    for item in items:
        if "elements" in item:
            new_item = item.copy()
            new_item["elements"] = elements_tree_map(f, item["elements"])
            new_items.append(new_item)
        else:
            new_items.append(f(item))
    return new_items


def _failed_elements(
    elements: list[dict[str, Any]], parent_names: tuple[str, ...] = ()
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield the identifier of each resolved element that wasn't fetched or validated, and the element."""
    for element in elements:
        names = (*parent_names, element.get("name") or "unnamed")
        if "elements" in element:
            yield from _failed_elements(element["elements"], names)
        elif "error_message" in element:
            yield ":".join(names), element


def _directory_to_items(directory):
    items: list[dict[str, Any]] = []
    dir_elements: dict[str, Any] = {}
    for root, dirs, files in os.walk(directory):
        if root in dir_elements:
            target = dir_elements[root]
        else:
            target = items
        for dir in sorted(dirs):
            dir_dict = {"name": dir, "elements": []}
            dir_elements[os.path.join(root, dir)] = dir_dict["elements"]
            target.append(dir_dict)
        for file in sorted(files):
            target.append({"src": "path", "path": os.path.join(root, file)})

    return items


def _has_src_to_name(item: dict[str, Any], default: str) -> str:
    # Logic should broadly match logic of _has_src_to_path but not resolve the item
    # into a path. Never raises, so an item that failed can still be named.
    name = item.get("name")
    if name is None:
        src = item.get("src")
        if src == "url":
            name = (item.get("url") or "").split("/")[-1]
        elif src == "path":
            name = os.path.basename(item.get("path") or "")
        elif src == "pasted":
            name = "Pasted Entry"
    return name or default


def _has_src_to_path(
    upload_config: "UploadConfig",
    item: dict[str, Any],
    is_dataset: bool = False,
    link_data_only: bool = False,
    link_data_only_explicitly_set: bool = False,
) -> tuple[str, str, bool]:
    assert "src" in item, item
    src = item.get("src")
    name = item.get("name")
    is_link = False
    if src == "url":
        url = item.get("url")
        file_sources = ensure_file_sources(upload_config.file_sources)
        assert url, "url cannot be empty"
        if not link_data_only_explicitly_set:
            file_source, rel_path = file_sources.get_file_source_path(url)
            prefer_links = file_source.prefer_links()
            if prefer_links:
                if rel_path.startswith("/"):
                    rel_path = rel_path[1:]
                path = os.path.abspath(os.path.join(file_source.root, rel_path))
                is_link = True

        if not is_link:
            try:
                path = stream_url_to_file(
                    url, file_sources=upload_config.file_sources, dir=upload_config.working_directory
                )
            except Exception as e:
                raise Exception(f"Failed to fetch url {url}. {str(e)}")

        if name is None:
            name = url.split("/")[-1]
    elif src == "pasted":
        path = stream_to_file(StringIO(item["paste_content"]), dir=upload_config.working_directory)
        if name is None:
            name = "Pasted Entry"
    else:
        assert src == "path"
        path = item["path"]
        if name is None:
            name = os.path.basename(path)

    # Actual target dataset will validate and put results in dict
    # that gets passed back to Galaxy.
    if not is_dataset and (hashes := _item_hashes(item)):
        if os.path.isdir(path):
            raise UploadProblemException("A checksum cannot be verified for a directory.")
        for hash_dict in hashes:
            _handle_hash_validation(hash_dict["hash_function"], hash_dict["hash_value"], path)
    return name, path, is_link


def _item_hashes(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect the checksums in an item's ``hashes`` list and in its MD5 and SHA keys."""
    hashes = list(item.get("hashes") or [])
    for key in HASH_NAMES:
        if hash_value := item.get(key):
            hashes.append({"hash_function": key, "hash_value": hash_value})
    return hashes


def _handle_hash_validation(hash_function: HashFunctionNameEnum, hash_value: str, path: str):
    verify_hash(path, hash_func_name=hash_function, hash_value=hash_value, what="upload")


def _arg_parser():
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--galaxy-root")
    parser.add_argument("--datatypes-registry")
    parser.add_argument("--request-version")
    parser.add_argument("--request")
    parser.add_argument("--working-directory")
    return parser


def get_file_sources(working_directory, file_sources_as_dict=None):
    from galaxy.files import ConfiguredFileSources

    file_sources = None
    if file_sources_as_dict is None:
        file_sources_path = os.path.join(working_directory, "file_sources.json")
        if os.path.exists(file_sources_path):
            file_sources_as_dict = None
            with open(file_sources_path) as f:
                file_sources_as_dict = json.load(f)
    if file_sources_as_dict is not None:
        file_sources = ConfiguredFileSources.from_dict(file_sources_as_dict)
    if file_sources is None:
        ConfiguredFileSources.from_dict(None)
    return file_sources


class UploadConfig:
    def __init__(
        self,
        request: dict[str, Any],
        registry: Registry,
        working_directory: str,
        allow_failed_collections: bool,
        file_sources_dict: Optional[dict] = None,
    ):
        self.registry = registry
        self.working_directory = working_directory
        self.allow_failed_collections = allow_failed_collections
        self.check_content = request.get("check_content", True)
        self.to_posix_lines = request.get("to_posix_lines", False)
        self.space_to_tab = request.get("space_to_tab", False)
        self.auto_decompress = request.get("auto_decompress", False)
        self.deferred = request.get("deferred", False)
        self.link_data_only, self.link_data_only_explicit = _link_data_only(request)
        self.file_sources_dict = file_sources_dict
        self._file_sources = None

        self.__workdir = os.path.abspath(working_directory)
        self.__upload_count = 0

    @property
    def file_sources(self):
        if self._file_sources is None:
            self._file_sources = get_file_sources(self.working_directory, file_sources_as_dict=self.file_sources_dict)
        return self._file_sources

    def get_option(self, item, key):
        """Return item[key] if specified otherwise use default from UploadConfig.

        This default represents the default for the whole request instead item which
        is the option for individual files.
        """
        if key in item:
            return item[key]
        else:
            return getattr(self, key)

    def __new_dataset_path(self):
        path = os.path.join(self.working_directory, f"gxupload_{self.__upload_count}")
        self.__upload_count += 1
        return path

    def ensure_in_working_directory(self, path: str, purge_source, in_place) -> str:
        if in_directory(path, self.__workdir):
            return path

        new_path = self.__new_dataset_path()
        if purge_source:
            try:
                shutil.move(path, new_path)
                # Drop .info file if it exists
                try:
                    os.remove(f"{path}.info")
                except FileNotFoundError:
                    pass
            except OSError as e:
                # We may not have permission to remove converted_path
                if e.errno != errno.EACCES:
                    raise
        else:
            shutil.copy(path, new_path)

        return new_path


def _link_data_only(has_config_dict) -> tuple[bool, bool]:
    if "link_data_only" in has_config_dict:
        link_data_only_raw = has_config_dict["link_data_only"]
        if not isinstance(link_data_only_raw, bool):
            # Allow the older string values of 'copy_files' and 'link_to_files'
            link_data_only = link_data_only_raw == "copy_files"
        else:
            link_data_only = link_data_only_raw
        link_data_only_explicit = True
    else:
        link_data_only = False
        link_data_only_explicit = False
    return link_data_only, link_data_only_explicit


if __name__ == "__main__":
    main()
