"""Stable identities for layout receipts, including older unnormalized keys."""
import json


def layout_name(kind, name):
    if kind != "text":
        return name
    normalized = "-".join(name.lower().split())
    if not 1 <= len(normalized) <= 100:
        raise ValueError("Invalid normalized text channel name.")
    return normalized


def resource_key(kind, name, parent=None):
    return json.dumps([kind, parent, layout_name(kind, name)])


def normalize_keys(records):
    if not isinstance(records, dict):
        raise ValueError("Invalid saved layout mapping.")
    result = {}
    for key, value in records.items():
        try:
            parts = json.loads(key)
        except (ValueError, TypeError):
            parts = None
        if (isinstance(parts, list) and len(parts) == 3 and parts[0] == "text"
                and isinstance(parts[2], str)):
            key = resource_key("text", parts[2], parts[1])
        if key in result:
            raise ValueError("Conflicting saved layout keys. Review the existing mapping.")
        result[key] = value
    return result
