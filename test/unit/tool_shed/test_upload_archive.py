import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from galaxy.exceptions import InternalServerError
from galaxy.util.compression_utils import CompressedFile
from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.test.base.populators import repo_files
from tool_shed.util import hg_util
from tool_shed.util.commit_util import check_archive
from tool_shed.webapp.model import Repository
from ._util import (
    upload,
    upload_directories_to_repository,
)

BAD_TABLE_CONF = b"""<tables>
    <table name="sample_indexes" type="not_a_table_type">
        <columns>value, path</columns>
        <file path="tool-data/sample.loc" />
    </table>
</tables>
"""


def _add_file(tar: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    tar.addfile(info, io.BytesIO(content))


def _add_link(tar: tarfile.TarFile, name: str, target: str, type: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.type = type
    info.linkname = target
    tar.addfile(info)


def _write_tar(path: Path, build) -> Path:
    with tarfile.open(path, "w") as tar:
        build(tar)
    return path


def _check(repository: Repository, path: Path):
    with CompressedFile.open_tar(str(path)) as tar:
        return check_archive(repository, tar)


def test_check_archive_accepts_plain_files(new_repository: Repository, tmp_path: Path):
    def build(tar):
        _add_file(tar, "tool.xml", b"<tool/>")
        _add_file(tar, "test-data/input.txt", b"1\n")

    results = _check(new_repository, _write_tar(tmp_path / "ok.tar", build))
    assert not results.invalid
    assert [m.name for m in results.valid] == ["tool.xml", "test-data/input.txt"]


@pytest.mark.parametrize("link_type", [tarfile.LNKTYPE, tarfile.SYMTYPE])
def test_check_archive_rejects_links(new_repository: Repository, tmp_path: Path, link_type: bytes):
    def build(tar):
        _add_file(tar, "tool.xml", b"<tool/>")
        _add_link(tar, "copy.xml", "tool.xml", link_type)

    results = _check(new_repository, _write_tar(tmp_path / "links.tar", build))
    assert [m.name for m in results.invalid] == ["copy.xml"]


def test_check_archive_rejects_duplicate_names(new_repository: Repository, tmp_path: Path):
    def build(tar):
        _add_file(tar, "tool.xml", b"<tool/>")
        _add_file(tar, "./tool.xml", b"<tool id='other'/>")

    results = _check(new_repository, _write_tar(tmp_path / "dupes.tar", build))
    assert [m.name for m in results.invalid] == ["./tool.xml"]


def test_upload_only_changes_files_in_the_archive(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    upload_directories_to_repository(provides_repositories, new_repository, "column_maker")
    repo_path = Path(new_repository.repo_path())
    (tool_config,) = [p for p in repo_path.rglob("column_maker.xml") if ".hg" not in p.parts]
    before = tool_config.read_text()
    target = tool_config.relative_to(repo_path).as_posix()

    def build(tar):
        _add_link(tar, "copy.xml", target, tarfile.LNKTYPE)
        _add_file(tar, "copy.xml", b"<tool/>")

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "links.tar", build))
    assert tool_config.read_text() == before


@pytest.mark.parametrize("root", [".", "./", ""])
def test_upload_accepts_archives_listing_their_root(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path, root: str
):
    source = next(iter(repo_files("column_maker")))
    upload(
        provides_repositories,
        new_repository,
        _write_tar(tmp_path / "root.tar", lambda tar: tar.add(source, arcname=root)),
    )
    repo_path = Path(new_repository.repo_path(provides_repositories.app))
    assert (repo_path / "column_maker.xml").read_text() == (source / "column_maker.xml").read_text()


def _uploaded_repository(provides_repositories: ProvidesRepositoriesContext, repository: Repository) -> Path:
    upload_directories_to_repository(provides_repositories, repository, "column_maker")
    return Path(repository.repo_path(provides_repositories.app))


def _commit_directly(repo_path: Path, message: str) -> None:
    # Commit straight to the repository, the way a push would, rather than through an upload.
    hg_util.add_changeset(repo_path, ".")
    hg_util.commit_changeset(repo_path, ".", "pusher", message)


@pytest.mark.parametrize("inside_repository", [True, False])
def test_upload_refuses_to_write_through_file_symlinks(
    provides_repositories: ProvidesRepositoriesContext,
    new_repository: Repository,
    tmp_path: Path,
    inside_repository: bool,
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)
    if inside_repository:
        target = repo_path / "column_maker" / "column_maker.xml"
        (repo_path / "notes.txt").symlink_to(target.relative_to(repo_path))
    else:
        target = tmp_path / "elsewhere.txt"
        target.write_text("unchanged\n")
        (repo_path / "notes.txt").symlink_to(target)
    _commit_directly(repo_path, "add a link")
    before = target.read_text()

    def build(tar):
        _add_file(tar, "notes.txt", b"replaced\n")

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "notes.tar", build))
    assert target.read_text() == before
    assert (repo_path / "notes.txt").is_symlink()


