from pathlib import Path
import tempfile
import unittest

from item_schema import ItemSchema, load_schema


class SchemaTest(unittest.TestCase):
    def test_default_types_and_optional_fit(self):
        schema = load_schema()
        self.assertEqual(list(schema.fields('t-shirt')), ['style', 'fit', 'size'])
        self.assertNotIn('fit', schema.fields('Pendant'))
        self.assertEqual(schema.normalize({'base_type': 'pendant', 'style': 'metal', 'size': 'small'}),
                         {'base_type': 'Pendant', 'style': 'Metal', 'size': 'Small'})

    def test_custom_field_and_restricted_values(self):
        schema = ItemSchema({'allow_custom_types': False, 'types': {'Sticker': {'fields': {
            'color': {'choices': ['Black', 'White'], 'allow_custom': False},
            'quantity': {'choices': [1, 2]},
            'note': {'required': False},
        }}}})
        self.assertEqual(schema.normalize({'base_type': 'Sticker', 'color': 'black', 'quantity': '2'}),
                         {'base_type': 'Sticker', 'color': 'Black', 'quantity': '2'})
        for attributes in ({'base_type': 'Other'}, {'base_type': 'Sticker', 'color': 'Red'},
                           {'base_type': 'Sticker', 'color': 'Black'},
                           {'base_type': 'Sticker', 'color': 'Black', 'quantity': '2', 'typo': 'value'}):
            with self.subTest(attributes=attributes), self.assertRaises(ValueError):
                schema.normalize(attributes)

    def test_custom_types_use_default_fields(self):
        schema = load_schema()
        self.assertEqual(schema.normalize({'base_type': 'Mug', 'style': 'Ceramic', 'size': 'One size'}),
                         {'base_type': 'Mug', 'style': 'Ceramic', 'size': 'One size'})

    def test_bad_configurations_are_rejected(self):
        invalid = [None, {'types': []}, {'types': {'Thing': {'typo': {}}}},
                   {'types': {'Thing': {'fields': {'base_type': {}}}}},
                   {'types': {'Thing': {'fields': {'size': {'required': 'yes'}}}}},
                   {'types': {'Thing': {'fields': {'size': {'allow_custom': False}}}}},
                   {'types': {'Thing': {'fields': {'size': {'choices': [True]}}}}}]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                ItemSchema(data)

    def test_file_errors_and_executable_yaml_tags_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'items.yaml'
            for content in ('types: [', '!!python/object:builtins.object {}'):
                path.write_text(content)
                with self.assertRaisesRegex(ValueError, 'Could not load item schema'):
                    load_schema(path)
            with self.assertRaises(ValueError):
                load_schema(Path(folder) / 'missing.yaml')


if __name__ == '__main__':
    unittest.main()
