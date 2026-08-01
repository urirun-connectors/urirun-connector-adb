# Author: Tom Sapletta · https://tom.sapletta.com
# Part of the ifURI solution.

from __future__ import annotations

import json

import urirun
from urirun import v2
from urirun_connector_adb import (
    connector_manifest,
    devices_list,
    main,
    screen_capture,
    sys_info,
    urirun_bindings,
)
import urirun_connector_adb.core as core

# urirun generates `adb://host/...` (host = URI placeholder, not device hostname)
ROUTE_DEVICES = "adb://host/devices/query/list"
ROUTE_CAPTURE = "adb://host/screen/query/capture"
ROUTE_SCREEN_INFO = "adb://host/screen/query/info"
ROUTE_TAP = "adb://host/input/command/tap"
ROUTE_SWIPE = "adb://host/input/command/swipe"
ROUTE_KEY = "adb://host/input/command/key"
ROUTE_TEXT = "adb://host/input/command/text"
ROUTE_FS_LIST = "adb://host/fs/query/list"
ROUTE_FS_READ = "adb://host/fs/query/read"
ROUTE_FS_WRITE = "adb://host/fs/command/write"
ROUTE_SYS_INFO = "adb://host/sys/query/info"
ROUTE_APP_OPEN = "adb://host/app/command/open"
ROUTE_APP_LIST = "adb://host/app/query/list"
ROUTE_DOCTOR = "adb://host/doctor/query/report"

ALL_ROUTES = {
    ROUTE_DEVICES, ROUTE_CAPTURE, ROUTE_SCREEN_INFO,
    ROUTE_TAP, ROUTE_SWIPE, ROUTE_KEY, ROUTE_TEXT,
    ROUTE_FS_LIST, ROUTE_FS_READ, ROUTE_FS_WRITE,
    ROUTE_SYS_INFO, ROUTE_APP_OPEN, ROUTE_APP_LIST, ROUTE_DOCTOR,
}


def test_devices_list_no_adb(monkeypatch) -> None:
    monkeypatch.setattr(core, "_require_adb", lambda: None)
    r = devices_list()
    assert r["ok"] is False
    assert "adb not found" in r["error"]


def test_screen_capture_adb_missing(monkeypatch) -> None:
    monkeypatch.setattr(core, "_require_adb", lambda: None)
    r = screen_capture(output="/tmp/test.png")
    assert r["ok"] is False
    assert "adb not found" in r["error"]


def test_bindings_are_isolated_handlers() -> None:
    b = urirun_bindings()["bindings"]
    assert set(b) == ALL_ROUTES
    binding = b[ROUTE_CAPTURE]
    assert binding["adapter"] == "local-function-subprocess"
    assert binding["python"]["module"] == "urirun_connector_adb.core"
    assert binding["python"]["export"] == "screen_capture"
    assert "argv" not in binding
    json.dumps(urirun_bindings())  # must be serializable


def test_runtime_executes_from_compiled_registry(monkeypatch) -> None:
    # URIRUN_ADB_DISABLE=1 is inherited by the child subprocess so _require_adb()
    # returns None immediately, avoiding any real adb call.
    monkeypatch.setenv("URIRUN_ADB_DISABLE", "1")
    registry = urirun.compile_registry(json.loads(json.dumps(urirun_bindings())))
    env = v2.run(
        ROUTE_CAPTURE,
        registry,
        payload={"output": "/tmp/adb-test.png"},
        mode="execute",
        policy=urirun.policy(allow=["adb://*"]),
    )
    # Transport/plumbing succeeded (the compiled route ran).
    assert env["ok"] is True
    data = urirun.result_data(env)
    # The action itself failed because no adb binary was available.
    assert data["ok"] is False
    assert "adb not found" in str(data.get("error", ""))


def test_screen_capture_tags_screenshot_as_frozen_artifact(monkeypatch) -> None:
    captured_calls: list = []

    def fake_adb(args, *, timeout=30):
        captured_calls.append(args)
        return True, "", ""

    monkeypatch.setattr(core, "_adb", fake_adb)
    monkeypatch.setattr(core.os.path, "getsize", lambda _p: 54321)
    r = screen_capture(output="/tmp/fake-screen.png")
    assert r["ok"] is True
    assert r["kind"] == "screenshot"
    assert r["live"] is False
    assert r["bytes"] == 54321


def test_manifest_prose_plus_derived_routes() -> None:
    m = connector_manifest()
    assert m["id"] == "adb"
    assert set(m["routes"]) == ALL_ROUTES
    assert m["uriSchemes"] == ["adb"]
    assert m["summary"]


def test_cli_bindings_and_manifest(capsys) -> None:
    assert main(["bindings"]) == 0
    assert ROUTE_DEVICES in json.loads(capsys.readouterr().out)["bindings"]
    assert main(["manifest"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "adb"


def test_serial_env_var_is_forwarded(monkeypatch) -> None:
    monkeypatch.setenv("ADB_SERIAL", "emulator-5554")
    serial = core._serial()
    assert serial == ["-s", "emulator-5554"]


def test_serial_env_var_empty_gives_no_flags(monkeypatch) -> None:
    monkeypatch.delenv("ADB_SERIAL", raising=False)
    assert core._serial() == []


def test_mutating_route_dry_run_via_runtime_plan_mode() -> None:
    # Dry-run is the runtime's job, not the module's: in the default plan mode
    # the isolated handler is short-circuited (never touches the device) and the
    # runtime returns a simulated envelope. This is the same contract as KVM.
    registry = urirun.compile_registry(json.loads(json.dumps(urirun_bindings())))
    env = v2.run(
        ROUTE_TAP,
        registry,
        payload={"x": 100, "y": 200},
        mode="plan",
        policy=urirun.policy(allow=["adb://*"]),
    )
    assert env["ok"] is True
    data = urirun.result_data(env)
    assert data.get("simulated") is True
    assert "input_tap" in data.get("ref", "")


def test_sys_info_no_adb(monkeypatch) -> None:
    monkeypatch.setattr(core, "_require_adb", lambda: None)
    r = sys_info()
    assert r["ok"] is False
