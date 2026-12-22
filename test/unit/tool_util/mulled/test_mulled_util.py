import pytest

from galaxy.tool_util.deps.container_resolvers import ResolutionCache
from galaxy.tool_util.deps.mulled import util
from galaxy.tool_util.deps.mulled.util import (
    build_target,
    find_remote_mulled_name,
    get_files_from_conda_package,
    parse_tag,
    quay_manifest_platforms,
    quay_repositories,
    quay_tag_metadata,
    select_mulled_v2_tag,
    select_single_package_tag,
    v2_image_name,
    version_sorted,
)
from galaxy.util.unittest_utils import (
    skip_if_quay_down,
    skip_on_network_error,
)
from ..util import (
    external_dependency_management,
    FakeQuaySession,
)

BWA_SAMTOOLS = [build_target("bwa", version="0.7.17"), build_target("samtools", version="1.17")]
BWA_SAMTOOLS_REPO, BWA_SAMTOOLS_HASH = v2_image_name(BWA_SAMTOOLS).split(":")


def test_quay_repositories_paginates(mocker):
    first_page = mocker.Mock()
    first_page.json.return_value = {
        "repositories": [{"name": "bwa"}],
        "next_page": "page-2",
    }
    second_page = mocker.Mock()
    second_page.json.return_value = {"repositories": [{"name": "samtools"}]}
    get = mocker.patch("galaxy.tool_util.deps.mulled.util.requests.get", side_effect=[first_page, second_page])

    assert quay_repositories("biocontainers") == ["bwa", "samtools"]
    assert get.call_args_list[0].kwargs["params"] == {"public": "true", "namespace": "biocontainers"}
    assert get.call_args_list[1].kwargs["params"]["next_page"] == "page-2"
    first_page.raise_for_status.assert_called_once_with()
    second_page.raise_for_status.assert_called_once_with()


@pytest.mark.parametrize(
    "tags,tag",
    [
        (["2.22--he941832_1", "2.22--he860b03_2", "2.22--hdbcaa40_3"], "2.22--hdbcaa40_3"),
        (["1.1.2--py27_0", "1.1.2--py36_0", "1.1.2--py35_0"], "1.1.2--py36_0"),
        (
            ["6725cda82000b8e514baddcbf8c2dce054e3f797-1", "6725cda82000b8e514baddcbf8c2dce054e3f797-0"],
            "6725cda82000b8e514baddcbf8c2dce054e3f797-1",
        ),
        (["python:3.5", "python:3.7", "python:3.7--2"], "python:3.7--2"),
    ],
)
def test_version_sorted(tags, tag):
    assert version_sorted(tags)[0] == tag


# --- shared tag selectors (pure, no network) --------------------------------


def test_select_single_package_tag_exact():
    tags = ["1.17--h0_0", "1.16--h0_0"]
    assert select_single_package_tag(tags, "1.16") == ("1.16--h0_0", True)


def test_select_single_package_tag_no_exact_no_fallback():
    assert select_single_package_tag(["1.17--h0_0"], "9.9") == (None, False)


def test_select_single_package_tag_no_exact_with_fallback():
    assert select_single_package_tag(["1.17--h0_0"], "9.9", allow_newest_fallback=True) == ("1.17--h0_0", False)


def test_select_single_package_tag_no_version_requires_fallback():
    assert select_single_package_tag(["1.17--h0_0"], None) == (None, False)
    assert select_single_package_tag(["1.17--h0_0"], None, allow_newest_fallback=True) == ("1.17--h0_0", False)


def test_select_single_package_tag_empty():
    assert select_single_package_tag([], "1.0") == (None, False)


def test_parse_tag_platform_suffix():
    parsed = parse_tag("0.2.7--h84a7dbf_12-arm64")
    assert str(parsed.version) == "0.2.7"
    assert str(parsed.build_string) == "h84a7dbf_12"
    assert parsed.build_number == 12


def test_select_mulled_v2_tag_exact():
    tags = ["abc123-1", "abc123-0", "def456-0"]
    assert select_mulled_v2_tag(tags, "abc123") == ("abc123-1", True)


