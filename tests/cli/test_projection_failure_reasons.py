from __future__ import annotations

import asyncio
import json

import pytest

from dotman.cli import main
from dotman.sync_deck import CommandDeck, SyncDeckApp
from tests.engine.test_sync_session import make_engine


def _run_cli(engine, capsys, *args: str) -> tuple[int, str, str]:
    code = main(["--config", str(engine.config.config_path), *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize("json_output", [True, False])
def test_render_failure_reasons_joined_and_other_stderr_hidden(
    tmp_path, monkeypatch, capsys, json_output
):
    render_cmd = (
        "printf 'gpg: private payload dump\\n' >&2; "
        "printf 'dotman-warning: should stay hidden\\n' >&2; "
        "printf 'dotman-error:   no GPU matches vars.render_gpu.pci  \\n' >&2; "
        "printf 'dotman-error: fallback disabled\\n' >&2; "
        "printf 'dotman-error: no GPU matches vars.render_gpu.pci\\n' >&2; "
        "exit 7"
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "push-only", b"repo", b"live", f'render = "{render_cmd}"')],
    )
    args = ["--no-confirm", "push"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    expected_message = (
        f"comparison projection failed for {tmp_path / 'repo/packages/app/unit'} "
        "with exit 7: no GPU matches vars.render_gpu.pci; fallback disabled"
    )

    assert code != 0
    assert "gpg:" not in out and "gpg:" not in err
    assert "should stay hidden" not in out and "should stay hidden" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        assert [d["message"] for d in unit["diagnostics"]] == [expected_message]
    else:
        assert expected_message in out


@pytest.mark.parametrize("json_output", [True, False])
def test_capture_failure_reason_shown_on_pull(
    tmp_path, monkeypatch, capsys, json_output
):
    capture_cmd = (
        "printf 'private staging path /tmp/secret\\n' >&2; "
        "printf 'dotman-warning: hidden capture warning\\n' >&2; "
        "printf 'dotman-error: keyring is locked\\n' >&2; "
        "exit 4"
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
    expected_message = (
        f"comparison projection failed for {tmp_path / 'repo/packages/app/unit'} "
        "with exit 4: keyring is locked"
    )

    assert code != 0
    assert "private staging path" not in out and "private staging path" not in err
    assert "hidden capture warning" not in out and "hidden capture warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        assert [d["message"] for d in unit["diagnostics"]] == [expected_message]
    else:
        assert expected_message in out


@pytest.mark.parametrize("side", ["repo", "live"])
@pytest.mark.parametrize("json_output", [True, False])
def test_comparison_command_failure_reason_shown(
    tmp_path, monkeypatch, capsys, side, json_output
):
    failing_cmd = (
        "printf 'private compare noise\\n' >&2; "
        "printf 'dotman-warning: hidden compare warning\\n' >&2; "
        "printf 'dotman-error: invalid JSON in input\\n' >&2; "
        "exit 5"
    )
    repo_cmd = failing_cmd if side == "repo" else "printf equal"
    live_cmd = failing_cmd if side == "live" else "printf equal"
    extra = (
        "[targets.unit.compare]\n"
        f'repo = "{repo_cmd}"\n'
        f'live = "{live_cmd}"'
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
    expected_message = (
        f"comparison projection failed for {tmp_path / 'repo/packages/app/unit'} "
        "with exit 5: invalid JSON in input"
    )

    assert code != 0
    assert "private compare noise" not in out and "private compare noise" not in err
    assert "hidden compare warning" not in out and "hidden compare warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        assert [d["message"] for d in unit["diagnostics"]] == [expected_message]
    else:
        assert expected_message in out


@pytest.mark.parametrize(
    "stderr_script",
    [
        "printf 'private failure detail\\n' >&2",
        "printf 'dotman-error:   \\n' >&2; printf 'private failure detail\\n' >&2",
    ],
    ids=["no-marker", "blank-marker"],
)
@pytest.mark.parametrize("json_output", [True, False])
def test_nonzero_exit_without_error_reason_shows_only_exit_code(
    tmp_path, monkeypatch, capsys, stderr_script, json_output
):
    render_cmd = f"{stderr_script}; exit 9"
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "push-only", b"repo", b"live", f'render = "{render_cmd}"')],
    )
    args = ["--no-confirm", "push"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    expected_message = (
        f"comparison projection failed for {tmp_path / 'repo/packages/app/unit'} with exit 9"
    )

    assert code != 0
    assert "private failure detail" not in out and "private failure detail" not in err

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert [d["message"] for d in unit["diagnostics"]] == [expected_message]
    else:
        assert expected_message in out
        assert f"{expected_message}:" not in out


@pytest.mark.parametrize(
    ("operation", "policy", "extra", "check_path", "expected_bytes"),
    [
        (
            "push",
            "push-only",
            'render = "printf \'dotman-error: spurious error on success\\n\' >&2; printf \'rendered\'"',
            "live/unit",
            b"rendered",
        ),
        (
            "pull",
            "pull-only",
            'capture = "printf \'dotman-error: spurious error on success\\n\' >&2; printf \'captured\'"',
            "repo/packages/app/unit",
            b"captured",
        ),
        (
            "sync",
            "both",
            (
                "[targets.unit.compare]\n"
                'repo = "printf \'dotman-error: spurious error on success\\n\' >&2; printf \'equal\'"\n'
                'live = "printf \'equal\'"'
            ),
            None,
            None,
        ),
    ],
    ids=["render-push", "capture-pull", "compare-sync"],
)
@pytest.mark.parametrize("json_output", [True, False])
def test_error_marker_ignored_on_zero_exit(
    tmp_path, monkeypatch, capsys, operation, policy, extra, check_path, expected_bytes, json_output
):
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", policy, b"repo", b"live", extra)],
    )
    args = ["--no-confirm", operation]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)

    assert code == 0
    assert "spurious error on success" not in out and "spurious error on success" not in err
    if check_path is not None:
        assert (tmp_path / check_path).read_bytes() == expected_bytes

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        assert payload["summary"]["diagnostics"] == []
        for unit in payload["sync_units"]:
            assert unit["diagnostics"] == []
    else:
        assert "warning:" not in out
        assert "failed" not in out


