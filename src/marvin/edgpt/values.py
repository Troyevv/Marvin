import json


def dump(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def select(data, keys):
    return {key: data[key] for key in keys.split() if key in data}


def identifier(value):
    if type(value) in (int, str):
        return str(value).encode("utf-8", "replace").decode()
    return None


def records(data, key):
    value = data.get(key)
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []
