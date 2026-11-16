import pytest

from galaxy.exceptions import (
    ObjectNotFound,
    RequestParameterInvalidException,
)
from tool_shed.managers.repositories import add_allow_push_user
from tool_shed.util import hg_util
from tool_shed.webapp.model import (
    Repository,
    User,
)
from ._util import (
    random_name,
    TestToolShedApp,
    user_fixture,
)


def _hgrc(repository: Repository) -> str:
    with open(hg_util.get_hgrc_path(repository.repo_path())) as fh:
        return fh.read()


def test_add_allow_push_user(shed_app: TestToolShedApp, new_repository: Repository):
    collaborator = user_fixture(shed_app, random_name())
    assert collaborator.username
    assert collaborator.username in add_allow_push_user(shed_app, new_repository, collaborator.username)
    assert shed_app.security_agent.can_push(collaborator, new_repository)


def test_add_allow_push_unknown_user(shed_app: TestToolShedApp, new_repository: Repository):
    before = _hgrc(new_repository)
    with pytest.raises(ObjectNotFound):
        add_allow_push_user(shed_app, new_repository, f"{random_name()}\nother")
    assert _hgrc(new_repository) == before


def test_add_allow_push_deleted_user(shed_app: TestToolShedApp, new_repository: Repository):
    collaborator = user_fixture(shed_app, random_name())
    collaborator.deleted = True
    shed_app.model.session.commit()
    assert collaborator.username
    with pytest.raises(ObjectNotFound):
        add_allow_push_user(shed_app, new_repository, collaborator.username)
    assert not shed_app.security_agent.can_push(collaborator, new_repository)


@pytest.mark.parametrize(
    "username",
    [
        "pusher\nother",
        "pusher\r\nother",
        "pusher\n",
        "pusher,other",
        "Pusher",
        "",
    ],
)
def test_set_allow_push_rejects_invalid_usernames(new_repository: Repository, new_user: User, username: str):
    before = _hgrc(new_repository)
    with pytest.raises(RequestParameterInvalidException):
        new_repository.set_allow_push([username])
    assert _hgrc(new_repository) == before
