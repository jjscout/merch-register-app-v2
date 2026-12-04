"""Load and validate the editable item form schema. No executable YAML tags."""
from pathlib import Path
import re

import yaml

DEFAULT_SCHEMA = Path(__file__).resolve().with_name("items.yaml")


def clean(value):
    return " ".join(str(value).split()) if value is not None else ""


class ItemSchema:
    def __init__(self, data):
        if not isinstance(data, dict) or set(data) - {"types", "default_fields", "allow_custom_types"}:
            raise ValueError("Schema must contain types, with optional default_fields and allow_custom_types.")
        self.allow_custom_types = data.get("allow_custom_types", True)
        if not isinstance(self.allow_custom_types, bool):
            raise ValueError("allow_custom_types must be true or false.")
        types = data.get("types")
        if not isinstance(types, dict) or not types:
            raise ValueError("types must be a nonempty mapping of item type names.")
        self.types = {}
        for name, spec in types.items():
            if not isinstance(name, str) or not clean(name):
                raise ValueError("Item type names must be nonempty text.")
            name = clean(name)
            if any(name.casefold() == saved.casefold() for saved in self.types):
                raise ValueError(f"Duplicate item type: {name}")
            if not isinstance(spec, dict) or set(spec) - {"fields"}:
                raise ValueError(f"{name} must contain a fields mapping.")
            self.types[name] = self.parse_fields(spec.get("fields", {}), name)
        self.default_fields = self.parse_fields(data.get("default_fields", {}), "default_fields")

    @staticmethod
    def parse_fields(fields, context):
        if not isinstance(fields, dict):
            raise ValueError(f"{context}.fields must be a mapping.")
        result = {}
        for key, raw in fields.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", key) or key == "base_type":
                raise ValueError(f"Invalid field ID {key!r} in {context}; use lowercase letters and underscores.")
            if not isinstance(raw, dict) or set(raw) - {"label", "choices", "required", "allow_custom"}:
                raise ValueError(f"Invalid settings for {context}.{key}.")
            label = raw.get("label", key.replace("_", " ").capitalize())
            if not isinstance(label, str) or not clean(label):
                raise ValueError(f"{context}.{key}.label must be nonempty text.")
            required, custom = raw.get("required", True), raw.get("allow_custom", True)
            if not isinstance(required, bool) or not isinstance(custom, bool):
                raise ValueError(f"{context}.{key}: required and allow_custom must be true or false.")
            choices = raw.get("choices", [])
            if not isinstance(choices, list) or any(
                    not isinstance(value, (str, int, float)) or isinstance(value, bool) or not clean(value)
                    for value in choices):
                raise ValueError(f"{context}.{key}.choices must be a list of text or numbers; quote YAML yes/no values.")
            choices = list(dict.fromkeys(clean(value) for value in choices))
            if not choices and not custom:
                raise ValueError(f"{context}.{key} needs choices when allow_custom is false.")
            result[key] = {"label": clean(label), "choices": choices,
                           "required": required, "allow_custom": custom}
        return result

    def type_name(self, name):
        name = clean(name)
        return next((saved for saved in self.types if saved.casefold() == name.casefold()), name)

    def fields(self, base):
        if not clean(base):
            return {}
        return self.types.get(self.type_name(base), self.default_fields)

    def normalize(self, attributes):
        base = self.type_name(attributes.get("base_type"))
        if not base:
            raise ValueError("Choose a base type.")
        if base not in self.types and not self.allow_custom_types:
            raise ValueError(f"Item type {base!r} is not allowed by the schema.")
        fields = self.fields(base)
        unknown = {key for key, value in attributes.items()
                   if key != "base_type" and key not in fields and clean(value)}
        if unknown:
            raise ValueError(f"Fields not defined for {base}: {', '.join(sorted(unknown))}.")
        result = {"base_type": base}
        for key, spec in fields.items():
            value = clean(attributes.get(key))
            if not value:
                if spec["required"]:
                    raise ValueError(f"Choose {spec['label'].lower()}.")
                continue
            canonical = next((choice for choice in spec["choices"]
                              if choice.casefold() == value.casefold()), None)
            if canonical is None and not spec["allow_custom"]:
                raise ValueError(f"Choose an allowed value for {spec['label'].lower()}.")
            result[key] = canonical or value
        return result


def load_schema(path=DEFAULT_SCHEMA):
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return ItemSchema(data)
    except (OSError, yaml.YAMLError, ValueError) as error:
        raise ValueError(f"Could not load item schema {path}: {error}") from error
