# Merch Register v2

A native Linux desktop app for registering RFID labels against item names. The app is called **Tag Desk**, with a minimal **Add items** screen.

Scan one or more labels, then click an existing item card to assign the whole unassigned batch to that item. Click the large **+** card to create a variant using **Base type**, **Style / material**, **Fit**, and **Size**. Repeated reads update the count without creating extra labels or interrupting your choices.

For example:

- T-shirt → Logo → Mens → L
- Tank top → Acaphella → Womens → S
- Pendant → Plastic → Small (no fit field)

The fields offer common choices and an **Other…** option. Custom choices are remembered after saving. Identical variants reuse the same item; size or fit differences create separate cards. Older free-text items remain available and existing databases are migrated without renaming their items.

If the wrong labels enter the batch, **Drop unassigned** clears it so you can rescan the correct labels. Dropped labels are not blacklisted. Saved assignments remain in the local database.

## Requirements

- Linux; tested on Pop!_OS with Python 3.12 and GTK 4.14.
- Python 3.9 or newer, PyGObject, GTK 4, and `pkexec`.
- The tested WCH USB HID RFID reader (`1a86:e229`).

On Ubuntu or Pop!_OS, install the system packages:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 pkexec
```

No pip packages or web server are required. SQLite comes with Python.

## Run

```bash
python3 tag_desk.py --connect
```

Complete the system authentication prompt and wait for **Reader connected** before scanning. The desktop UI runs as your regular user. A separate helper opens the configured input device, drops elevated privileges, and captures its keyboard events exclusively so scans do not type into other applications.

You can also launch without `--connect` and use the **Connect reader** button. Stop any other scanner console before connecting. Disconnecting or closing the app releases keyboard capture.

To add an application-menu shortcut for this checkout:

```bash
python3 install_desktop.py
```

Then search for **Tag Desk** in your application launcher. Rerun the installer if you move the checkout.

To keep using a database from an earlier installation, pass its path to the installer:

```bash
python3 install_desktop.py --database /absolute/path/to/inventory.sqlite3
```

## Reader selection and limits

The default reader serial is the unit used during development. Set an environment variable to use another unit with the same USB controller:

```bash
RFID_READER_SERIAL=YOUR_READER_SERIAL python3 tag_desk.py --connect
```

The serial can be found in `/dev/input/by-id/` or the device's sysfs `uniq` value. Reader discovery refuses to proceed unless exactly one USB vendor/product/serial match is present.

The decoder accepts complete, Enter-terminated 24-character hexadecimal IDs beginning with `E200` or `E280`, matching the observed reader output. It rejects truncated or joined lines. Format validation is not a checksum: it cannot detect every possible corrupted ID. The app does not change reader power, antenna behavior, scanning rate, or physical beeps.

## Local data

Assignments are committed to `tag-desk.sqlite3` beside `tag_desk.py`. To choose another database:

```bash
python3 tag_desk.py --database /absolute/path/to/inventory.sqlite3
```

Close the app before copying the database as a backup. Deleting the file while the app is closed resets the registry on the next launch. Databases and logs are excluded from Git.

Unassigned labels are a temporary batch held in memory. Save the batch before closing if you want to retain its assignments.

## Tests

Storage and decoder tests run without a desktop session:

```bash
python3 -m unittest discover -p 'test_*.py'
```

The native UI check needs a graphical session. It uses a temporary database and synthetic tag IDs, exercises card selection, bulk assignment, draft preservation, drop/rescan, and duplicate handling, then closes:

```bash
python3 check_ui.py
```

To keep rendered UI screenshots, add `--screenshots /path/to/screenshots`.

## Files

- `tag_desk.py`: GTK interface, item registry, and SQLite storage.
- `rfid_bridge.py`: reader process that emits scan events to the desktop app.
- `rfid_reader.py`: device discovery, privilege dropping, and input decoding.
- `install_desktop.py`: optional application-menu launcher installer.
