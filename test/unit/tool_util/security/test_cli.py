"""``python -m galaxy.tool_util.security``: the text and JSON output of the review's command line."""

import json

import pytest

from galaxy.tool_util.security.__main__ import main

TOOL = """<tool id="cli_tool" name="CLI tool" version="2.0" profile="24.0">
  <command><![CDATA[
python '$__tool_directory__/script.py' '$word' > '$out' &&
echo $other >> '$out'
  ]]></command>
  <inputs>
    <param name="word" type="text"/>
    <param name="other" type="text"><sanitizer sanitize="false"/></param>
  </inputs>
  <outputs><data name="out" format="txt"/></outputs>
</tool>
"""


@pytest.fixture
def tool_path(tmp_path):
    path = tmp_path / "cli_tool.xml"
    path.write_text(TOOL)
    return str(path)


def test_text_output_lists_the_findings_most_severe_first(tool_path, capsys):
    assert main([tool_path]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"{tool_path} (cli_tool")
    assert lines[1].split()[:3] == ["HIGH", "shell-injection", "command:3"]
    assert lines[2].split()[:3] == ["LOW", "option-injection", "command:2"]
    assert len(lines) == 3


def test_min_severity_leaves_out_lower_findings(tool_path, capsys):
    main(["--min-severity", "high", tool_path])
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines[1:]] == ["HIGH"]


def test_json_output_has_one_report_per_path(tool_path, capsys):
    main(["--json", tool_path])
    reports = json.loads(capsys.readouterr().out)
    report = reports[tool_path]
    assert report["tool_id"] == "cli_tool"
    assert report["max_severity"] == "high"
    assert [(f["rule"], f["severity"], f["expr"]) for f in report["findings"]] == [
        ("shell-injection", "high", "$other"),
        ("option-injection", "low", "$word"),
    ]
