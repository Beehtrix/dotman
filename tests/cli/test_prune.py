"""`dotman prune` deletes orphan state folders and unusable Sync Bases (#381).

Orphan state folders: real directories under `<state root>/repos/` that hold only the files dotman writes there
and that no configured repo's state folder leads to (compared by stat, following links).
Orphan local override folders (`<config root>/repos/`) are the user's: doctor reports them, prune never deletes them.
Unusable Sync Bases: the corrupt and orphaned records `doctor` counts.
JSON: {"operation": "prune", "mode": "dry-run" | "execute", "folders": [str],
       "sync_bases": [{"repo": str, "corrupt": int, "orphaned": int}]}
"""

import errno
import json
import os
import shutil
from pathlib import Path

import pytest

from dotman.cli import main
from dotman.interaction import ScriptedInteraction
from dotman.operation_lock import OperationBusy, OperationLock
from dotman.sync_base_store import FilePresent, Missing, SyncBaseRecord, SyncBaseStore
from tests.cli.test_sync_base_inspection import fixture_engine, store_record
from tests.helpers import write_named_manager_config_with_state_keys

USABLE = "main:app.unit"
LEGACY_NON_CANONICAL = "main:app.unit\nlegacy"  # control character: _identity() rejects it
ORPHAN_UNTRACKED_TARGET = "main:app.gone"


def config_repos() -> Path:
    return Path(os.environ["XDG_CONFIG_HOME"]) / "dotman" / "repos"


def state_repos() -> Path:
    return Path(os.environ["XDG_STATE_HOME"]) / "dotman" / "repos"


def make_dir(path: Path, name: str = "local.toml") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    # The smallest valid file of each kind: doctor fails on a malformed orphan tracked-packages.toml.
    (path / name).write_text("schema_version = 1\n" if name == "tracked-packages.toml" else "")
    return path


def state_dir(name: str, *entries: str) -> Path:
    """A state folder holding only the named dotman files; none given means an empty folder."""
    path = state_repos() / name
    path.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        make_dir(path, entry)
    return path


def link_main_state_to(target: str | Path) -> None:
    """Replace the configured repo's real state folder with a link, as a user would."""
    main = state_repos() / "main"
    shutil.rmtree(main)
    main.symlink_to(target, target_is_directory=True)


def checks_of(engine, *keys):
    return {(c.key, c.path): c for c in engine.doctor().checks if c.key in keys}


def stored_identities(engine, repo="main"):
    with SyncBaseStore.open(engine._tracked_state_context.state_root, repo, read_only=True) as store:
        return {identity.decode() for identity in store.identities()}


def doctor_counts(engine):
    checks = {check.key: check.count for check in engine.doctor().checks if check.key.startswith("sync_bases_")}
    return checks["sync_bases_corrupt"], checks["sync_bases_orphaned"]


def with_second_repo(engine, tmp_path):
    """Add a second, empty repo `extra` so every record stored under it is orphaned."""
    from dotman.command_runtime import ArgvCommand, CommandRequest
    from dotman.engine import DotmanEngine
    from tests.helpers import current_command_runtime, write_named_manager_config

    extra = tmp_path / "extra"
    (extra / "profiles").mkdir(parents=True)
    (extra / "profiles" / "default.toml").write_text("")
    (extra / "packages").mkdir()
    (extra / "packages" / ".gitkeep").write_text("")
    runtime = current_command_runtime()
    for args in [("init", "-q"), ("add", "."), ("-c", "user.name=Test", "-c", "user.email=t@example.test", "commit", "-qm", "x")]:
        assert runtime.run(CommandRequest(ArgvCommand(("git", *args)), cwd=extra)).exit_code == 0
    config_path = write_named_manager_config(tmp_path, {"main": tmp_path / "repo", "extra": extra})
    return DotmanEngine.from_config_path(config_path)


def run(engine, *args, interaction=None, json_output=False):
    argv = ["--config", str(engine.config.config_path), *(["--json"] if json_output else []), *args]
    return main(argv, interaction=interaction) if interaction else main(argv)


def run_json(engine, capsys, *args):
    code = run(engine, *args, json_output=True)
    out = capsys.readouterr().out
    return code, json.loads(out)


def orphan_checks(engine):
    return {(c.key, c.path): c for c in engine.doctor().checks if c.key in ("orphan_local_override_dir", "orphan_state_dir")}


# --- doctor -----------------------------------------------------------------


