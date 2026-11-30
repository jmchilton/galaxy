# Tool security review

Galaxy reviews the command and configfile templates of tools for places where a value a user controls can
leave the quotes or the argument it is written into: a text parameter, a collection element identifier, a
dataset name or metadata element, a group tag, a dataset's content, a user preference. Nothing from the tool is
run: the templates are compiled with Cheetah's compiler and the resulting syntax tree is analysed. A process
that prepares jobs reviews a tool when it prepares the tool's first job, and keeps the review as long as it
keeps the tool.

Before a job's command line is built, the values of the job are compared with the tool's findings. Two
options in `galaxy.yml` control what happens then:

- `tool_security_review` sets what a value may not do. Each level fails the jobs the one before it fails, and
  more:
  - `enforce_code` (the default): a value may not become code, such as starting a shell command, changing the
    program of another interpreter or the code of a configfile, or choosing the program that is run.
  - `enforce_data`: a value also stays the data it is meant to be. It may not name a path outside the job's
    directory, be read as an option, split into words that are options or paths, or change the structure of a
    data configfile. Element identifiers and dataset names that a template writes may not contain `/` or start
    with `-` or `~`.
  - `enforce_all`: a value also may not split into extra plain words or close its quotes.

  `log` only logs a warning for what `enforce_all` would fail, and `off` turns the review and the checks off.

- `tool_security_review_when_unsure`: for jobs the review cannot check, `strict` (the default) requires every
  value the job carries to be plain, and refuses every job of a tool none of whose values can be checked.
  `refuse` fails every such job, and `log` runs it and logs what `strict` would fail.

A plain value has no quotes, no `$ ; & | < > \ ( ) { } [ ] % # *`, no newline or tab, no word that starts with
`-`, and none of Galaxy's sanitizer tokens such as `__gt__`.

To see what the review finds in a tool, run

```console
$ python -m galaxy.tool_util.security path/to/tool.xml
```

The command applies Galaxy's reviewed exclusions to the files of Galaxy's own tool directories, as Galaxy
does (below), and lists the findings they match apart, under `excluded`. Add `--exclusions FILE`, once per
file, to apply other exclusions to every tool given.

## Reviewed exclusions

The review reports some findings that are false positives for a reason it can't see in the templates: a
script in the tool's directory that reads its arguments by position, a configfile that holds a single
value, a value the server builds itself. A reviewed exclusion records that judgement for one finding of one
tool version, so that no check of a job acts on it.

Galaxy ships the exclusions for its own tools in `lib/galaxy/tool_util/security/stock_exclusions.yml`, part
of `galaxy-tool-util`. It applies them to the review of each tool it loads from a file under its own `tools/`,
`lib/galaxy/tools/` or `lib/galaxy/datatypes/` directories, and not from the Tool Shed. A local tool that
reuses the id and version of one of Galaxy's tools doesn't get them. Each entry looks like this:

```yaml
exclusions:
  - tool_id: axt_to_fasta
    version: "1.0.0"
    match: {rule: option-injection, location: command, expr: "$dbkey_1"}
    reason: >-
      Positional argument to the tool's own script, which parses no options; a leading dash is read as
      data.
    reviewers:
      - {human: jmchilton, model: "Opus 5.5 High Effort"}
```

- **Tool:** `tool_id` and `version` name the tool as Galaxy does, including the version Galaxy gives a tool
  of an old profile that has none (`1.0.0`). Both are compared as exact strings, so write the version in
  quotes: an unquoted `1.0` is a number and is refused.
- **Match:** `rule`, `location` and `expr` are compared exactly with the fields of the same names in the
  review's findings, as `--json` prints them. Severity, line and context are not part of the match. An
  entry matches every finding of that tool version with those three values. The review reports the places
  where a template writes the same value in the same kind of place as one finding (its `line` and
  `more_lines`), and the places of different kinds as findings of their own, so an entry can match several
  places.
- **Reason:** required. It says what the reviewer checked.
- **Reviewers:** optional, for tracking only. Each is a person who signed off on the entry: `human`, a
  GitHub login, and optionally `model`, the model and effort they ran to do the review. Galaxy honours every
  valid entry, with or without reviewers.

Only a vulnerability finding whose values can't close the quotes they are written in can be excluded. A
quote that one value closes flips the quoting of every other value its template writes, which no exclusion
of one finding can account for, and a capability finding (code the template runs, reflection, a sanitizer
turned off) changes how the review reads the whole tool. An entry that matches any other finding leaves it
where it is.

A file that doesn't validate (a missing reason, a reviewer without `human` or with another key, an
unknown key, a name with spaces around it, an entry listed twice) is refused. If Galaxy's own file doesn't
load, Galaxy doesn't start while the review is on.

An exclusion never hides a finding. The review moves each finding an entry matches from its findings to
its excluded findings, with the entry's reason and any reviewers:

- the command prints them in a section of their own, and `--json` lists them under `excluded`, each with
  its `exclusion`;
- Galaxy logs each one when it reviews the tool, next to the summary of the other findings;
- the review's highest severity leaves them out.