@pytest.mark.parametrize("json_output", [True, False])
def test_proposal_only_render_failure_reason_shown_for_both_policy_drifted_target(
    tmp_path, monkeypatch, capsys, json_output
):
    # Policy both with default compare.repo = "raw": Render does not run during
    # Observation; it runs only while building the sync Proposal after repo drifts.
    render_cmd = (
        "printf 'private proposal render noise\\n' >&2; "
        "printf 'dotman-warning: dropped proposal warning\\n' >&2; "
        "printf 'dotman-error: proposal render blocked\\n' >&2; "
        "exit 7"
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

    # Drift repo so Proposal selects use-repo and runs Render.
    (tmp_path / "repo/packages/app/unit").write_bytes(b"updated-repo")

    args = ["--no-confirm", "sync"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    expected_suffix = "with exit 7: proposal render blocked"

    assert code != 0
    assert "private proposal render noise" not in out and "private proposal render noise" not in err
    assert "dropped proposal warning" not in out and "dropped proposal warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        messages = [d["message"] for d in unit["diagnostics"]]
        assert len(messages) == 1
        assert expected_suffix in messages[0]
        assert messages[0].endswith(": proposal render blocked")
    else:
        assert expected_suffix in out


@pytest.mark.parametrize("json_output", [True, False])
def test_lazy_capture_failure_reason_shown_on_pull(
    tmp_path, monkeypatch, capsys, json_output
):
    # compare.live = "raw" defers Capture from Observation to Proposal materialization.
    capture_cmd = (
        "printf 'private lazy capture noise\\n' >&2; "
        "printf 'dotman-warning: dropped lazy warning\\n' >&2; "
        "printf 'dotman-error: lazy capture denied\\n' >&2; "
        "exit 8"
    )
    extra = (
        f'capture = "{capture_cmd}"\n'
        "[targets.unit.compare]\n"
        'repo = "raw"\n'
        'live = "raw"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "pull-only", b"repo", b"live", extra)],
    )
    args = ["--no-confirm", "pull"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    expected_suffix = "with exit 8: lazy capture denied"

    assert code != 0
    assert "private lazy capture noise" not in out and "private lazy capture noise" not in err
    assert "dropped lazy warning" not in out and "dropped lazy warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        messages = [d["message"] for d in unit["diagnostics"]]
        assert len(messages) == 1
        assert expected_suffix in messages[0]
        assert messages[0].endswith(": lazy capture denied")
    else:
        assert expected_suffix in out


@pytest.mark.parametrize("json_output", [True, False])
def test_patch_capture_validation_render_failure_reason_shown(
    tmp_path, monkeypatch, capsys, json_output
):
    # Render succeeds on the original repo file (Observation), then fails when
    # Patch Capture validates the patched candidate during Proposal materialization.
    render_cmd = (
        'if grep -q line2 \\"$DOTMAN_REPO_PATH\\"; then '
        "printf 'private patch validation stderr\\n' >&2; "
        "printf 'dotman-warning: dropped patch warning\\n' >&2; "
        "printf 'dotman-error: patched output invalid\\n' >&2; "
        "exit 6; "
        "fi; "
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

    code, out, err = _run_cli(engine, capsys, *args)
    expected_suffix = "with exit 6: patched output invalid"

    assert code != 0
    assert "private patch validation stderr" not in out and "private patch validation stderr" not in err
    assert "dropped patch warning" not in out and "dropped patch warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        messages = [d["message"] for d in unit["diagnostics"]]
        assert len(messages) == 1
        assert expected_suffix in messages[0]
        assert messages[0].endswith(": patched output invalid")
    else:
        assert expected_suffix in out


@pytest.mark.parametrize("json_output", [True, False])
def test_checkpoint_qualification_render_failure_reason_shown_as_warning(
    tmp_path, monkeypatch, capsys, json_output
):
    # Pull with raw comparison runs Render only for checkpoint qualification.
    # A failed checkpoint Render warns without failing the pull.
    render_cmd = (
        "printf 'private checkpoint stderr\\n' >&2; "
        "printf 'dotman-warning: dropped checkpoint warning\\n' >&2; "
        "printf 'dotman-error: checkpoint render unavailable\\n' >&2; "
        "exit 11"
    )
    extra = (
        f'render = "{render_cmd}"\n'
        "[targets.unit.compare]\n"
        'repo = "raw"\n'
        'live = "raw"'
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "both", b"repo", b"live", extra)],
    )
    args = ["--no-confirm", "pull"]
    if json_output:
        args.insert(0, "--json")

    code, out, err = _run_cli(engine, capsys, *args)
    expected_suffix = "with exit 11: checkpoint render unavailable"

    assert code == 0
    assert (tmp_path / "repo/packages/app/unit").read_bytes() == b"live"
    assert "private checkpoint stderr" not in out and "private checkpoint stderr" not in err
    assert "dropped checkpoint warning" not in out and "dropped checkpoint warning" not in err
    assert "projection-warning" not in out

    if json_output:
        payload = json.loads(out)
        assert payload["status"] == "completed"
        unit = payload["sync_units"][0]
        assert unit["identity"] == "main:app.unit"
        assert len(unit["diagnostics"]) == 1
        diag = unit["diagnostics"][0]
        assert diag["severity"] == "warning"
        assert expected_suffix in diag["message"]
        assert diag["message"].endswith(": checkpoint render unavailable")
    else:
        assert "warning:" in out
        assert expected_suffix in out


def test_failure_reason_control_characters_escaped_in_human_and_deck_output(
    tmp_path, monkeypatch, capsys
):
    render_cmd = (
        "printf 'dotman-error: bad \\\\033[31mred\\\\033[0m value\\\\007\\\\n' >&2; "
        "exit 3"
    )
    engine = make_engine(
        tmp_path,
        monkeypatch,
        [("unit", "push-only", b"repo", b"live", f'render = "{render_cmd}"')],
    )
    expected_escaped = r"with exit 3: bad \u001b[31mred\u001b[0m value\u0007"

    # Human CLI output must escape control bytes and never emit raw ESC or BEL.
    code, out, err = _run_cli(engine, capsys, "--no-confirm", "push")
    assert code != 0
    assert "\x1b" not in out and "\x1b" not in err
    assert "\x07" not in out and "\x07" not in err
    assert expected_escaped in out

    # Command Deck review text and detail view must also show the escaped form.
    with engine.open_sync_session(engine.resolve_sync_scope([]), preview=True) as session:
        deck = CommandDeck(session, use_color=False)
        review = deck.review_text()
        assert "\x1b" not in review and "\x07" not in review
        assert expected_escaped in review

        app = SyncDeckApp(deck)

        async def read_detail() -> str:
            async with app.run_test(size=(220, 24)) as pilot:
                await pilot.pause()
                body = app.query_one("#detail-body")
                return "\n".join(body.render_line(y).text.rstrip() for y in range(body.size.height))

        detail = asyncio.run(asyncio.wait_for(read_detail(), timeout=5))
        assert "\x1b" not in detail and "\x07" not in detail
        assert expected_escaped in " ".join(detail.split())
