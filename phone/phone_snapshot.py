"""Schema for a single user-confirmed device reading, inside memory/1."""

import math

MEDIA = {"name": str, "mime": str, "bytes": int}
SCHEMAS = {
    "contacts": {"name": str, "number": str},
    "calendar": {"title": str, "begin": int, "end": int, "allDay": bool},
    "alarm": {"at": int},
    "files": MEDIA, "photos": MEDIA, "videos": MEDIA,
    "location": {"latitude": float, "longitude": float, "accuracyMeters": int, "time": int,
                 "source": str, "coordinateSystem": str, "precisePermission": bool, "mock": bool},
    "battery": {"percent": int, "charging": bool, "powerSave": bool},
    "network": {"transport": str, "validated": bool, "metered": bool},
    "phone_storage": {"available": int, "total": int},
    "device": {"model": str, "android": str, "zone": str},
    "audio": {"outputs": list},
}


def require(condition):
    if not condition:
        raise ValueError("Invalid device reading")


def validate_reading(snapshot):
    require(type(snapshot) is dict and set(snapshot) == {"v", "kind", "measured", "data"})
    require(type(snapshot["v"]) is int and snapshot["v"] == 1)
    require(type(snapshot["measured"]) is int and 0 < snapshot["measured"] <= 253402300799999)
    kind, data = snapshot["kind"], snapshot["data"]
    require(type(kind) is str and kind in SCHEMAS)
    fields = SCHEMAS[kind]
    require(type(data) is dict and data.keys() == fields.keys())
    for name, expected in fields.items():
        value = data[name]
        if expected is float:
            require(type(value) in (int, float) and -180 <= value <= 180 and math.isfinite(value))
        else:
            require(type(value) is expected)
        if expected is int:
            require(-1 <= value < 2**63)
        if expected is str:
            require(len(value) <= 160 and value.isprintable())
        if expected is list:
            require(len(value) <= 12 and all(type(x) is str and x.isprintable() and len(x)<=40 for x in value))
    if kind == "location":
        require(-90 <= data["latitude"] <= 90 and data["accuracyMeters"] > 0 and data["time"] > 0)
        require(data["coordinateSystem"] == "android" and data["source"] in ("gps", "network"))
    elif kind == "battery":
        require(0 <= data["percent"] <= 100)
    elif kind == "phone_storage":
        require(0 <= data["available"] <= data["total"])
    elif kind == "calendar":
        require(0 < data["begin"] <= data["end"])
    elif kind == "alarm":
        require(data["at"] > 0)
    elif kind == "contacts":
        require(data["number"].strip())
    elif kind in ("photos", "videos"):
        require(data["mime"].startswith("image/" if kind == "photos" else "video/"))
    return snapshot