No check of a job acts on an excluded finding: its values aren't refused for what it says, and it doesn't
make the job's values unsure, which would call for the strict check. Everything else the review found
stays: the other findings, what each template writes (a stray quote of another value still frees the
excluded value, `stray-quote`), and the template-wide reasons for the strict check (parts of a template that
weren't analysed, text sent to a shell, rewrites).

Galaxy's unit tests review each stock tool an entry names. They fail when the entry names a tool version
that isn't found, excludes nothing, or matches more places than were reviewed, so that a place added later
with the same three fields is reviewed rather than hidden.

## Refusal codes

Every refused job carries one or more codes: the message of the failed job starts with them
(`[shell-injection] This job was not run: ...`), and so does the warning Galaxy logs
(`Tool security review (shell-injection): job ...`).

The examples below are the cases of the review's declarative spec,
`lib/galaxy/tool_util/security/spec/`, which ships in `galaxy-tool-util`. Each case is a real tool XML file
and the jobs it refuses and runs. A job lists everything a template can read: parameter values (`inputs`),
datasets (`name`, `content`, `metadata`, `tags`), collections (element identifiers), the user's preferences,
and the review's settings (`config`). Galaxy's unit tests run every job through the evaluator that prepares
real jobs, in the mode of the job's `config` and in `log` mode. For the refused jobs that show `harm-marker`, they also build the
command with the review off and run it, to show that the value does harm without the review. They also
sweep every job: with the default settings, each value a job sets, each of a few preferences, and the user's
email and name in turn hold a value that starts a command, and the job must be refused or run without harm.

<!-- BEGIN refusal codes, generated by `python -m galaxy.tool_util.security.spec.docs` -->

### `shell-injection`

A value can close the quotes around it, or is written unquoted, and start another shell command.

#### raw_text_shell_injection

A text value written past its sanitizer can close its single quotes and start a command.

Tool `raw_text_single_quoted.xml`:

```
echo '${word.value}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
inputs:
  word: a;b|c && d
```

#### ftpfile_param_shell_injection

An ftpfile param is written as the user's file names, with no sanitizer, and can close its single quotes.

Tool `ftpfile_param_single_quoted.xml`:

```
cat '$f' > '$out'
```

Refused

```
inputs:
  f: a';touch harm-marker;'
```

Runs

```
inputs:
  f: /dev/null
```

#### ftpfile_param_double_quoted_shell_injection

An ftpfile param is written as it was sent, with no sanitizer, and can run a command substitution inside double quotes, where a color param cannot.

Tool `ftpfile_param_double_quoted.xml`:

```
echo "$f" > '$out'
```

Refused

```
inputs:
  f: $(touch harm-marker)
```

Runs

```
inputs:
  f: a.txt
```

#### element_identifier_shell_injection

Element identifiers are not sanitized; one in single quotes can start a command.

Tool `element_identifier_single_quoted.xml`:

```
#for $e in $input
echo '$e.element_identifier' >> '$out';
#end for
```

Refused

```
collections:
  input:
    elements:
    - identifier: a';touch harm-marker;'
```

Runs: Spaces, slashes and dots are common in identifiers and stay in place.

```
collections:
  input:
    elements:
    - identifier: sample 1/reads.fq
```

Runs: A lone quote only splits arguments, a medium finding the check lets through; the command it builds does not parse, which is the tool's bug rather than a way out.

```
collections:
  input:
    elements:
    - identifier: Bob's reads
```

#### group_tags_shell_injection

Group tags are not sanitized.

Tool `group_tags.xml`:

```
#for $g in $input.groups
echo '$g' >> '$out';
#end for
```

Refused

```
datasets:
  input:
    tags:
    - group:a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
datasets:
  input:
    tags:
    - group:a;b
    - name:sample1
```

#### dataset_content_shell_injection

A template that reads a dataset with open() writes its content; the check reads the file Galaxy keeps.

Tool `dataset_content_first_line.xml`:

```
#set $first = open(str($input)).readline().strip()
echo '$first' > '$out'
```

Refused

```
datasets:
  input:
    content: 'a'';touch harm-marker;''

      '
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
datasets:
  input:
    content: 'chr1;100|200

      '
```

#### user_preference_shell_injection

With the sanitizer off, a preference is written as the user set it. Read by name, with a subscript or a Cheetah name, it can close its single quotes and start a command.

Tool `user_preference_unsanitized.xml`:

```
echo '${__user__.extra_preferences["spec|label"]}' '$__user__.extra_preferences.label' > '$out'
```

Refused

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
    label: x
```

Refused

```
user:
  preferences:
    spec|label: x
    label: a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
user:
  preferences:
    spec|label: a;b|c && d
    label: a;b|c && d
```

#### user_account_sanitize_off

With the tool's sanitizer off, the email and name of the user object are written as they are stored, and the job check reads them as `$__user_email__` and `$__user_name__`.

Tool `user_account_sanitize_off.xml`:

```
echo '$__user__.email' '$__user__.username' > '$out'
```

Refused

```
user:
  username: a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
user:
  username: a;b|c && d
```

#### user_special_method_sanitize_off

With the tool's sanitizer off, a string method of `$__user_name__` gives the name as it is stored, which the job check reads.

Tool `user_special_method_unquoted.xml`:

```
echo ${__user_name__.lower()} > '$out'
```

Refused

```
user:
  username: a;touch harm-marker
```

Runs

```
user:
  username: someone
```

#### conditional_selector_by_subscript_keeps_its_case

Where the subscript test picks the case whose parameter is text, its raw value can close the quotes.

Tool `conditional_selector_subscript_text.xml`:

```
#if $c['sel'] == 'free'
echo '$c.word.value' > '$out'
#else
echo '$c.word' > '$out'
#end if
```

Refused

```
inputs:
  c:
    sel: free
    word: a';touch harm-marker;'
```

Runs

```
inputs:
  c:
    sel: free
    word: a;b|c && d
```

Runs

```
inputs:
  c:
    sel: fixed
    word: a
```

#### backslash_mapping_with_raw_backslash

Where the sanitizer keeps the user's own backslash, that backslash escapes the one the mapping writes, and the `>` after it redirects.

Tool `mapping_escape_gt_raw_backslash.xml`:

```
echo $p > '$out'
```

Refused

```
inputs:
  p: a\>harm-marker
```

Runs

```
inputs:
  p: a b-c
```

#### dq_escape_mapping_still_allows_substitution

Mapping `"` to `\"` and `\` to `\\` keeps a value inside its double quotes, but `$(` and backticks still run there.

Tool `mapping_escape_dq.xml`:

```
echo "$p" > '$out'
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs

```
inputs:
  p: a "b"; c\
```

#### dq_escape_mapping_with_raw_backslash

Where the sanitizer keeps the user's own backslash, it escapes the backslash of a `\"` the mapping writes, and the quote then closes the string.

Tool `mapping_escape_dq_raw_backslash.xml`:

```
echo "$p" > '$out'
```

Refused

```
inputs:
  p: 'x\";touch harm-marker #'
```

Runs

```
inputs:
  p: a;b|c && d
```

#### backslash_mapping_after_template_backslash

A backslash the template writes just before the value escapes the backslash of the value's first escape, and the `$` after it is bare.

Tool `mapping_escape_after_template_backslash.xml`:

```
#set t = "\\" + str($p)
echo $t > '$out'
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs

```
inputs:
  p: a b
```

#### backslash_mapping_after_computed_backslash

A value the template computes, whose text the analysis does not know (`"\\".strip()`), can end in a backslash too: written just before the value, it escapes the backslash of the value's first escape.

Tool `mapping_escape_after_computed_backslash.xml`:

```
#set b = "\\".strip()
echo ${b}${p} > '$out'
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs

```
inputs:
  p: a b
```

#### backslash_mapping_in_backticks

Inside backticks the shell takes away a backslash before `$`, then reads the text again: an escape the sanitizer writes for `$` does not hold there.

Tool `mapping_escape_in_backticks.xml`:

```
echo `echo $p` > '$out'
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs

```
inputs:
  p: a b
```

#### sq_escape_mapping_does_not_escape

Inside single quotes a backslash is a literal character: a sanitizer that maps `'` to `\'` leaves the quote to close the string.

Tool `mapping_escape_sq.xml`:

```
echo '$p' > '$out'
```

Refused

```
inputs:
  p: 'a'';touch harm-marker #'
```

Runs

```
inputs:
  p: a;b|c && d
```

#### replace_single_quote_escape_in_double_quotes

The same escape inside double quotes does not stop `$(` or backticks.

Tool `replace_single_quote_escape_dq.xml`:

```
echo "${p.value.replace("'", "'\\''")}" > '$out'
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs

```
inputs:
  p: a b
```

#### shlex_quote_lone_quote_fallback

A lone `'` is no word `shlex.quote` writes: it opens a string that the rest of the line ends up in. The review no longer reads the value as quoted, so the check refuses a value with command characters, although `shlex.quote` quotes them when the value is not empty.

Tool `shlex_quote_lone_quote_fallback.xml`:

```
#import shlex
printf '%s\n' ${ shlex.quote(str($word)) if str($word) else "'" } > '$out'
```

Refused

```
inputs:
  word: a;touch harm-marker
```

Runs

```
inputs:
  word: reads.fq
```

#### shlex_quote_backslash_fallback

A word that ends in a backslash is no word `shlex.quote` writes either: the backslash escapes the character after it. The review no longer reads the value as quoted, so the check refuses a value with command characters, although `shlex.quote` quotes them when the value is not empty.

Tool `shlex_quote_backslash_fallback.xml`:

```
#import shlex
printf '%s\n' ${ shlex.quote(str($word)) if str($word) else "none\\" } > '$out'
```

Refused

```
inputs:
  word: a;touch harm-marker
```

Runs

```
inputs:
  word: reads.fq
```

#### resub_pattern_from_local_that_keeps_quote

A pattern kept in a local that removes only `;` leaves the quote, and `$(` after it runs a command.

Tool `resub_pattern_local_partial.xml`:

```
#import re
#set $cre = '[;]'
#set $v = re.sub($cre, '', str($p.value))
echo 'fill:${v};' > '$out'
```

Refused

```
inputs:
  p: x'$(touch harm-marker)'
```

Runs

```
inputs:
  p: a;b
```

#### raw_dataset_model

`$input.unsanitized.name` is the dataset's name as the user set it, without the sanitizer: the check reads it from the model too.

Tool `raw_dataset_model.xml`:

```
echo '${input.unsanitized.name}' > '$out'
```

Refused

```
datasets:
  input:
    name: a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes when no quote closes them.

```
datasets:
  input:
    name: a;b|c
```

#### shell_runs_script_file

A shell given a script file reads the data piped into it as input, not as code, so the value is checked where it is written.

Tool `pipe_to_shell_script.xml`:

```
printf '%s\n' '${word.value}' | sh '$script' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs: Command characters stay inside the quotes, and the script reads them as data.

```
inputs:
  word: a;b|c $(touch harm-marker)
```

#### literal_call_text_raw_value

At the start of a command, call text is a function definition, and a raw value can end it, define a body and call it.

Tool `literal_call_text_raw.xml`:

```
int($p) > '$out'
```

Refused

```
inputs:
  p: ') { touch harm-marker; }; int; : $('
```

Runs

```
inputs:
  p: '5'
config:
  when_unsure: log
```

#### dict_keys_written

Iterating a dict gives its keys, so writing them writes the raw identifiers.

Tool `identifier_dict_keys.xml`:

```
#set d2 = {}
#for $i in $c
#silent d2[str($i.element_identifier)] = 'x'
#end for
#for k in d2
echo '${k}' >> '$out';
#end for
```

Refused

```
collections:
  c:
    elements:
    - identifier: a';touch harm-marker;'
```

Runs

```
collections:
  c:
    elements:
    - identifier: sample 1/reads.fq
```

#### token_literal_keeps_raw_value

A text equal to a string with `X` or a `__name__` token can come from other characters, which the raw value keeps: here `;` and a tab.

Tool `token_literal_raw_value.xml`:

```
#if str($p) == 'aXtouch__tc__harm-marker'
echo ${p.value} > '$out'
#else
echo none > '$out'
#end if
```

Refused

```
inputs:
  p: "a;touch\tharm-marker"
```

Runs

```
inputs:
  p: abc
```

#### either_side_unnarrowed_keeps_value

When one side of the `or` says nothing about the value, the branch can write any identifier.

Tool `either_side_unnarrowed.xml`:

```
#for $e in $c
#set $name = str($e.element_identifier)
#if $name == 'reads.fa' or $name.endswith('.fq')
ln -s '$e' '$name' &&
#end if
#end for
echo done > '$out'
```

Refused

```
collections:
  c:
    elements:
    - identifier: x';touch harm-marker;'.fq
```

Runs

```
collections:
  c:
    elements:
    - identifier: reads.fq
```

#### literal_inequality_branch_always_renders

The `!=` form is always true, so its body always renders.

Tool `always_true_literal_if.xml`:

```
#if '$p' != 'x'
echo ${p.value} > '$out'
#end if
```

Refused

```
inputs:
  p: a;touch harm-marker
```

Runs

```
inputs:
  p: abc
```

#### literal_rewrite

A rewrite with literal text of a value as the job carries it adds what it writes only to a value that holds what it replaces, so the job check judges each job with it. Escaping the double quote of a value that a string method reads past its sanitizer leaves `$` and backticks live.

Tool `raw_text_escaped_double_quoted.xml`:

```
#set $escaped = $word.replace('"', '\\"')
echo "$escaped" > '$out'
```

Refused

```
inputs:
  word: $(touch harm-marker)
```

Refused: The job check does not follow the escaping, so a double quote with a command character is refused too.

```
inputs:
  word: x" ; touch harm-marker ; "
```

Runs

```
inputs:
  word: a;b|c && d's
```

Runs: A double quote alone cannot start a command.

```
inputs:
  word: say "hi"
```

#### known_helper

The read group helper of bwa and bowtie2 looks a parameter up with `getVar` by the name it is called with. Called with literal names only, it reads the parameters it names, whose values are checked as usual.

Tool `known_helper.xml`:

```
#def rg_param(name)
    #if $varExists("rg")
        #return $rg.get($name, None)
    #else
        #return $getVar($name, None)
    #end if
#end def
echo '${rg_param('word').value}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a;b|c && d
```

#### known_loop

The hmmer3 tools write each output a select names with `getVar` of the selected value. Galaxy accepts only the select's options, so the loop reads the parameters they name, whose values are checked as usual.

Tool `known_loop.xml`:

```
#for o in str($fields).split(','):
    echo '${getVar($o).value}' >> '$out' &&
#end for
true
```

Refused

```
inputs:
  fields:
  - other
  - word
  word: a';touch harm-marker;'
  other: b
```

Runs

```
inputs:
  fields:
  - word
  - other
  word: a;b|c && d
  other: b
```

#### known_global_list

The gatk4 tools look a parameter up in each section of a list they set once, with `getVar` of the section and the name. The list is fixed, so the loop reads the parameters it names, whose values are checked as usual.

Tool `known_global_list.xml`:

```
#set global $sections = ['', 'optional.']
#for $sect in $sections
    #if $varExists($sect + "other")
        echo '${getVar($sect + "other").value}' >> '$out' &&
    #end if
#end for
true
```

Refused

```
inputs:
  optional:
    other: a';touch harm-marker;'
```

Runs

```
inputs:
  optional:
    other: a;b|c && d
```

#### known_literal_list

idpqonvert and llm_hub look a parameter up with `getVar` of each name in a list written in the template, changed by `replace` with fixed text. The names are fixed, so the loop reads the parameters they name, whose values are checked as usual.

Tool `known_literal_list.xml`:

```
#for $engine in ["comet:xcorr", "ms-gf:specevalue"]
    #set $name = $engine.replace(":", "_")
    echo '${getVar("scoring." + $name + "_weight").value}' >> '$out' &&
#end for
true
```

Refused

```
inputs:
  scoring:
    comet_xcorr_weight: '1'
    ms-gf_specevalue_weight: a';touch harm-marker;'
```

Runs

```
inputs:
  scoring:
    comet_xcorr_weight: '1'
    ms-gf_specevalue_weight: a;b|c && d
```

#### known_select_value

infernal cmbuild writes each output a select names with `getVar` of each item of the select's value. Galaxy accepts only the select's options, as a list, or as one option, whose letters the loop then gives: the loop reads the parameters these name, whose values are checked as usual.

Tool `known_select_value.xml`:

```
#for j in $fields.value:
    echo '${getVar($j).value}' >> '$out' &&
#end for
true
```

Refused

```
inputs:
  fields:
  - other
  - word
  word: a';touch harm-marker;'
  other: b
```

Runs

```
inputs:
  fields:
  - word
  - other
  word: a;b|c && d
  other: b
```

#### nested_scope_lookup

Cheetah looks `$name` up in the frame that runs it. A generator expression, a lambda or (before Python 3.12) a comprehension runs in a frame of its own, which does not hold the template's `#set` locals: there `$label` is the parameter, whatever the template set `label` to. The review reads it as the parameter, whose value is checked as usual.

Tool `nested_scope_lookup.xml`:

```
#set $label = 'sample'
echo '${"".join(str($label.value) for _x in [1])}' > '$out'
```

Refused

```
inputs:
  label: a';touch harm-marker;'
```

Runs

```
inputs:
  label: a;b|c && d
```

#### nested_scope_lambda

A lambda's body runs in the lambda's own frame too: `$label` there is the parameter, not the `#set` local.

Tool `nested_scope_lambda.xml`:

```
#set $label = 'sample'
#set $quoted = lambda: "'%s'" % $label.value
echo ${quoted()} > '$out'
```

Refused

```
inputs:
  label: a';touch harm-marker;'
```

Runs

```
inputs:
  label: a;b|c && d
```

#### maybe_unset_local

A `#set` that does not run leaves its local unbound, and `$label` after it is then the parameter of that name. The review reads the name as the local or the parameter, whose value is checked as usual. The job parameters that are not inputs do not reach the templates of a regular tool, so a local of any other name is the local alone.

Tool `maybe_unset_local.xml`:

```
#if $mode == 'fixed'
#set $label = 'sample'
#end if
echo '$label' > '$out'
```

Refused

```
inputs:
  mode: given
  label: a';touch harm-marker;'
```

Runs

```
inputs:
  mode: given
  label: a;b|c && d
```

#### galaxy_url_replaced

A tool that keeps all its job parameters (`<inputs check_values="false">`, a data source tool, which seldom sanitizes) passes its templates the request parameters as they were sent. A parameter named like a value Galaxy sets before it adds the job's parameters (`__galaxy_url__`, `__history_id__`, `__datatypes_config__`) then replaces it, so the review reads such a name as a job parameter, whose value is checked as usual.

Tool `galaxy_url_data_source.xml`:

```
echo '$__galaxy_url__' > '$out'
```

Refused

```
inputs:
  word: a
  __galaxy_url__: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  __galaxy_url__: http://localhost:8080
```

#### getvar_request_parameter

In a tool that keeps all its job parameters, `getVar` of a name no input has reads the request parameter of that name when there is one, whose value is checked as usual.

Tool `getvar_request_parameter.xml`:

```
echo '$getVar("organism", "")' > '$out'
```

Refused

```
inputs:
  word: a
  organism: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  organism: Homo sapiens
```

#### output_filtered_request_parameter

In a tool that keeps all its job parameters, the name of an output whose filter fails is the request parameter of that name: Galaxy sets an empty dataset there only for a name nothing else has.

Tool `output_filtered_request_parameter.xml`:

```
echo '$report' > '$out'
```

Refused

```
inputs:
  word: a
  report: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  report: b
```

Runs: Where the filter passes, the name is the path of the output.

```
inputs:
  word: x
  report: a';touch harm-marker;'
```

#### collection_elements_request_parameter

In a tool that keeps all its job parameters, Galaxy binds the elements of an output collection after the request parameters: a request parameter named like an element does not replace its path. One no element is named after is still the request parameter.

Tool `collection_elements_request_parameter.xml`:

```
echo '$organism' > '$forward' && echo b > '$reverse' && echo c > '$out'
```

Refused

```
inputs:
  word: a
  organism: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  organism: Homo sapiens
  forward: a';touch harm-marker;'
```

#### collection_filtered_element_named_like_input

Galaxy creates no output collection whose filter fails, and binds none of its elements: an element named like an input is then the input.

Tool `collection_filtered_element_named_like_input.xml`:

```
echo '$reverse' > '$out'
```

Refused

```
inputs:
  word: a
  reverse: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  reverse: r
```

Runs: Where the filter passes, the element is the path of its dataset.

```
inputs:
  word: x
  reverse: a';touch harm-marker;'
```

#### collection_filtered_request_parameter

In a tool that keeps all its job parameters, an element of an output collection whose filter fails is the request parameter of that name.

Tool `collection_filtered_request_parameter.xml`:

```
echo '$forward' > '$out'
```

Refused

```
inputs:
  word: a
  forward: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  forward: b
```

Runs: Where the filter passes, the element is the path of its dataset.

```
inputs:
  word: x
  forward: a';touch harm-marker;'
```

#### collection_discovered_request_parameter

The elements of an output collection that Galaxy discovers after the job ran bind no name in its templates: a name like one of them is a request parameter.

Tool `collection_discovered_request_parameter.xml`:

```
mkdir -p split && echo '$first' > split/first.txt && echo c > '$out'
```

Refused

```
inputs:
  word: a
  first: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  first: b
```

#### getvar_self

`$self.getVar("name")` is the template object's getVar, as `$getVar("name")` is: it reads the input of that name, here written past its sanitizer.

Tool `getvar_self.xml`:

```
echo '${self.getVar("word")}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a;b|c
```

#### pure_lambda

A lambda whose body reads only its arguments, literals and functions that compute a value from them is read as what it gives for the values the template passes: here a value quoted by `json.dumps`, whose own quote still closes the single quotes around it.

Tool `pure_lambda.xml`:

```
#import json
#set $quoted = lambda value: json.dumps(value)
echo '${quoted($word.value)}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a;b|c && d
```

#### identifiers_filtered_by_lambda

`filter` with the same lambda keeps the identifiers it is given, as they are: the cleaned text only decides which ones.

Tool `identifiers_filtered_by_lambda.xml`:

```
#import re
#set $labels = '\'' + '\',\''.join(filter(lambda x: re.sub('[^\w\-]', '_', x), $groups.keys())) + '\''
echo $labels > '$out'
```

Refused

```
collections:
  groups:
    elements:
    - identifier: a';touch harm-marker;'
```

Runs

```
collections:
  groups:
    elements:
    - identifier: sample_1
```

#### identifiers_cleaned_by_lambda_with_param_pattern

A lambda whose pattern is not a literal, here the text of a param, is read as any lambda: what it gives can hold the identifiers it is given.

Tool `identifiers_cleaned_by_lambda_with_param_pattern.xml`:

```
#import re
#set $labels = '\'' + '\',\''.join(map(lambda x: re.sub(str($pattern), '_', x), $groups.keys())) + '\''
echo $labels > '$out'
```

Refused

```
inputs:
  pattern: x
collections:
  groups:
    elements:
    - identifier: a';touch harm-marker;'
```

Runs

```
inputs:
  pattern: x
collections:
  groups:
    elements:
    - identifier: sample_1
```

### `nested-interpreter`

A value is written into the program of another interpreter (`bash -c`, `sed`, `perl -e`, ...) and can change what that program does.

#### nested_shell

A value in the program of `bash -c` is shell code again, inside the outer quotes.

Tool `nested_shell.xml`:

```
bash -c 'echo ${word.value}' > '$out'
```

Refused

```
inputs:
  word: a;touch harm-marker
```

Runs

```
inputs:
  word: hello world
```

#### sed_program

A value in a sed program can end the s command and add one that runs a shell command (`e`, GNU sed).

Tool `sed_program.xml`:

```
echo x | sed 's/x/${word.value}/' > '$out'
```

Refused

```
inputs:
  word: 'y/;e touch harm-marker

    s/x/'
```

Runs

```
inputs:
  word: hello world
```

#### dataset_content_nested_shell

Cheetah writes `\$` as `$`, so the outer shell runs a command substitution inside the double quotes of `sh -c "..."` and writes the dataset's content into the program text of the nested shell, which reads it as code.

Tool `dataset_content_nested_shell.xml`:

```
sh -c "echo \$(cat '$fields')" > '$out'
```

Refused

```
datasets:
  fields:
    content: 'a; touch harm-marker

      '
```

Runs

```
datasets:
  fields:
    content: 'a b

      '
```

### `configfile-injection`

A value is written into a configfile that a script runs and can end its string and add code.

#### sed_program_file_after_sandbox

GNU sed compiles the program of each `-e` or `-f` as it reaches it among its options, so a `--sandbox` after the `-f` leaves that program free to run commands.

Tool `sed_program_file_after_sandbox.xml`:

```
sed -r -f '$program_file' --sandbox '$input' > '$out'
```

Refused

```
inputs:
  program: p;1e touch harm-marker
datasets:
  input: {}
```

Runs

```
inputs:
  program: s/x/y/g
datasets:
  input: {}
```

#### sed_program_file

A sed program read with `-f` from a configfile, without `--sandbox`, can run shell commands (`e`, GNU sed).

Tool `sed_program_file.xml`:

```
sed -r -f '$program_file' '$input' > '$out'
```

Refused

```
inputs:
  program: p;1e touch harm-marker
datasets:
  input: {}
```

Runs

```
inputs:
  program: s/x/y/g
datasets:
  input: {}
```

#### sed_sandbox_program_file_second_reader

A program file counts as sandboxed only when every command that reads it is a sed with `--sandbox` before its `-f`: here a second sed runs the same file without it.

Tool `sed_sandbox_program_file_second_reader.xml`:

```
sed --sandbox -n -f '$program_file' '$input' > '$out'; sed -r -f '$program_file' '$input' >> '$out'
```

Refused: The first sed refuses the program; the second runs it.

```
inputs:
  program: p;1e touch harm-marker
datasets:
  input: {}
```

Runs

```
inputs:
  program: s/x/y/g
datasets:
  input: {}
```

#### configfile_python

A value in a string of a Python configfile can end the string and add Python code.

Tool `configfile_python.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  word: ''';open(''harm-marker'',''w'');'''
```

Runs

```
inputs:
  word: a;b "c" $d
```

#### repr_inside_python_string

Inside a string, the quotes repr() writes end that string, so even a sanitized value that has no quote of its own is then Python code.

Tool `repr_inside_python_string.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  word: +str(open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119)))+
```

Runs: A value without a call cannot run anything: here the line is `word = '' or ''`.

```
inputs:
  word: ' or '
```

#### json_inside_python_string

json.dumps() of a string writes it between double quotes. Inside a "..." string of a Python configfile, those quotes end the string.

Tool `json_inside_python_string.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  word: +str(open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119)))+
```

Runs: A value without a call cannot run anything: here the line is `word = "" or ""`.

```
inputs:
  word: ' or '
```

#### json_inside_fstring

json.dumps() escapes quotes and backslashes but keeps braces. Written as an f-string of a Python configfile, braces in the value are an expression the script evaluates.

Tool `json_inside_fstring.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  word: '{open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))}'
```

Runs: Quotes and backslashes stay inside the string json.dumps() writes.

```
inputs:
  word: a \" b
```

#### python_os_system_is_shell

A string of a Python configfile that `os.system()` runs is a shell command. A sanitized value cannot end the Python string, but the shell splits it into words, which can be options.

Tool `python_os_system.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  p: -o harm-marker
config:
  mode: enforce_data
```

Runs

```
inputs:
  p: words
config:
  mode: enforce_data
```

#### python_os_system_raw_value

A raw value that a validator keeps free of single quotes cannot end the Python string `os.system()` runs, but the shell that runs the string runs the commands the value adds.

Tool `python_os_system_raw.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  p: a; touch harm-marker
```

Refused

```
inputs:
  p: $(touch harm-marker)
```

Runs: Words the shell splits are refused only from `enforce_data` on.

```
inputs:
  p: hello world
```

#### python_os_system_escapes

A backslash in a value written into a Python string is an escape of that string, which can write any character, a quote or `;` too, into the command `os.system()` gives the shell.

Tool `python_os_system_escapes.xml`:

```
python3 '$script' > '$out'
```

Refused

```
inputs:
  p: x\x27\x3btouch harm\x2dmarker\x3b\x27
```

Runs: Without a backslash the value stays inside the shell's single quotes.

```
inputs:
  p: hello world
```

#### user_preferences_loop_python_code

Read in a loop, a preference and its name are sanitized, and written as Python code they can still call functions. The job check reads every preference of the job's user and every name of one.

Tool `user_preferences_loop_python_code.xml`:

```
python3 '$script' > '$out'
```

Refused

```
user:
  preferences:
    '1': open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
```

Refused

```
user:
  preferences:
    open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119)): '1'
```

Runs: Numbers are plain Python.

```
user:
  preferences:
    '1': '2'
```

### `stray-quote`

A quote in one value is harmless by itself but flips the quoting of the rest of the line, which leaves the command characters of another value unquoted.

#### stray_quote

A lone quote in one value is harmless by itself, but it flips the quoting of the rest of the line, which leaves the command characters of the next value unquoted.

Tool `stray_quote.xml`:

```
#for $e in $input
echo '$e.element_identifier' >> '$out';
#end for
echo '${word.value}' >> '$out'
```

Refused

```
inputs:
  word: x;touch harm-marker;#
collections:
  input:
    elements:
    - identifier: Bob's reads
```

Runs: The same value with no quote before it stays inside its quotes.

```
inputs:
  word: x;touch harm-marker;#
collections:
  input:
    elements:
    - identifier: Bobs reads
```

Runs: The same lone quote next to a value without command characters.

```
inputs:
  word: it's fine
collections:
  input:
    elements:
    - identifier: Bob's reads
```

### `path-traversal`

A value is written as a path a command writes or reads (a redirection, an argument of `cp`, `ln`, `mv`, ...) and can name a file outside the job's directory. Refused from `enforce_data` on.

#### dataset_info_is_user_text

The info of a dataset is text the user set, and can hold a path.

Tool `dataset_info_link_name.xml`:

```
mkdir -p links && ln -s '$d' 'links/$d.info' && cat '$d' > '$out'
```

Refused

```
datasets:
  d:
    info: ../harm-marker
config:
  mode: enforce_data
```

Runs

```
datasets:
  d:
    info: notes
config:
  mode: enforce_data
```

#### path_traversal

A file name the user gives is written as a path `cp` writes to. With `enforce_data`, a slash in it is refused, since it can name a file outside the job's directory.

Tool `copy_to_named_file.xml`:

```
mkdir -p outputs && cp '$input' 'outputs/$name' && cp '$input' '$out'
```

Refused

```
inputs:
  name: ../harm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs

```
inputs:
  name: reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, a path is not refused.

```
inputs:
  name: ../reads.txt
datasets:
  input:
    name: reads.txt
```

#### backslash_mapping_keeps_path

`\/` is still a slash once the shell takes the backslash away: with `enforce_data`, a value with one is refused as a redirection target.

Tool `mapping_escape_slash_redirect.xml`:

```
echo x > $p
```

Refused

```
inputs:
  p: /tmp/elsewhere
config:
  mode: enforce_data
```

Runs

```
inputs:
  p: result
config:
  mode: enforce_data
```

### `option-injection`

A value starts an argument and can begin with a dash, so the command reads it as an option. Refused from `enforce_data` on.

#### option_injection

A quoted value that starts an argument can begin with a dash, and `sort` reads it as an option. With `enforce_data`, a leading dash is refused.

Tool `sort_quoted_operand.xml`:

```
cp '$input' reads.txt && sort '$file' reads.txt > '$out'
```

Refused

```
inputs:
  file: -oharm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs: A dash inside the value is not an option.

```
inputs:
  file: reads-1.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, a leading dash is not refused.

```
inputs:
  file: -r
datasets:
  input:
    name: reads.txt
```

#### echoed_operand_option

What echo writes inside a command substitution is an argument of another command, so a value that begins with a dash is still an option there. With `enforce_data`, a leading dash is refused.

Tool `sort_echoed_operand.xml`:

```
cp '$input' reads.txt && sort "\$(echo '$file')" reads.txt > '$out'
```

Refused

```
inputs:
  file: -oharm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Refused

```
inputs:
  file: -oharm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_all
```

Runs

```
inputs:
  file: reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

#### printf_format_option

printf reads a format that begins with a dash as an option; `-v name` sets that shell variable to what it would write. With `enforce_data`, a leading dash is refused.

Tool `printf_format_option.xml`:

```
mark=none && printf '$p' harm-marker > '$out' && touch "\$mark"
```

Refused

```
inputs:
  p: -vmark
config:
  mode: enforce_data
```

Runs: A dash inside the value is not an option.

```
inputs:
  p: sample-1
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, a leading dash is not refused.

```
inputs:
  p: -vmark
```

### `argument-injection`

A value is written unquoted, or can close its quotes, and can split into more words. From `enforce_data` on, a job is refused when a word can then be an option, a home directory, a path or a glob; with `enforce_all`, also when the words are plain or the value only closes its quotes.

#### color_rgb_unquoted_splits

With `rgb="true"`, a colour renders as a tuple such as `(255, 0, 0)`, whose spaces split it unquoted.

Tool `color_rgb_unquoted.xml`:

```
echo $col > '$out'
```

Refused

```
inputs:
  col: '#ff0000'
config:
  mode: enforce_all
```

Runs: The words hold only digits, commas and parentheses, which `enforce_code` lets through.

```
inputs:
  col: '#ff0000'
```

#### color_param_unquoted_comments

Unquoted, the `#` of a `#RRGGBB` colour starts a shell comment that drops the rest of the command line.

Tool `color_param_unquoted.xml`:

```
echo $col > '$out'
```

Refused

```
inputs:
  col: '#ff0000'
config:
  mode: enforce_all
```

Runs: A colour name holds only letters and digits.

```
inputs:
  col: grey
config:
  mode: enforce_all
```

#### repr_closes_shell_single_quotes

repr() writes its own quotes, which end the shell's single quotes around it: the value is then unquoted, and the shell splits it into words. With `enforce_data`, a word that can be an option is refused.

Tool `repr_in_shell_single_quotes.xml`:

```
cp '$input' reads.txt && sort '${repr(str($files))}' > '$out'
```

Refused

```
inputs:
  files: reads.txt -o harm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs

```
inputs:
  files: reads.txt reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, words the shell splits are not refused.

```
inputs:
  files: reads.txt -r
datasets:
  input:
    name: reads.txt
```

#### argument_injection

An unquoted value splits into words. With `enforce_data`, a job is refused when a word can be an option, a home directory, a path or a glob; with `enforce_all`, also when the words are plain.

Tool `sort_unquoted_operands.xml`:

```
cp '$input' reads.txt && sort $files > '$out'
```

Refused

```
inputs:
  files: reads.txt -o harm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Refused: Plain words are refused only with `enforce_all`.

```
inputs:
  files: reads.txt reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_all
```

Runs

```
inputs:
  files: reads.txt reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs

```
inputs:
  files: reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_all
```

#### unquoted_quotes_and_dash_split_into_options

With a dash allowed too, a word of the value can be an option, also between quotes.

Tool `unquoted_letters_spaces_quotes_dash.xml`:

```
cp '$input' reads.txt && sort $files > '$out'
```

Refused

```
inputs:
  files: reads.txt "-o" harm-marker
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs

```
inputs:
  files: '"reads.txt" reads.txt'
datasets:
  input: {}
config:
  mode: enforce_data
```

#### dataset_content_command_substitution

A command substitution that reads a dataset writes its content where the job runs. Unquoted, the shell splits it into words and globs them, so it can add options. The check reads the file Galaxy keeps; with `enforce_data`, content with a word that starts with a dash is refused.

Tool `dataset_content_substitution.xml`:

```
sort -k \$(cat '$fields') '$fields' > '$out'
```

Refused

```
datasets:
  fields:
    content: '1 -o harm-marker

      '
config:
  mode: enforce_data
```

Runs

```
datasets:
  fields:
    content: '1

      '
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, words the shell splits are not refused.

```
datasets:
  fields:
    content: '1 -r

      '
```

#### check_values_false_ignores_param_sanitizer

A tool that does not check its values gets its inputs without parameter wrappers: Galaxy writes a text value through the default sanitizer, not the param's own. A letters-only sanitizer does not apply, and the unquoted value splits into words. With `enforce_data`, a word that can be an option is refused.

Tool `check_values_false_custom_sanitizer.xml`:

```
cp '$input' reads && sort $files > '$out'
```

Refused

```
inputs:
  files: reads -o harm-marker
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs

```
inputs:
  files: reads reads
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, words the shell splits are not refused.

```
inputs:
  files: reads -r
datasets:
  input: {}
```

#### env_assignment

`env` takes every word before the command as an assignment or the command: an unquoted value that splits runs a command of its own.

Tool `env_assignment.xml`:

```
env LABEL=$label sort '$input' > '$out'
```

Refused

```
inputs:
  label: x touch harm-marker
datasets:
  input:
    name: reads.txt
```

Runs

```
inputs:
  label: x
datasets:
  input:
    name: reads.txt
```

#### export_value

bash and dash from 0.5.11 take an operand of `export` whole, older dash splits it into more assignments. With `enforce_data`, an unquoted value of one that holds a space and a `=` is refused.

Tool `export_value.xml`:

```
export LABEL=$label && sort '$input' > '$out'
```

Refused

```
inputs:
  label: x OTHER=1
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs

```
inputs:
  label: x y
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

#### literal_call_text_is_a_syntax_error

Call text the template leaves to the shell (`--start int($p)`) puts a `(` after an argument, where bash fails to parse the line and runs none of it. A sanitized value cannot change that: it is only a word of the text.

Tool `literal_call_text_sanitized.xml`:

```
echo --start int($p) > '$out'
```

Refused: `enforce_all` still refuses a value that splits into more words.

```
inputs:
  p: a b
config:
  mode: enforce_all
```

Runs: Bash fails to parse the line, so the job fails and runs nothing.

```
inputs:
  p: touch harm-marker
```

Runs

```
inputs:
  p: ) (touch harm-marker)
```

### `path-like-name`

An element identifier or a dataset name that a template writes contains `/` or starts with `-` or `~`. Tools use names as file names and arguments in ways the review does not follow (a program's own options, paths in R or Python), where such a name is a path or an option. Refused from `enforce_data` on.

#### path_like_name

`sort -o` writes to a file named after the element identifier, which the review does not take for a path of its own. With `enforce_data`, an identifier or dataset name that a template writes may not contain a slash or start with a dash or a tilde.

Tool `sort_to_named_file.xml`:

```
mkdir -p sorted && sort -o 'sorted/${input.element_identifier}' '$input' && cp '$input' '$out'
```

Refused

```
datasets:
  input:
    name: ../harm-marker
config:
  mode: enforce_data
```

Refused

```
datasets:
  input:
    name: -reads.txt
config:
  mode: enforce_data
```

Runs

```
datasets:
  input:
    name: reads 1.txt
config:
  mode: enforce_data
```

Runs: With `enforce_code`, the default, a path is not refused.

```
datasets:
  input:
    name: ../reads.txt
```

### `not-plain-unchecked-place`

The tool writes values in places the review cannot judge (parts of the template it did not follow, or values it cannot trace), and a value is not plain.

#### not_analysed_strict

Where the review does not follow parts of a template, it cannot tell which characters do harm, so every value the template reads must be plain.

Tool `search_list.xml`:

```
#for $e in $input
echo '$e.element_identifier' >> '$out';
#end for
echo '$currentTime' > /dev/null
```

Refused

```
collections:
  input:
    elements:
    - identifier: a';touch harm-marker;'
```

Refused: Even a character that is harmless where the value is written.

```
collections:
  input:
    elements:
    - identifier: a;b
```

Runs

```
collections:
  input:
    elements:
    - identifier: sample 1/reads.fq
```

Runs: An administrator can run such jobs and only log what the strict check refuses.

```
collections:
  input:
    elements:
    - identifier: a;b
config:
  when_unsure: log
```

#### mutator_passed_on

The review follows a method that changes a list where the template calls it on the list, or maps it over values. Passed on to anything else, here `filter`, what it adds is not followed: every value the template reads must be plain.

Tool `mutator_passed_on.xml`:

```
#set $words = []
#silent list(filter(words.append, [$word.value]))
echo '${' '.join($words)}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: sample_1
```

### `not-plain-check-error`

Comparing the job's values with the review's findings failed (a bug), so the job got the strict check instead, and a value is not plain.

#### check_failed

When comparing a job's values with the review fails, every value must be plain.

Tool `raw_text_single_quoted.xml`:

```
echo '${word.value}' > '$out'
```

Refused

```
inputs:
  word: a;b
fault: check
```

Runs

```
inputs:
  word: hello
fault: check
```

### `uncheckable-review-failed`

The review of the tool failed, so nothing is known about what its templates do.

#### review_failed

A tool whose review fails cannot have any job checked.

Tool `raw_text_single_quoted.xml`:

```
echo '${word.value}' > '$out'
```

Refused

```
inputs:
  word: hello
fault: review
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
fault: review
```

### `uncheckable-rewrites`

The templates change values in ways that can bring back characters the sanitizer took out (`chr()`, a decoder, a `.replace` or `re.sub` of the sanitizer's tokens, of text that is not literal, or of a value template code changed before). A literal rewrite of a value as the job carries it is checked with each job.

#### unquoted_quotes_rewritten

Where a rewrite of the template can add a quote the check does not see, a value of plain words and quotes stays medium, so that the strict check refuses its jobs with `enforce_data`.

Tool `unquoted_quotes_rewritten.xml`:

```
#set s = str($files).replace('q', '"')
cp '$input' reads.txt && sort $s > '$out'
```

Refused

```
inputs:
  files: reads.txt
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs

```
inputs:
  files: reads.txt
datasets:
  input: {}
```

#### replace_that_adds_a_quote_breaks_escape

A replace that writes a single quote does undo it. The check cannot tell which values it changes, so it runs no job of the tool.

Tool `sq_escaped_replace_adds_quote.xml`:

```
#set s = str($p).strip()
#set s = $s.replace('x', "'")
echo '$s' > '$out'
```

Refused

```
inputs:
  p: 'x;touch harm-marker #'
```

Runs

```
inputs:
  p: a;b|c && d
config:
  when_unsure: log
```

#### rewrites_restore_tokens

A template that turns the sanitizer's tokens back into quotes and redirects undoes the sanitizer.

Tool `rewrites_restore_tokens.xml`:

```
echo '${str($word).replace("__sq__", "'").replace("__gt__", ">")}' > '$out'
```

Refused

```
inputs:
  word: x' >harm-marker '
```

Refused: Even a plain value.

```
inputs:
  word: hello
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
```

#### rewrites_and_template_code

A refusal names every reason no value of the tool can be checked.

Tool `rewrites_and_template_code.xml`:

```
#import subprocess
echo '${str($word).replace("__sq__", "'").replace("__gt__", ">")}' > '$out'
```

Refused

```
inputs:
  word: x' >harm-marker '
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
```

### `uncheckable-template-code`

The templates run Python that can read text the job does not carry (imports, `open()`, `#include` of anything but a template macro, a lambda that reads more than its arguments or changes a value, `$__app__`, `getattr`, what the dataset model behind `.unsanitized` reaches beyond its own strings and metadata).

#### raw_dataset_history

Beyond the dataset's own strings and metadata, the model reaches its history, its tags and the job that made it, which no check of the job's values sees: every job is refused.

Tool `raw_dataset_history.xml`:

```
echo '${input.unsanitized.history.name}' > '$out'
```

Refused

```
datasets:
  input:
    name: reads
```

Runs

```
datasets:
  input:
    name: reads
config:
  when_unsure: log
```

#### include_dataset

`#include` of a value reads template code the job sends: here the dataset, which no sanitizer touches. Its `#` directives would run in the server; every job is refused.

Tool `include_dataset.xml`:

```
#set $path = str($input)
#include $path
echo x > '$out'
```

Refused

```
datasets:
  input:
    content: 'touch harm-marker

      '
```

Runs

```
datasets:
  input:
    content: 'echo hi

      '
config:
  when_unsure: log
```

#### template_macro_rebound

`#include source=$pre#` reads the template macro `pre` only while nothing else answers to `$pre`. Here a `#set` does, so the value is included: every job is refused.

Tool `template_macro_rebound.xml`:

```
#set $pre = str($word)
#include source=$pre#
echo x > '$out'
```

Refused

```
inputs:
  word: touch harm-marker &&
```

Runs

```
inputs:
  word: echo hi &&
config:
  when_unsure: log
```

#### lambda_late_binding

A lambda reads a name of the template when it is called, not when it is made. Here the template sets the name again in between, to a value: the review does not follow such a lambda, and every job is refused.

Tool `lambda_late_binding.xml`:

```
#set $label = 'sample'
#set $quoted = lambda: "'%s'" % label
#set $label = $word.value
echo ${quoted()} > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a;b
config:
  when_unsure: log
```

#### lambda_changes_a_list

A lambda that changes a list of the template with what its call passes in is not followed either: every job is refused.

Tool `lambda_changes_a_list.xml`:

```
#set $words = []
#set $add = lambda value: words.append(value)
#silent $add($word.value)
echo '${' '.join($words)}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a;b
config:
  when_unsure: log
```

#### template_code

A template that imports code can read text the job does not carry, so no value counts as plain.

Tool `template_code.xml`:

```
#import subprocess
echo '$word' > '$out';
echo '$currentTime' > /dev/null
```

Refused

```
inputs:
  word: hello
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
```

#### user_object_unsanitized

With the sanitizer off, the user object is read as it is stored. A template that reads it other than by the name of one preference, here every preference in a loop, writes values the job check cannot trace.

Tool `user_preferences_unsanitized_loop.xml`:

```
#for $name in $__user__.extra_preferences
echo '${__user__.extra_preferences[$name]}' >> '$out' &&
#end for
true
```

Refused

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

Runs

```
user:
  preferences:
    spec|label: Bob
config:
  when_unsure: log
```

#### reflection_bypass

Read by name through `getattr`, the dataset model is out of the review's sight: it can write any value without a finding about it, its history's name as well as its own, so every job is refused.

Tool `reflection_getattr.xml`:

```
#set $attribute = 'unsanitized'
#set $name = getattr($input, $attribute).name
echo '${name}' > '$out'
```

Refused

```
datasets:
  input:
    name: x'; touch harm-marker; echo '
```

Refused: Even a plain name.

```
datasets:
  input:
    name: reads.fq
```

Runs

```
datasets:
  input:
    name: reads.fq
config:
  when_unsure: log
```

#### getvar_user_name

A name the user gives (`$getVar(str($which))`) can be any variable, which no check of the job's values sees: every job is refused.

Tool `getvar_user_name.xml`:

```
echo '$getVar(str($which), "none")' > '$out'
```

Refused

```
inputs:
  which: label
  label: hello
```

Runs

```
inputs:
  which: label
  label: hello
config:
  when_unsure: log
```

#### local_named_os_holding_the_module

A local named `os` is the local only when what it is set to is built from literals and inputs. Set through another local to the os module, `$os.environ` is the module's.

Tool `local_named_os_holding_the_module.xml`:

```
#set $module = $os
#set $os = $module
#set $home = $os.environ.get("HOME")
echo '$mode' > '$out'
```

Refused

```
inputs:
  mode: a
```

Runs

```
inputs:
  mode: a
config:
  when_unsure: log
```

#### output_size_limit_reach

Reading past the output size limit, or keeping the configuration in a variable, is still flagged.

Tool `output_size_limit_reach.xml`:

```
#set $config = $__app__.config
echo '$__app__.config.output_size_limit.__class__' > '$out' &&
echo '$config.output_size_limit' >> '$out'
```

Refused

```
{}
```

Runs

```
config:
  when_unsure: log
```

### `uncheckable-letters-are-code`

Letters alone can be code where the tool writes a value: the program to run, text piped to a shell that runs it (not one that runs a script file), or unquoted Perl or Ruby code.

#### export_name

A value that names the variable `export` sets can set BASH_ENV, PATH or LD_PRELOAD with letters alone.

Tool `export_name.xml`:

```
export $name=1 && sort '$input' > '$out'
```

Refused

```
inputs:
  name: LABEL
datasets:
  input:
    name: reads.txt
```

Runs

```
inputs:
  name: LABEL
datasets:
  input:
    name: reads.txt
config:
  when_unsure: log
```

#### pipe_to_shell

A value in text piped to a shell is code whatever its characters, so every job is refused.

Tool `pipe_to_shell.xml`:

```
echo 'echo ${word.value}' | sh > '$out'
```

Refused

```
inputs:
  word: a;touch harm-marker
```

Refused: Even a plain value.

```
inputs:
  word: hello
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
```

#### command_position

A value that names the program to run is code with letters alone.

Tool `command_position.xml`:

```
$program > '$out'
```

Refused

```
inputs:
  program: touch harm-marker
```

Runs

```
inputs:
  program: echo
config:
  when_unsure: log
```

#### subshell_value_is_a_command

A value alone in a subshell is its command, with letters alone.

Tool `subshell_command_word.xml`:

```
( $p ) > '$out'
```

Refused

```
inputs:
  p: touch harm-marker
```

Runs

```
inputs:
  p: 'true'
config:
  when_unsure: log
```

#### server_file_call_named_by_value

A function that changes a file of the server and returns None writes nothing, but a value in its argument names the file it changes, which no character check can make safe: every job is refused.

Tool `server_file_call_value.xml`:

```
#import os
$os.makedirs(os.path.join(os.path.dirname(str($out)), 'd_' + str($p)), exist_ok=True)
echo x > '$out'
```

Refused

```
inputs:
  p: x
```

Runs

```
inputs:
  p: x
config:
  when_unsure: log
```

#### server_file_call_silent

The same call in a `#silent` line, which writes nothing either, is refused the same way.

Tool `server_file_call_silent.xml`:

```
#import os
#silent os.makedirs(os.path.join(os.path.dirname(str($out)), 'd_' + str($p)), exist_ok=True)
echo x > '$out'
```

Refused

```
inputs:
  p: x
```

Runs

```
inputs:
  p: x
config:
  when_unsure: log
```

#### helper_result_is_the_command

What a

Tool `helper_returns_argument.xml`:

```
#def label(a)
#return $a
#end def
$label($p) || echo none > '$out'
```

Refused

```
inputs:
  p: touch harm-marker
```

Runs

```
inputs:
  p: 'true'
config:
  when_unsure: log
```

### `uncheckable-untraced-value`

The templates write a value the review cannot trace to one input or preference (what the user object reaches beyond the account and the preferences, the user object read in a loop, a conditional built at run time), so no check sees it. This applies wherever the value's finding is enforced, not only at the code level.

#### user_attribute_sanitize_off

With the tool's sanitizer off, the strings of the user object are written as the user set them. An address is no value the job check reads, so the job is refused whatever its values.

Tool `user_attribute_sanitize_off.xml`:

```
echo '$__user__.addresses[0].desc' > '$out'
```

Refused

```
user:
  addresses:
  - a';touch harm-marker;'
```

Runs

```
user:
  addresses:
  - home
config:
  when_unsure: log
```

#### user_specials_unsanitized

`.unsanitized` of `$__user_email__` or `$__user_name__` is the value as it is stored, past the sanitizer. No check reads it from the job's user, so the job is refused whatever its values.

Tool `user_special_unsanitized.xml`:

```
echo '${__user_email__.unsanitized}' '${__user_name__.unsanitized}' > '$out'
```

Refused

```
user:
  username: a';touch harm-marker;'
```

Refused

```
user:
  email: a';touch harm-marker;'
```

Runs

```
user:
  username: someone
config:
  when_unsure: log
```

#### user_attribute_python_code

A string the user object reaches is sanitized, but written as Python code a sanitized value can still call functions. No check can read it from the job's user, so the job is refused whatever its values.

Tool `user_attribute_python_code.xml`:

```
python3 '$script' > '$out'
```

Refused

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
```

Runs

```
user:
  addresses:
  - '12'
config:
  when_unsure: log
```

#### user_attribute_unquoted

Unquoted, a sanitized string of the user object still splits into words, and no check can read it: from `enforce_data` on, where its finding is enforced, the job is refused whatever its values.

Tool `user_attribute_unquoted.xml`:

```
echo $__user__.addresses[0].desc > '$out'
```

Refused

```
user:
  addresses:
  - -n home
config:
  mode: enforce_all
```

Runs: `enforce_code` does not refuse words.

```
user:
  addresses:
  - -n home
```

#### user_attribute_loop_untraced

A loop over what the user object reaches reads sanitized strings no check can read from the job's user: the job is refused whatever its values.

Tool `user_attribute_loop_python_code.xml`:

```
python3 '$script' > '$out'
```

Refused

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
```

Runs

```
user:
  addresses:
  - '12'
config:
  when_unsure: log
```

#### user_attribute_loop_unquoted

Unquoted in a loop over the user's addresses, a sanitized address still splits into words, and no check can read it: from `enforce_data` on, where its finding is enforced, the job is refused whatever its values.

Tool `user_attribute_loop_unquoted.xml`:

```
#for $address in $__user__.addresses
echo $address.desc >> '$out' &&
#end for
true
```

Refused

```
user:
  addresses:
  - -n home
config:
  mode: enforce_all
```

Runs

```
user:
  addresses:
  - -n home
config:
  mode: enforce_all
  when_unsure: log
```

#### user_attribute_reversed

A list of the user object that the template reorders in place still holds sanitized strings no check can read: the job is refused whatever its values.

Tool `user_attribute_reversed_python_code.xml`:

```
python3 '$script' > '$out'
```

Refused: The user's last address is the first one of the reversed list.

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
  - '12'
```

Runs

```
user:
  addresses:
  - '12'
  - '13'
config:
  when_unsure: log
```

#### user_attribute_reordered_in_loop

A loop that reads an address of the user and then reverses the list reads another address in its next pass. What the user object reaches is untraced: the job is refused whatever its values.

Tool `user_attribute_reordered_in_loop.xml`:

```
python3 '$script' > '$out'
```

Refused: The user's last address is the first one of the list, the other one is first once it is reversed.

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
  - '12'
```

Runs

```
user:
  addresses:
  - '12'
  - '13'
config:
  when_unsure: log
```

#### user_attribute_reordered_by_function

A function the template passes the user's addresses to can reorder them in place. What the user object reaches is untraced: the job is refused whatever its values.

Tool `user_attribute_reordered_by_function.xml`:

```
python3 '$script' > '$out'
```

Refused: The user's last address is the first one of the list, the other one is first once it is reversed.

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
  - '12'
```

Runs

```
user:
  addresses:
  - '12'
  - '13'
config:
  when_unsure: log
```

#### user_attribute_reordered_as_stored

Reordering the stored addresses through `.unsanitized` reorders what a later read of the user object gives. What the user object reaches is untraced: the job is refused whatever its values.

Tool `user_attribute_reordered_as_stored.xml`:

```
python3 '$script' > '$out'
```

Refused: The user's last address is the first one of the list, the other one is first once it is reversed.

```
user:
  addresses:
  - open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))
  - '12'
```

Runs

```
user:
  addresses:
  - '12'
  - '13'
config:
  when_unsure: log
```

#### untraced_value

`.unsanitized` of what a template reads from the user object is the object as it is stored, past the sanitizer. What it reaches cannot be traced to one value, so no check sees it, and the job is refused whatever its values.

Tool `user_object_unsanitized_attribute.xml`:

```
echo '${__user__.unsanitized.extra_preferences["spec|label"]}' > '$out'
```

Refused

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

Runs

```
user:
  preferences:
    spec|label: hello
config:
  when_unsure: log
```

#### user_preferences_items_unsanitized

`.unsanitized` of a preference read in a loop over `.items()` is the preference as it is stored, past the sanitizer, and no check sees it: the job is refused whatever its values.

Tool `user_preferences_items_unsanitized.xml`:

```
#for $name, $value in $__user__.extra_preferences.items()
echo '$value.unsanitized' >> '$out' &&
#end for
true
```

Refused

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

Runs

```
user:
  preferences:
    spec|label: hello
config:
  when_unsure: log
```

#### user_preferences_copy_unsanitized

What a method of the user object gives is wrapped in the sanitizer too, and `.unsanitized` of what it reaches is that object as it is stored, past the sanitizer: no check sees it, and the job is refused whatever its values.

Tool `user_preferences_copy_unsanitized.xml`:

```
echo '${__user__.extra_preferences.copy()["spec|label"].unsanitized}' > '$out'
```

Refused

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

Runs

```
user:
  preferences:
    spec|label: hello
config:
  when_unsure: log
```

#### user_preferences_set_item

A value the template sets into the preferences is whatever it sets, as it is, not a preference the user set: what the template reads from them then is untraced, and the job is refused whatever its values.

Tool `user_preferences_set_item.xml`:

```
#set $preferences = $__user__.extra_preferences
#set $preferences["spec|label"] = $word
echo '${preferences["spec|label"]}' > '$out'
```

Refused

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: hello
config:
  when_unsure: log
```

#### request_parameters_unsanitized

`.unsanitized` of a request parameter is the value as it was sent, past the sanitizer. No check reads it, so the job is refused whatever its values.

Tool `request_parameters_unsanitized.xml`:

```
echo '${__galaxy_url__.unsanitized}' '${organism.unsanitized}' > '$out'
```

Refused

```
inputs:
  word: a
  __galaxy_url__: a';touch harm-marker;'
  organism: b
```

Refused

```
inputs:
  word: a
  __galaxy_url__: http://localhost:8080
  organism: a';touch harm-marker;'
```

Runs

```
inputs:
  word: a
  __galaxy_url__: http://localhost:8080
  organism: b
config:
  when_unsure: log
```

### `uncheckable-strict-check-error`

The strict check itself failed (a bug), so none of the job's values could be checked.

#### strict_check_failed

When the strict check itself fails, the job is refused.

Tool `search_list.xml`:

```
#for $e in $input
echo '$e.element_identifier' >> '$out';
#end for
echo '$currentTime' > /dev/null
```

Refused

```
collections:
  input:
    elements:
    - identifier: sample1
fault: strict_check
```

Runs

```
collections:
  input:
    elements:
    - identifier: sample1
config:
  when_unsure: log
fault: strict_check
```

### `uncheckable-when-unsure`

The review cannot check the job, and the server refuses every such job (`tool_security_review_when_unsure: refuse`) instead of checking its values strictly.

#### refused_when_unsure

An administrator can refuse every job the review cannot check instead of checking its values strictly.

Tool `search_list.xml`:

```
#for $e in $input
echo '$e.element_identifier' >> '$out';
#end for
echo '$currentTime' > /dev/null
```

Refused

```
collections:
  input:
    elements:
    - identifier: sample1
config:
  when_unsure: refuse
```

Runs: With the default `strict`, the same job runs, since its values are plain.

```
collections:
  input:
    elements:
    - identifier: sample1
```

### Jobs that run

Values the review lets through, where a check that is too strict would refuse common names.

#### sanitized_text_stays_quoted

The default sanitizer turns quotes into tokens, so a sanitized text value cannot leave its quotes.

Tool `sanitized_text_single_quoted.xml`:

```
echo '$word' > '$out'
```

Runs

```
inputs:
  word: a';touch harm-marker;'
```

#### file_param_stays_quoted

A file param is written as Galaxy writes a text param, through its sanitizer, so it cannot leave its single quotes.

Tool `file_param_single_quoted.xml`:

```
cat '$f' > '$out'
```

Runs: Galaxy gives the path where it stored the uploaded file.

```
inputs:
  f: /dev/null
```

Runs: Quotes and command characters are turned into tokens and stay inside the quotes. No file has the name that results, so `cat` fails, but nothing else runs.

```
inputs:
  f: a';touch harm-marker;'
```

#### color_param_validated

Galaxy validates color values (every supported release does): it renders a color param only when it is a colour name, bare hex or `#RRGGBB`, which cannot leave its double quotes or begin with a dash.

Tool `color_param_double_quoted.xml`:

```
echo "$col" > '$out'
```

Runs

```
inputs:
  col: '#ff0000'
```

Runs

```
inputs:
  col: grey
config:
  mode: enforce_all
```

#### color_value_validated

`.value` of a color param is the value as it was sent, which Galaxy checks as it evaluates the job, however the value reached it.

Tool `color_value_double_quoted.xml`:

```
echo "$col.value" > '$out'
```

Runs

```
inputs:
  col: '#FF0000'
```

#### data_column_checked_unquoted

Galaxy checks a data_column value against the columns of the referenced dataset as it evaluates the job, however the value reached the job (a step saved in the workflow editor skips the check of the request), and fails the job when its parameters do not hold the referenced dataset param. What it can check depends on the datasets the job runs with, which a review of the tool does not see: the review reads the value as text the user chose, one level lower.

Tool `data_column_unquoted.xml`:

```
echo $col > '$out'
```

Runs

```
inputs:
  col: '2'
datasets:
  input:
    ext: tabular
    content: "a\tb\tc\n"
    metadata:
      columns: 3
config:
  mode: enforce_all
```

#### data_column_multiple_checked_unquoted

A data_column with `multiple="true"` renders its column numbers joined by commas, `1,3`.

Tool `data_column_multiple_unquoted.xml`:

```
echo $cols > '$out'
```

Runs

```
inputs:
  cols: 1,3
datasets:
  input:
    ext: tabular
    content: "a\tb\tc\n"
    metadata:
      columns: 3
config:
  mode: enforce_all
```

#### data_column_optional_unset_unquoted

An optional data_column with no column selected renders as `None`.

Tool `data_column_optional_unquoted.xml`:

```
echo $col > '$out'
```

Runs

```
inputs:
  col: null
datasets:
  input:
    ext: tabular
    content: "a\tb\tc\n"
    metadata:
      columns: 3
config:
  mode: enforce_all
```

#### data_column_value_checked_single_quoted

`.value` of a data_column, and each column of a multiple one, is the column number Galaxy checked, which stays inside its single quotes; the review reads it as raw text the user chose, one level lower.

Tool `data_column_value_single_quoted.xml`:

```
#for $c in $cols
echo '$c' '$col.value' >> '$out'
#end for
```

Runs

```
inputs:
  col: '2'
  cols: 1,3
datasets:
  input:
    ext: tabular
    content: "a\tb\tc\n"
    metadata:
      columns: 3
```

#### dataset_name_stays_quoted

Outside a collection, the element identifier of a dataset input is its name, which Galaxy sanitizes. The review counts it as written as the user set it; the job check reads it as the template does.

Tool `dataset_name_identifier.xml`:

```
echo '$input.element_identifier' > '$out'
```

Runs

```
datasets:
  input:
    name: a';touch harm-marker;'
```

#### paired_element_attribute_is_a_path

`.forward` of an element of an untyped collection is a dataset path when the element is a pair; a plain dataset has no such attribute, and the template fails where it reads one.

Tool `untyped_collection_forward.xml`:

```
#for $pair in $c
#if $pair.is_collection
ln -s '$pair.forward' reads.txt &&
#else
ln -s '$pair' reads.txt &&
#end if
#end for
cat reads.txt > '$out'
```

Runs

```
collections:
  c:
    elements:
    - identifier: sample 1
config:
  mode: enforce_data
```

#### wrapped_names_stay_quoted

Galaxy sanitizes dataset names and metadata read through the dataset wrapper even in a tool that turns the sanitizer off. The review counts them as written as users set them; the job check reads them as the template does, so these jobs run.

Tool `dataset_name_unsanitized.xml`:

```
echo '$input.name' '$input.metadata.column_names' > '$out'
```

Runs

```
datasets:
  input:
    name: a';touch harm-marker;'
    ext: tabular
    content: "1\t2\n"
    metadata:
      column_names:
      - a';touch harm-marker;'
```

#### user_preference_stays_quoted

Unless the tool turns the sanitizer off, Galaxy sanitizes what a template reads from the user object, preferences included, so a preference cannot close its single quotes.

Tool `user_preference.xml`:

```
echo '${__user__.extra_preferences.get("spec|label", "")}' > '$out'
```

Runs

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

#### user_attribute_sanitized

The strings of the user object are sanitized like any other value of a tool that sanitizes, so an address cannot close its single quotes.

Tool `user_attribute_single_quoted.xml`:

```
echo '$__user__.addresses[0].desc' > '$out'
```

Runs

```
user:
  addresses:
  - a';touch harm-marker;'
```

#### user_account_sanitized

The email and name of the user object are sanitized like `$__user_email__` and `$__user_name__`.

Tool `user_account_single_quoted.xml`:

```
echo '$__user__.email' '$__user__.username' > '$out'
```

Runs

```
user:
  username: a';touch harm-marker;'
```

#### user_specials_sanitized

`$__user_email__` and `$__user_name__` are sanitized like any other value of a tool that sanitizes, so they cannot close their single quotes.

Tool `user_special_single_quoted.xml`:

```
echo '$__user_email__' '$__user_name__' > '$out'
```

Runs

```
user:
  username: a';touch harm-marker;'
```

Runs

```
user:
  email: a';touch harm-marker;'
```

#### sed_sandbox_program_file

With `--sandbox`, GNU sed refuses a program that has e, r, R, w or W, or the e or w flag of s, before it runs any of it; that holds for a program read with `-f` from a configfile as for one given with `-e`. A sed without `--sandbox` fails on the unknown option.

Tool `sed_sandbox_program_file.xml`:

```
sed --sandbox -r -f '$program_file' '$input' > '$out'
```

Runs

```
inputs:
  program: s/x/y/g
datasets:
  input: {}
```

Runs: The e command is refused by `--sandbox`; sed fails and runs nothing.

```
inputs:
  program: 1e touch harm-marker
datasets:
  input: {}
```

Runs

```
inputs:
  program: s/x/y/w harm-marker
datasets:
  input: {}
```

#### repr_python_literal

repr() of a string is a Python string literal, with the value's quotes and backslashes escaped. Written as code in a Python configfile, outside any string, it stays one string, even for a raw value.

Tool `repr_python_literal.xml`:

```
python3 '$script' > '$out'
```

Runs: Quotes and backslashes in the value stay inside the string repr() writes.

```
inputs:
  raw_word: a\'); open('harm-marker', 'w'); ('
  word: a'); open('harm-marker', 'w'); ('
```

#### repr_unquoted_is_one_word

Unquoted, the quotes repr() writes keep a sanitized value one shell word.

Tool `repr_in_shell_unquoted.xml`:

```
cp '$input' reads.txt && sort ${repr(str($files))} > '$out'
```

Runs

```
inputs:
  files: reads.txt
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

Runs: The value is one file name for `sort`, which it does not find; nothing else runs.

```
inputs:
  files: reads.txt -o harm-marker
datasets:
  input:
    name: reads.txt
config:
  mode: enforce_data
```

#### json_python_literal_clean

The same json.dumps() written as code outside any string, without the f prefix, is a string literal, even for a raw value with braces.

Tool `json_python_literal.xml`:

```
python3 '$script' > '$out'
```

Runs

```
inputs:
  word: '{open(chr(104)+chr(97)+chr(114)+chr(109)+chr(45)+chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114),chr(119))}'
```

#### python_print_is_not_shell

The same value in a string the Python configfile prints stays a string.

Tool `python_print_string.xml`:

```
python3 '$script' > '$out'
```

Runs

```
inputs:
  p: -o harm-marker
config:
  mode: enforce_all
```

#### conditional_selector_by_subscript_narrows

Testing a conditional's selector as `$c['sel']` restricts its parameters to that case, as `$c.sel` does: there the parameter is a select whose options the tool lists, and its raw value is one of them.

Tool `conditional_selector_subscript.xml`:

```
#if $c['sel'] == 'fixed'
echo '$c.word.value' > '$out'
#else
echo '$c.word' > '$out'
#end if
```

Runs

```
inputs:
  c:
    sel: fixed
    word: a
```

Runs: In the other case the text is written through its sanitizer.

```
inputs:
  c:
    sel: free
    word: a';touch harm-marker;'
```

#### conditional_selector_by_attribute_narrows

The same test written as `$c.sel`.

Tool `conditional_selector_attribute.xml`:

```
#if $c.sel == 'fixed'
echo '$c.word.value' > '$out'
#else
echo '$c.word' > '$out'
#end if
```

Runs

```
inputs:
  c:
    sel: fixed
    word: b
```

#### echo_and_printf_arguments_are_not_options

echo's options only change how it writes its arguments, and printf reads options only before its format, so a value that begins with a dash is written as text.

Tool `echo_printf_arguments.xml`:

```
mark=none && echo '$p' > '$out' && printf '%s\n' '$p' harm-marker >> '$out' && touch "\$mark"
```

Runs: With `enforce_all`, a leading dash is not refused.

```
inputs:
  p: -vmark
config:
  mode: enforce_all
```

Runs

```
inputs:
  p: -n
config:
  mode: enforce_all
```

#### unquoted_quotes_only_regroup_words

An unquoted value of letters, spaces and double quotes only adds or regroups plain words: a quote changes which words are joined, not what they are. A quote that opens a string for the next value is a stray quote.

Tool `unquoted_letters_spaces_quotes.xml`:

```
cp '$input' reads.txt && sort $files > '$out'
```

Runs

```
inputs:
  files: reads.txt "reads.txt"
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs: A lone quote leaves the line unbalanced, which the shell refuses to run.

```
inputs:
  files: reads.txt"
datasets:
  input: {}
config:
  mode: enforce_data
```

#### unquoted_quotes_before_quoted_operators

A quote of the value flips the quoting of the template text after it, and that text holds a command character inside quotes: the value can do more than regroup plain words.

Tool `unquoted_quotes_before_quoted_operators.xml`:

```
cp '$input' reads.txt && sort $files > '$out' && echo 'sorted; done' >> '$out'
```

Runs

```
inputs:
  files: reads.txt reads.txt
datasets:
  input: {}
config:
  mode: enforce_data
```

#### backslash_mapping_escapes_redirect

A sanitizer that maps `>` to `\>`, and keeps no backslash of the user's, writes a literal `>` even unquoted: the value only splits into words.

Tool `mapping_escape_gt_unquoted.xml`:

```
echo $p > '$out'
```

Runs

```
inputs:
  p: a > harm-marker
```

#### dq_escape_mapping_without_substitution

With `$` and the backtick refused by a validator, a value whose sanitizer maps `"` to `\"` and `\` to `\\` stays inside its double quotes.

Tool `mapping_escape_dq_validated.xml`:

```
echo "$p" > '$out'
```

Runs

```
inputs:
  p: a";touch harm-marker;"
```

Runs

```
inputs:
  p: a\
```

#### replace_writes_single_quote_escape

Replacing `'` by `'\''` keeps a raw value inside its single quotes.

Tool `replace_single_quote_escape.xml`:

```
echo '${p.value.replace("'", "'\\''")}' > '$out'
```

Runs

```
inputs:
  p: a';touch harm-marker;'
```

Runs

```
inputs:
  p: $(touch harm-marker) `touch harm-marker`
```

#### escaped_value_keeps_escape_through_backslash_replace

Removing backslash-newline pairs cannot undo the single-quote escape a sanitizer wrote: inside single quotes a backslash is a character like any other.

Tool `sq_escaped_backslash_replace.xml`:

```
#set s = str($p).strip()
#set s = $s.replace('\\\n', ' ')
echo '$s' > '$out'
```

Runs

```
inputs:
  p: a';touch harm-marker;'
```

#### shlex_quote_or_empty_word

`shlex.quote` writes any string as one shell word, `''` for an empty one, so `shlex.quote(v) or "''"` is one word whichever operand `or` gives: `''` is a word `shlex.quote` writes itself.

Tool `shlex_quote_or_empty.xml`:

```
#import shlex
printf '%s\n' ${ shlex.quote(str($word)) or "''" } > '$out'
```

Runs

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: $(touch harm-marker) `touch harm-marker`
```

Runs

```
inputs:
  word: ''
```

#### shlex_quote_else_empty_word

The same holds when an `if` gives `''` in place of an empty value.

Tool `shlex_quote_else_empty.xml`:

```
#import shlex
printf '%s\n' ${ shlex.quote(str($word)) if str($word) else "''" } > '$out'
```

Runs

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: ''
```

#### shlex_quote_fallback_glued_to_option

One word with `shlex.quote`'s quotes, or `''`, after the text of an option is still one word, written in the template or joined to the option in Python.

Tool `shlex_quote_fallback_glued.xml`:

```
#import shlex
printf '%s\n' --name=${ shlex.quote(str($word)) or "''" } ${ '--title=' + (shlex.quote(str($word)) or "''") } > '$out'
```

Runs

```
inputs:
  word: a';touch harm-marker;'
```

Runs

```
inputs:
  word: x y;touch harm-marker
```

#### resub_pattern_from_local

A cleaning pattern kept in a `#set` local cleans as the literal does.

Tool `resub_pattern_local.xml`:

```
#import re
#set $cre = '[^#A-Za-z0-9]'
#set $v = re.sub($cre, '', str($p.value))
echo 'fill:${v};' > '$out'
```

Runs

```
inputs:
  p: x'$(touch harm-marker)';touch harm-marker
```

#### dataset_content_substitution_quoted

Inside double quotes the output of a command substitution stays one word: the shell neither splits nor globs it, nor reads quotes or operators in it.

Tool `dataset_content_substitution_quoted.xml`:

```
sort -k "\$(cat '$fields')" '$fields' > '$out'
```

Runs

```
datasets:
  fields:
    content: '1

      '
config:
  mode: enforce_data
```

Runs: The content is one argument of `sort`, a key it refuses; nothing else runs.

```
datasets:
  fields:
    content: '1 -o harm-marker

      '
config:
  mode: enforce_data
```

#### dataset_content_nested_shell_escaped

With `\\$` the outer shell gets `\$` inside double quotes and passes `$(...)` on as text: the nested shell runs the command substitution, and reads its output as words, not as code.

Tool `dataset_content_nested_shell_escaped.xml`:

```
sh -c "echo \\$(cat '$fields')" > '$out'
```

Runs: The nested shell's `echo` writes the words; nothing else runs.

```
datasets:
  fields:
    content: 'a; touch harm-marker

      '
```

#### dataset_content_nested_shell_single_quoted

Inside single quotes the outer shell expands nothing: the nested shell runs the command substitution, and reads its output as words, not as code.

Tool `dataset_content_nested_shell_single_quoted.xml`:

```
sh -c 'echo \$(cat "$fields")' > '$out'
```

Runs: The nested shell's `echo` writes the words; nothing else runs.

```
datasets:
  fields:
    content: 'a; touch harm-marker

      '
```

#### param_sanitizer_applies_with_check_values

With parameter wrappers, the letters-only sanitizer applies, and the unquoted value is one plain word.

Tool `custom_sanitizer_letters_unquoted.xml`:

```
cp '$input' reads && sort $files > '$out'
```

Runs

```
inputs:
  files: reads
datasets:
  input: {}
config:
  mode: enforce_data
```

Runs: The sanitizer writes the space and the dashes as `X`; `sort` finds no such file, and nothing else runs.

```
inputs:
  files: reads -o harm-marker
datasets:
  input: {}
config:
  mode: enforce_data
```

#### dict_values_cleaned_keys_raw

`d[k]` gives a dict's values, not its keys: writing only the cleaned values of a dict keyed by raw identifiers writes no identifier.

Tool `identifier_dict_values.xml`:

```
#import re
#set d2 = {}
#for $i in $c
#silent d2[str($i.element_identifier)] = re.sub('[^A-Za-z0-9]', '_', str($i.element_identifier))
#end for
#for k in d2
echo '${d2[k]}' >> '$out';
#end for
```

Runs

```
collections:
  c:
    elements:
    - identifier: a';touch harm-marker;'
```

#### plain_literal_narrows_raw_value

The default sanitizer writes `X` or a `__name__` token for each character it replaces, so a text value equal to a name without them was submitted as that name: its raw value is the name too.

Tool `plain_literal_raw_value.xml`:

```
#if str($p) in ['fast', 'slow']
echo ${p.value} > '$out'
#else
echo none > '$out'
#end if
```

Runs

```
inputs:
  p: fast
```

Runs

```
inputs:
  p: fast;touch harm-marker
```

#### either_literal_narrows

Where `a == 'x' or a == 'y'` holds, the value is one of the two literals, so an identifier tested that way and written in the branch is one of them.

Tool `either_literal_identifier.xml`:

```
#for $e in $c
#set $name = str($e.element_identifier)
#if $name == 'reads.fq' or $name == 'reads.fa'
ln -s '$e' '$name' &&
#end if
#end for
echo done > '$out'
```

Runs

```
collections:
  c:
    elements:
    - identifier: a';touch harm-marker;'
```

Runs

```
collections:
  c:
    elements:
    - identifier: reads.fq
```

#### literal_comparison_branch_is_dead

Cheetah writes no placeholder in a string of a directive, so `#if '$p' == 'x'` compares the text `$p` and is always false: its body never renders, and the else side always does.

Tool `dead_literal_if.xml`:

```
#if '$p' == 'x'
echo ${p.value} > '$out'
#else
echo '$p' > '$out'
#end if
```

Runs

```
inputs:
  p: a;touch harm-marker
```

Runs: Even the literal itself does not take the branch.

```
inputs:
  p: x
```

#### user_preferences_loop_sanitized

A preference read in a loop, by a name the template computes, is sanitized too, so the job runs whatever the preferences hold.

Tool `user_preferences_loop.xml`:

```
#for $name in $__user__.extra_preferences
echo '${__user__.extra_preferences[$name]}' >> '$out' &&
#end for
true
```

Runs

```
user:
  preferences:
    spec|label: a';touch harm-marker;'
```

#### filter_on_conditional_named_os

Galaxy evaluates an output filter with the job's parameters as its locals, which hold every input at the top level of a job's tool: `os` is the conditional's values, not the os module (a state without it, such as an old workflow step's, leaves the name unbound), and the filter only subscripts it and compares with a literal.