def test_upload_refuses_to_write_through_directory_symlinks(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo_path / "docs").symlink_to(elsewhere)
    _commit_directly(repo_path, "add a link")

    def build(tar):
        _add_file(tar, "docs/notes.txt", b"replaced\n")

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "docs.tar", build))
    assert list(elsewhere.iterdir()) == []


def test_upload_refuses_to_write_under_hg_in_any_case(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)

    def build(tar):
        _add_file(tar, "column_maker/extra.txt", b"extra\n")
        _add_file(tar, ".Hg/notes.txt", b"replaced\n")

    upload(provides_repositories, new_repository, _write_tar(tmp_path / "hg.tar", build))
    assert not (repo_path / ".hg" / "notes.txt").exists()
    assert not (repo_path / ".Hg" / "notes.txt").exists()
    assert (repo_path / "column_maker" / "extra.txt").read_text() == "extra\n"


def test_refused_upload_leaves_no_pending_changes(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)
    tool_config = repo_path / "column_maker" / "column_maker.xml"
    before = tool_config.read_text()
    tip = new_repository.tip()

    def build(tar):
        _add_file(tar, "column_maker/column_maker.xml", b"<tool/>")
        _add_file(tar, "column_maker/extra.txt", b"extra\n")
        _add_file(tar, "column_maker/tool_data_table_conf.xml.sample", BAD_TABLE_CONF)

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "bad.tar", build))
    assert new_repository.tip() == tip
    assert tool_config.read_text() == before
    assert not (repo_path / "column_maker" / "extra.txt").exists()
    assert not (repo_path / "column_maker" / "tool_data_table_conf.xml.sample").exists()
    status = subprocess.check_output(["hg", "status"], cwd=repo_path, text=True)
    assert status == ""


def test_refused_first_upload_leaves_an_empty_repository(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = Path(new_repository.repo_path(provides_repositories.app))

    def build(tar):
        _add_file(tar, "extra.txt", b"extra\n")
        _add_file(tar, "tool_data_table_conf.xml.sample", BAD_TABLE_CONF)

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "bad.tar", build))
    assert new_repository.is_new()
    assert not (repo_path / "extra.txt").exists()
    status = subprocess.check_output(["hg", "status"], cwd=repo_path, text=True)
    assert status == ""


@pytest.mark.parametrize("name", ["docs/../notes.txt", "docs/../more/notes.txt", "fresh/../docs/notes.txt"])
def test_upload_refuses_parent_steps_through_symlinks(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path, name: str
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "inner").mkdir(parents=True)
    (repo_path / "docs").symlink_to(elsewhere / "inner")
    _commit_directly(repo_path, "add a link")

    def build(tar):
        _add_file(tar, "column_maker/extra.txt", b"extra\n")
        _add_file(tar, name, b"replaced\n")

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "parent.tar", build))
    assert [p.relative_to(elsewhere).as_posix() for p in elsewhere.rglob("*")] == ["inner"]
    assert not (repo_path / "notes.txt").exists()


def test_upload_drops_hgrc_files_in_any_case(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)

    def build(tar):
        _add_file(tar, "column_maker/extra.txt", b"extra\n")
        _add_file(tar, "column_maker/HGRC", b"[ui]\n")

    upload(provides_repositories, new_repository, _write_tar(tmp_path / "hgrc.tar", build))
    assert "HGRC" not in [p.name for p in (repo_path / "column_maker").iterdir()]
    assert (repo_path / "column_maker" / "extra.txt").read_text() == "extra\n"


def test_refused_upload_removes_files_hg_ignores(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path
):
    repo_path = _uploaded_repository(provides_repositories, new_repository)

    def build(tar):
        _add_file(tar, ".hgignore", b"syntax: glob\n*.txt\n")
        _add_file(tar, "column_maker/extra/notes.txt", b"extra\n")
        _add_file(tar, "column_maker/tool_data_table_conf.xml.sample", BAD_TABLE_CONF)

    with pytest.raises(InternalServerError):
        upload(provides_repositories, new_repository, _write_tar(tmp_path / "ignored.tar", build))
    assert not (repo_path / ".hgignore").exists()
    assert not (repo_path / "column_maker" / "extra").exists()
    status = subprocess.check_output(["hg", "status", "--all"], cwd=repo_path, text=True)
    assert [line for line in status.splitlines() if not line.startswith("C ")] == []
