# urirun-connector-adb

**Android Debug Bridge** — connector ekosystemu [ifURI / urirun](https://github.com/if-uri/urirun).
Schemat URI: `adb://`

Control an Android device over `adb://` URI routes — list devices, capture the
screen, read screen info, drive touch/keys/text input, and read/write files on
the device. Every adb capability becomes a first-class URI instead of an ad-hoc
`adb shell` invocation.

## Opis

`adb://` wraps the Android Debug Bridge so device control routes through the same
URI mesh as every other connector. Both a default `host` target and an explicit
`device` target are exposed; the device is selected with the standard
`adb -s <serial>` semantics.

Routes (selected):

| URI | Co robi |
| --- | --- |
| `adb://host/devices/query/list` | list connected ADB devices |
| `adb://host/screen/query/capture` | capture the screen to a PNG file |
| `adb://host/screen/query/info` | screen resolution / density |
| `adb://host/input/command/tap` | tap at X,Y |
| `adb://host/input/command/swipe` | swipe gesture |
| `adb://host/input/command/key` | key event |
| `adb://host/input/command/text` | type text |
| `adb://host/app/query/list` / `app/command/open` | list / launch apps |
| `adb://host/fs/query/list` · `fs/query/read` · `fs/command/write` | device filesystem |
| `adb://host/sys/query/info` | device/system info |

The `device/...` target mirrors the screen/input/fs routes for an explicitly
addressed device.

## Wymagania

- **python:** urirun
- **system:** `adb` (Android platform-tools) on `PATH`, a device with USB
  debugging enabled (or a network adb target)

Set `URIRUN_ADB_DISABLE=1` to make the connector a no-op (used by tests so no real
device is needed).

## Instalacja (dev)

```bash
pip install -e .
PYTHONPATH=. pytest -q
```

## Powiązane

- [urirun](https://github.com/if-uri/urirun) — rdzeń ekosystemu
- [urirun-connector-webnode](https://github.com/if-uri/urirun-connector-webnode) — browser/page over CDP