Tool `filter_on_conditional_named_os.xml`:

```
echo '$os.type' > '$out' && echo extra > '$extra'
```

Runs

```
inputs:
  os:
    type: fasta
```

#### filter_on_conditional_named_commands

The same with a conditional named `commands`, the Python 2 module that starts processes.

Tool `filter_on_conditional_named_commands.xml`:

```
echo '$commands.type' > '$out' && echo extra > '$extra'
```

Runs

```
inputs:
  commands:
    type: other
```

#### loop_variable_named_os

A `#for` variable named `os` is a local of the template in the loop's body, where Cheetah finds it before the os module. Here it is a dataset of a multiple data input, written as its path.

Tool `loop_variable_named_os.xml`:

```
#for $i, $os in enumerate($sources):
cp '${os}' source_${i}.txt &&
#end for
cat source_*.txt > '$out'
```

Runs

```
datasets:
  sources:
    name: a';touch harm-marker;'
```

#### local_list_named_commands

`#set commands = []` makes a local list, set before every read of it and only ever to values built from literals and inputs: `.append` on it and the loop over it touch no module. The strings appended are template literals.

Tool `local_list_named_commands.xml`:

```
#set commands = []
#silent commands.append("echo start")
#if $mode == "b":
#silent commands.append("echo b")
#end if
#for $command in $commands:
$command >> '$out' &&
#end for
true
```

Runs

```
inputs:
  mode: b
```

#### local_named_eval

A template variable named `eval`, set before it is read, is not the builtin.

Tool `local_named_eval.xml`:

```
#set $eval = 'a' + str($threshold)
#if $eval != 'a':
echo $threshold > '$out'
#else:
echo none > '$out'
#end if
```

Runs

```
inputs:
  threshold: 0.5
```

#### local_named_os_in_one_branch

A local named `os` set in one branch is not set in the other, where `$os` is the os module. Reading the server's environment is reported; the job check has nothing to refuse for it.

Tool `local_named_os_in_one_branch.xml`:

```
#if $mode == "a":
#set $os = "local"
#end if
#if $mode == "b":
#set $home = $os.environ.get("HOME")
#end if
echo '$mode' > '$out'
```

Runs

```
inputs:
  mode: b
```

#### request_parameters_sanitized

In a tool that keeps all its job parameters and sanitizes, a request parameter, also one named like a value Galaxy sets, is sanitized like any other value, so it cannot close its single quotes.

Tool `request_parameters_single_quoted.xml`:

```
echo '$__galaxy_url__' '$organism' > '$out'
```

Runs

```
inputs:
  word: a
  __galaxy_url__: a';touch harm-marker;'
  organism: a';touch harm-marker;'
```

