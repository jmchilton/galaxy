import io
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest

from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.util import (
    hg_util,
    repository_content_util,
)
from tool_shed.webapp.model import Repository
from ._util import upload_directories_to_repository

HOLD_LOCK = """
import fcntl, sys, time
lock_file = open(sys.argv[1], "a")
fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
print("locked", flush=True)
time.sleep(60)
"""


def _write_tar(path: Path, name: str) -> str:
    content = b"content\n"
    with tarfile.open(path, "w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return str(path)


class _RecordingCommit:
    """Stands in for the commit step, holding the first caller until released."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.first_entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, app, host, username, repository, full_path, filenames_in_archive, *args, **kwd):
        name = filenames_in_archive[0]
        self.calls.append(("enter", name))
        if len(self.calls) == 1:
            self.first_entered.set()
            self.release.wait(30)
        self.calls.append(("exit", name))
        return False, "not committed", [], "", 0, 0


class _UploadThread(threading.Thread):
    def __init__(self, trans: ProvidesRepositoriesContext, repository: Repository, tar_path: str):
        super().__init__(daemon=True)
        self.trans = trans
        self.repository = repository
        self.tar_path = tar_path
        assert trans.user and trans.user.username
        self.username: str = trans.user.username
        self.error: BaseException | None = None

    def run(self):
        try:
            repository_content_util.upload_tar(
                self.trans, self.username, self.repository, self.tar_path, "upload", dry_run=False
            )
        except BaseException as e:
            self.error = e


@pytest.fixture
def recording_commit(monkeypatch) -> _RecordingCommit:
    recorder = _RecordingCommit()
    monkeypatch.setattr(repository_content_util, "handle_directory_changes", recorder)
    discard_working_changes = hg_util.discard_working_changes

    def recording_discard(repo_path, added_paths):
        # Recorded once the cleanup has finished, so it must come before the next upload starts.
        discard_working_changes(repo_path, added_paths)
        recorder.calls.append(("discarded", added_paths[0]))

    monkeypatch.setattr(hg_util, "discard_working_changes", recording_discard)
    return recorder


def test_uploads_to_one_repository_run_one_at_a_time(
    provides_repositories: ProvidesRepositoriesContext,
    new_repository: Repository,
    recording_commit: _RecordingCommit,
    tmp_path: Path,
):
    repo_path = Path(new_repository.repo_path(provides_repositories.app))
    first = _UploadThread(provides_repositories, new_repository, _write_tar(tmp_path / "a.tar", "a.txt"))
    second = _UploadThread(provides_repositories, new_repository, _write_tar(tmp_path / "b.tar", "b.txt"))
    first.start()
    assert recording_commit.first_entered.wait(30)
    second.start()
    second.join(0.5)
    # The second upload has not started extracting while the first is still working.
    assert recording_commit.calls == [("enter", "a.txt")]
    assert not (repo_path / "b.txt").exists()
    recording_commit.release.set()
    first.join(30)
    second.join(30)
    assert not first.is_alive() and not second.is_alive()
    assert first.error is None and second.error is None
    assert recording_commit.calls == [
        ("enter", "a.txt"),
        ("exit", "a.txt"),
        ("discarded", "a.txt"),
        ("enter", "b.txt"),
        ("exit", "b.txt"),
        ("discarded", "b.txt"),
    ]


def test_upload_waits_for_another_process_and_resumes_when_it_exits(
    provides_repositories: ProvidesRepositoriesContext,
    new_repository: Repository,
    recording_commit: _RecordingCommit,
    tmp_path: Path,
):
    repo_path = new_repository.repo_path(provides_repositories.app)
    recording_commit.release.set()
    holder = subprocess.Popen(
        [sys.executable, "-I", "-c", HOLD_LOCK, hg_util.upload_lock_path(repo_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        upload = _UploadThread(provides_repositories, new_repository, _write_tar(tmp_path / "a.tar", "a.txt"))
        upload.start()
        upload.join(0.5)
        assert upload.is_alive()
        assert recording_commit.calls == []
    finally:
        # The holder never releases the lock itself; the kernel drops it when the process dies.
        holder.kill()
        holder.wait()
    upload.join(30)
    assert not upload.is_alive()
    assert upload.error is None
    assert recording_commit.calls == [("enter", "a.txt"), ("exit", "a.txt"), ("discarded", "a.txt")]


def test_upload_lock_is_not_part_of_the_working_copy(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository
):
    upload_directories_to_repository(provides_repositories, new_repository, "column_maker")
    repo_path = new_repository.repo_path(provides_repositories.app)
    assert Path(hg_util.upload_lock_path(repo_path)).exists()
    status = subprocess.check_output(["hg", "status", "--unknown", "--ignored"], cwd=repo_path, text=True)
    assert status == ""
