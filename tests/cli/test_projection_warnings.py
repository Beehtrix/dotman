from __future__ import annotations

import asyncio
import json
import sys

import pytest

from dotman import sync_deck
from dotman.cli import main
from dotman.sync_base_store import FilePresent
from dotman.sync_deck import CommandDeck, SyncDeckApp
from dotman.sync_session import EditProposal, PrepareProposalReview, SetResolutionIntent
from tests.engine.test_sync_session import make_engine, open_session


def _run_cli(engine, capsys, *args: str) -> tuple[int, str, str]:
    code = main(["--config", str(engine.config.config_path), *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _projection_warnings(unit: dict) -> list[dict]:
    return [d for d in unit["diagnostics"] if d["code"] == "projection-warning"]


@pytest.mark.parametrize("operation", ["push", "sync"])
@pytest.mark.parametrize("json_output", [True, False])
def test_render_warning_shown_and_other_stderr_hidden(
    tmp_path, monkeypatch, capsys, operation, json_output
):
    render_cmd = (
        "printf 'gpg: encrypted with 4096-bit RSA key\\n' >&2; "
        "printf 'dotman-warning:   card1 has no Vulkan driver  \\n' >&2; "
        "printf 'dotman-warning: fallback profile active\\n' >&2; "
        "printf 'rendered'"
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "push-only", b"repo", b"live", f'render = "{render_cmd}"')],
    )
    args = ["--no-confirm", operation]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    assert code == 0
    assert "gpg:" not in out and "gpg:" not in err
    assert (tmp_path / "live/unit").read_bytes() == b"rendered"

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        unit = payload["sync_units"][0]
        assert _projection_warnings(unit) == [
            {
                "code": "projection-warning",
                "message": "card1 has no Vulkan driver",
                "severity": "warning",
            },
            {
                "code": "projection-warning",
                "message": "fallback profile active",
                "severity": "warning",
            },
        ]
    else:
        assert "[ok] main:app.unit" in out
        assert "warning: card1 has no Vulkan driver" in out
        assert "warning: fallback profile active" in out