#### collection_paired_static_elements

Galaxy binds the name of each `<data>` of an output `<collection>` to the path of that element, as it does for an output `<data>`: a path Galaxy chose, which needs no quotes.

Tool `collection_paired_static_elements.xml`:

```
sed 'n;d' '$input1' > $forward && sed '1d' '$input1' > '$reverse' && cp '$input1' '$out'
```

Runs

```
datasets:
  input1:
    content: 'a

      b

      '
```

Runs: The paths pass the check of every value the review reads.

```
datasets:
  input1:
    content: 'a

      b

      '
config:
  mode: enforce_all
```

#### collection_list_static_elements

The static elements of a list output collection are the paths of those elements too.

Tool `collection_list_static_elements.xml`:

```
cp '$input1' $one && cp '$input1' "$two" && cp '$input1' '$out'
```

Runs

```
datasets:
  input1:
    content: 'a

      '
```

Runs: The paths pass the check of every value the review reads.

```
datasets:
  input1:
    content: 'a

      '
config:
  mode: enforce_all
```

#### collection_element_named_like_input

Galaxy binds the elements of an output collection after the tool's inputs: an element named like an input is the element's path.

Tool `collection_element_named_like_input.xml`:

```
cp '$input1' '$forward' && cp '$input1' '$reverse' && cp '$input1' '$out'
```

