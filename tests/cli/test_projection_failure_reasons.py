from __future__ import annotations

import json

import pytest

from dotman.cli import main
from tests.engine.test_sync_session import make_engine


def _run_cli(engine, capsys, *args: str) -> tuple[int, str, str]:
    code = main(["--config", str(engine.config.config_path), *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize("operation", ["push", "sync"])
@pytest.mark.parametrize("json_output", [True, False])
def test_render_failure_reasons_joined_and_other_stderr_hidden(
    tmp_path, monkeypatch, capsys, operation, json_output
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
    args = ["--no-confirm", operation]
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


@pytest.mark.parametrize("operation", ["pull", "sync"])
@pytest.mark.parametrize("json_output", [True, False])
def test_capture_failure_reason_shown_on_pull_and_sync(
    tmp_path, monkeypatch, capsys, operation, json_output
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
    args = ["--no-confirm", operation]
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
@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("json_output", [True, False])
def test_comparison_command_failure_reason_shown(
    tmp_path, monkeypatch, capsys, side, dry_run, json_output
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
    if dry_run:
        args.append("--dry-run")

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
