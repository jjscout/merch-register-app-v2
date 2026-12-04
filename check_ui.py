import sys
from pathlib import Path
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tag_desk
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, GLib

A = 'E20000000000000000000001'
B = 'E20000000000000000000002'
C = 'E20000000000000000000003'
D = 'E20000000000000000000004'
E = 'E20000000000000000000005'
F = 'E20000000000000000000006'
errors = []


def screenshot(window, name):
    paintable = Gtk.WidgetPaintable.new(window)
    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, window.get_width(), window.get_height())
    node = snapshot.to_node()
    texture = window.get_native().get_renderer().render_texture(node, None)
    assert texture.save_to_png(str(Path(output_folder) / name))


def ready(window):
    try:
        assert window.current is None
        assert window.main_title.get_text() == 'Add items'
        assert not window.new_item.get_visible()
        assert window.suggestions.get_visible()
        assert window.item_cards.get_child_at_index(0).get_child() == window.add_card
        screenshot(window, 'tag-desk-empty.png')
        window.on_tag(A)
        window.add_card.emit('clicked')
        assert window.new_item.get_visible()
        window.entry.set_text('USB cable')
        window.on_tag(A)
        window.on_tag(B)
        assert window.current == A
        assert window.entry.get_text() == 'USB cable'
        assert len(window.registry.pending) == 2
        assert window.save_button.get_label() == 'Save item for all 2 labels'
        window.save_new_item(None)
        assert window.current is None
        assert len(window.registry.labels()) == 2
        window.on_tag(C)
        window.on_tag(D)
        assert window.current == C
        assert window.suggestions.get_visible()
        assert not window.new_item.get_visible()
        assert len(window.item_buttons) == 1
        assert window.catalog[0]['name'] == 'USB cable'
        assert window.item_cards.get_child_at_index(1).get_child() == window.add_card
        GLib.timeout_add(400, lambda: finish(window) or False)
    except Exception as error:
        errors.append(error)
        window.close()


def finish(window):
    try:
        screenshot(window, 'tag-desk-suggestion.png')
        window.item_buttons[window.catalog[0]['id']].emit('clicked')
        assert len(window.registry.labels()) == 4
        assert len(window.registry.items()) == 1
        assert window.current is None
        window.on_tag(A)
        assert window.current is None
        window.on_tag(E)
        window.on_tag(F)
        window.add_card.emit('clicked')
        window.entry.set_text('Wrong batch')
        window.drop_unassigned(None)
        assert not window.registry.pending
        assert window.current is None
        assert window.entry.get_text() == ''
        assert len(window.registry.labels()) == 4
        assert len(window.registry.items()) == 1
        assert window.queue.get_row_at_index(0) is None
        window.on_tag(E)
        assert window.registry.pending == {E: 1}
        window.add_card.emit('clicked')
        window.entry.set_text('HDMI adapter')
        window.save_new_item(None)
        assert len(window.registry.items()) == 2
        assert len(window.registry.labels()) == 5
        for _ in range(255):
            window.log('Log buffer limit check')
        assert window.activity.get_buffer().get_line_count() <= 250
    except Exception as error:
        errors.append(error)
    finally:
        window.close()


with tempfile.TemporaryDirectory() as folder:
    output_folder = folder
    tag_desk.run_app(Path(folder) / 'test.sqlite3', on_ready=ready)
if errors:
    raise errors[0]
print('UI checks passed: item cards, plus card, bulk card assignment, draft preservation, drop/rescan and saved-label preservation.')