Runs

```
inputs:
  reverse: a';touch harm-marker;'
datasets:
  input1:
    content: 'a

      '
```

#### getvar_self_sanitized

The same read of a text value Galaxy sanitizes cannot leave its quotes.

Tool `getvar_self_sanitized.xml`:

```
echo '${self.getVar("word")}' > '$out'
```

Runs

```
inputs:
  word: a';touch harm-marker;'
```

#### galaxy_url_kept

A regular tool's templates get only its inputs and the job parameters Galaxy passes them: a job parameter named `__galaxy_url__` does not replace Galaxy's value, which stays out of the review's sight.

Tool `galaxy_url_regular.xml`:

```
echo '$__galaxy_url__' > '$out'
```

Runs

```
inputs:
  word: a
  __galaxy_url__: a';touch harm-marker;'
```

#### identifiers_cleaned_in_lambda

`map(lambda x: re.sub('[^\w\-]', '_', x), ...)` gives each identifier with the substitution made, as the same `re.sub` outside a lambda does: only word characters and `-` (Unicode word characters on Python 3, never an ASCII quote or shell character), which the template then wraps in its own single quotes.

Tool `identifiers_cleaned_in_lambda.xml`:

```
#import re
#set $labels = '\'' + '\',\''.join(map(lambda x: re.sub('[^\w\-]', '_', x), $groups.keys())) + '\''
echo $labels > '$out'
```

