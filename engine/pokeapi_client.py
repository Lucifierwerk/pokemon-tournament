"""Данные о покемонах: локальный JSON-кэш в памяти + PokéAPI как запасной источник.

Весь кэш (покемоны, приёмы, типы) читается с диска один раз при импорте,
поэтому во время игры обращений к диску и сети практически нет.
"""
import json
import logging
import os
import random
import threading

import requests

from engine.names_ru import MOVE_NAMES_RU, POKEMON_NAMES_RU

log = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cache")
POKEMON_CACHE = os.path.join(CACHE_DIR, "pokemon")
MOVES_CACHE = os.path.join(CACHE_DIR, "moves")
TYPES_CACHE = os.path.join(CACHE_DIR, "types")

BASE_URL = "https://pokeapi.co/api/v2"
SPRITE_URL = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/{}.png"
HTTP_TIMEOUT = 8

DEFAULT_MOVE = {"name": "tackle", "type": "normal", "power": 40, "accuracy": 100}

_POKEMON: dict[int, dict] = {}
_MOVES: dict[str, dict] = {}
_TYPES: dict[str, dict] = {}
_lock = threading.Lock()
_http = requests.Session()


def get_ru_name(name):
    return POKEMON_NAMES_RU.get(name.lower(), name.replace("-", " ").title())


def get_move_name_ru(name):
    return MOVE_NAMES_RU.get(name.lower(), name.replace("-", " ").title())


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    # Кэш на диске — best effort (на хостинге ФС может быть только для чтения/эфемерной)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log.warning("Не удалось записать кэш %s: %s", path, e)


def _normalize_pokemon(p):
    """Приводит запись к актуальному виду (имена берутся из словаря, а не из старого кэша)."""
    p["name_ru"] = get_ru_name(p["name"])
    p["sprite"] = p.get("sprite") or SPRITE_URL.format(p["id"])
    p["moves"] = [dict(m, name_ru=get_move_name_ru(m["name"])) for m in (p.get("moves") or [DEFAULT_MOVE])]
    return p


def _load_dir(path):
    if not os.path.isdir(path):
        return {}
    out = {}
    for fn in os.listdir(path):
        if fn.endswith(".json"):
            data = _read_json(os.path.join(path, fn))
            if data:
                out[fn[:-5]] = data
    return out


def _load_all():
    for key, p in _load_dir(POKEMON_CACHE).items():
        if key.isdigit():
            _POKEMON[int(key)] = _normalize_pokemon(p)
    _MOVES.update(_load_dir(MOVES_CACHE))
    _TYPES.update(_load_dir(TYPES_CACHE))
    log.info("Кэш загружен: %d покемонов, %d приёмов, %d типов", len(_POKEMON), len(_MOVES), len(_TYPES))


def cached_pokemon_count():
    return len(_POKEMON)


def cached_ids_for_type(type_name, limit):
    return sorted(pokemon_id for pokemon_id, p in _POKEMON.items()
                  if 1 <= pokemon_id <= limit and type_name in p["types"])


def fetch_move(move_name):
    if move_name in _MOVES:
        return _MOVES[move_name]
    try:
        r = _http.get(f"{BASE_URL}/move/{move_name}", timeout=HTTP_TIMEOUT)
        if r.status_code != 200:
            return None
        d = r.json()
        move = {
            "name": d["name"],
            "type": d["type"]["name"],
            "power": d["power"] or 0,  # 0 = статусный приём, в бою не используется
            "accuracy": d["accuracy"] or 90,
        }
    except (requests.RequestException, ValueError, KeyError):
        return None
    _MOVES[move_name] = move
    _write_json(os.path.join(MOVES_CACHE, f"{move_name}.json"), move)
    return move


def fetch_type_chart(type_name):
    if type_name in _TYPES:
        return _TYPES[type_name]
    try:
        r = _http.get(f"{BASE_URL}/type/{type_name}", timeout=HTTP_TIMEOUT)
        if r.status_code != 200:
            return None
        rel = r.json()["damage_relations"]
        chart = {k: [t["name"] for t in rel[k]] for k in ("double_damage_to", "half_damage_to", "no_damage_to")}
    except (requests.RequestException, ValueError, KeyError):
        return None
    _TYPES[type_name] = chart
    _write_json(os.path.join(TYPES_CACHE, f"{type_name}.json"), chart)
    return chart


def get_type_multiplier(attacker_type, defender_types):
    chart = fetch_type_chart(attacker_type)
    if not chart:
        return 1.0
    multiplier = 1.0
    for def_type in defender_types:
        if def_type in chart["no_damage_to"]:
            return 0.0
        if def_type in chart["double_damage_to"]:
            multiplier *= 2.0
        elif def_type in chart["half_damage_to"]:
            multiplier *= 0.5
    return multiplier


def _download_pokemon(pokemon_id):
    r = _http.get(f"{BASE_URL}/pokemon/{pokemon_id}", timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        return None
    d = r.json()
    stats = {s["stat"]["name"]: s["base_stat"] for s in d["stats"]}

    # До 4 атакующих приёмов из первых 20 случайных
    all_moves = [m["move"]["name"] for m in d["moves"]]
    random.shuffle(all_moves)
    moves = []
    for move_name in all_moves[:20]:
        move = fetch_move(move_name)
        if move and move.get("power"):
            moves.append(move)
            if len(moves) >= 4:
                break

    return {
        "id": d["id"],
        "name": d["name"],
        "types": [t["type"]["name"] for t in d["types"]],
        "hp": stats.get("hp", 50),
        "attack": stats.get("attack", 50),
        "defense": stats.get("defense", 50),
        "speed": stats.get("speed", 50),
        "moves": moves or [DEFAULT_MOVE],
        "sprite": d["sprites"]["front_default"] or SPRITE_URL.format(d["id"]),
    }


def _fallback_pokemon(pokemon_id):
    return _normalize_pokemon({
        "id": pokemon_id, "name": f"pokemon-{pokemon_id}", "types": ["normal"],
        "hp": 50, "attack": 50, "defense": 50, "speed": 50, "moves": [DEFAULT_MOVE],
    }) | {"name_ru": f"Покемон #{pokemon_id}"}


def fetch_pokemon(pokemon_id):
    """Всегда возвращает покемона: из кэша, из PokéAPI или заглушку."""
    if pokemon_id in _POKEMON:
        return _POKEMON[pokemon_id]
    with _lock:
        if pokemon_id in _POKEMON:
            return _POKEMON[pokemon_id]
        try:
            raw = _download_pokemon(pokemon_id)
        except (requests.RequestException, ValueError, KeyError) as e:
            log.warning("Ошибка загрузки покемона %s: %s", pokemon_id, e)
            raw = None
        if not raw:
            return _fallback_pokemon(pokemon_id)
        _write_json(os.path.join(POKEMON_CACHE, f"{pokemon_id}.json"), raw)
        _POKEMON[pokemon_id] = _normalize_pokemon(raw)
        return _POKEMON[pokemon_id]


def reel_card(pokemon_id):
    """Лёгкая карточка для ленты рулетки (без сетевых запросов)."""
    p = _POKEMON.get(pokemon_id)
    return {
        "id": pokemon_id,
        "sprite": p["sprite"] if p else SPRITE_URL.format(pokemon_id),
        "name_ru": p["name_ru"] if p else f"Покемон #{pokemon_id}",
    }


_load_all()