def test_select_mulled_v2_tag_no_match_no_fallback():
    assert select_mulled_v2_tag(["def456-0"], "abc123") == (None, False)


def test_select_mulled_v2_tag_no_match_with_fallback():
    assert select_mulled_v2_tag(["def456-0"], "abc123", allow_newest_fallback=True) == ("def456-0", False)


def test_select_mulled_v2_tag_no_version_hash_is_newest_exact():
    # No version-hash (v1 / unversioned): the newest tag is the canonical match.
    assert select_mulled_v2_tag(["def456-0"], None) == ("def456-0", True)


def test_select_mulled_v2_tag_empty():
    assert select_mulled_v2_tag([], "abc123") == (None, False)


# --- find_remote_mulled_name (network faked) --------------------------------


NGMLR_BUILDS: dict[str, list[str] | None] = {
    "0.2.6--0": None,
    "0.2.7--h9a82719_3": None,
    "0.2.7--h84a7dbf_12": ["arm64"],
    "0.2.7--h84a7dbf_12-arm64": None,
    "0.2.7--h3be2455_12": ["amd64"],
    "0.2.7--h3be2455_12-amd64": None,
}
NGMLR_TAGS = {"0.2.7": ["amd64", "arm64", "arm/v7"], **NGMLR_BUILDS}


@pytest.fixture
def quay_repos(monkeypatch):
    monkeypatch.setattr(util, "quay_repositories", lambda namespace: ["ngmlr", BWA_SAMTOOLS_REPO])


def _find_ngmlr(session, target_platform=None, resolution_cache=None):
    if resolution_cache is None:
        resolution_cache = ResolutionCache()
    return find_remote_mulled_name(
        [build_target("ngmlr", version="0.2.7")],
        "biocontainers",
        resolution_cache=resolution_cache,
        session=session,
        target_platform=target_platform,
    )


@pytest.mark.parametrize("target_platform", ["linux/amd64", "linux/arm64", "linux/arm/v7"])
def test_find_remote_prefers_multi_arch_version_tag(quay_repos, target_platform):
    assert _find_ngmlr(FakeQuaySession(NGMLR_TAGS), target_platform) == ("ngmlr:0.2.7", True)


def test_find_remote_prefers_build_over_single_image_version_tag(quay_repos):
    session = FakeQuaySession({"0.2.7": None, "0.2.7--h9a82719_3": None})
    assert _find_ngmlr(session, "linux/amd64") == ("ngmlr:0.2.7--h9a82719_3", True)


@pytest.mark.parametrize(
    "target_platform,tag",
    [
        ("linux/amd64", "0.2.7--h3be2455_12"),
        ("linux/arm64", "0.2.7--h84a7dbf_12"),
        ("linux/arm64/v8", "0.2.7--h84a7dbf_12"),
    ],
)
def test_find_remote_picks_build_for_platform(quay_repos, target_platform, tag):
    assert _find_ngmlr(FakeQuaySession(NGMLR_BUILDS), target_platform) == (f"ngmlr:{tag}", True)


@pytest.mark.parametrize("machine,tag", [("x86_64", "0.2.7--h3be2455_12"), ("aarch64", "0.2.7--h84a7dbf_12")])
def test_find_remote_defaults_to_host_platform(quay_repos, monkeypatch, machine, tag):
    monkeypatch.setattr("platform.machine", lambda: machine)
    assert _find_ngmlr(FakeQuaySession(NGMLR_BUILDS)) == (f"ngmlr:{tag}", True)


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_find_remote_mulled_v2_picks_build_for_platform(quay_repos, arch):
    session = FakeQuaySession({f"{BWA_SAMTOOLS_HASH}-0-amd64": None, f"{BWA_SAMTOOLS_HASH}-0-arm64": None})
    match = find_remote_mulled_name(
        BWA_SAMTOOLS,
        "biocontainers",
        resolution_cache=ResolutionCache(),
        session=session,
        target_platform=f"linux/{arch}",
    )
    assert match == (f"{BWA_SAMTOOLS_REPO}:{BWA_SAMTOOLS_HASH}-0-{arch}", True)


