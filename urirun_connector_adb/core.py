# Author: Tom Sapletta · https://tom.sapletta.com
# Part of the ifURI solution.

"""ADB (Android Debug Bridge) connector for urirun.

Routes expose Android device control through adb:// URI routes:

* ``adb://device/devices/query/list``      -- list connected ADB devices
* ``adb://device/screen/query/capture``    -- capture screen to PNG file
* ``adb://device/screen/query/info``       -- get screen resolution
* ``adb://device/input/command/tap``       -- tap at X,Y coordinates
* ``adb://device/input/command/swipe``     -- swipe gesture
* ``adb://device/input/command/key``       -- send keyevent (HOME, BACK, etc.)
* ``adb://device/input/command/text``      -- type text
* ``adb://device/fs/query/list``           -- list files on device
* ``adb://device/fs/query/read``           -- read file as base64
* ``adb://device/fs/command/write``        -- write file from base64
* ``adb://device/sys/query/info``          -- device properties (model, SDK, IP)
* ``adb://device/app/command/open``        -- launch app or URL
* ``adb://device/app/query/list``          -- list installed packages

Target device is selected via ``ADB_SERIAL`` env var (USB serial or WiFi address
like ``203.0.113.1:5555``). WiFi ADB must be connected first with
``adb connect IP:5555`` before using the connector.

All routes use ``isolated=True``: they run out-of-process via ``python -m urirun.exec``
so bindings are registry-portable.

Screen capture uses a two-step pull (screencap → /sdcard, then adb pull) to avoid
Android 6 binary pipe corruption when reading screencap stdout directly.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile
from typing import Any

import urirun

from . import _urirun_compat

CONNECTOR_ID = "adb"
conn = _urirun_compat.connector(CONNECTOR_ID, scheme="adb")

_DEVICE_STAGING_PATH = "/sdcard/.urirun-screen.png"


# --- ADB binary & device helpers -------------------------------------------

def _require_adb() -> str | None:
    """Return path to adb binary, checking PATH and common SDK locations.

    Set URIRUN_ADB_DISABLE=1 to force 'not found' (useful in tests).
    """
    if os.environ.get("URIRUN_ADB_DISABLE") == "1":
        return None
    candidates = [
        shutil.which("adb"),
        os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
        os.path.expanduser("~/.android/sdk/platform-tools/adb"),
        "/usr/lib/android-sdk/platform-tools/adb",
        "/usr/bin/adb",
        "/opt/android-sdk/platform-tools/adb",
    ]
    for loc in candidates:
        if loc and os.path.isfile(loc):
            return loc
    return None


def _serial() -> list[str]:
    """Return ['-s', ADB_SERIAL] if env is set, else empty list."""
    serial = os.environ.get("ADB_SERIAL", "").strip()
    return ["-s", serial] if serial else []


def _adb(args: list[str], *, timeout: int = 30) -> tuple[bool, str, str]:
    """Run adb with optional device serial. Returns (ok, stdout, stderr)."""
    adb_bin = _require_adb()
    if adb_bin is None:
        return False, "", "adb not found; install Android platform-tools"
    cmd = [adb_bin] + _serial() + args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError) as exc:
        return False, "", str(exc)
    ok = proc.returncode == 0
    return ok, proc.stdout, proc.stderr


# --- route declarations: query (read-only) ----------------------------------
#
# Mutating routes (input/*, fs/command/*, app/command/*) are gated by the
# urirun runtime, not by this module: a binding runs only with mode="execute"
# (CLI: --execute). In the default plan mode the runtime short-circuits the
# isolated handler and returns {"simulated": true} without touching the device,
# so no in-module dry-run guard is needed (matches urirun-connector-kvm).

@conn.handler("devices/query/list", isolated=True, meta={"label": "List connected ADB devices"})
def devices_list() -> dict[str, Any]:
    """List all connected ADB devices with their serial, state, and model."""
    ok, stdout, stderr = _adb(["devices", "-l"])
    if not ok:
        return urirun.fail(stderr or "adb devices failed", connector=CONNECTOR_ID)
    lines = stdout.strip().splitlines()
    devices = []
    for line in lines[1:]:  # skip "List of devices attached" header
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        # parse "model:Nexus_7" from long-form output
        model = ""
        for part in parts[2:]:
            if part.startswith("model:"):
                model = part.split(":", 1)[1].replace("_", " ")
                break
        devices.append({"serial": serial, "state": state, "model": model})
    return urirun.ok(connector=CONNECTOR_ID, devices=devices, count=len(devices))


@conn.handler("screen/query/capture", isolated=True, meta={"label": "Capture Android screen"})
def screen_capture(output: str = "android-screen.png") -> dict[str, Any]:
    """Capture the Android screen to a PNG file.

    Uses two-step capture (screencap to /sdcard then adb pull) to avoid Android 6
    binary corruption when piping screencap stdout directly.
    """
    if not output:
        return urirun.fail("output is required", connector=CONNECTOR_ID)

    # Step 1: capture on device
    ok_cap, _, err_cap = _adb(["shell", "screencap", "-p", _DEVICE_STAGING_PATH])
    if not ok_cap:
        return urirun.fail(f"screencap failed: {err_cap}", connector=CONNECTOR_ID,
                           action="screen_capture")

    # Step 2: pull from device to host
    ok_pull, _, err_pull = _adb(["pull", _DEVICE_STAGING_PATH, output])
    if not ok_pull:
        return urirun.fail(f"adb pull failed: {err_pull}", connector=CONNECTOR_ID,
                           action="screen_capture")

    # Step 3: validate non-empty
    try:
        size = os.path.getsize(output)
    except OSError:
        size = 0
    if size == 0:
        return urirun.fail(f"screencap produced empty file at {output}",
                           connector=CONNECTOR_ID, action="screen_capture")

    # cleanup staging file (best-effort)
    _adb(["shell", "rm", "-f", _DEVICE_STAGING_PATH])

    result = urirun.ok(connector=CONNECTOR_ID, action="screen_capture",
                       output=output, bytes=size)
    return urirun.tag(result, "screenshot")


@conn.handler("screen/query/info", isolated=True, meta={"label": "Query Android screen size"})
def screen_info() -> dict[str, Any]:
    """Get physical screen resolution from the device."""
    ok, stdout, stderr = _adb(["shell", "wm", "size"])
    if not ok:
        return urirun.fail(stderr or "wm size failed", connector=CONNECTOR_ID)
    # "Physical size: 1200x1920" or "Override size: ..."
    for line in stdout.splitlines():
        if "size:" in line.lower():
            parts = line.split(":")[-1].strip().split("x")
            if len(parts) == 2:
                try:
                    return urirun.ok(connector=CONNECTOR_ID,
                                     width=int(parts[0]), height=int(parts[1]),
                                     raw=line.strip())
                except ValueError:
                    pass
    return urirun.fail(f"could not parse wm size output: {stdout!r}",
                       connector=CONNECTOR_ID)


@conn.handler("fs/query/list", isolated=True, meta={"label": "List files on Android device"})
def fs_list(path: str = "/sdcard/") -> dict[str, Any]:
    """List files and directories at path on the Android device."""
    if not path:
        path = "/sdcard/"
    ok, stdout, stderr = _adb(["shell", "ls", "-la", path])
    if not ok:
        return urirun.fail(stderr or f"ls failed for {path!r}", connector=CONNECTOR_ID)
    entries = []
    for line in stdout.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("total"):
            continue
        parts = line.split(None, 7)
        if len(parts) >= 8:
            entries.append({
                "permissions": parts[0],
                "size": parts[4] if parts[0][0] != "d" else None,
                "name": parts[7],
                "type": "dir" if parts[0].startswith("d") else "file",
            })
        elif len(parts) >= 2:
            entries.append({"name": parts[-1], "type": "unknown"})
    return urirun.ok(connector=CONNECTOR_ID, path=path, entries=entries, count=len(entries))


@conn.handler("fs/query/read", isolated=True, meta={"label": "Read file from Android device"})
def fs_read(path: str = "", max_bytes: int = 3_000_000) -> dict[str, Any]:
    """Read a file from the Android device, returned as base64-encoded bytes."""
    if not path:
        return urirun.fail("path is required", connector=CONNECTOR_ID)
    tmp = tempfile.mktemp(suffix=".bin", prefix="urirun-adb-pull-")
    try:
        ok, _, stderr = _adb(["pull", path, tmp], timeout=60)
        if not ok:
            return urirun.fail(f"adb pull failed: {stderr}", connector=CONNECTOR_ID,
                               action="fs_read", path=path)
        size = os.path.getsize(tmp)
        if size > max_bytes:
            return urirun.fail(
                f"file too large: {size} bytes > max_bytes={max_bytes}",
                connector=CONNECTOR_ID, action="fs_read", path=path, bytes=size,
            )
        with open(tmp, "rb") as fh:
            data = fh.read()
        return urirun.ok(connector=CONNECTOR_ID, path=path, bytes=size,
                         bytes_b64=base64.b64encode(data).decode())
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


@conn.handler("sys/query/info", isolated=True, meta={"label": "Query Android device properties"})
def sys_info() -> dict[str, Any]:
    """Read key device properties: model, manufacturer, Android version, IP address."""
    keys = [
        "ro.product.model",
        "ro.product.manufacturer",
        "ro.build.version.release",
        "ro.build.version.sdk",
        "ro.product.cpu.abi",
    ]
    ok, stdout, stderr = _adb(["shell", "getprop"])
    if not ok:
        return urirun.fail(stderr or "getprop failed", connector=CONNECTOR_ID)

    props: dict[str, str] = {}
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("[") and "]: [" in line:
            k, _, v = line.partition("]: [")
            k = k.lstrip("[")
            v = v.rstrip("]")
            if k in keys:
                props[k] = v

    # LAN IP via ip route
    ok_ip, ip_out, _ = _adb(["shell", "ip", "route", "get", "8.8.8.8"])
    lan_ip = ""
    if ok_ip:
        for token in ip_out.split():
            if token.count(".") == 3 and token != "8.8.8.8":
                lan_ip = token
                break

    return urirun.ok(
        connector=CONNECTOR_ID,
        model=props.get("ro.product.model", ""),
        manufacturer=props.get("ro.product.manufacturer", ""),
        androidVersion=props.get("ro.build.version.release", ""),
        sdkVersion=props.get("ro.build.version.sdk", ""),
        cpuAbi=props.get("ro.product.cpu.abi", ""),
        lanIp=lan_ip,
    )


@conn.handler("app/query/list", isolated=True, meta={"label": "List installed Android apps"})
def app_list(filter: str = "third-party") -> dict[str, Any]:
    """List installed packages. filter: 'third-party' (default), 'system', or 'all'."""
    flag_map = {"third-party": ["-3"], "system": ["-s"], "all": []}
    flags = flag_map.get(filter, ["-3"])
    ok, stdout, stderr = _adb(["shell", "pm", "list", "packages"] + flags)
    if not ok:
        return urirun.fail(stderr or "pm list packages failed", connector=CONNECTOR_ID)
    packages = []
    for line in stdout.strip().splitlines():
        line = line.strip()
        if line.startswith("package:"):
            packages.append(line[len("package:"):])
    return urirun.ok(connector=CONNECTOR_ID, packages=packages, count=len(packages),
                     filter=filter)


# --- route declarations: commands (mutating, dry-run guarded) ---------------

@conn.handler("input/command/tap", isolated=True, meta={"label": "Tap Android screen at X,Y"})
def input_tap(x: int = 0, y: int = 0) -> dict[str, Any]:
    """Tap the Android screen at pixel coordinates (x, y)."""
    ok, _, stderr = _adb(["shell", "input", "tap", str(x), str(y)])
    if not ok:
        return urirun.fail(stderr or "input tap failed", connector=CONNECTOR_ID,
                           action="input_tap")
    return urirun.ok(connector=CONNECTOR_ID, action="input_tap", x=x, y=y, executed=True)


@conn.handler("input/command/swipe", isolated=True, meta={"label": "Swipe on Android screen"})
def input_swipe(x1: int = 0, y1: int = 0, x2: int = 0, y2: int = 0,
                duration_ms: int = 300) -> dict[str, Any]:
    """Swipe from (x1,y1) to (x2,y2) over duration_ms milliseconds."""
    ok, _, stderr = _adb(["shell", "input", "swipe",
                           str(x1), str(y1), str(x2), str(y2), str(duration_ms)])
    if not ok:
        return urirun.fail(stderr or "input swipe failed", connector=CONNECTOR_ID,
                           action="input_swipe")
    return urirun.ok(connector=CONNECTOR_ID, action="input_swipe",
                     x1=x1, y1=y1, x2=x2, y2=y2, duration_ms=duration_ms, executed=True)


@conn.handler("input/command/key", isolated=True, meta={"label": "Send Android keyevent"})
def input_key(keycode: str = "HOME") -> dict[str, Any]:
    """Send a keyevent to the Android device (HOME, BACK, ENTER, POWER, etc.)."""
    if not keycode:
        return urirun.fail("keycode is required", connector=CONNECTOR_ID)
    # prepend KEYCODE_ if not already there and not numeric
    adb_key = keycode if (keycode.startswith("KEYCODE_") or keycode.isdigit()) else f"KEYCODE_{keycode}"
    ok, _, stderr = _adb(["shell", "input", "keyevent", adb_key])
    if not ok:
        return urirun.fail(stderr or "input keyevent failed", connector=CONNECTOR_ID,
                           action="input_key")
    return urirun.ok(connector=CONNECTOR_ID, action="input_key",
                     keycode=adb_key, executed=True)


@conn.handler("input/command/text", isolated=True, meta={"label": "Type text on Android device"})
def input_text(text: str = "") -> dict[str, Any]:
    """Type a string on the Android device (spaces must be %s in adb shell)."""
    if not text:
        return urirun.fail("text is required", connector=CONNECTOR_ID)
    # ADB input text requires spaces as %s
    escaped = text.replace(" ", "%s")
    ok, _, stderr = _adb(["shell", "input", "text", escaped])
    if not ok:
        return urirun.fail(stderr or "input text failed", connector=CONNECTOR_ID,
                           action="input_text")
    return urirun.ok(connector=CONNECTOR_ID, action="input_text", executed=True,
                     length=len(text))


@conn.handler("fs/command/write", isolated=True, meta={"label": "Write file to Android device"})
def fs_write(path: str = "", bytes_b64: str = "") -> dict[str, Any]:
    """Write base64-encoded bytes to a file on the Android device."""
    if not path:
        return urirun.fail("path is required", connector=CONNECTOR_ID)
    if not bytes_b64:
        return urirun.fail("bytes_b64 is required", connector=CONNECTOR_ID)
    try:
        data = base64.b64decode(bytes_b64)
    except Exception as exc:
        return urirun.fail(f"invalid base64: {exc}", connector=CONNECTOR_ID)

    tmp = tempfile.mktemp(prefix="urirun-adb-push-")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        ok, _, stderr = _adb(["push", tmp, path], timeout=60)
        if not ok:
            return urirun.fail(f"adb push failed: {stderr}", connector=CONNECTOR_ID,
                               action="fs_write", path=path)
        return urirun.ok(connector=CONNECTOR_ID, action="fs_write",
                         path=path, bytes=len(data), executed=True)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


@conn.handler("app/command/open", isolated=True, meta={"label": "Open app or URL on Android"})
def app_open(uri: str = "", package: str = "", activity: str = "") -> dict[str, Any]:
    """Launch an app or URL on the Android device via am start."""
    if uri:
        ok, _, stderr = _adb(["shell", "am", "start", "-a",
                               "android.intent.action.VIEW", "-d", uri])
    elif package and activity:
        ok, _, stderr = _adb(["shell", "am", "start", "-n",
                               f"{package}/{activity}"])
    elif package:
        ok, _, stderr = _adb(["shell", "monkey", "-p", package, "-c",
                               "android.intent.category.LAUNCHER", "1"])
    else:
        return urirun.fail("uri or package is required", connector=CONNECTOR_ID)

    if not ok:
        return urirun.fail(stderr or "am start failed", connector=CONNECTOR_ID,
                           action="app_open")
    return urirun.ok(connector=CONNECTOR_ID, action="app_open",
                     uri=uri, package=package, executed=True)


# --- authoring surface: bindings / manifest / CLI --------------------------

def urirun_bindings() -> dict[str, Any]:
    """Serializable v2 bindings (entry point: urirun.bindings)."""
    return conn.bindings()

@conn.handler("adb://host/doctor/query/report", isolated=True, meta={"label": "Connector readiness report"})
def doctor() -> dict[str, Any]:
    """Return a safe, read-only connector readiness report for CI smoke tests."""
    return {
        "ok": True,
        "connector": CONNECTOR_ID,
        "version": _connector_version(),
        "status": "ready",
    }


def _connector_version() -> str:
    try:
        from importlib.metadata import version

        return version("urirun-connector-adb")
    except Exception:
        return "0.1.0"


def connector_manifest() -> dict[str, Any]:
    """Full manifest: prose + routes derived from handlers."""
    return conn.manifest(_urirun_compat.load_manifest(__package__))


def main(argv: list[str] | None = None) -> int:
    """Console-script entry point."""
    return conn.cli(argv, manifest_prose=_urirun_compat.load_manifest(__package__))


if __name__ == "__main__":
    import sys
    raise SystemExit(main())
