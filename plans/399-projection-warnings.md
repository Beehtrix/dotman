---
status: done
---

# Projection warnings and failure reasons (#399)

## Goal

A custom Render, Capture or comparison command can tell the user something
without breaking the private output contract:

1. Part 1 (#399): on exit 0, each stderr line that starts with
   `dotman-warning:` becomes a warning Diagnostic on the target.
2. Part 2 (follow-up, after Part 1 lands): on a non-zero exit, each stderr line
   that starts with `dotman-error:` becomes the failure reason, instead of only
   `exit N`.
3. Part 3: the dotfiles GPU selector (`~/Projects/dotfiles/scripts/select_render_gpu.py`)
   emits its Vulkan warning with the marker, and its doc drops the note that
   push hides it.

## Intention

The reporter's render script picks a GPU and warns on stderr when that GPU has
no Vulkan driver. The output is still correct, so failing is wrong, yet
`dotman push --dry-run` showed nothing. Dotman drops all projection stderr on
purpose (commit c795dc4): it can hold payload bytes and private staging paths,
and tools such as `gpg --decrypt` print chatter on every success. A marker lets
the command author choose what to publish; everything else stays private.

## Scope & Constraints

- Only marked lines are published, verbatim (no path scrubbing; c795dc4 removed
  scrubbing). Unmarked stderr stays dropped on success and on failure.
- Part 1 ignores `dotman-warning:` lines on a non-zero exit (decision Q2-a).
- Warnings use the existing `Diagnostic(severity="warning")` channel. An in-sync
  target with a warning keeps today's rule: it becomes a row and opens the
  interactive Deck (decision Q1-a).
- The human log prefixes warning diagnostics with the styled `warning:` term, as
  the Deck already does.
- The standalone `dotman capture patch --render` CLI path
  (`template_commands.py`) is out of scope.
- Docs: `docs/repository.md` (custom commands), `docs/sync.md` where it lists
  diagnostics, `skills/dotman/SKILL.md`.

## Work Plan

Part 1, layer A (push, pull and planning-time sync projections):
- `projection.project_file_view` returns `ProjectedView(content, warnings)`;
  parse marked lines from stderr on exit 0.
- `sync_observation._observe_file` attaches the warnings as
  `Diagnostic("projection-warning", text, "warning")`, deduplicated.
- Update the other callers (`sync_session._render`, `sync_capture`) to read
  `.content`.
- Log: `sync_deck_command.visible_entry` prefixes warning messages.

Part 1, layer B (projections run while building a sync Proposal):
- Warnings from `_render` / `_capture` (and patch capture's Render of the
  candidate) are cached with the projected payload and carried on the Proposal
  beside `checkpoint_warnings`, so they show for the row and in the result, once.

Part 2: `dotman-error:` lines on a non-zero exit extend the failure message.

Part 3: dotfiles script, its test and `docs/render-gpu.md`.

## Validation

- Existing suites: `uv run pytest tests -q -x` (change-scoped first).
- One independent test agent after Part 1 is committed (gpg-style chatter
  ignored, marked line shown in push/pull/sync log and JSON, in-sync target with
  warning, failing command ignores warning markers, dedupe).
- Separate reviewer over production + tests.
- Manual probe with isolated HOME/XDG dirs.

## Progress

- [x] Part 1 layer A
- [x] Part 1 layer B
- [x] Part 1 docs + skill (full suite green; isolated probe showed push, pull,
  sync, JSON, in-sync, gpg chatter hidden, failed run hides its marker)
- [x] Part 1 tests (test agent) and review (Gemini Carbon). Review found two
  bugs, fixed in 8559af8 (no-Base skip hid a unit's diagnostics) and 2cc1019
  (patch validation Render warnings lost from the Render cache); its two test
  gaps (Deck, checkpoint qualification) are covered in 895943d.
- [x] Part 2: feature, tests, and review (Gemini Carbon: no production bugs;
  its test gaps, Proposal-time failures and escaping, are covered).
- [x] Part 3: dotfiles branch feat/gpu-dotman-markers (1fd42397), to merge
  once a dotman with Parts 1-2 is installed.

## Surprises & Discoveries

- Planning only runs Render when needed: `push` always renders; `sync` renders
  during planning only when `compare.repo = "render"` (the `jinja-patch` preset
  does), otherwise while building the Proposal (layer B).

- A warning on an Observation would have withheld obsolete-Base reclamation for
  its whole directory (`_reclaim_obsolete_bases`); provider warnings are now
  excluded from that check.
- Four session paths read the Capture cache directly; they now go through
  `_captured`, since the cache holds (payload, warnings).
- An in-sync unit gets a never-included "diagnostic" row only to show its
  warnings, so "unincluded row" alone no longer withholds Base reclamation;
  only unincluded drift rows do.
- With `--no-confirm`, a unit skipped for lacking a Sync Base has the skip line
  as its only human entry; any diagnostic it carried (warnings included) was
  never printed before 8559af8.
- `tests/cli/test_prune.py::test_doctor_reports_an_unlistable_state_folder_as_a_failed_check[candidate]`
  fails on Python 3.14 (its strict xfail expects PermissionError, #384) and
  passes as xfail on 3.13; unrelated to this work.

## Decisions

- Marker on stderr (`dotman-warning:`) over a `DOTMAN_WARNING_FILE` side
  channel: the file is stricter but a script then needs a fallback to show the
  warning when run by hand. Raw stderr (rejected): breaks privacy and floods on
  gpg chatter. Per-target `warn_on_stderr` flag (rejected): new config surface
  and still publishes raw stderr.
- Warnings on failure are ignored (Q2-a); failure reasons get their own marker
  in Part 2.

## Outcomes & Retrospective

- Projection commands publish `dotman-warning:` notes (exit 0) and
  `dotman-error:` reasons (non-zero exit); all other stderr stays private. The
  decision and rejected alternatives live in
  `docs/adr/0010-projection-commands-publish-only-marked-stderr-lines.md`; the
  contract lives in `docs/repository.md`, `docs/sync.md` and `docs/cli.md`.
- Independent tests caught a real bug the implementer missed (warned in-sync
  rows withheld Base reclamation through `included=False`), and review found
  two more paths that dropped warnings. Every path that runs a provider needed
  its own guard; the caches made "where does this warning live" the hard part.
