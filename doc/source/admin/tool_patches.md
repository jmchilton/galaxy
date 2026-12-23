# Tool Patches

Galaxy can patch installed tools when it loads them. A tool patch is a small declarative edit to a tool's XML for one tool version, such as a changed command line. Galaxy applies it in memory, after macro expansion. The tool's files on disk and its version stay unchanged. Patches come in **collections**, directories of patch files that Galaxy reads at startup.

Tool patching is off until you list a collection, and removing the collection turns it off again (see [Jobs and reproducibility](#jobs-and-reproducibility)). The Galaxy project maintains a public collection at [galaxyproject.github.io/tool-patches](https://galaxyproject.github.io/tool-patches/#/). That site covers what the collection contains and how to write a patch. This page covers running a collection: adding it, choosing what may apply, and checking what applied.

## Adding a collection

1. Put the collection somewhere every Galaxy process can read, for example by cloning [galaxyproject/tool-patches](https://github.com/galaxyproject/tool-patches) to `/srv/galaxy/tool-patches`.
2. List it in `galaxy.yml`:

   ```yaml
   galaxy:
     tool_patch_paths:
       - /srv/galaxy/tool-patches
   ```

3. Restart every Galaxy process: web, job handlers and Celery workers. Galaxy reads collections once per process, so updating a collection (a `git pull`, say) also takes a restart.

On startup each process logs one line per collection it loaded:

```
tool patches: loaded collection <name> <version> from /srv/galaxy/tool-patches
```

A directory that isn't a valid collection is logged at error level (`tool patches: skipping collection ...`) and ignored, and Galaxy starts without it. A single invalid patch file is skipped with an error naming the file, and the rest of the collection still loads.

### Several collections

`tool_patch_paths` is ordered. For each tool version, Galaxy takes the patch from the first listed collection that has a file for that tool. To override the project's patch for one tool, list your own collection first. Galaxy never falls back to a later collection's patch, even when the first file doesn't apply to the installed tool or fails to load, but it still runs the later collections' [checks](#checks).

Relative paths resolve against Galaxy's `config_dir`, the directory that holds `galaxy.yml` by default. The entry `builtin` names a collection packaged with Galaxy, which holds no patches in this release.

## Release gating

A compatibility (`compat`) change names the first Galaxy release series that needs it, and an older Galaxy leaves it out. You can therefore list a collection ahead of an upgrade. Other kinds of change, such as security fixes, aren't tied to a release.

## Choosing which patches apply

Two options limit which patches Galaxy applies. A patch over either limit is not applied, and its patch state becomes `advisory` with a code saying why.

| Option | Default | Effect | Advisory code |
|---|---|---|---|
| `tool_patch_reproducibility` | `ordinary_inputs` | The highest reproducibility impact allowed, from lowest: `identical`, `rejects_inputs`, `unusual_inputs`, `ordinary_inputs`. Each patch file declares its level. | `reproducibility_above_cap` |
| `tool_patch_dependency_changes` | `true` | Whether a patch may change a tool's dependencies, the packages and containers it runs with. | `dependency_changes_disabled` |

A patch at `identical` leaves job outputs byte-identical, so every `tool_patch_reproducibility` setting allows it. [Configuration Options](options.rst) describes each level.

## Checks

A patch file with security changes can carry checks, which tell Galaxy whether the problem is gone from the tool it loaded. Galaxy runs the checks of every listed collection, whether or not that collection's patch applied, so a tool fixed by an upgrade or by your own patch passes too.

When a check fails, the problem is still there and the tool gets the patch state `exposed`. Galaxy still loads the tool and runs its jobs as usual, and each process logs one warning per tool:

```
tool patches: <owner>/<repo>/<tool_id>/<version> is exposed: <collection> <collection_version> <patch_file> fails "<reason>"
```

To clear it, upgrade the tool to a version with the fix, or get the fix onto the installed version: list that collection before the one that overrides it, or add the fix to your own collection's file.

A collection written for a later Galaxy may hold checks this Galaxy can't read. Galaxy skips those checks, still uses the rest of the file, and logs a warning naming them. Upgrade Galaxy to run them.

## Checking what applied

The outcome for each patched tool is its **patch state**:

| State | Meaning | What to do |
|---|---|---|
| `applied` | Galaxy applied the patch. | Nothing. |
| `already_applied` | The installed tool already contains the fix. | Nothing. |
| `mismatch` | The patch doesn't fit the installed tool, usually because the tool's content differs from what the patch was written for. Galaxy leaves the change out. | Nothing if `checks` is `passed`: the tool was fixed some other way. Otherwise update the repository to its latest installable revision at that version. If the mismatch persists, report it to the collection. |
| `skipped` | Every compat change in the file is for a later Galaxy release (see [Release gating](#release-gating)). | Nothing. |
| `advisory` | No change of this kind was applied. Either a policy limit held the patch back, or the collection has an advisory for this tool version instead of a patch. | Follow the advisory's message, which may ask you to raise a limit or upgrade the tool. |
| `exposed` | A check found the problem still present in the loaded tool (see [Checks](#checks)). The tool loads as usual. | Upgrade the tool, or get the fix onto it. |
| `shadowed` | An earlier collection's file for this tool is unusable, and it keeps this collection's patch from applying (see [Several collections](#several-collections)). | Fix or remove the earlier collection's file, or reorder `tool_patch_paths`. |

`already_applied` is not proof that a tool is fixed. A patch that only removes something also reads this way when it finds nothing to remove. For a security fix, look at the result of its checks.

Galaxy logs each state as the tool loads: `applied` at info level, `mismatch` and `advisory` as warnings, and `already_applied`, `skipped` and `shadowed` at debug level. An `applied` patch is logged as a warning when its file also has an advisory, which describes what the patch leaves open. The lines name the tool, the collection and the patch file:

```
tool patches: <owner>/<repo>/<tool_id>/<version> compat patch applied from galaxyproject/tool-patches:patches/<owner>/<repo>/<tool_id>/<version>.yml
```

Admins also see the states in the tool API. `GET /api/tools/{tool_id}` adds a `patches` list for a patched tool, with these fields among others:

- `state` and `kind`: the patch state, and the kind of change it is for (`security`, `compat` or `python2to3`).
- `collection` and `path`: the patch file, which says what the patch changes and which jobs it affects.
- `advisory`: the advisory, if there is one.
- `checks`: `passed`, `failed` or `unreadable` (none failed, but Galaxy couldn't read at least one), for a file with checks. `failed_checks` and `unreadable_checks` name the checks.

Other users never see `patches`.

## Jobs and reproducibility

A patched tool keeps its version, so jobs run before and after a patch show the same tool version. Galaxy does not record on a job whether a patch applied. The job cache treats patched tools like any other tool, and a cached job from before a patch can be reused. Removing a collection from `tool_patch_paths` and restarting returns every tool to its installed content.

## Further reading

- [The tool-patches collection](https://galaxyproject.github.io/tool-patches/#/): what it patches and why.
- [Patch file format](https://galaxyproject.github.io/tool-patches/#/docs/format): for writing patches and checks, and for how Galaxy decides a patch's state.
- [Configuration Options](options.rst): `tool_patch_paths`, `tool_patch_reproducibility` and `tool_patch_dependency_changes`.