def test_doctor_warns_per_orphan_state_folder_with_the_prune_hint(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    tracked = state_dir("oldkey", "tracked-packages.toml")
    empty = state_dir("empty")

    checks = orphan_checks(engine)

    assert set(checks) == {("orphan_state_dir", tracked), ("orphan_state_dir", empty)}
    for check in checks.values():
        assert check.status == "warn"
        assert check.detail == "orphan state folder: no configured repo has this state_key"
        assert check.hint == "Run `dotman prune` to delete it."

    code = run(engine, "doctor")
    out = capsys.readouterr().out
    assert code == 0  # warnings alone keep doctor healthy
    assert str(tracked) in out and str(empty) in out


def test_doctor_warns_about_a_stray_valid_name_local_override_folder(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    stray = make_dir(config_repos() / "gone")

    checks = orphan_checks(engine)

    assert set(checks) == {("orphan_local_override_dir", stray)}
    check = checks[("orphan_local_override_dir", stray)]
    assert check.status == "warn"
    assert check.detail == "orphan local override folder: no configured repo has this name"
    assert check.hint == "If you renamed the repo, move it to the new name; otherwise delete it."
    assert run(engine, "doctor") == 0
    assert str(stray) in capsys.readouterr().out


def test_doctor_does_not_report_links_or_names_that_are_not_repo_names(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    external = make_dir(tmp_path / "external")
    make_dir(config_repos() / "main")
    make_dir(config_repos() / ".git" / "objects")
    make_dir(config_repos() / "main.bak")
    (config_repos() / "alias").symlink_to(external, target_is_directory=True)
    (config_repos() / "broken").symlink_to(tmp_path / "nowhere", target_is_directory=True)
    (config_repos() / "stray-file").write_text("x")

    assert checks_of(engine, "orphan_local_override_dir") == {}


def test_doctor_ignores_configured_folders_and_regular_files(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    make_dir(config_repos() / "main")
    (config_repos() / "stray-file").write_text("x")
    (state_repos() / "stray-file").write_text("x")

    assert orphan_checks(engine) == {}


def test_doctor_matches_state_folders_by_state_key_not_repo_name(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    write_named_manager_config_with_state_keys(tmp_path, {"main": tmp_path / "repo"}, state_keys={"main": "m"})
    state_dir("m", "tracked-packages.toml")
    stale = state_dir("main", "tracked-packages.toml")  # the old key, now unowned (fixture's folder, rewritten)

    assert set(checks_of(engine.from_config_path(engine.config.config_path), "orphan_state_dir")) == {("orphan_state_dir", stale)}


def test_shared_xdg_home_does_not_mistake_a_repos_other_folder_for_an_orphan(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    write_named_manager_config_with_state_keys(tmp_path, {"main": tmp_path / "repo"}, state_keys={"main": "m"})
    shared = tmp_path / "shared"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(shared))
    monkeypatch.setenv("XDG_STATE_HOME", str(shared))
    make_dir(shared / "dotman" / "repos" / "main")  # local override of `main`
    make_dir(shared / "dotman" / "repos" / "m", "tracked-packages.toml")  # state of `main`
    engine = engine.from_config_path(engine.config.config_path)

    assert checks_of(engine, "orphan_state_dir") == {}
    code = run(engine, "--no-confirm", "prune")
    assert code == 0
    assert "nothing to prune" in capsys.readouterr().out
    assert (shared / "dotman" / "repos" / "main").is_dir() and (shared / "dotman" / "repos" / "m").is_dir()



def test_shared_xdg_home_reports_each_folder_on_its_own_side_only(tmp_path, monkeypatch):
    # One `repos/` holds both kinds, so a state folder must not pass for an orphan local override.
    engine = fixture_engine(tmp_path, monkeypatch)
    write_named_manager_config_with_state_keys(tmp_path, {"main": tmp_path / "repo"}, state_keys={"main": "m"})
    shared = tmp_path / "shared"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(shared))
    monkeypatch.setenv("XDG_STATE_HOME", str(shared))
    repos = shared / "dotman" / "repos"
    make_dir(repos / "m", "tracked-packages.toml")  # state of `main`
    old_state = make_dir(repos / "oldkey", "tracked-packages.toml")
    old_override = make_dir(repos / "gone")
    engine = engine.from_config_path(engine.config.config_path)

    assert set(checks_of(engine, "orphan_state_dir", "orphan_local_override_dir")) == {
        ("orphan_state_dir", old_state),
        ("orphan_local_override_dir", old_override),
    }


def test_shared_xdg_home_keeps_a_configured_repos_empty_local_override_folder(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    write_named_manager_config_with_state_keys(tmp_path, {"main": tmp_path / "repo"}, state_keys={"main": "m"})
    shared = tmp_path / "shared"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(shared))
    monkeypatch.setenv("XDG_STATE_HOME", str(shared))
    repos = shared / "dotman" / "repos"
    make_dir(repos / "m", "tracked-packages.toml")
    local = repos / "main"
    local.mkdir()  # empty, as `dotman edit local` leaves it when the editor exits unsaved
    engine = engine.from_config_path(engine.config.config_path)

    assert checks_of(engine, "orphan_state_dir", "orphan_local_override_dir") == {}
    assert run(engine, "--no-confirm", "prune") == 0
    assert local.is_dir()


def test_doctor_reports_an_empty_orphan_local_override_folder(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    gone = config_repos() / "gone"
    gone.mkdir(parents=True)

    assert set(checks_of(engine, "orphan_local_override_dir")) == {("orphan_local_override_dir", gone)}

def test_unusable_sync_base_hint_points_at_prune(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    store_record(engine, identity=LEGACY_NON_CANONICAL)
    check = next(c for c in engine.doctor().checks if c.key == "sync_bases_corrupt")
    assert "dotman prune" in check.hint and "reset sync-base" not in check.hint


# --- prune: what gets deleted -------------------------------------------------


def test_prune_deletes_orphan_state_folders_made_of_dotman_names(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    keep = state_repos() / "main"
    stray = state_repos() / "stray-file"
    stray.write_text("x")
    tracked = state_dir("oldkey", "tracked-packages.toml")
    empty = state_dir("empty")
    bases = state_dir("old.key", "sync-bases.layout", "sync-bases.lock")
    (bases / "bases").mkdir()

    code = run(engine, "--no-confirm", "prune")

    assert code == 0
    assert not tracked.exists() and not empty.exists() and not bases.exists()
    assert keep.is_dir() and stray.is_file()
    assert "pruned 3 folders and 0 unusable Sync Bases" in capsys.readouterr().out


def test_prune_never_deletes_local_override_folders(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    stray = make_dir(config_repos() / "gone")
    empty = config_repos() / "empty"
    empty.mkdir()

    for args in (("--no-confirm", "prune"), ("prune", "--dry-run")):
        assert run(engine, *args) == 0
        out = capsys.readouterr().out
        assert out.strip() == "nothing to prune"
        assert (stray / "local.toml").is_file() and empty.is_dir()
    assert ("orphan_local_override_dir", stray) in orphan_checks(engine)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda d: (d / "notes.txt").write_text("mine"), id="user-file"),
        pytest.param(lambda d: (d / ".git" / "objects").mkdir(parents=True), id="git-dir"),
        pytest.param(lambda d: ((d / "packages").mkdir(), (d / "profiles").mkdir()), id="checkout-like-tree"),
        pytest.param(lambda d: (d / "tracked-packages.toml.tmp").write_text("x"), id="interrupted-write-temp-file"),
        pytest.param(lambda d: make_dir(d, "local.toml"), id="local-override-file"),
    ],
)
def test_a_state_folder_holding_anything_else_is_neither_reported_nor_deleted(tmp_path, monkeypatch, capsys, build):
    engine = fixture_engine(tmp_path, monkeypatch)
    folder = state_dir("backup", "tracked-packages.toml")  # dotman's file next to something else
    build(folder)
    alone = state_repos() / "alone"
    alone.mkdir()
    build(alone)
    before = sorted(alone.iterdir())

    assert checks_of(engine, "orphan_state_dir") == {}
    code, payload = run_json(engine, capsys, "prune", "--dry-run")
    assert code == 0 and payload["folders"] == []
    assert run(engine, "--no-confirm", "prune") == 0
    assert (folder / "tracked-packages.toml").is_file() and sorted(alone.iterdir()) == before


def test_prune_never_deletes_a_link_under_state_repos_or_its_target(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    target = make_dir(tmp_path / "elsewhere", "tracked-packages.toml")
    to_dir = state_repos() / "gone"
    to_dir.symlink_to(target, target_is_directory=True)
    to_file = state_repos() / "file-link"
    to_file.symlink_to(target / "tracked-packages.toml")
    broken = state_repos() / "broken"
    broken.symlink_to(tmp_path / "nowhere", target_is_directory=True)

    assert checks_of(engine, "orphan_state_dir") == {}
    code, payload = run_json(engine, capsys, "--no-confirm", "prune")
    assert code == 0 and payload["folders"] == []
    assert to_dir.is_symlink() and to_file.is_symlink() and broken.is_symlink()
    assert (target / "tracked-packages.toml").is_file()


def test_prune_drops_legacy_non_canonical_record_and_keeps_usable(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    store_record(engine, identity=USABLE)
    store_record(engine, identity=LEGACY_NON_CANONICAL)
    assert doctor_counts(engine) == (1, 0)

    code = run(engine, "--no-confirm", "prune")

    out = capsys.readouterr().out
    assert code == 0
    assert "pruned 0 folders and 1 unusable Sync Base\n" in out
    assert doctor_counts(engine) == (0, 0)
    assert stored_identities(engine) == {USABLE}
    assert engine.info_sync_base(USABLE)["status"] == "usable"


def test_prune_drops_orphaned_untracked_target_and_vanished_directory_child(tmp_path, monkeypatch):
    from tests.engine.test_sync_directory_observation import directory_engine

    engine = directory_engine(tmp_path, monkeypatch)
    store_record(engine, identity=ORPHAN_UNTRACKED_TARGET)
    store_record(engine, identity="main:app.tree/gone", payload=Missing())
    assert doctor_counts(engine) == (0, 2)

    assert run(engine, "--no-confirm", "prune") == 0

    assert doctor_counts(engine) == (0, 0)
    assert stored_identities(engine) == set()


def test_prune_drops_record_files_that_fail_validation(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    store_record(engine, identity=USABLE)
    store_record(engine, identity=ORPHAN_UNTRACKED_TARGET).write_bytes(b"not a record")
    assert doctor_counts(engine) == (1, 0)

    assert run(engine, "--no-confirm", "prune") == 0

    assert doctor_counts(engine) == (0, 0)
    assert stored_identities(engine) == {USABLE}


def test_prune_covers_every_repo(tmp_path, monkeypatch):
    engine = with_second_repo(fixture_engine(tmp_path, monkeypatch), tmp_path)
    state_root = engine._tracked_state_context.state_root
    for repo in ("main", "extra"):
        with SyncBaseStore.open(state_root, repo) as store:
            store.replace(SyncBaseRecord(f"{repo}:app.gone".encode(), FilePresent(b"orphan")))

    assert run(engine, "--no-confirm", "prune") == 0

    assert stored_identities(engine, "main") == set() and stored_identities(engine, "extra") == set()


def test_prune_leaves_a_store_of_only_usable_bases_untouched(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    database = store_record(engine, identity=USABLE)
    before = database.read_bytes()

    code = run(engine, "--no-confirm", "prune")

    assert code == 0
    assert "nothing to prune" in capsys.readouterr().out
    assert database.read_bytes() == before


# --- prune: modes -------------------------------------------------------------


def seed_everything(engine):
    store_record(engine, identity=LEGACY_NON_CANONICAL)
    return state_dir("oldkey", "tracked-packages.toml")


def test_dry_run_lists_and_deletes_nothing(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)

    for flag in ("--dry-run", "-d"):
        code = run(engine, "prune", flag)
        out = capsys.readouterr().out
        assert code == 0
        assert [line.split() for line in out.splitlines() if line.split()[:1] == ["state"]] == [["state", str(state)]]
        assert "main: 1 corrupt, 0 orphaned" in out
        assert state.is_dir()
        assert stored_identities(engine) == {LEGACY_NON_CANONICAL}


def test_dry_run_does_not_take_the_lock(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    seed_everything(engine)
    with OperationLock.acquire(engine._tracked_state_context.state_root):
        assert run(engine, "prune", "--dry-run") == 0


def test_nothing_to_prune_needs_no_terminal_and_no_confirmation(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)

    assert run(engine, "prune") == 0
    assert capsys.readouterr().out.strip() == "nothing to prune"


@pytest.mark.parametrize("json_output", [False, True], ids=["no-terminal", "json"])
def test_unattended_prune_without_no_confirm_fails_and_deletes_nothing(tmp_path, monkeypatch, json_output):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)

    # Under --json, give prune a way to ask, so only --json itself can refuse.
    interaction = ScriptedInteraction(confirmations=[True]) if json_output else None
    code = run(engine, "prune", interaction=interaction, json_output=json_output)

    assert code == 1
    assert state.is_dir()
    assert stored_identities(engine) == {LEGACY_NON_CANONICAL}


def test_declining_the_confirmation_exits_130_and_deletes_nothing(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)
    interaction = ScriptedInteraction(confirmations=[False])

    code = run(engine, "prune", interaction=interaction)

    assert code == 130
    assert len(interaction.requests) == 1  # one confirmation for everything
    assert state.is_dir()
    assert stored_identities(engine) == {LEGACY_NON_CANONICAL}


def test_accepting_the_confirmation_deletes(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)

    code = run(engine, "prune", interaction=ScriptedInteraction(confirmations=[True]))

    assert code == 0
    assert not state.exists()
    assert stored_identities(engine) == set()


def test_prune_takes_the_manager_lock(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)
    with OperationLock.acquire(engine._tracked_state_context.state_root):
        # The busy error may surface as an exception or as a nonzero exit; either way nothing is removed.
        try:
            code = run(engine, "--no-confirm", "prune")
        except OperationBusy:
            code = None
        assert code != 0
    assert state.is_dir()
    assert stored_identities(engine) == {LEGACY_NON_CANONICAL}


# --- output -------------------------------------------------------------------


@pytest.mark.parametrize("mode_args,mode,deleted", [(("--dry-run",), "dry-run", False), ((), "execute", True)])
def test_json_shape(tmp_path, monkeypatch, capsys, mode_args, mode, deleted):
    engine = fixture_engine(tmp_path, monkeypatch)
    state = seed_everything(engine)

    code, payload = run_json(engine, capsys, "--no-confirm", "prune", *mode_args)

    assert code == 0
    assert payload["operation"] == "prune" and payload["mode"] == mode
    assert payload["folders"] == [str(state)]
    assert payload["sync_bases"] == [{"repo": "main", "corrupt": 1, "orphaned": 0}]
    assert state.exists() is not deleted


def test_human_output_never_prints_sync_base_identities(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    store_record(engine, identity=LEGACY_NON_CANONICAL)

    for args in (("prune", "--dry-run"), ("--no-confirm", "prune")):
        run(engine, *args)
        out = capsys.readouterr().out
        assert "legacy" not in out and "app.unit" not in out
        assert "1 corrupt" in out


# --- removed flag ---------------------------------------------------------------


def test_reset_sync_base_unusable_flag_is_gone(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    store_record(engine, identity=LEGACY_NON_CANONICAL)
    for extra in ((), ("main",)):
        with pytest.raises(SystemExit) as caught:
            run(engine, "reset", "sync-base", "--unusable", *extra)
        assert caught.value.code == 2
    assert stored_identities(engine) == {LEGACY_NON_CANONICAL}


def test_reset_sync_base_requires_a_unit(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as caught:
        run(engine, "reset", "sync-base")
    assert caught.value.code == 2


# --- configured state folders reached through links ----------------------------


def test_prune_keeps_the_folder_a_configured_state_link_points_at(tmp_path, monkeypatch):
    # actual_main holds only dotman names, so only the stat comparison protects it.
    engine = fixture_engine(tmp_path, monkeypatch)
    actual = state_dir("actual_main", "tracked-packages.toml")
    link_main_state_to("actual_main")

    assert checks_of(engine, "orphan_state_dir") == {}
    assert run(engine, "--no-confirm", "prune") == 0
    assert (actual / "tracked-packages.toml").is_file()


def test_prune_keeps_the_folder_at_the_end_of_a_chain_of_state_links(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    actual = state_dir("actual_main", "tracked-packages.toml")
    (state_repos() / "current").symlink_to("actual_main", target_is_directory=True)
    link_main_state_to("current")

    assert checks_of(engine, "orphan_state_dir") == {}
    for _ in range(2):
        assert run(engine, "--no-confirm", "prune") == 0
        assert (state_repos() / "current").is_symlink()
        assert (actual / "tracked-packages.toml").is_file()


def test_prune_keeps_a_state_folder_reached_through_a_link_outside_repos(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    external = make_dir(tmp_path / "external", "tracked-packages.toml")
    link_main_state_to(external)

    assert run(engine, "--no-confirm", "prune") == 0
    assert (state_repos() / "main").is_symlink()
    assert (external / "tracked-packages.toml").is_file()


def test_prune_keeps_a_folder_that_a_configured_state_link_reaches_through_dotdot(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    (state_repos() / "wrapper" / "sub").mkdir(parents=True)
    actual = state_dir("actual_main", "tracked-packages.toml")
    link_main_state_to("wrapper/sub/../../actual_main")

    assert checks_of(engine, "orphan_state_dir") == {}
    assert run(engine, "--no-confirm", "prune") == 0
    assert (actual / "tracked-packages.toml").is_file()


def test_a_configured_state_folder_that_leads_nowhere_claims_nothing(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    (state_repos() / "stray").write_text("x")  # ENOTDIR for the path below
    link_main_state_to("stray/sub")
    orphan = state_dir("oldkey", "tracked-packages.toml")

    # doctor adds an `orphan_folders` check only when the scan fails.
    assert "orphan_folders" not in {check.key for check in engine.doctor().checks}
    assert ("orphan_state_dir", orphan) in orphan_checks(engine)
    # prune itself stops before deleting: the Sync Base store fails on a state folder that is a broken link.


def test_a_configured_local_override_link_claims_its_target_for_doctor(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    make_dir(config_repos() / "actual_main")
    (config_repos() / "current").symlink_to("actual_main", target_is_directory=True)
    (config_repos() / "main").symlink_to("current", target_is_directory=True)

    assert checks_of(engine, "orphan_local_override_dir") == {}


# --- unreadable folders -----------------------------------------------------------

requires_permissions = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")


@requires_permissions
def test_prune_reports_a_folder_it_cannot_delete_as_a_runtime_error(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    locked = state_dir("locked")
    (locked / "bases").mkdir()
    (locked / "bases" / "record").write_text("x")
    (locked / "bases").chmod(0o500)  # its entries cannot be unlinked
    try:
        code = run(engine, "--no-confirm", "prune")
    finally:
        (locked / "bases").chmod(0o700)

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err and "cannot delete repo folder" in err and str(locked) in err


@requires_permissions
@pytest.mark.parametrize("unreadable", ["repos", "candidate"])
def test_an_unlistable_state_folder_fails_prune_without_a_traceback(tmp_path, monkeypatch, capsys, unreadable):
    engine = fixture_engine(tmp_path, monkeypatch)
    candidate = state_dir("oldkey", "tracked-packages.toml")
    locked, mode = (state_repos(), 0o100) if unreadable == "repos" else (candidate, 0o000)
    locked.chmod(mode)
    try:
        code = run(engine, "--no-confirm", "prune")
    finally:
        locked.chmod(0o700)

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err and "cannot list repo folders" in err
    assert (candidate / "tracked-packages.toml").is_file()


@requires_permissions
@pytest.mark.parametrize("unreadable", ["repos", "candidate"])
def test_doctor_reports_an_unlistable_state_folder_as_a_failed_check(tmp_path, monkeypatch, unreadable):
    engine = fixture_engine(tmp_path, monkeypatch)
    candidate = state_dir("oldkey", "tracked-packages.toml")
    locked, mode = (state_repos(), 0o100) if unreadable == "repos" else (candidate, 0o000)
    locked.chmod(mode)
    try:
        checks = {check.key: check for check in engine.doctor().checks}
    finally:
        locked.chmod(0o700)

    assert checks["orphan_folders"].status == "failed"
    assert "cannot list repo folders" in checks["orphan_folders"].detail
    assert "orphan_tracked_packages_file" not in checks


@pytest.mark.parametrize("value", ["", "rel"])
def test_prune_ignores_an_empty_or_relative_xdg_variable(tmp_path, monkeypatch, capsys, value):
    engine = fixture_engine(tmp_path, monkeypatch)
    cwd = tmp_path / "cwd"
    base = cwd / value if value else cwd
    precious = [make_dir(base / "dotman" / "repos" / "precious", "tracked-packages.toml")]
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("XDG_STATE_HOME", value)
    monkeypatch.setenv("XDG_CONFIG_HOME", value)

    code, payload = run_json(engine, capsys, "prune", "--dry-run")
    assert code == 0 and "precious" not in json.dumps(payload)
    assert run(engine, "--no-confirm", "prune") == 0
    assert (precious[0] / "tracked-packages.toml").is_file()


@requires_permissions
def test_doctor_reports_an_unreadable_orphan_local_override_folder_without_reading_it(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    gone = make_dir(config_repos() / "gone")
    gone.chmod(0o000)
    try:
        checks = checks_of(engine, "orphan_local_override_dir", "orphan_folders")
    finally:
        gone.chmod(0o700)

    assert set(checks) == {("orphan_local_override_dir", gone)}


@requires_permissions
def test_doctor_reports_unreadable_state_repos_as_failed_checks(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    main_state = state_repos() / "main"
    tracked_file = main_state / "tracked-packages.toml"
    state_repos().chmod(0o000)
    try:
        code = run(engine, "doctor", json_output=True)
    finally:
        state_repos().chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    repo_checks = {
        check["key"]: check
        for check in payload["checks"]
        if check["repo_name"] == "main" and check["key"] in ("state_dir", "tracked_packages_file")
    }
    assert set(repo_checks) == {"state_dir", "tracked_packages_file"}
    assert repo_checks["state_dir"]["status"] == "failed"
    assert repo_checks["state_dir"]["path"] == str(main_state)
    assert repo_checks["state_dir"]["detail"].startswith("state path cannot be checked:")
    assert repo_checks["tracked_packages_file"]["status"] == "failed"
    assert repo_checks["tracked_packages_file"]["path"] == str(tracked_file)
    assert repo_checks["tracked_packages_file"]["detail"].startswith("tracked packages file cannot be read:")


@requires_permissions
@pytest.mark.parametrize(
    "argv",
    [("list", "tracked"), ("--no-confirm", "push", "--dry-run")],
    ids=["list-tracked", "push-dry-run"],
)
def test_commands_reading_tracked_packages_fail_cleanly_when_state_repos_is_unreadable(
    tmp_path, monkeypatch, capsys, argv
):
    engine = fixture_engine(tmp_path, monkeypatch)
    tracked_file = state_repos() / "main" / "tracked-packages.toml"
    state_repos().chmod(0o000)
    try:
        code = run(engine, *argv)
    finally:
        state_repos().chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(tracked_file) in captured.err
    assert "cannot be read:" in captured.err
    if argv == ("list", "tracked"):
        assert captured.out == ""


@requires_permissions
@pytest.mark.parametrize("argv", [("list", "tracked"), ("doctor",)], ids=["list-tracked", "doctor"])
def test_repo_commands_fail_cleanly_when_local_override_folder_is_unreadable(
    tmp_path, monkeypatch, capsys, argv
):
    engine = fixture_engine(tmp_path, monkeypatch)
    local_override = make_dir(config_repos() / "main", "local.toml") / "local.toml"
    local_override.write_text('[vars]\nmarker = "present"\n', encoding="utf-8")
    config_repos().chmod(0o000)
    try:
        code = run(engine, *argv)
    finally:
        config_repos().chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "Traceback" not in captured.err
    assert str(local_override) in captured.err
    assert "cannot be read:" in captured.err


@requires_permissions
@pytest.mark.parametrize("argv", [("list", "tracked"), ("untrack", "main:app")], ids=["list-tracked", "untrack"])
@pytest.mark.parametrize("unreadable", ["repos", "orphan"])
def test_tracking_commands_fail_cleanly_when_state_repos_or_orphan_folder_is_unreadable(
    tmp_path, monkeypatch, capsys, argv, unreadable
):
    engine = fixture_engine(tmp_path, monkeypatch)
    orphan = state_dir("oldkey", "tracked-packages.toml")
    if unreadable == "repos":
        locked, mode = state_repos(), 0o100
        expected_path, expected_phrase = state_repos(), "cannot be listed:"
    else:
        locked, mode = orphan, 0o000
        expected_path, expected_phrase = orphan / "tracked-packages.toml", "cannot be read:"
    locked.chmod(mode)
    try:
        code = run(engine, *argv)
    finally:
        locked.chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(expected_path) in captured.err
    assert expected_phrase in captured.err


@requires_permissions
def test_track_fails_cleanly_when_state_repos_is_not_writable(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    main_state = state_repos() / "main"
    shutil.rmtree(main_state)
    state_repos().chmod(0o500)
    try:
        code = run(engine, "track", "main:app")
    finally:
        state_repos().chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(main_state / "tracked-packages.toml") in captured.err
    assert "cannot be written:" in captured.err


@requires_permissions
def test_edit_local_fails_cleanly_when_config_repos_is_unreadable(tmp_path, monkeypatch, capsys):
    import dotman.cli_interaction as cli_interaction
    from dotman.command_runtime import MemoryCommandRuntime

    engine = fixture_engine(tmp_path, monkeypatch)
    config_repos().mkdir(parents=True, exist_ok=True)
    local_override = config_repos() / "main" / "local.toml"
    monkeypatch.setenv("EDITOR", "nvim")
    monkeypatch.setattr(cli_interaction, "current_command_runtime", lambda: MemoryCommandRuntime([]))
    config_repos().chmod(0o000)
    try:
        code = run(engine, "edit", "local", "main")
    finally:
        config_repos().chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(local_override) in captured.err
    assert "folder cannot be created:" in captured.err


def test_edit_local_fails_cleanly_when_config_repo_folder_is_a_regular_file(tmp_path, monkeypatch, capsys):
    import dotman.cli_interaction as cli_interaction
    from dotman.command_runtime import MemoryCommandRuntime

    engine = fixture_engine(tmp_path, monkeypatch)
    config_repos().mkdir(parents=True, exist_ok=True)
    main_config = config_repos() / "main"
    main_config.write_text("not a directory\n", encoding="utf-8")
    local_override = main_config / "local.toml"
    monkeypatch.setenv("EDITOR", "nvim")
    monkeypatch.setattr(cli_interaction, "current_command_runtime", lambda: MemoryCommandRuntime([]))

    code = run(engine, "edit", "local", "main")
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "LocalOverrideError" in captured.err
    assert str(local_override) in captured.err
    assert "folder cannot be created:" in captured.err


def test_tracked_packages_path_as_directory_fails_cleanly_without_breaking_prune(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    tracked_file = state_repos() / "main" / "tracked-packages.toml"
    tracked_file.unlink()
    tracked_file.mkdir()

    list_code = run(engine, "list", "tracked")
    list_captured = capsys.readouterr()
    assert list_code == 1
    assert "Traceback" not in list_captured.err
    assert str(tracked_file) in list_captured.err
    assert "cannot be read:" in list_captured.err

    doctor_code = run(engine, "doctor", json_output=True)
    doctor_captured = capsys.readouterr()
    assert doctor_code == 1
    assert "Traceback" not in doctor_captured.err
    doctor_payload = json.loads(doctor_captured.out)
    assert doctor_payload["ok"] is False
    tracked_check = next(
        check
        for check in doctor_payload["checks"]
        if check["repo_name"] == "main" and check["key"] == "tracked_packages_file"
    )
    assert tracked_check["status"] == "failed"
    assert tracked_check["path"] == str(tracked_file)
    assert tracked_check["detail"].startswith("tracked packages file cannot be read:")

    prune_code, prune_payload = run_json(engine, capsys, "prune", "--dry-run")
    assert prune_code == 0
    assert prune_payload["operation"] == "prune"


@pytest.mark.parametrize("argv", [("list", "tracked"), ("doctor",)], ids=["list-tracked", "doctor"])
def test_local_override_path_as_directory_fails_cleanly(tmp_path, monkeypatch, capsys, argv):
    engine = fixture_engine(tmp_path, monkeypatch)
    local_override = config_repos() / "main" / "local.toml"
    local_override.mkdir(parents=True)

    code = run(engine, *argv)
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(local_override) in captured.err
    assert "cannot be read:" in captured.err


def test_configured_state_folder_as_regular_file_fails_list_tracked(tmp_path, monkeypatch, capsys):
    engine = fixture_engine(tmp_path, monkeypatch)
    main_state = state_repos() / "main"
    shutil.rmtree(main_state)
    main_state.write_text("not a directory\n", encoding="utf-8")

    code = run(engine, "list", "tracked")
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(main_state / "tracked-packages.toml") in captured.err
    assert "cannot be read:" in captured.err


@pytest.mark.parametrize("argv", [("list", "tracked"), ("doctor",)], ids=["list-tracked", "doctor"])
def test_local_override_folder_as_regular_file_fails_cleanly(tmp_path, monkeypatch, capsys, argv):
    engine = fixture_engine(tmp_path, monkeypatch)
    config_repos().mkdir(parents=True, exist_ok=True)
    main_config = config_repos() / "main"
    main_config.write_text("not a directory\n", encoding="utf-8")

    code = run(engine, *argv)
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(main_config / "local.toml") in captured.err
    assert "cannot be read:" in captured.err


def test_doctor_reports_self_loop_orphan_tracked_packages_file_as_failed_check(tmp_path, monkeypatch):
    engine = fixture_engine(tmp_path, monkeypatch)
    orphan = state_dir("oldkey")
    loop = orphan / "tracked-packages.toml"
    loop.symlink_to(loop.name)

    checks = checks_of(engine, "orphan_tracked_packages_file")
    assert set(checks) == {("orphan_tracked_packages_file", loop)}
    check = checks[("orphan_tracked_packages_file", loop)]
    assert check.status == "failed"
    assert "cannot be read:" in check.detail


@pytest.mark.parametrize("kind", ["config", "state"])
def test_link_loop_at_repo_folder_fails_cleanly(tmp_path, monkeypatch, capsys, kind):
    engine = fixture_engine(tmp_path, monkeypatch)
    if kind == "config":
        base = config_repos()
        base.mkdir(parents=True, exist_ok=True)
        expected_filename = "local.toml"
    else:
        base = state_repos()
        shutil.rmtree(base / "main")
        expected_filename = "tracked-packages.toml"
    (base / "main").symlink_to("loop")
    (base / "loop").symlink_to("main")

    code = run(engine, "list", "tracked")
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "RuntimeError" not in captured.err
    assert str(base / "main" / expected_filename) in captured.err
    assert "cannot be read:" in captured.err

    if kind == "state":
        doctor_code = run(engine, "doctor", json_output=True)
        doctor_captured = capsys.readouterr()
        assert doctor_code == 1
        assert "Traceback" not in doctor_captured.err
        payload = json.loads(doctor_captured.out)
        assert payload["ok"] is False
        repo_checks = {
            check["key"]: check
            for check in payload["checks"]
            if check["repo_name"] == "main" and check["key"] in ("state_dir", "tracked_packages_file")
        }
        assert set(repo_checks) == {"state_dir", "tracked_packages_file"}
        state_check = repo_checks["state_dir"]
        assert state_check["status"] == "failed"
        assert state_check["path"] == str(base / "main")
        assert state_check["detail"].startswith("state path cannot be checked:")
        assert os.strerror(errno.ELOOP) in state_check["detail"]
        assert state_check["hint"] == (
            f"Fix the filesystem path or permissions of {base / 'main'} and the folders above it."
        )
        tracked_check = repo_checks["tracked_packages_file"]
        assert tracked_check["status"] == "failed"
        assert tracked_check["path"] == str(base / "main" / expected_filename)
        assert tracked_check["detail"].startswith("tracked packages file cannot be read:")


@pytest.mark.parametrize("link_kind", ["self_loop", "real_folder"])
def test_unconfigured_links_in_state_repos_are_skipped_across_commands(tmp_path, monkeypatch, capsys, link_kind):
    engine = fixture_engine(tmp_path, monkeypatch)
    link = state_repos() / "old"
    if link_kind == "self_loop":
        link.symlink_to("old")
    else:
        external = tmp_path / "external_orphan"
        external.mkdir()
        (external / "tracked-packages.toml").write_text(
            "\n".join(
                [
                    "schema_version = 1",
                    "",
                    "[[packages]]",
                    'repo = "removed"',
                    'package_id = "ghost"',
                    'profile = "default"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        link.symlink_to(external, target_is_directory=True)

    list_code, list_payload = run_json(engine, capsys, "list", "tracked")
    assert list_code == 0
    assert [pkg["package_id"] for pkg in list_payload["packages"]] == ["app"]
    assert list_payload["invalid_package_entries"] == []

    doctor_code, doctor_payload = run_json(engine, capsys, "doctor")
    assert doctor_code == 0
    assert doctor_payload["ok"] is True
    assert [c for c in doctor_payload["checks"] if "orphan" in c["key"] and c["status"] != "ok"] == []

    untrack_code = run(engine, "untrack", "main:app")
    untrack_captured = capsys.readouterr()
    assert untrack_code == 0
    assert "Traceback" not in untrack_captured.err


@requires_permissions
def test_unconfigured_link_to_unreadable_folder_in_state_repos_is_skipped_across_commands(
    tmp_path, monkeypatch, capsys
):
    engine = fixture_engine(tmp_path, monkeypatch)
    external = make_dir(tmp_path / "external_locked", "tracked-packages.toml")
    (state_repos() / "old").symlink_to(external, target_is_directory=True)
    external.chmod(0o000)
    try:
        list_code, list_payload = run_json(engine, capsys, "list", "tracked")
        doctor_code, doctor_payload = run_json(engine, capsys, "doctor")
        untrack_code = run(engine, "untrack", "main:app")
        untrack_captured = capsys.readouterr()
    finally:
        external.chmod(0o700)

    assert list_code == 0
    assert [pkg["package_id"] for pkg in list_payload["packages"]] == ["app"]
    assert list_payload["invalid_package_entries"] == []
    assert doctor_code == 0
    assert doctor_payload["ok"] is True
    assert [c for c in doctor_payload["checks"] if "orphan" in c["key"] and c["status"] != "ok"] == []
    assert untrack_code == 0
    assert "Traceback" not in untrack_captured.err


@pytest.mark.parametrize("remove", ["state_dir", "tracked_file"])
def test_missing_state_folder_or_tracked_file_still_means_not_written_yet(
    tmp_path, monkeypatch, capsys, remove
):
    engine = fixture_engine(tmp_path, monkeypatch)
    main_state = state_repos() / "main"
    if remove == "state_dir":
        shutil.rmtree(main_state)
    else:
        (main_state / "tracked-packages.toml").unlink()

    doctor_code, doctor_payload = run_json(engine, capsys, "doctor")
    assert doctor_code == 0
    assert doctor_payload["ok"] is True
    repo_checks = {
        check["key"]: check
        for check in doctor_payload["checks"]
        if check["repo_name"] == "main" and check["key"] in ("state_dir", "tracked_packages_file")
    }
    assert repo_checks["state_dir"]["status"] == "ok"
    assert repo_checks["tracked_packages_file"]["status"] == "ok"

    list_code, list_payload = run_json(engine, capsys, "list", "tracked")
    assert list_code == 0
    assert list_payload["packages"] == []
