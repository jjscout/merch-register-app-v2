"""Exercise the native GTK workflow using temporary data and synthetic tag IDs."""
import argparse
from pathlib import Path
import tempfile

import yaml

import tag_desk
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, GLib

A, B, C, D, E, F, G = [f'E200{i:020X}' for i in range(1, 8)]
errors = []


def screenshot(window, name):
    paintable = Gtk.WidgetPaintable.new(window)
    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, window.get_width(), window.get_height())
    node = snapshot.to_node()
    texture = window.get_native().get_renderer().render_texture(node, None)
    assert texture.save_to_png(str(output_folder / name))


def fill(window, base, style, fit, size):
    window.base_choice.set_value(base)
    window.variant_choices['style'].set_value(style)
    if fit:
        window.variant_choices['fit'].set_value(fit)
    window.variant_choices['size'].set_value(size)


def stage(window, callback):
    def perform():
        try:
            callback(window)
        except Exception as error:
            errors.append(error)
            window.close()
        return False
    GLib.timeout_add(350, perform)


def ready(window):
    try:
        assert window.main_title.get_text() == 'Add items'
        assert window.current is None
        assert not window.new_item.get_visible()
        window.on_tag(A)
        window.add_card.emit('clicked')
        fill(window, 'T-shirt', 'Logo', 'Mens', 'L')
        window.on_tag(A)
        window.on_tag(B)
        assert window.base_choice.value() == 'T-shirt'
        assert window.variant_choices['style'].value() == 'Logo'
        assert window.variant_choices['fit'].value() == 'Mens'
        assert window.variant_choices['size'].value() == 'L'
        assert len(window.registry.pending) == 2
        stage(window, clothing)
    except Exception as error:
        errors.append(error)
        window.close()


def clothing(window):
    screenshot(window, 'tag-desk-clothing.png')
    window.save_new_item(None)
    assert len(window.registry.labels()) == 2
    assert window.catalog[0]['name'] == 'T-shirt · Logo · Mens · L'
    window.on_tag(C)
    window.on_tag(D)
    assert len(window.item_buttons) == 1
    assert not window.new_item.get_visible()
    stage(window, cards)


def cards(window):
    screenshot(window, 'tag-desk-suggestion.png')
    window.item_buttons[window.catalog[0]['id']].emit('clicked')
    assert len(window.registry.labels()) == 4
    assert len(window.registry.items()) == 1
    window.on_tag(A)
    assert window.current is None
    window.on_tag(E)
    window.add_card.emit('clicked')
    fill(window, 'Pendant', 'Plastic', '', 'Small')
    assert window.variant_choices['style'].title.get_text() == 'Material'
    assert 'fit' not in window.variant_choices
    stage(window, pendant)


def pendant(window):
    screenshot(window, 'tag-desk-pendant.png')
    window.save_new_item(None)
    assert len(window.registry.items()) == 2
    assert len(window.registry.labels()) == 5
    assert window.catalog[0]['name'] == 'Pendant · Plastic · Small'
    window.on_tag(F)
    window.add_card.emit('clicked')
    fill(window, 'Mug', 'Ceramic', '', 'One size')
    window.drop_unassigned(None)
    assert not window.registry.pending
    assert window.base_choice.value() == ''
    assert window.queue.get_row_at_index(0) is None
    assert len(window.registry.labels()) == 5
    window.on_tag(F)
    assert window.registry.pending == {F: 1}
    window.add_card.emit('clicked')
    fill(window, 'Mug', 'Ceramic', '', 'One size')
    window.save_new_item(None)
    assert len(window.registry.items()) == 3
    assert len(window.registry.labels()) == 6
    assert 'Mug' in window.base_choice.values
    window.base_choice.set_value('Mug')
    assert 'Ceramic' in window.variant_choices['style'].values
    assert 'One size' in window.variant_choices['size'].values
    window.on_tag(G)
    window.add_card.emit('clicked')
    fill(window, 'T-shirt', 'Logo', 'Mens', 'L')
    original = window.schema_path.read_text()
    window.schema_path.write_text('types: [')
    assert not window.reload_schema()
    assert window.registry.pending == {G: 1}
    assert window.variant_choices['style'].value() == 'Logo'
    updated = yaml.safe_load(original)
    updated['types']['T-shirt']['fields'] = {
        **updated['types']['T-shirt']['fields'],
        'color': {'label': 'Color', 'choices': ['Black', 'White'], 'allow_custom': False}}
    window.schema_path.write_text(yaml.safe_dump(updated, sort_keys=False))
    assert window.reload_schema()
    assert window.base_choice.value() == 'T-shirt'
    assert window.variant_choices['size'].value() == 'L'
    assert 'color' in window.variant_choices
    assert not window.variant_choices['color'].allow_custom
    window.save_new_item(None)
    assert G in window.registry.pending  # The new required field must be completed.
    window.variant_choices['color'].set_value('Black')
    stage(window, finish_schema)


def finish_schema(window):
    screenshot(window, 'tag-desk-yaml-field.png')
    window.save_new_item(None)
    assert len(window.registry.labels()) == 7
    assert window.catalog[0]['name'] == 'T-shirt · Logo · Mens · L · Black'
    for _ in range(255):
        window.log('Log buffer limit check')
    assert window.activity.get_buffer().get_line_count() <= 250
    window.close()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--screenshots', type=Path)
args = parser.parse_args()
with tempfile.TemporaryDirectory() as folder:
    output_folder = args.screenshots or Path(folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    schema_path = Path(folder) / 'items.yaml'
    schema_path.write_text(tag_desk.DEFAULT_SCHEMA.read_text())
    tag_desk.run_app(Path(folder) / 'test.sqlite3', on_ready=ready, schema_path=schema_path)
if errors:
    raise errors[0]
print('UI checks passed: schema-driven fields, live reload, rejected invalid reload, draft preservation, strict choices and batch assignment.')