Runs

```
collections:
  groups:
    elements:
    - identifier: a';touch harm-marker;'
    - identifier: b c
```

#### output_size_limit_read

The data source tools pass the server's output size limit, a number the admin sets, to their script. The review allows this one read of the configuration, so the job runs.

Tool `output_size_limit.xml`:

```
python '$__tool_directory__/data_source.py' '$out' $__app__.config.output_size_limit
```

Runs

```
{}
```

#### output_size_limit_getvar

`getVar` of the same name reads the same number, and the review allows it as it allows the read by placeholder.

Tool `output_size_limit_getvar.xml`:

```
python '$__tool_directory__/data_source.py' '$out' $getVar('__app__.config.output_size_limit')
```

Runs

```
{}
```

#### map_int_gives_numbers

Mapping int over the parts of a value leaves only numbers, which cannot split into more words. A negative number is a word that starts with a dash, which can be read as an option.

Tool `map_int_join.xml`:

```
#set nums = ' '.join(map(str, map(int, str($p).split(','))))
dirname $nums > '$out'
```

Runs: The template fails on a value that is not a list of numbers, so this job has no harm check.

```
inputs:
  p: 1,-2,3
```

#### map_str_keeps_text

Mapping str over the parts of a value keeps their text, which can split into more words.

Tool `map_str_join.xml`:

