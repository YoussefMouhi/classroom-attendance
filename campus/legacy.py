"""Translate the upstream Firebase Students export into plain roster data."""

import json


def read_students(source):
    payload = json.load(source)
    if not isinstance(payload, dict):
        raise ValueError("Expected a Firebase object with a Students collection.")
    collection = payload.get("Students")
    if isinstance(collection, list):
        entries = enumerate(collection)
    elif isinstance(collection, dict):
        entries = collection.items()
    else:
        raise ValueError("Expected a Firebase object with a Students collection.")
    for identifier, record in entries:
        if record is None:
            continue
        if not isinstance(record, dict):
            raise ValueError(f"Invalid student record at key {identifier}.")
        name = record.get("name")
        email = record.get("email") or ""
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or not isinstance(email, str) or len(email) > 254:
            raise ValueError(f"Invalid student name or email at key {identifier}.")
        if not str(identifier).isascii() or not str(identifier).isdecimal() or len(str(identifier)) > 40:
            raise ValueError(f"Invalid student identifier at key {identifier}.")
        classes = record.get("classes", {})
        if not isinstance(classes, dict) or any(not 1 <= len(key) <= 120 for key in classes):
            raise ValueError(f"Invalid class membership at key {identifier}.")
        yield str(identifier), name.strip(), email.strip(), tuple(classes)
