PASSAGES = [
    {"id": "21", "name": "East Entry 1", "type": "entry", "host": "192.168.18.34", "operator": True},
    {"id": "22", "name": "East Entry 2", "type": "entry", "host": "192.168.18.35", "operator": False},
    {"id": "23", "name": "East Exit 1", "type": "exit", "host": "192.168.18.32", "operator": True},
    {"id": "24", "name": "East Exit 2", "type": "exit", "host": "192.168.18.33", "operator": False},
    {"id": "729", "name": "West Entry 1", "type": "entry", "host": "192.168.18.36", "operator": True},
    {"id": "730", "name": "West Entry 2", "type": "entry", "host": "192.168.18.37", "operator": False},
    {"id": "731", "name": "West Exit 1", "type": "exit", "host": "192.168.18.38", "operator": True},
    {"id": "3175", "name": "West Exit 2", "type": "exit", "host": "192.168.18.39", "operator": False},
]

CAMERAS = {
    "192.168.18.15": "21",
    "192.168.18.13": "22",
    "192.168.18.18": "23",
    "192.168.18.23": "24",
    "192.168.18.21": "729",
    "192.168.18.20": "730",
    "192.168.18.22": "731",
    "192.168.18.14": "3175",
}


def passage_by_id(passage_id: str) -> dict | None:
    for passage in PASSAGES:
        if passage["id"] == str(passage_id):
            return passage
    return None


def passage_name(passage_id: str | None) -> str | None:
    if not passage_id:
        return None
    passage = passage_by_id(passage_id)
    return passage["name"] if passage else passage_id


def passages_of_type(kind: str) -> list[dict]:
    return [passage for passage in PASSAGES if passage["type"] == kind]
