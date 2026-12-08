# Tool security tooling

`galaxy-tool-util` has command line tools for the [static security review](../admin/tool_security_review.md)
of tools that are not loaded in a Galaxy: tools in a directory, two versions of a set of tools, and a
repository's tools across its history. They apply [tool patches](../admin/tool_security_review.md) offline when
given collections, and every one of them is a thin `main(argv)` over library functions that return pydantic
models, so planemo and other tools can call them directly.

These tools report findings of real tools. Before a fix is released, their output tells an attacker where
to look: do not paste it into a public issue or pull request, and keep their caches private (they are
created 0700, with files 0600).

## Summaries of a directory

```console
$ galaxy-tool-security-review --summary tools/
```

prints each tool's review, then counts: findings by rule and severity, tools by uncheckable code, patch state
and disposition, and the 20 worst tools (worst severity first, then the most findings). With `--json`, the
summary is added under the top-level key `__summary__`; without `--summary` the JSON is unchanged.

## Comparing two sets of tools

```console
$ galaxy-tool-security-diff BEFORE AFTER
```

compares the reviews of two sets of tools, such as a pull request's base and head. Each side is one of:

- a directory or tool file, reviewed now;
- `git:<repo path>@<rev>[:<subdir>]`, a git revision, archived with `git archive` into a private temporary
  directory, which is removed afterwards;
- a JSON file: a saved scan (`galaxy-tool-security-scan`), or the output of `galaxy-tool-security-review
  --json`.

A tool is identified by its id and version; when one id and version appear twice on a side, the tool file's
path relative to the side's root tells them apart. A finding is identified by its rule, place (location and
quoting context) and the inputs it reads and how, as the review CLI matches findings across a tool patch: a
finding that only moved to another line is unchanged, one that now reads another input is cleared there and
new here, and one whose severity changed is `changed`, not cleared. For each tool that changed, the diff lists
the findings introduced, cleared and changed, and the uncheckable codes added and removed. A tool on one side
only is `added` or `removed`, with its findings introduced or cleared. A tool reviewed before whose file no
longer parses, or whose review now raises, is `unreviewable`: none of its findings counts as cleared.

- `--tool-patch-path` (repeatable) applies collections on both sides before reviewing, with every op applied.
  Saved JSON sides are compared as they were saved.
- `--fail-on-introduced [SEVERITY]` exits 1 when a finding at or above the severity (any, without one) is new
  or went up to it, when a tool is `unreviewable`, or when the after side has an error at a new path: a change
  that stops a tool from being reviewed never passes.
- `--rule` and `--tool-id` (glob) narrow the comparison.
- `--json` prints the diff (`galaxy-tool-security-diff`).

## Following a repository's tools across its revisions

```console
$ galaxy-tool-security-chain OWNER/NAME [--tool-patch-path collection/] [--installed tools.yml]
```

reviews every revision of a Tool Shed repository, or of a local clone, git directory or archived trees, and
shows one timeline per tool id. Each row is a revision that has the tool: its revision number and short node
(`*` when the Tool Shed can install it, `I` when it is installed), the tool version, the prefix of its content
digest, the unpatched counts of critical, high, medium and low findings, the patch states, the patched counts,
and the revision's events.

The sources:

- `OWNER/NAME` alone fetches the repository from the Tool Shed (`--tool-shed URL`, default the main Tool Shed).
- `--hg PATH` reads a local hg clone.
- `--git PATH --path SUBDIR [--revs A..B]` reads the commits of a git repository that touch `SUBDIR`.
- `--trees DIR [--revs C1,C2,...]` reads directories named by changeset, such as earlier archived sweeps. Give
  `--revs` in history order; otherwise the trees are taken in name order, and the chain says so. Per-changeset
  overrides are chosen by the directory name, so a tree named by a 12-digit node misses an override named by the
  full node.

With `--hg` and `--trees`, `OWNER/NAME` names the Tool Shed guids of the tools, so that Tool Shed patch keys
match them. `--since CHANGESET` starts at a revision, and `--tool-id` (repeatable) keeps only some tools.

A tool content is its id, version and `expanded_sha256`: the sha256 of the expanded tool's canonical (C14N)
XML, the digest the patch database's coverage records. Each content is patched and reviewed once per set of
patch files that applies to it: the revision's changeset chooses per-changeset overrides, so the same content
can be patched differently at two revisions. The events, derived per tool id in revision order:

- `finding_introduced`: a finding of the unpatched content appears;
- `fixed_upstream`: a finding of the unpatched content goes away, and does not come back later;
- `patch_applies`, `patch_already_applied` (the content already has the fix) and `patch_mismatch`: one range
  of consecutive revisions per patch file, change kind and state;
- `exposed`: a revision checked for exposure whose patched content has a finding at or above `--severity`
  (default `high`), or an outstanding advisory (a mismatched security patch whose file's checks do not pass,
  an advisory that says the tool is vulnerable, also on a patch that applied, or a collection's failing checks:
  an `exposed` patch state), or whose review failed. With `--installed`, the installed revisions are checked;
  otherwise the installable ones; for
  a source without installability (git, trees), the last revision;
- `same_version_drift`: one id and version with more than one content, the case per-changeset overrides exist
  for.

Which findings count is the refusal rule's, read from the assessments, so the chain follows any change to it.
A revision whose review failed is unknown: it neither introduces nor fixes a finding. Interactive tools, by
their declared `tool_type`, are left out as Galaxy leaves them out (Galaxy decides by the class it builds, which
a `<type>` element can change). A tool that imports macros from outside the archived tree is not reviewed,
and is listed as an error.