def test_find_remote_only_inspects_requested_version(quay_repos):
    session = FakeQuaySession(NGMLR_BUILDS)
    assert _find_ngmlr(session, "linux/amd64")
    assert "0.2.6--0" not in session.manifest_requests


def test_find_remote_caches_single_image_manifests(quay_repos):
    session = FakeQuaySession({"0.2.7--h9a82719_3": None})
    resolution_cache = ResolutionCache()
    for _ in range(2):
        assert _find_ngmlr(session, "linux/amd64", resolution_cache) == ("ngmlr:0.2.7--h9a82719_3", True)
    assert session.manifest_requests == ["0.2.7--h9a82719_3"]


def test_find_remote_single_exact(monkeypatch):
    monkeypatch.setattr(util, "mulled_tags_for", lambda *a, **k: ["1.17--h0_0", "1.16--h0_0"])
    match = find_remote_mulled_name([build_target("samtools", version="1.17")], "biocontainers")
    assert match == ("samtools:1.17--h0_0", True)


def test_find_remote_single_no_fallback_returns_none(monkeypatch):
    monkeypatch.setattr(util, "mulled_tags_for", lambda *a, **k: ["1.17--h0_0"])
    # exact-only (resolver semantics): a missing version yields no match.
    assert find_remote_mulled_name([build_target("samtools", version="9.9")], "biocontainers") is None


def test_find_remote_single_newest_fallback(monkeypatch):
    monkeypatch.setattr(util, "mulled_tags_for", lambda *a, **k: ["1.17--h0_0", "1.16--h0_0"])
    match = find_remote_mulled_name(
        [build_target("samtools", version="9.9")], "biocontainers", allow_newest_fallback=True
    )
    assert match == ("samtools:1.17--h0_0", False)


def test_find_remote_multi_exact(monkeypatch):
    targets = [build_target("bwa", version="0.7.17"), build_target("samtools", version="1.17")]
    repo, version_hash = v2_image_name(targets).split(":", 1)

    def fake_tags(namespace, image, **k):
        return [f"{version_hash}-0"] if image == repo else []

    monkeypatch.setattr(util, "mulled_tags_for", fake_tags)
    match = find_remote_mulled_name(targets, "biocontainers")
    assert match == (f"{repo}:{version_hash}-0", True)


def test_find_remote_multi_no_match_returns_none(monkeypatch):
    targets = [build_target("bwa", version="0.7.17"), build_target("samtools", version="1.17")]
    monkeypatch.setattr(util, "mulled_tags_for", lambda *a, **k: ["unrelated-0"])
    assert find_remote_mulled_name(targets, "biocontainers") is None
    match = find_remote_mulled_name(targets, "biocontainers", allow_newest_fallback=True)
    assert match is not None and match.exact is False


@external_dependency_management
@skip_if_quay_down
@pytest.mark.parametrize("target_platform", ["linux/amd64", "linux/arm64"])
def test_find_remote_live_quay(target_platform):
    tags = quay_tag_metadata("biocontainers", "ngmlr")
    platforms = quay_manifest_platforms("biocontainers", "ngmlr", tags["0.2.7"]["manifest_digest"])
    assert platforms and target_platform in platforms
    match = find_remote_mulled_name(
        [build_target("ngmlr", version="0.2.7")], "biocontainers", target_platform=target_platform
    )
    assert match and match.exact


@external_dependency_management
@skip_on_network_error
def test_get_files_from_conda_package():
    content_dict = get_files_from_conda_package(
        "https://anaconda.org/conda-forge/chopin2/1.0.6/download/noarch/chopin2-1.0.6-pyhd8ed1ab_0.tar.bz2",
        ["info/recipe/meta.yaml"],
    )
    assert "info/recipe/meta.yaml" in content_dict, content_dict
    assert isinstance(content_dict["info/recipe/meta.yaml"], bytes)
    content_dict = get_files_from_conda_package(
        "https://anaconda.org/conda-forge/chopin2/1.0.7/download/noarch/chopin2-1.0.7-pyhd8ed1ab_1.conda",
        ["info/about.json", "info/recipe/meta.yaml", "foo/bar"],
    )
    assert sorted(content_dict.keys()) == ["info/about.json", "info/recipe/meta.yaml"], content_dict
