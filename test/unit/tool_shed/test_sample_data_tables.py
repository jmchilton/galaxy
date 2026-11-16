from pathlib import Path

import pytest

import galaxy.tools.data
from galaxy.util import requests as galaxy_requests
from tool_shed.context import ProvidesRepositoriesContext
from tool_shed.managers.repositories import reset_metadata_on_repository
from tool_shed.util import hg_util
from tool_shed.webapp.model import Repository
from ._util import (
    TestToolShedApp,
    upload_directories_to_repository,
)

REFGENIE_TABLE_CONF = """<tables>
    <table name="sample_fasta_indexes" type="refgenie" asset="fasta">
        <file path="tool-data/refgenie.yml" />
        <field name="value" template="true">${__REFGENIE_UUID__}</field>
        <field name="name" template="true">${__REFGENIE_GENOME__}</field>
    </table>
</tables>
"""

REFGENIE_YML = """config_version: 0.4
genome_folder: {genome_folder}
genome_servers:
 - http://127.0.0.1:9
genomes:
  2230c535660fb4774114bfa966a62f823fdb6d21acf138d4:
    aliases:
      - samplegenome
    assets:
      fasta:
        default_tag: default
        tags:
          default:
            asset_path: fasta
            asset_digest: 4eb430296bc02ed7e4006624f1d5ac53
            seek_keys:
              fasta: samplegenome.fa
"""

URL_TABLE_CONF = """<tables>
    <table name="sample_url_indexes" comment_char="#">
        <columns>value, path</columns>
        <file url="http://127.0.0.1:9/sample_url_indexes.loc" />
        <file path="tool-data/sample_url_indexes.loc" />
    </table>
</tables>
"""

TOOL_XML = """<tool id="sample_refgenie_tool" name="sample_refgenie_tool" version="1.0">
    <command>echo $index</command>
    <inputs>
        <param name="index" type="select" label="Index">
            <options from_data_table="sample_fasta_indexes" />
        </param>
    </inputs>
    <outputs>
        <data name="output" format="txt" />
    </outputs>
</tool>
"""

TABULAR_TABLE_CONF = """<tables>
    <table name="sample_indexes" comment_char="#">
        <columns>value, path</columns>
        <file path="tool-data/sample_indexes.loc" />
    </table>
</tables>
"""


@pytest.fixture
def template_calls(monkeypatch):
    calls: list[str] = []

    def spy(template_text, *args, **kwargs):
        calls.append(template_text)
        return ""

    monkeypatch.setattr(galaxy.tools.data, "fill_template", spy)
    return calls


@pytest.fixture
def url_requests(monkeypatch):
    calls: list[str] = []

    def spy(url, *args, **kwargs):
        calls.append(url)
        raise OSError("no network in tests")

    monkeypatch.setattr(galaxy_requests, "get", spy)
    return calls


def _load(shed_app: TestToolShedApp, tmp_path: Path, table_conf: str):
    conf = tmp_path / "tool_data_table_conf.xml.sample"
    conf.write_text(table_conf)
    return shed_app.tool_data_tables.add_new_entries_from_config_file(
        config_filename=conf,
        tool_data_path=shed_app.config.tool_data_path,
        shed_tool_data_table_config=shed_app.config.shed_tool_data_table_config,
        persist=False,
    )


def test_refgenie_tables_are_not_loaded(shed_app: TestToolShedApp, tmp_path: Path, template_calls):
    tool_data_path = Path(shed_app.config.tool_data_path)
    (tool_data_path / "refgenie.yml").write_text(REFGENIE_YML.format(genome_folder=tmp_path))

    table_elems, error_message = _load(shed_app, tmp_path, REFGENIE_TABLE_CONF)

    assert "Unknown data table type 'refgenie'" in error_message
    assert table_elems == []
    assert "sample_fasta_indexes" not in shed_app.tool_data_tables.data_tables
    assert template_calls == []


def test_url_table_files_are_not_fetched(shed_app: TestToolShedApp, tmp_path: Path, url_requests):
    tool_data_path = Path(shed_app.config.tool_data_path)
    (tool_data_path / "sample_url_indexes.loc").write_text("hg19\t/data/hg19\n")

    _, error_message = _load(shed_app, tmp_path, URL_TABLE_CONF)

    assert not error_message
    assert url_requests == []
    assert shed_app.tool_data_tables["sample_url_indexes"].get_fields() == [["hg19", "/data/hg19"]]


def test_tabular_tables_still_load(shed_app: TestToolShedApp, tmp_path: Path):
    tool_data_path = Path(shed_app.config.tool_data_path)
    (tool_data_path / "sample_indexes.loc").write_text("# comment\nhg19\t/data/hg19\n")

    table_elems, error_message = _load(shed_app, tmp_path, TABULAR_TABLE_CONF)

    assert not error_message
    assert len(table_elems) == 1
    assert shed_app.tool_data_tables["sample_indexes"].get_fields() == [["hg19", "/data/hg19"]]


def test_metadata_does_not_render_sample_table_templates(
    provides_repositories: ProvidesRepositoriesContext, new_repository: Repository, tmp_path: Path, template_calls
):
    upload_directories_to_repository(provides_repositories, new_repository, "column_maker")
    # Commit straight to the repository, the way a push would, rather than through an upload.
    repo_path = Path(new_repository.repo_path(provides_repositories.app))
    (repo_path / "tool-data").mkdir()
    (repo_path / "sample_refgenie_tool.xml").write_text(TOOL_XML)
    (repo_path / "tool_data_table_conf.xml.sample").write_text(REFGENIE_TABLE_CONF)
    (repo_path / "tool-data" / "refgenie.yml.sample").write_text(REFGENIE_YML.format(genome_folder=tmp_path))
    hg_util.add_changeset(repo_path, ".")
    hg_util.commit_changeset(repo_path, ".", "pusher", "add a data table")

    encoded_id = provides_repositories.app.security.encode_id(new_repository.id)
    reset_metadata_on_repository(provides_repositories, encoded_id)

    assert template_calls == []
