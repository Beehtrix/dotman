from __future__ import annotations

import json

import pytest

from dotman.cli import main
from tests.engine.test_sync_session import make_engine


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
