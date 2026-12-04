#!/usr/bin/env python3
"""Tag Desk: assign RFID labels to locally saved item names."""
import argparse
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent


def timestamp():
    return datetime.now(ZoneInfo("Asia/Jerusalem")).isoformat(timespec="seconds")


class Registry:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
                last_used TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS labels (
                tag TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id),
                created TEXT NOT NULL, last_seen TEXT NOT NULL, reads INTEGER NOT NULL);
        """)
        self.pending = {}
        self.counts = Counter()

    def items(self):
        return list(self.db.execute("SELECT * FROM items ORDER BY last_used DESC,id DESC"))

    def labels(self):
        return list(self.db.execute("""SELECT labels.*,items.name FROM labels
            JOIN items ON items.id=labels.item_id ORDER BY labels.created DESC,tag"""))

    def lookup(self, tag):
        return self.db.execute("""SELECT labels.*,items.name FROM labels
            JOIN items ON items.id=labels.item_id WHERE tag=?""", (tag,)).fetchone()

    def receive(self, tag):
        tag = tag.strip().upper()
        if not re.fullmatch(r"E(?:200|280)[0-9A-F]{20}", tag):
            raise ValueError("Reader output is not a complete supported tag ID.")
        self.counts[tag] += 1
        known = self.lookup(tag)
        if known:
            with self.db:
                self.db.execute("UPDATE labels SET last_seen=?,reads=reads+1 WHERE tag=?",
                                (timestamp(), tag))
        else:
            self.pending[tag] = self.pending.get(tag, 0) + 1
        return tag, known

    def assign(self, tag, name):
        return self.assign_many([tag], name)

    def assign_many(self, tags, name):
        tags = tuple(dict.fromkeys(tags))
        name = " ".join(name.split())
        if not name:
            raise ValueError("Enter an item name.")
        if len(name) > 200:
            raise ValueError("Use an item name of 200 characters or fewer.")
        if not tags or any(tag not in self.pending for tag in tags):
            raise ValueError("Scan at least one unassigned label first.")
        now = timestamp()
        with self.db:
            self.db.execute("""INSERT INTO items(name,name_key,last_used) VALUES(?,?,?)
                ON CONFLICT(name_key) DO UPDATE SET last_used=excluded.last_used""",
                (name, name.casefold(), now))
            item = self.db.execute("SELECT id,name FROM items WHERE name_key=?",
                                   (name.casefold(),)).fetchone()
            self.db.executemany("INSERT INTO labels VALUES(?,?,?,?,?)",
                                [(tag, item["id"], now, now, self.pending[tag]) for tag in tags])
        for tag in tags:
            del self.pending[tag]
        return item["name"]

    def drop_pending(self):
        count = len(self.pending)
        for tag in self.pending:
            self.counts.pop(tag, None)
        self.pending.clear()
        return count


def run_app(db_path, on_ready=None, auto_connect=False):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gio, Gdk

    class Window(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Tag Desk")
            self.set_default_size(1040, 760)
            self.registry = Registry(db_path)
            self.current = None
            self.process = None
            self.reader_watch = None
            self.reader_buffer = b""
            self.session_invalid = 0
            self.queue_rows = {}
            self.catalog = []
            self.connect("close-request", self.on_close)

            header = Gtk.HeaderBar()
            header.set_title_widget(Gtk.Box())
            self.connection = Gtk.Label(label="Reader disconnected", css_classes=["dim-label"])
            header.pack_start(self.connection)
            self.connect_button = Gtk.Button(label="Connect reader")
            self.connect_button.connect("clicked", self.toggle_reader)
            header.pack_end(self.connect_button)
            self.set_titlebar(header)

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            for side in ("top", "bottom", "start", "end"):
                getattr(root, f"set_margin_{side}")(24)
            self.set_child(root)
            self.main_title = Gtk.Label(label="Add items", xalign=0, css_classes=["title-1"])
            root.append(self.main_title)
            main = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
            main.set_vexpand(True)
            main.set_position(340)
            root.append(main)
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            left.set_margin_end(20)
            self.pending_title = Gtk.Label(label="0 unassigned", xalign=0,
                                           css_classes=["dim-label"])
            left.append(self.pending_title)
            self.queue = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            self.queue.add_css_class("boxed-list")
            self.queue.set_placeholder(Gtk.Label(label="New labels will appear here.",
                                                 margin_top=24, margin_bottom=24))
            scroll = Gtk.ScrolledWindow(min_content_height=190, child=self.queue)
            scroll.set_vexpand(True)
            left.append(scroll)
            left.append(Gtk.Separator())
            self.drop_button = Gtk.Button(label="Drop unassigned")
            self.drop_button.set_tooltip_text("Clear this batch, then rescan the labels you want.")
            self.drop_button.connect("clicked", self.drop_unassigned)
            self.drop_button.set_sensitive(False)
            left.append(self.drop_button)
            main.set_start_child(left)

            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            right.set_margin_start(20)
            self.suggestions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.item_cards = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                homogeneous=True, row_spacing=12, column_spacing=12,
                min_children_per_line=1, max_children_per_line=3)
            self.item_buttons = {}
            self.suggestions.append(Gtk.ScrolledWindow(child=self.item_cards,
                hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=150,
                max_content_height=300, propagate_natural_height=True))
            right.append(self.suggestions)
            self.new_item = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.entry = Gtk.Entry(placeholder_text="Item name", max_length=200)
            self.entry.connect("activate", self.save_new_item)
            self.new_item.append(self.entry)
            self.save_button = Gtk.Button(label="Save item", css_classes=["suggested-action"])
            self.save_button.connect("clicked", self.save_new_item)
            self.new_item.append(self.save_button)
            right.append(self.new_item)
            self.notice = Gtk.Label(label="", xalign=0, wrap=True)
            right.append(self.notice)
            main.set_end_child(right)

            activity = Gtk.Expander(label="Log")
            self.activity = Gtk.TextView(editable=False, cursor_visible=False, monospace=True)
            activity.set_child(Gtk.ScrolledWindow(child=self.activity, min_content_height=110))
            root.append(activity)
            self.refresh_catalog()
            self.refresh_editor()

        def log(self, text):
            line = f"[{datetime.now(ZoneInfo('Asia/Jerusalem')).strftime('%H:%M:%S')}] {text}"
            print(line, flush=True)
            buffer = self.activity.get_buffer()
            buffer.insert(buffer.get_end_iter(), line + "\n")
            if buffer.get_line_count() > 250:
                _, end = buffer.get_iter_at_line(50)
                buffer.delete(buffer.get_start_iter(), end)

        def refresh_catalog(self):
            self.catalog = self.registry.items()
            while (child := self.item_cards.get_child_at_index(0)) is not None:
                self.item_cards.remove(child)
            self.item_buttons = {}
            for item in self.catalog:
                card = Gtk.Button()
                card.set_size_request(160, 130)
                card.set_tooltip_text(f"Assign the unassigned batch to {item['name']}")
                content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                    margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
                content.append(Gtk.Label(label=item["name"], xalign=0, wrap=True,
                    max_width_chars=20, hexpand=True, css_classes=["heading"]))
                card.set_child(content)
                card.connect("clicked", lambda _button, name=item["name"]: self.assign(name))
                card.set_sensitive(bool(self.registry.pending))
                self.item_buttons[item["id"]] = card
                self.item_cards.insert(card, -1)
            self.add_card = Gtk.Button()
            self.add_card.set_size_request(160, 130)
            self.add_card.set_tooltip_text("Add item")
            self.add_card.update_property([Gtk.AccessibleProperty.LABEL], ["Add item"])
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                margin_top=10, margin_bottom=10, margin_start=16, margin_end=16)
            plus = Gtk.Label()
            plus.set_markup('<span size="36000" weight="light">+</span>')
            content.append(plus)
            self.add_card.set_child(content)
            self.add_card.connect("clicked", self.show_new_item)
            self.add_card.set_sensitive(bool(self.registry.pending))
            self.item_cards.insert(self.add_card, -1)

        def refresh_queue(self):
            for tag in tuple(self.queue_rows):
                if tag not in self.registry.pending:
                    self.queue.remove(self.queue_rows.pop(tag))
            for tag, count in self.registry.pending.items():
                if tag not in self.queue_rows:
                    row = Gtk.ListBoxRow()
                    row.tag = tag
                    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                  margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
                    box.append(Gtk.Label(label=tag, xalign=0, css_classes=["monospace"]))
                    row.count_label = Gtk.Label(xalign=0, css_classes=["dim-label"])
                    box.append(row.count_label)
                    row.set_child(box)
                    self.queue_rows[tag] = row
                    self.queue.append(row)
                self.queue_rows[tag].count_label.set_text(
                    f"Read {count} {'time' if count == 1 else 'times'}")
            self.pending_title.set_text(f"{len(self.registry.pending)} unassigned")
            self.drop_button.set_sensitive(bool(self.registry.pending))
            if self.current not in self.registry.pending:
                self.current = next(iter(self.registry.pending), None)
                self.entry.set_text("")
                self.notice.set_text("")
                self.refresh_editor()
            else:
                self.refresh_batch_text()

        def refresh_batch_text(self):
            size = len(self.registry.pending)
            self.save_button.set_label(f"Save item for all {size} labels" if size > 1 else "Save item")

        def refresh_editor(self):
            has_tag = bool(self.registry.pending)
            self.refresh_batch_text()
            for card in self.item_buttons.values():
                card.set_sensitive(has_tag)
            self.add_card.set_sensitive(has_tag)
            self.new_item.set_visible(False)
            self.new_item.set_sensitive(has_tag)

        def show_new_item(self, _button):
            self.new_item.set_visible(True)
            self.entry.grab_focus()

        def save_new_item(self, _widget):
            self.assign(self.entry.get_text())

        def assign(self, name):
            tags = tuple(self.registry.pending)
            try:
                name = self.registry.assign_many(tags, name)
            except (ValueError, sqlite3.Error) as error:
                self.notice.set_text(str(error))
                return
            self.current = None
            self.refresh_catalog()
            self.refresh_queue()
            self.refresh_editor()
            noun = "label" if len(tags) == 1 else "labels"
            self.notice.set_text(f"Saved {len(tags)} {noun} as “{name}”.")
            self.log(f"Saved {len(tags)} {noun} → {name}")

        def drop_unassigned(self, _button):
            count = self.registry.drop_pending()
            self.current = None
            self.refresh_queue()
            self.refresh_editor()
            self.notice.set_text(f"Dropped {count} unassigned labels. Rescan the batch you want.")
            self.log(f"Dropped {count} unassigned labels; they can be scanned again.")

        def on_tag(self, tag):
            try:
                tag, known = self.registry.receive(tag)
            except (ValueError, sqlite3.Error) as error:
                self.log(str(error))
                return
            count = self.registry.counts[tag]
            self.log(f"{tag} · read {count}" + (f" · {known['name']}" if known else " · unassigned"))
            self.refresh_queue()
            if known and self.current is None:
                self.notice.set_text(f"Recognized “{known['name']}”.")

        def toggle_reader(self, _button):
            if self.process:
                self.disconnect_reader()
                return
            self.connection.set_text("Waiting for system authentication…")
            self.connect_button.set_label("Cancel connection")
            self.log("Connecting to reader; complete the system authentication prompt if shown.")
            try:
                command = ["pkexec", "--disable-internal-agent", "/usr/bin/python3",
                           str(ROOT / "rfid_bridge.py")]
                if serial := os.environ.get("RFID_READER_SERIAL"):
                    command.extend(["--serial", serial])
                self.process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    bufsize=0)
                os.set_blocking(self.process.stdout.fileno(), False)
                self.reader_buffer = b""
                self.reader_watch = GLib.io_add_watch(self.process.stdout.fileno(),
                    GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.reader_output)
            except OSError as error:
                self.log(f"Could not connect: {error}")
                self.disconnect_reader()

        def reader_output(self, fd, condition):
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                return True
            except OSError:
                data = b""
            if data:
                self.reader_buffer += data
                while b"\n" in self.reader_buffer:
                    line, self.reader_buffer = self.reader_buffer.split(b"\n", 1)
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError):
                        self.log(line.decode(errors="replace"))
                        continue
                    kind = event.get("event")
                    if kind == "ready":
                        self.connection.set_text("Reader connected · scans captured")
                        self.connect_button.set_label("Disconnect reader")
                        self.log(f"Reader connected: {event['device']}")
                    elif kind == "tag":
                        self.on_tag(event["tag"])
                    elif kind in ("invalid", "error"):
                        self.log(event["message"])
                        if kind == "error":
                            self.connection.set_text(event["message"])
                            self.notice.set_text(event["message"])
                        else:
                            self.session_invalid += 1
                return True
            self.reader_watch = None
            self.disconnect_reader(remove_watch=False)
            self.log("Reader disconnected. Its keyboard output is no longer captured.")
            return False

        def disconnect_reader(self, remove_watch=True):
            if remove_watch and self.reader_watch:
                GLib.source_remove(self.reader_watch)
            self.reader_watch = None
            process, self.process = self.process, None
            if process:
                try:
                    process.stdin.close()
                    process.terminate()
                except (OSError, PermissionError):
                    pass
                process.stdout.close()
                process.poll()
            self.connection.set_text("Reader disconnected")
            self.connect_button.set_label("Connect reader")

        def on_close(self, _window):
            self.disconnect_reader()
            self.registry.db.close()
            return False

    flags = Gio.ApplicationFlags.NON_UNIQUE if on_ready else Gio.ApplicationFlags.DEFAULT_FLAGS
    app = Gtk.Application(application_id="local.codex.TagDesk", flags=flags)
    def activate(application):
        window = application.get_active_window()
        if window is None:
            window = Window(application)
        window.present()
        if on_ready:
            GLib.timeout_add(300, lambda: on_ready(window) or False)
        if auto_connect and window.process is None:
            GLib.idle_add(lambda: window.toggle_reader(None) or False)
    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "tag-desk.sqlite3")
    parser.add_argument("--connect", action="store_true", help="Connect the reader when the app opens.")
    args = parser.parse_args()
    raise SystemExit(run_app(args.database, auto_connect=args.connect))