@pytest.mark.parametrize("json_output", [True, False])
def test_capture_warning_shown_on_pull(tmp_path, monkeypatch, capsys, json_output):
    capture_cmd = (
        "printf 'gpg: status noise\\n' >&2; "
        "printf 'dotman-warning: stripped local-only key\\n' >&2; "
        "printf 'captured'"
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "pull-only", b"repo", b"live", f'capture = "{capture_cmd}"')],
    )
    args = ["--no-confirm", "pull"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    assert code == 0
    assert "gpg:" not in out and "gpg:" not in err
    assert (tmp_path / "repo/packages/app/unit").read_bytes() == b"captured"

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        unit = payload["sync_units"][0]
        assert _projection_warnings(unit) == [
            {
                "code": "projection-warning",
                "message": "stripped local-only key",
                "severity": "warning",
            }
        ]
    else:
        assert "[ok] main:app.unit" in out
        assert "warning: stripped local-only key" in out


@pytest.mark.parametrize("json_output", [True, False])
def test_comparison_command_warning_shown(tmp_path, monkeypatch, capsys, json_output):
    compare_repo_cmd = (
        "printf 'gpg: noise\\n' >&2; "
        "printf 'dotman-warning: normalized timestamps\\n' >&2; "
        "printf 'equal'"
    )
    extra = (
        "[targets.unit.compare]\n"
        f'repo = "{compare_repo_cmd}"\n'
        'live = "printf equal"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"repo", b"live", extra)],
    )
    args = ["--no-confirm", "sync"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    assert code == 0
    assert "gpg:" not in out and "gpg:" not in err

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        assert payload["summary"]["in_sync_units"] == 0
        assert [u["identity"] for u in payload["sync_units"]] == ["main:app.unit"]
        assert _projection_warnings(payload["sync_units"][0]) == [
            {
                "code": "projection-warning",
                "message": "normalized timestamps",
                "severity": "warning",
            }
        ]
    else:
        assert "[ok] main:app.unit" in out
        assert "warning: normalized timestamps" in out


@pytest.mark.parametrize("operation", ["push", "pull", "sync"])
@pytest.mark.parametrize("json_output", [True, False])
def test_in_sync_target_with_warning_is_listed_and_succeeds(
    tmp_path, monkeypatch, capsys, operation, json_output
):
    if operation == "pull":
        policy = "pull-only"
        source, live = b"captured", b"live"
        extra = (
            'capture = "printf \'dotman-warning: in-sync capture note\\n\' >&2; '
            "printf 'captured'\""
        )
        expected_msg = "in-sync capture note"
    else:
        policy = "push-only"
        source, live = b"repo", b"rendered"
        extra = (
            'render = "printf \'dotman-warning: in-sync render note\\n\' >&2; '
            "printf 'rendered'\""
        )
        expected_msg = "in-sync render note"

    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", policy, source, live, extra)],
    )
    args = ["--no-confirm", operation]
    if json_output:
        args.insert(0, "--json")

    code, out, _ = _run_cli(engine, capsys, *args)
    assert code == 0

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        assert payload["summary"]["in_sync_units"] == 0
        assert [u["identity"] for u in payload["sync_units"]] == ["main:app.unit"]
        assert _projection_warnings(payload["sync_units"][0]) == [
            {
                "code": "projection-warning",
                "message": expected_msg,
                "severity": "warning",
            }
        ]
    else:
        assert "[ok] main:app.unit" in out
        assert f"warning: {expected_msg}" in out


@pytest.mark.parametrize("operation", ["push", "pull", "sync"])
@pytest.mark.parametrize("json_output", [True, False])
def test_nonzero_exit_drops_warning_lines(
    tmp_path, monkeypatch, capsys, operation, json_output
):
    failing_cmd = (
        "printf 'dotman-warning: should not appear\\n' >&2; "
        "printf 'private stderr line\\n' >&2; "
        "exit 7"
    )
    if operation == "pull":
        policy = "pull-only"
        extra = f'capture = "{failing_cmd}"'
    else:
        policy = "push-only"
        extra = f'render = "{failing_cmd}"'

    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", policy, b"repo", b"live", extra)],
    )
    args = ["--no-confirm", operation]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    assert code != 0
    assert "should not appear" not in out and "should not appear" not in err
    assert "private stderr line" not in out and "private stderr line" not in err
    assert "projection-warning" not in out
    assert "7" in out or "7" in err


@pytest.mark.parametrize("json_output", [True, False])
def test_duplicate_warnings_across_multiple_runs_deduplicated(
    tmp_path, monkeypatch, capsys, json_output
):
    counter = tmp_path / "render-runs.log"
    render_cmd = (
        f"printf 'run\\n' >> '{counter}'; "
        "printf 'dotman-warning: repeated note\\n' >&2; "
        'cat \\"$DOTMAN_REPO_PATH\\"'
    )
    extra = (
        f'render = "{render_cmd}"\n'
        'capture = "patch"\n'
        "[targets.unit.compare]\n"
        'repo = "render"\n'
        'live = "raw"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"line1\n", b"line1\nline2\n", extra)],
    )

    args = ["--no-confirm", "pull"]
    if json_output:
        args.insert(0, "--json")

    code, out, _ = _run_cli(engine, capsys, *args)
    assert code == 0
    assert len(counter.read_text().splitlines()) >= 2

    if json_output:
        payload = json.loads(out)
        assert _projection_warnings(payload["sync_units"][0]) == [
            {
                "code": "projection-warning",
                "message": "repeated note",
                "severity": "warning",
            }
        ]
    else:
        assert out.count("warning: repeated note") == 1


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("json_output", [True, False])
def test_proposal_only_render_warning_shown_for_both_policy_drifted_target(
    tmp_path, monkeypatch, capsys, dry_run, json_output
):
    # Policy both with default compare.repo = "raw": Render is not run during
    # observation; it runs only while building the sync Proposal for a drifted target.
    render_cmd = (
        "printf 'dotman-warning: proposal-only warning\\n' >&2; "
        'cat \\"$DOTMAN_REPO_PATH\\"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"initial", b"initial", f'render = "{render_cmd}"')],
    )
    # Establish a Sync Base while repo and live agree (raw compare -> Render not run).
    code, init_out, _ = _run_cli(engine, capsys, "--json", "--no-confirm", "sync")
    assert code == 0
    init_payload = json.loads(init_out)
    assert init_payload["sync_units"] == []
    assert init_payload["summary"]["in_sync_units"] == 1

    # Now drift repo so Proposal selects use-repo and runs Render.
    (tmp_path / "repo/packages/app/unit").write_bytes(b"updated-repo")

    args = ["--no-confirm", "sync"]
    if json_output:
        args.insert(0, "--json")
    if dry_run:
        args.append("--dry-run")

    code, out, _ = _run_cli(engine, capsys, *args)
    assert code == 0

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        unit = payload["sync_units"][0]
        assert _projection_warnings(unit) == [
            {
                "code": "projection-warning",
                "message": "proposal-only warning",
                "severity": "warning",
            }
        ]
    else:
        assert "warning: proposal-only warning" in out


