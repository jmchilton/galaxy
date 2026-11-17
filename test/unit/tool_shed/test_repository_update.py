import pytest

from galaxy.exceptions import RequestParameterInvalidException
from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.managers.repositories import create_repository
from tool_shed.util.repository_util import (
    update_validated_repository,
    validate_repository_name,
)
from tool_shed.webapp.model import (
    Repository,
    User,
)
from tool_shed_client.schema import CreateRepositoryRequest
from ._util import (
    provides_repositories_fixture,
    random_name,
    repository_fixture,
    TestToolShedApp,
    user_fixture,
)

NON_HTTP_URLS = [
    "javascript:void(0)",
    "JavaScript:void(0)",
    "data:text/plain,hi",
    "ftp://example.org/tool",
    "//example.org",
]


def _create_request(**kwds) -> CreateRepositoryRequest:
    return CreateRepositoryRequest(name=random_name(), synopsis="a tool", category_ids=[], **kwds)


@pytest.mark.parametrize("field", ["homepage_url", "remote_repository_url"])
@pytest.mark.parametrize("url", NON_HTTP_URLS)
def test_create_refuses_non_http_links(provides_repositories: ProvidesRepositoriesContext, field: str, url: str):
    with pytest.raises(RequestParameterInvalidException):
        create_repository(provides_repositories, _create_request(**{field: url}))


@pytest.mark.parametrize("field", ["homepage_url", "remote_repository_url"])
@pytest.mark.parametrize("url", NON_HTTP_URLS)
def test_update_refuses_non_http_links(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, field: str, url: str
):
    result, message = update_validated_repository(provides_repositories, new_repository, **{field: url})
    assert result is None
    assert message
    assert getattr(new_repository, field) is None


def test_create_and_update_accept_http_links(provides_repositories: ProvidesRepositoriesContext):
    repository = create_repository(
        provides_repositories,
        _create_request(homepage_url="https://example.org/tool", remote_repository_url="http://example.org/src"),
    )
    assert repository.homepage_url == "https://example.org/tool"
    result, _ = update_validated_repository(
        provides_repositories, repository, homepage_url="HTTPS://example.org/other", remote_repository_url=""
    )
    assert result is repository
    assert repository.homepage_url == "HTTPS://example.org/other"
    assert repository.remote_repository_url == ""


@pytest.mark.parametrize("name", ["newname\n", "newname\r\n", "\nnewname"])
def test_repository_names_must_match_entirely(provides_repositories: ProvidesRepositoriesContext, name: str):
    assert validate_repository_name(provides_repositories.app, name, provides_repositories.user)
    with pytest.raises(RequestParameterInvalidException):
        create_repository(provides_repositories, CreateRepositoryRequest(name=name, synopsis="a tool", category_ids=[]))


def test_rename_checks_names_in_the_owners_namespace(
    shed_app: TestToolShedApp, provides_repositories: ProvidesRepositoriesContext, new_user: User
):
    existing = repository_fixture(shed_app, new_user, random_name())
    renamed = repository_fixture(shed_app, new_user, random_name())
    original_name = renamed.name
    collaborator = provides_repositories_fixture(shed_app, user_fixture(shed_app, random_name()))
    hgweb = shed_app.hgweb_config_manager
    existing_entry = hgweb.get_entry(f"repos/{new_user.username}/{existing.name}")

    result, message = update_validated_repository(collaborator, renamed, name=existing.name)

    assert result is None
    assert message and "already" in message
    assert renamed.name == original_name
    assert hgweb.get_entry(f"repos/{new_user.username}/{existing.name}") == existing_entry


def test_update_resending_a_stored_link_still_applies(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository
):
    # Rows stored before links were checked can hold other values, and clients
    # re-send every field on each update.
    new_repository.homepage_url = "example.org/tool"
    provides_repositories.sa_session.commit()

    result, message = update_validated_repository(
        provides_repositories, new_repository, homepage_url="example.org/tool", description="new synopsis"
    )

    assert result is new_repository, message
    assert new_repository.description == "new synopsis"