The summary of each tool lists the revisions with outstanding findings, those a patch covers (findings before
it, none after), the exposed ones, the derived fix points, and the `fixed_in` of the advisories of its patch
files. `--installed FILE` takes an ephemeris tool list (`tools: [{name, owner, revisions: [...]}]`, of which the
entries of `OWNER/NAME` count) or a list of changesets. `--installable-only` follows only the installable
revisions. `--fail-on-exposed` exits 1 when a revision is exposed. `--json` prints the chain
(`galaxy-tool-security-chain`).

### Data sources and the cache

The cache is `--cache DIR`, by default `$XDG_CACHE_HOME/galaxy-tool-security` (`~/.cache/...`):

| Path | What |
|---|---|
| `toolshed/<host>/hg/<owner>/<name>/` | the `hg clone -U` of a Tool Shed repository |
| `toolshed/<host>/trees/<owner>/<name>/<node>/` | the repository archived at a changeset |
| `toolshed/<host>/installable/<owner>/<name>.json` | the last answer of `get_ordered_installable_revisions` |
| `hg/trees/<node>/` | a local clone archived at a changeset |
| `git/trees/<commit>-<subdir digest>/` | a git directory archived at a commit |
| `reviews/<expanded_sha256>-<Galaxy version>-<patch engine version>-<patch digest or none>.json` | the assessment of a content |

Trees never expire, since a changeset's content never changes; test data is left out of them. The Tool Shed's
HTTP file and archive endpoints refuse automated clients, so it is read through the hg wire protocol: the clone
is made once and pulled only when a wanted changeset (an installable or installed one) is missing, and the
installable revisions are asked for once per run. Network operations are at least `--min-interval` seconds
apart (default 1) and carry a generic User-Agent. Each repository has a lock, so two runs do not fetch into it
at once. The reviews are keyed by the Galaxy version, so a development checkout keeps them across changes to
the analyser: remove `reviews/` after changing it. A large repository's history can take a lot of disk;
`du -sh` the cache to see it.

### Offline use

`--offline` uses only the cache: the clone, the trees and the last installable answer. What is missing is an
error that names it, such as a repository never cloned or an installed changeset the clone lacks. `--hg`,
`--git` and `--trees` never use the network.

### Mercurial

Tool Shed and local hg sources run `hg` as a subprocess: `--hg-cmd`, else `hg` on `PATH`, else the `hg` beside
the running Python (a Galaxy virtualenv has one, since Galaxy depends on Mercurial). Mercurial is not a
dependency of `galaxy-tool-util`; without it these sources stop with an error that says so.

## Safety

- Tool content is data. Tool files are parsed and their macros expanded; no command, script, `<code>` file or
  Cheetah template of them is run.
- hg runs with `HGRCPATH=""` and `HGPLAIN=1`, and git with `GIT_CONFIG_NOSYSTEM=1` and
  `GIT_CONFIG_GLOBAL=/dev/null`, so no hooks, extensions, aliases or credential helpers of the user or the
  system apply. A local clone's own `.hg/hgrc` or `.git/config` still applies: only read clones you trust.
- Archived trees lose every symlink that resolves outside them, and every hard link; their directories are 0700
  and files 0600. A git directory's symlink to a file elsewhere in the repository, such as a shared macros
  file, becomes a copy of that file.
- Macro expansion reads only files inside the archived tree: a tool that imports macros from outside it is not
  reviewed. Directories you scan yourself are read as they are.
- Network requests are rate limited and identify only as `galaxy-tool-security-chain`.

## JSON formats

Each document has `format` and `format_version`; a change of shape bumps the version.

| Format | Version | Written by |
|---|---|---|
| `galaxy-tool-security-scan` | 1 | `directory.scan_paths` |
| `galaxy-tool-security-diff` | 1 | `galaxy-tool-security-diff --json` |
| `galaxy-tool-security-chain` | 1 | `galaxy-tool-security-chain --json` |
| `galaxy-tool-security-toolbox-report` | 1 | `galaxy-tool-security-report` (galaxy-app) |

Each tool in them is a `ToolAssessment` (`assessment_format_version` 1), the model of the admin API: its
identity, `status`, `exclusion`, `patches`, outstanding `severities` and `dispositions`, `codes`,
`advisories_outstanding`, and with detail its `review` and `patch_review`. A finding carries its `refs`
(accessor, param and key of each value it reads), which identify it across scans.

## Library API for planemo

| Call | Returns |
|---|---|
| `galaxy.tool_util.security.assessment.assess_tool_source(tool_source, *, patch_db, guid, tool_path, changeset, threshold)` | `ToolAssessment` |
| `galaxy.tool_util.security.assessment.finding_identity(finding)` | what identifies a finding across changes |
| `galaxy.tool_util.security.directory.scan_paths(paths, *, patch_db)` | `ScanDocument` |
| `galaxy.tool_util.security.directory.summarize(scan)` | `ScanSummary` |
| `galaxy.tool_util.security.directory.diff_scans(before, after)` | `ScanDiff` |
| `galaxy.tool_util.security.directory.scan_git_revision(repo, rev, subdir)` / `load_scan(side)` | `ScanDocument` |
| `galaxy.tool_util.security.directory.offline_patch_database(paths)` | `ToolPatchDatabase` with every op applied |
| `galaxy.tool_util.security.chain.sources.{ToolShedSource, HgSource, GitSource, TreeSource}` | `.revisions()`: a list of `Revision` |
| `galaxy.tool_util.security.chain.engine.build_chain(revisions, *, repository, patch_db, tool_ids, installed, cache)` | `ToolChain` |
| `galaxy.tool_util.security.render.{print_scan, print_summary, print_diff, print_chain}` | text |

planemo walks tools its own way, so the per-tool entry point takes a `ToolSource`, as `lint_tool_source` does;
the path-walking helpers are conveniences.