@pytest.mark.parametrize(
    "extra_args",
    [["--dry-run"], [], ["--report"]],
    ids=["dry-run", "run", "report"],
)
def test_no_base_skip_shows_projection_warning(
    tmp_path, monkeypatch, capsys, extra_args
):
    render_cmd = (
        "printf 'dotman-warning: no-base render note\\n' >&2; "
        "printf 'rendered'"
    )
    extra = (
        f'render = "{render_cmd}"\n'
        "[targets.unit.compare]\n"
        'repo = "render"\n'
        'live = "raw"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"repo", b"live", extra)],
    )

    code, out, _ = _run_cli(engine, capsys, "--no-confirm", "sync", *extra_args)
    assert code == 0
    assert "[skipped] main:app.unit (no Base)" in out
    assert out.count("warning: no-base render note") == 1
    assert (tmp_path / "repo/packages/app/unit").read_bytes() == b"repo"
    assert (tmp_path / "live/unit").read_bytes() == b"live"


def test_reused_validated_patch_candidate_keeps_render_warning(tmp_path, monkeypatch):
    render_cmd = (
        'grep -q line2 \\"$DOTMAN_REPO_PATH\\" '
        "&& printf 'dotman-warning: candidate-only warning\\n' >&2; "
        'cat \\"$DOTMAN_REPO_PATH\\"'
    )
    extra = (
        f'render = "{render_cmd}"\n'
        'capture = "patch"\n'
        'editor = { run = "printf \'line1\\nline2\\n\' > \\"$DOTMAN_SOURCE\\"", io = "pipe" }\n'
        "[targets.unit.compare]\n"
        'repo = "render"\n'
        'live = "raw"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"line1\n", b"line1\nline2\n", extra)],
    )

    with open_session(engine, preview=True) as session:
        row = session.view.rows[0]
        assert not [
            d for d in row.observation.diagnostics if d.code == "projection-warning"
        ]

        # Capture patches repo to line1\nline2\n and validates via Render, which warns.
        session.dispatch(
            SetResolutionIntent(
                session.view.session_id, session.view.revision, row.row_id, "use-live"
            )
        )
        reviewed = session.dispatch(
            PrepareProposalReview(
                session.view.session_id, session.view.revision, row.row_id
            )
        )
        assert [
            (d.code, d.message, d.severity)
            for d in reviewed.view.rows[0].proposal.warnings
            if d.code == "projection-warning"
        ] == [("projection-warning", "candidate-only warning", "warning")]

        # Switch away and edit back to the same candidate bytes so the Proposal reuses
        # the validated candidate without capturing again.
        session.dispatch(
            SetResolutionIntent(
                session.view.session_id,
                session.view.revision,
                row.row_id,
                "use-repository",
            )
        )
        edited = session.dispatch(
            EditProposal(session.view.session_id, session.view.revision, row.row_id)
        )
        assert edited.result.status == "saved"
        proposal = edited.view.rows[0].proposal
        assert proposal.repository == FilePresent(b"line1\nline2\n")
        assert [
            (d.code, d.message, d.severity)
            for d in proposal.warnings
            if d.code == "projection-warning"
        ] == [("projection-warning", "candidate-only warning", "warning")]


