import pytest

from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.managers import repositories as repository_manager
from tool_shed.managers.tools import tool_source_for
from tool_shed.util import hg_util
from tool_shed.webapp.model import Repository
from ._util import upload_directories_to_repository


@pytest.fixture
def column_maker(provides_repositories: ProvidesRepositoriesContext, new_repository: Repository) -> Repository:
    upload_directories_to_repository(provides_repositories, new_repository, "column_maker")
    assert len(new_repository.downloadable_revisions) == 3
    return new_repository


def _reset(provides_repositories: ProvidesRepositoriesContext, repository: Repository, dry_run: bool = False):
    encoded_id = provides_repositories.app.security.encode_id(repository.id)
    return repository_manager.reset_metadata_on_repository(provides_repositories, encoded_id, dry_run=dry_run)


def test_reset_clones_the_repository_directory(
    provides_repositories: ProvidesRepositoriesContext, column_maker: Repository
):
    # The unit test context's hostname is not a URL hg can clone from, so this
    # only succeeds when the reset reads the repository from disk.
    response = _reset(provides_repositories, column_maker)
    assert response.status == "ok"
    assert len(column_maker.downloadable_revisions) == 3


@pytest.mark.parametrize("dry_run", [False, True])
def test_failed_clone_keeps_metadata(
    provides_repositories: ProvidesRepositoriesContext, column_maker: Repository, monkeypatch, dry_run: bool
):
    monkeypatch.setattr(hg_util, "clone_repository", lambda *args, **kwargs: (False, "clone failed"))
    response = _reset(provides_repositories, column_maker, dry_run=dry_run)
    assert response.status == "error"
    provides_repositories.sa_session.expire_all()
    assert len(column_maker.downloadable_revisions) == 3


def test_tool_source_clones_the_repository_directory(
    provides_repositories: ProvidesRepositoriesContext, column_maker: Repository
):
    assert column_maker.user is not None
    trs_tool_id = f"{column_maker.user.username}~{column_maker.name}~Add_a_column1"
    tool_source = tool_source_for(provides_repositories, trs_tool_id, "1.2.0")[0]
    assert tool_source.parse_id() == "Add_a_column1"
