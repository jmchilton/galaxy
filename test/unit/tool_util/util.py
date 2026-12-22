import json
from contextlib import contextmanager
from os import environ
from typing import (
    Any,
)

import pytest
import requests

external_dependency_management = pytest.mark.external_dependency_management


class FakeQuaySession(requests.Session):
    """Serve the Quay API for one repository from a ``{tag: architectures}`` mapping.

    Architectures (e.g. ``["amd64", "arm/v7"]``) make a tag a manifest list, ``None`` a single
    image that doesn't report its platform. Requested manifests are recorded by tag.
    """

    def __init__(self, tags: dict[str, list[str] | None]) -> None:
        super().__init__()
        self.tags = tags
        self.manifest_requests: list[str] = []

    def get(self, url, **kwargs) -> requests.Response:
        data: dict[str, Any]
        if "/manifest/" in str(url):
            tag = str(url).rsplit("/", 1)[1]
            self.manifest_requests.append(tag)
            manifests = []
            for name in self.tags[tag] or []:
                architecture, _, variant = name.partition("/")
                platform = {"os": "linux", "architecture": architecture}
                if variant:
                    platform["variant"] = variant
                manifests.append({"platform": platform})
            data = {
                "is_manifest_list": self.tags[tag] is not None,
                "manifest_data": json.dumps({"manifests": manifests}),
            }
        else:
            # Use the tag itself as the digest, so manifest requests can be traced back to it.
            data = {"tags": {tag: {"name": tag, "manifest_digest": tag} for tag in self.tags}}
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(data).encode()
        return response


def dict_verify_each(target_dict: dict, expectations: list[Any]):
    assert_json_encodable(target_dict)
    for path, expectation in expectations:
        exception = target_dict.get("exception")
        assert not exception, f"Test failed to generate with exception {exception}"
        dict_verify(target_dict, path, expectation)


def dict_verify(target_dict: dict, expectation_path: list[Any], expectation: Any):
    rest = target_dict
    for path_part in expectation_path:
        rest = rest[path_part]
    assert rest == expectation, f"{rest} != {expectation} for {expectation_path}"


def assert_json_encodable(as_dict: dict):
    json.dumps(as_dict)


@contextmanager
def modify_environ(values, keys_to_remove=None):
    """
    Modify the environment for a test, adding/updating values in dict `values` and
    removing any environment variables mentioned in list `keys_to_remove`.
    """
    old_environ = environ.copy()
    try:
        if values:
            environ.update(values)
        if keys_to_remove:
            for key in keys_to_remove:
                if key in environ:
                    del environ[key]
        yield
    finally:
        environ.clear()
        environ.update(old_environ)
