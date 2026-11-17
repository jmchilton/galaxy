from pathlib import Path

import pytest

from tool_shed.util.hgweb_config import HgWebConfigManager


@pytest.fixture
def manager(tmp_path: Path) -> HgWebConfigManager:
    manager = HgWebConfigManager()
    manager.hgweb_config_dir = str(tmp_path)
    manager.hgweb_repo_prefix = "repos/"
    manager.add_entry("repos/owner/existing", "files/000/repo_1")
    return manager


@pytest.mark.parametrize(
    "lhs", ["repos/owner/name\n", "repos/owner/na\rme", "repos/owner/na\x00me", "repos/owner/\x7fname"]
)
def test_add_entry_refuses_control_characters(manager: HgWebConfigManager, lhs: str):
    before = Path(manager.hgweb_config).read_text()
    with pytest.raises(ValueError):
        manager.add_entry(lhs, "files/000/repo_2")
    assert Path(manager.hgweb_config).read_text() == before


def test_add_entry_refuses_control_characters_in_path(manager: HgWebConfigManager):
    before = Path(manager.hgweb_config).read_text()
    with pytest.raises(ValueError):
        manager.add_entry("repos/owner/name", "files/000/repo_2\nother = x")
    assert Path(manager.hgweb_config).read_text() == before


def test_change_entry_refuses_control_characters(manager: HgWebConfigManager):
    before = Path(manager.hgweb_config).read_text()
    with pytest.raises(ValueError):
        manager.change_entry("repos/owner/existing", "repos/owner/renamed\n", "files/000/repo_1")
    assert Path(manager.hgweb_config).read_text() == before
    assert manager.get_entry("repos/owner/existing") == "files/000/repo_1"


def test_entries_are_still_written(manager: HgWebConfigManager):
    manager.add_entry("repos/owner/other", "files/000/repo_2")
    manager.change_entry("repos/owner/existing", "repos/owner/renamed", "files/000/repo_1")
    assert manager.get_entry("repos/owner/other") == "files/000/repo_2"
    assert manager.get_entry("repos/owner/renamed") == "files/000/repo_1"