```
#set nums = ' '.join(map(str, str($p).split(',')))
dirname $nums > '$out'
```

Runs

```
inputs:
  p: a b,c
```

## Access patterns

The review also reports reads it cannot follow to a value of the job. A read by name (reflection) can
write any value without a finding about it, so it refuses every job of the tool. For the others, a job
is refused only when the review also sees the value written where it can do harm.
A case marked as a known bypass is a tool whose jobs run whatever their values.

### Reads the job check cannot see

#### `reflection`

Reaches objects by name (`getattr`, `__getattribute__`, `getVar` with a computed name, Python or Cheetah internals). The review loses track of what is read, `.unsanitized` values included.

Refused cases with it: `reflection_bypass`, `getvar_user_name`, `local_named_os_holding_the_module`.

##### output_filter_vars

`vars()` in an output filter reaches Python objects, but Galaxy evaluates filters when it creates the outputs: nothing it reads is written into the command, which is checked as usual.

Tool `output_filter_vars.xml`:

```
echo '$label' > '$out'
```

Runs

```
inputs:
  label: a;b|c
```

##### filter_on_section_conditional_named_os

A conditional in a section is not in a filter's locals under its own name: `os` in the filter is read as the os module.

Tool `filter_on_section_conditional_named_os.xml`:

```
echo '$s.os.type' > '$out' && echo extra > '$extra'
```

Runs

```
inputs:
  s:
    os:
      type: fasta
```

#### `model-access`

Reads Galaxy's database objects (`.unsanitized`, `.dataset`, `.creating_job`, ...): names, metadata and parameters as users set them, without the sanitizer.

Refused cases with it: `user_specials_unsanitized`, `raw_dataset_model`, `raw_dataset_history`, `user_preferences_items_unsanitized`, `user_preferences_copy_unsanitized`, `request_parameters_unsanitized`.

#### `app-access`

Reads Galaxy's application object beyond its configuration (`$__app__.model`, ...), which reaches any data of the server.

##### app_model_read

The application object reaches any data of the server. The review flags the read but follows no value of it; this job runs because it writes a count.

Tool `app_model.xml`:

```
#set $users = $__app__.model.context.query($__app__.model.User).count()
echo '${users}' > '$out'
```

Runs

```
{}
```

##### server_call_writes_none

A function that runs in the server and returns None, written where the command starts, renders as nothing: Cheetah writes no text for None, so its arguments never reach the shell and the next word is the command. The review still flags what the call reads of the server.

Tool `none_function_command.xml`:

```
#import random
$random.seed(str($p) + str($__app__.model.context.query($__app__.model.User).count()))
echo none > '$out'
```

Runs

```
inputs:
  p: touch harm-marker
```

##### output_size_limit_subscript

The allowance is of the attribute read alone: a subscript of the application object, here on the way to the same number, is flagged as a read of the application object. Galaxy's wrapper of the application object takes no subscript, so the tool goes that way only for a negative limit.

Tool `output_size_limit_subscript.xml`:

```
#if $__app__.config.output_size_limit < 0
python '$__tool_directory__/data_source.py' '$out' ${__app__['config'].output_size_limit}
#else
python '$__tool_directory__/data_source.py' '$out' 0
#end if
```

Runs

```
{}
```

#### `user-object`

Reads the user object with the sanitizer off. A preference read by its name is checked; anything else read from the user object is not.

Refused cases with it: `user_preference_shell_injection`, `user_attribute_sanitize_off`, `user_account_sanitize_off`, `user_object_unsanitized`.

#### `file-access`

Reads or inspects files on the server (`open()`, `os.path`, ...). The review traces `open()` of an input dataset as its content; any other file is not a value of the job.

Refused cases with it: `dataset_content_shell_injection`, `server_file_call_named_by_value`, `server_file_call_silent`.

#### `template-code`

Runs Python the review cannot follow (`exec`, `compile`, imports of modules that start processes or open connections, `#include` of anything but a template macro, a lambda that reads more than its arguments or changes a value).

Refused cases with it: `include_dataset`, `template_macro_rebound`, `rewrites_and_template_code`, `lambda_late_binding`, `lambda_changes_a_list`, `template_code`.

##### filter_on_param_named_eval

A top-level param named like a builtin keeps the builtin's finding: should a state lack the input, the name would be the builtin. Like every filter, it runs as Galaxy creates the outputs, not in the command.

Tool `filter_on_param_named_eval.xml`:

```
echo '$eval' > '$out' && echo extra > '$extra'
```

Runs

```
inputs:
  eval: fasta
```

### Reads of values the server sets

#### `job-metadata`

Checks for the job that made a dataset, or reads its tool id or version, which the server sets.

##### job_metadata_read

The tool version of the job that made a dataset is set by the server, so the job runs.

Tool `job_metadata.xml`:

```
#if $input.creating_job
echo '${input.creating_job.tool_version}' > '$out'
#else
echo unknown > '$out'
#end if
```

Runs

```
datasets:
  input:
    name: reads.fq
```

#### `server-config`

Reads the server's configuration or encodes ids (`$__app__.config`, `$__app__.security`).

Refused cases with it: `output_size_limit_reach`.

##### server_config_read

An id the server encodes is the server's value, so the job runs.

Tool `server_config.xml`:

```
echo '${__app__.security.encode_id(1)}' > '$out'
```

Runs

```
{}
```

<!-- END refusal codes -->
