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

from item_schema import DEFAULT_SCHEMA, clean, load_schema

ROOT = Path(__file__).resolve().parent


def timestamp():
    return datetime.now(ZoneInfo("Asia/Jerusalem")).isoformat(timespec="seconds")


def variant_key(values):
    return "variant:" + json.dumps({key: clean(value).casefold() for key, value in values.items()
                                   if clean(value)}, sort_keys=True, ensure_ascii=False,
                                  separators=(",", ":"))


def item_values(item):
    if item["attributes_json"]:
        return json.loads(item["attributes_json"])
    return {field: item[field] for field in ("base_type", "style", "fit", "size") if item[field]}


class Registry:
    def __init__(self, path, schema=None):
        self.schema = schema if schema is not None else load_schema()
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
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(items)")}
        with self.db:
            for column in ("base_type", "style", "fit", "size", "attributes_json"):
                if column not in columns:
                    self.db.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")
            for item in self.db.execute("SELECT * FROM items WHERE base_type IS NOT NULL AND attributes_json IS NULL"):
                values = item_values(item)
                self.db.execute("UPDATE items SET attributes_json=?,name_key=? WHERE id=?",
                                (json.dumps(values, ensure_ascii=False), variant_key(values), item["id"]))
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

    def assign_many(self, tags, name=None, *, attributes=None, item_id=None):
        tags = tuple(dict.fromkeys(tags))
        if not tags or any(tag not in self.pending for tag in tags):
            raise ValueError("Scan at least one unassigned label first.")
        values = {}
        if attributes is not None:
            values = self.schema.normalize(attributes)
            name = " · ".join(value for value in values.values() if value)
            key = variant_key(values)
        else:
            name = " ".join((name or "").split())
            key = name.casefold()
        if item_id is None and not name:
            raise ValueError("Enter an item name.")
        if len(name) > 200:
            raise ValueError("Use an item name of 200 characters or fewer.")
        now = timestamp()
        with self.db:
            if item_id is not None:
                item = self.db.execute("SELECT id,name FROM items WHERE id=?", (item_id,)).fetchone()
                if item is None:
                    raise ValueError("Choose an existing item.")
                self.db.execute("UPDATE items SET last_used=? WHERE id=?", (now, item_id))
            else:
                self.db.execute("""INSERT INTO items(name,name_key,last_used,base_type,style,fit,size,attributes_json)
                    VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(name_key) DO UPDATE SET last_used=excluded.last_used""",
                    (name, key, now,
                     *(values.get(field, "") if attributes is not None else None
                       for field in ("base_type", "style", "fit", "size")),
                     json.dumps(values, ensure_ascii=False) if attributes is not None else None))
                item = self.db.execute("SELECT id,name FROM items WHERE name_key=?", (key,)).fetchone()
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


