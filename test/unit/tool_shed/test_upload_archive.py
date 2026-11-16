import io
import tarfile
from pathlib import Path

import pytest

from galaxy.exceptions import InternalServerError
from galaxy.util.compression_utils import CompressedFile
from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.util.commit_util import check_archive
from tool_shed.webapp.model import Repository
from ._util import (
    upload,
    upload_directories_to_repository,
)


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
