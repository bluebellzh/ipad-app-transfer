# ipad-app-transfer

[中文说明](README.zh-CN.md)

Move the data of individual apps (saves, settings, documents) from one iPad or iPhone to another, on a Mac. It does not replace the whole device the way a normal backup restore does.

It reads app data from a connected device, or from an `.imazingapp` package, and writes it to the target through Apple's backup and restore service. Then it reads the data back and compares every file.

> **This is not an Apple-supported use of restore.** It may stop working after a system update. Back up the target device before you use it.

## What it can and cannot do

- The app itself is not copied. Install it on the target from the App Store first.
- Many apps need you to sign in again, because passwords in the keychain are not copied.
- Files that an app excludes from backups, such as caches, are not copied.
- App extension data is not copied.
- Devices with encrypted local backups are not supported. Turn that setting off in Finder first.
- Every restore restarts the device and may show Setup Assistant.

## Install

You need a Mac, [uv](https://docs.astral.sh/uv/), and a USB cable.

```sh
uv tool install git+https://github.com/bluebellzh/ipad-app-transfer
```

## Use

Connect the device by USB, unlock it, and tap **Trust**.

### Between two connected devices

```sh
ipad-app-transfer list
ipad-app-transfer transfer --app "Game Name" --from OLD_UDID --to NEW_UDID
```

Repeat `--app` for more apps. They are written together, so the device restarts only once.

### In steps

```sh
ipad-app-transfer export --app com.example.game -o game-export   # old device
ipad-app-transfer check game-export                              # new device
ipad-app-transfer restore game-export
ipad-app-transfer verify game-export
```

`inspect`, `check`, `restore` and `verify` also accept `.imazingapp` files, and several sources at once:

```sh
ipad-app-transfer restore First.imazingapp Second.imazingapp
```

`restore --dry-run` does everything except write to the device.

### Around a restore

1. Install the apps on the target, and leave them closed.
2. Turn off **Settings > your name > Find My**. The device refuses a restore while it is on.
3. Run `restore`, and enter the passcode on the device when asked.
4. After the restart, go through Setup Assistant to the Home Screen. Do not restore from iCloud or erase the device.
5. Run `verify` before you open the apps.
6. **Turn Find My back on.** Without it the device has no Activation Lock.

Setup Assistant can turn Find My on by itself, so check it again before another restore.

## Going back

Before each restore, the target's current data for those apps is saved in `~/Library/Application Support/ipad-app-transfer/safety`. To put it back:

```sh
ipad-app-transfer restore ~/Library/Application\ Support/ipad-app-transfer/safety/DATE-TIME
```

This brings back the old files, but does not delete files that the first restore added.

## Privacy

Everything stays on your Mac. Exports and safety copies are **not encrypted** and may contain logins and device identifiers. Do not share them, and delete them when you no longer need them.

## What has been tested

| | Status |
|---|---|
| `.imazingapp` to an iPad mini on iPadOS 27.3.1, four apps, with the scripts this tool grew from | Worked, every file verified |
| Building and comparing, on the real data from that restore | Same restore index as the scripts, same comparison result |
| All steps against made-up backups | Automated tests |
| `list` and `check` on a real device | Work |
| `export`, `restore`, `verify` and `transfer` in this packaged form | **Not yet run on real devices** |
| Copying straight from one device to another, writing to an iPhone, other system versions | **Not yet tried** |

Try an unimportant app first.

## Problems

| Code | Meaning |
|---|---|
| 208 | The device is locked. Unlock it, or add `--wait 120`. |
| 211 | Find My is on. |
| 212 | Setup Assistant is not finished. |

## Development

```sh
uv sync
uv run pytest
uv run ruff check .
```

How it works:

1. `device.py` streams a backup of the device and keeps only the chosen apps.
2. `appdata.py` reads that export, or a package, into one common form.
3. `builder.py` makes a partial backup from it, using the target's own backup as the template.
4. `compare.py` compares the data read back. The system rewrites SQLite databases when it backs up, so those are compared by content.

## License

GPL-3.0-or-later. Built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3), which uses the same license. Not affiliated with Apple or iMazing.