def test_interactive_in_sync_warning_opens_command_deck(tmp_path, monkeypatch, capsys):
    render_cmd = (
        "printf 'dotman-warning: in-sync deck note\\n' >&2; "
        "printf 'rendered'"
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "push-only", b"repo", b"rendered", f'render = "{render_cmd}"')],
    )
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    opened: list[list[str]] = []

    def fake_deck(session, *, use_color):
        opened.append([row.row_id for row in session.view.rows])
        return True

    monkeypatch.setattr(sync_deck, "run_command_deck", fake_deck)

    code, _, _ = _run_cli(engine, capsys, "sync")
    assert code == 0
    assert opened == [["main:app.unit"]]


def _detail_facts(app: SyncDeckApp) -> list[str]:
    body = app.query_one("#detail-body")
    return [
        " ".join(body.render_line(y).text.rstrip().split())
        for y in range(body.size.height)
    ]


def test_command_deck_shows_observation_and_proposal_only_warnings(
    tmp_path, monkeypatch, capsys
):
    obs_render = (
        "printf 'dotman-warning: observation deck note\\n' >&2; "
        "printf 'rendered'"
    )
    obs_engine = make_engine(
        tmp_path / "obs",
        monkeypatch,
        [("unit", "push-only", b"repo", b"rendered", f'render = "{obs_render}"')],
    )
    with obs_engine.open_sync_session(
        obs_engine.resolve_sync_scope([]), preview=True
    ) as session:
        app = SyncDeckApp(CommandDeck(session, use_color=False))

        async def check_obs():
            async with app.run_test(size=(100, 24)):
                assert "warning: observation deck note" in _detail_facts(app)

        asyncio.run(asyncio.wait_for(check_obs(), timeout=5))

    prop_render = (
        "printf 'dotman-warning: proposal deck note\\n' >&2; "
        'cat \\"$DOTMAN_REPO_PATH\\"'
    )
    prop_engine = make_engine(
        tmp_path / "prop",
        monkeypatch,
        [("unit", "both", b"initial", b"initial", f'render = "{prop_render}"')],
    )
    code, _, _ = _run_cli(prop_engine, capsys, "--no-confirm", "sync")
    assert code == 0
    (tmp_path / "prop/repo/packages/app/unit").write_bytes(b"updated-repo")

    with prop_engine.open_sync_session(
        prop_engine.resolve_sync_scope([]), preview=True
    ) as session:
        assert not [
            d
            for d in session.view.rows[0].observation.diagnostics
            if d.code == "projection-warning"
        ]
        deck = CommandDeck(session, use_color=False)
        deck.open_review()
        assert "warning: proposal deck note" in deck.review_text()
        deck.back()

        app = SyncDeckApp(deck)

        async def check_prop():
            async with app.run_test(size=(100, 24)):
                assert "warning: proposal deck note" in _detail_facts(app)

        asyncio.run(asyncio.wait_for(check_prop(), timeout=5))


@pytest.mark.parametrize("policy", ["pull-only", "both"])
@pytest.mark.parametrize("json_output", [True, False])
def test_pull_checkpoint_qualification_render_warning_deduplicated(
    tmp_path, monkeypatch, capsys, policy, json_output
):
    capture_cmd = (
        "printf 'dotman-warning: shared note\\n' >&2; "
        "printf 'dotman-warning: capture-only note\\n' >&2; "
        "printf 'captured'"
    )
    render_cmd = (
        "printf 'dotman-warning: shared note\\n' >&2; "
        "printf 'dotman-warning: render-checkpoint note\\n' >&2; "
        "printf 'live'"
    )
    extra = f'capture = "{capture_cmd}"\nrender = "{render_cmd}"'
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", policy, b"repo", b"live", extra)],
    )
    args = ["--no-confirm", "pull"]
    if json_output:
        args.insert(0, "--json")

    code, out, _ = _run_cli(engine, capsys, *args)
    assert code == 0
    assert (tmp_path / "repo/packages/app/unit").read_bytes() == b"captured"

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        warnings = _projection_warnings(payload["sync_units"][0])
        assert warnings == [
            {
                "code": "projection-warning",
                "message": "shared note",
                "severity": "warning",
            },
            {
                "code": "projection-warning",
                "message": "capture-only note",
                "severity": "warning",
            },
            {
                "code": "projection-warning",
                "message": "render-checkpoint note",
                "severity": "warning",
            },
        ]
    else:
        assert out.count("warning: shared note") == 1
        assert out.count("warning: capture-only note") == 1
        assert out.count("warning: render-checkpoint note") == 1