def run_app(db_path, on_ready=None, auto_connect=False, schema_path=DEFAULT_SCHEMA):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gio, Gdk

    class Choice(Gtk.Box):
        def __init__(self, title):
            super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
            self.title = Gtk.Label(label=title, xalign=0)
            self.append(self.title)
            self.dropdown = Gtk.DropDown.new_from_strings(["Choose…", "Other…"])
            self.dropdown.update_property([Gtk.AccessibleProperty.LABEL], [title])
            self.append(self.dropdown)
            self.custom = Gtk.Entry(placeholder_text=f"New {title.lower()}", max_length=80)
            self.custom.set_visible(False)
            self.append(self.custom)
            self.values = []
            self.allow_custom = True
            self.updating = False
            self.on_change = None
            self.dropdown.connect("notify::selected", self.changed)
            self.custom.connect("changed", self.changed)

        def value(self):
            if not self.values and self.allow_custom:
                return self.custom.get_text().strip()
            index = self.dropdown.get_selected()
            if 1 <= index <= len(self.values):
                return self.values[index - 1]
            return self.custom.get_text().strip() if self.allow_custom and index == len(self.values) + 1 else ""

        def changed(self, *_args):
            if self.updating:
                return
            self.dropdown.set_visible(bool(self.values) or not self.allow_custom)
            self.custom.set_visible(self.allow_custom and
                                    (not self.values or self.dropdown.get_selected() == len(self.values) + 1))
            if self.on_change:
                self.on_change()

        def set_options(self, values, preserve=False, allow_custom=True):
            previous = self.value() if preserve else ""
            self.updating = True
            self.values = list(dict.fromkeys(value for value in values if value))
            self.allow_custom = allow_custom
            self.dropdown.set_model(Gtk.StringList.new(["Choose…", *self.values] +
                                                       (["Other…"] if allow_custom else [])))
            self.custom.set_text("")
            self.dropdown.set_selected(0)
            self.updating = False
            self.set_value(previous)

        def set_value(self, value):
            self.updating = True
            self.custom.set_text("")
            if not value:
                self.dropdown.set_selected(0)
            elif value in self.values:
                self.dropdown.set_selected(self.values.index(value) + 1)
            elif self.allow_custom:
                self.custom.set_text(value)
                self.dropdown.set_selected(len(self.values) + 1 if self.values else 0)
            else:
                self.dropdown.set_selected(0)
            self.updating = False
            self.changed()

    class Window(Gtk.ApplicationWindow):
        def __init__(self, app, schema):
            super().__init__(application=app, title="Tag Desk")
            self.set_default_size(1040, 760)
            self.registry = Registry(db_path, schema)
            self.schema_path = Path(schema_path).resolve()
            self.variant_choices = {}
            self.active_base = ""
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
            schema_menu = Gtk.MenuButton(label="Schema")
            self.schema_popover = Gtk.Popover()
            schema_actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                    margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
            for text, action in (("Edit YAML", self.edit_schema), ("Reload YAML", self.reload_schema)):
                button = Gtk.Button(label=text)
                button.connect("clicked", action)
                schema_actions.append(button)
            self.schema_popover.set_child(schema_actions)
            schema_menu.set_popover(self.schema_popover)
            header.pack_end(schema_menu)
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
            self.item_cards = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                homogeneous=True, row_spacing=12, column_spacing=12,
                min_children_per_line=1, max_children_per_line=3)
            self.item_buttons = {}
            right.append(Gtk.ScrolledWindow(child=self.item_cards,
                hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=150,
                max_content_height=300, propagate_natural_height=True))
            self.new_item = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.fields = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
            self.base_choice = Choice("Base type")
            self.fields.attach(self.base_choice, 0, 0, 2, 1)
            self.base_choice.on_change = self.base_changed
            self.new_item.append(self.fields)
            self.save_button = Gtk.Button(label="Save item", css_classes=["suggested-action"])
            self.save_button.connect("clicked", self.save_new_item)
            self.new_item.append(self.save_button)
            right.append(self.new_item)
            self.notice = Gtk.Label(label="", xalign=0, wrap=True)
            right.append(self.notice)
            main.set_end_child(Gtk.ScrolledWindow(child=right,
                hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=240))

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
                card.connect("clicked", lambda _button, item_id=item["id"]: self.assign(item_id=item_id))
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
            self.refresh_base_options()

        def refresh_base_options(self):
            schema = self.registry.schema
            choices = list(schema.types)
            if schema.allow_custom_types:
                choices = self.options("base_type", choices)
            self.base_choice.set_options(choices, preserve=True,
                                         allow_custom=schema.allow_custom_types)

        def options(self, field, defaults, base=None):
            values = list(defaults)
            for item in self.catalog:
                attributes = item_values(item)
                if base is None or attributes.get("base_type", "").casefold() == base.casefold():
                    if attributes.get(field) and attributes[field] not in values:
                        values.append(attributes[field])
            return values

        def base_changed(self):
            self.notice.set_text("")
            base = self.base_choice.value()
            previous = {field: choice.value() for field, choice in self.variant_choices.items()}
            if base.casefold() != self.active_base.casefold():
                previous = {}
            self.active_base = base
            for choice in self.variant_choices.values():
                self.fields.remove(choice)
            self.variant_choices = {}
            specs = self.registry.schema.fields(base)
            for index, (field, spec) in enumerate(specs.items()):
                title = spec["label"] + (" (optional)" if not spec["required"] else "")
                choice = Choice(title)
                choices = self.options(field, spec["choices"], base) if spec["allow_custom"] else spec["choices"]
                choice.set_options(choices, allow_custom=spec["allow_custom"])
                choice.set_value(previous.get(field, ""))
                choice.on_change = lambda: self.notice.set_text("")
                self.variant_choices[field] = choice
                span = 2 if index == len(specs) - 1 and len(specs) % 2 else 1
                self.fields.attach(choice, index % 2, 1 + index // 2, span, 1)

        def edit_schema(self, _button):
            self.schema_popover.popdown()
            try:
                Gio.AppInfo.launch_default_for_uri(self.schema_path.as_uri(), None)
            except GLib.Error as error:
                self.notice.set_text(str(error))

        def reload_schema(self, _button=None):
            self.schema_popover.popdown()
            try:
                schema = load_schema(self.schema_path)
            except ValueError as error:
                self.notice.set_text(str(error))
                self.log(str(error))
                return False
            self.registry.schema = schema
            self.refresh_base_options()
            self.notice.set_text("Item schema reloaded.")
            self.log(f"Reloaded schema: {self.schema_path}")
            return True

        def reset_form(self):
            self.base_choice.set_value("")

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
                self.reset_form()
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
            self.base_choice.dropdown.grab_focus()

        def save_new_item(self, _widget):
            self.assign(attributes={"base_type": self.base_choice.value(),
                **{field: choice.value() for field, choice in self.variant_choices.items()}})

        def assign(self, name=None, *, item_id=None, attributes=None):
            tags = tuple(self.registry.pending)
            try:
                name = self.registry.assign_many(tags, name, item_id=item_id, attributes=attributes)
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
            try:
                schema = load_schema(schema_path)
            except ValueError as error:
                dialog = Gtk.MessageDialog(application=application, modal=True,
                    message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE,
                    text="Could not load item schema", secondary_text=str(error))
                dialog.add_button("Edit YAML", Gtk.ResponseType.APPLY)
                dialog.add_button("Retry", Gtk.ResponseType.ACCEPT)
                def respond(widget, response):
                    if response == Gtk.ResponseType.APPLY:
                        try:
                            Gio.AppInfo.launch_default_for_uri(Path(schema_path).resolve().as_uri(), None)
                        except GLib.Error as open_error:
                            widget.set_property("secondary-text", str(open_error))
                        return
                    widget.destroy()
                    if response == Gtk.ResponseType.ACCEPT:
                        activate(application)
                    else:
                        application.quit()
                dialog.connect("response", respond)
                dialog.present()
                return
            window = Window(application, schema)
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
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA,
                        help="YAML file defining item types and fields (default: items.yaml).")
    args = parser.parse_args()
    raise SystemExit(run_app(args.database, auto_connect=args.connect, schema_path=args.schema))
