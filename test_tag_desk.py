from pathlib import Path
import sqlite3
import tempfile
import unittest

from tag_desk import Registry
from item_schema import ItemSchema

A = "E28000000000000000000001"
B = "E20000000000000000000002"


class RegistryTest(unittest.TestCase):
    def test_schema_fields_persist_without_fixed_sql_columns_and_order_does_not_duplicate(self):
        fields = {'color': {'choices': ['Black']}, 'size': {'choices': ['S']}}
        schema = ItemSchema({'types': {'Sticker': {'fields': fields}}})
        registry = Registry(':memory:', schema)
        registry.receive(A)
        registry.assign_many([A], attributes={'base_type': 'Sticker', 'color': 'Black', 'size': 'S'})
        registry.schema = ItemSchema({'types': {'Sticker': {'fields': dict(reversed(list(fields.items())))}}})
        registry.receive(B)
        registry.assign_many([B], attributes={'base_type': 'Sticker', 'color': 'Black', 'size': 'S'})
        self.assertEqual(len(registry.items()), 1)
        self.assertIn('"color": "Black"', registry.items()[0]['attributes_json'])
        self.assertEqual(len(registry.labels()), 2)
        registry.db.close()

    def test_old_structured_keys_migrate_and_reuse_existing_variant(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.sqlite3'
            registry = Registry(path)
            registry.receive(A)
            attributes = {'base_type': 'T-shirt', 'style': 'Logo', 'fit': 'Mens', 'size': 'L'}
            registry.assign_many([A], attributes=attributes)
            item_id = registry.items()[0]['id']
            registry.db.execute('UPDATE items SET attributes_json=NULL,name_key=?',
                                ('variant:["t-shirt","logo","mens","l"]',))
            registry.db.commit()
            registry.db.close()
            registry = Registry(path)
            registry.receive(B)
            registry.assign_many([B], attributes=attributes)
            self.assertEqual(len(registry.items()), 1)
            self.assertEqual(registry.items()[0]['id'], item_id)
            self.assertEqual(len(registry.labels()), 2)
            registry.db.close()

    def test_structured_clothing_and_pendant_variants(self):
        registry = Registry(":memory:")
        examples = [
            ({"base_type": "T-shirt", "style": "Logo", "fit": "Mens", "size": "L"},
             "T-shirt · Logo · Mens · L"),
            ({"base_type": "Tank top", "style": "Acaphella", "fit": "Womens", "size": "S"},
             "Tank top · Acaphella · Womens · S"),
            ({"base_type": "Pendant", "style": "Plastic", "size": "Small"},
             "Pendant · Plastic · Small"),
        ]
        for index, (attributes, name) in enumerate(examples):
            tag = f"E200{index:020X}"
            registry.receive(tag)
            self.assertEqual(registry.assign_many([tag], attributes=attributes), name)
            item = next(row for row in registry.items() if row["name"] == name)
            self.assertEqual(item["base_type"], attributes["base_type"])
            self.assertEqual(item["style"], attributes["style"])
            self.assertEqual(item["fit"], attributes.get("fit", ""))
            self.assertEqual(item["size"], attributes["size"])
        registry.db.close()

    def test_variants_reuse_normalized_fields_and_existing_cards(self):
        registry = Registry(":memory:")
        registry.receive(A)
        attributes = {"base_type": " T-shirt ", "style": "Logo", "fit": "Mens", "size": "L"}
        registry.assign_many([A], attributes=attributes)
        registry.receive(B)
        registry.assign_many([B], attributes={key: value.lower() for key, value in attributes.items()})
        self.assertEqual(len(registry.items()), 1)
        item = registry.items()[0]
        tag = "E20000000000000000000003"
        registry.receive(tag)
        registry.assign_many([tag], item_id=item["id"])
        self.assertEqual(len(registry.items()), 1)
        self.assertEqual(len(registry.labels()), 3)
        self.assertEqual(registry.lookup(tag)["name"], item["name"])
        registry.db.close()

    def test_incomplete_variant_keeps_pending_labels(self):
        registry = Registry(":memory:")
        registry.receive(A)
        attributes = {"base_type": "T-shirt", "style": "Logo", "fit": "Mens", "size": "L"}
        for missing in attributes:
            with self.assertRaises(ValueError):
                registry.assign_many([A], attributes={**attributes, missing: ""})
            self.assertIn(A, registry.pending)
            self.assertFalse(registry.items())
        registry.db.close()

    def test_legacy_database_migrates_without_renaming_saved_items(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.sqlite3"
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE items(id INTEGER PRIMARY KEY,name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,last_used TEXT NOT NULL);
                CREATE TABLE labels(tag TEXT PRIMARY KEY,item_id INTEGER NOT NULL REFERENCES items(id),
                    created TEXT NOT NULL,last_seen TEXT NOT NULL,reads INTEGER NOT NULL);
                INSERT INTO items VALUES(7,'Original item','original item','2026-12-04');
            """)
            db.execute("INSERT INTO labels VALUES(?,7,'2026-12-04','2026-12-04',3)", (A,))
            db.commit()
            db.close()
            registry = Registry(path)
            self.assertEqual(registry.lookup(A)["name"], "Original item")
            self.assertIsNone(registry.items()[0]["base_type"])
            registry.receive(B)
            registry.assign_many([B], item_id=7)
            self.assertEqual(len(registry.items()), 1)
            self.assertEqual(len(registry.labels()), 2)
            registry.db.close()

    def test_registration_reuse_repeats_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "items.sqlite3"
            registry = Registry(path)
            registry.receive(A)
            registry.receive(A)
            self.assertEqual(registry.pending, {A: 2})
            self.assertEqual(registry.assign(A, "  USB   cable  "), "USB cable")
            registry.receive(B)
            registry.assign(B, "usb CABLE")
            self.assertEqual(len(registry.items()), 1)
            self.assertEqual(len(registry.labels()), 2)
            registry.receive(A)
            self.assertEqual(registry.pending, {})
            self.assertEqual(registry.lookup(A)["reads"], 3)
            registry.db.close()
            registry = Registry(path)
            self.assertEqual(registry.lookup(B)["name"], "USB cable")
            self.assertEqual(len(registry.labels()), 2)
            registry.db.close()

    def test_incomplete_input_and_empty_names_do_not_create_items(self):
        registry = Registry(":memory:")
        for tag in (A[:-1], A + B, "hello"):
            with self.assertRaises(ValueError):
                registry.receive(tag)
        registry.receive(A)
        with self.assertRaises(ValueError):
            registry.assign(A, "  ")
        self.assertEqual(registry.items(), [])
        self.assertIn(A, registry.pending)
        registry.db.close()

    def test_bulk_assignment_is_atomic_and_uses_one_name(self):
        registry = Registry(":memory:")
        registry.receive(A)
        registry.receive(A)
        registry.receive(B)
        with self.assertRaises(ValueError):
            registry.assign_many([A, "not-pending"], "USB cable")
        self.assertEqual(registry.items(), [])
        self.assertEqual(len(registry.pending), 2)
        registry.assign_many([A, B], "USB cable")
        self.assertEqual(len(registry.items()), 1)
        self.assertEqual({row["name"] for row in registry.labels()}, {"USB cable"})
        self.assertEqual(registry.lookup(A)["reads"], 2)
        self.assertFalse(registry.pending)
        registry.db.close()

    def test_drop_only_clears_pending_and_allows_immediate_rescan(self):
        registry = Registry(":memory:")
        registry.receive(A)
        registry.assign(A, "USB cable")
        registry.receive(B)
        registry.receive(B)
        self.assertEqual(registry.drop_pending(), 1)
        self.assertEqual(registry.lookup(A)["name"], "USB cable")
        self.assertEqual(len(registry.items()), 1)
        registry.receive(B)
        self.assertEqual(registry.pending, {B: 1})
        self.assertEqual(registry.counts[B], 1)
        registry.db.close()


if __name__ == "__main__":
    unittest.main()
