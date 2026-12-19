import logging
import mimetypes
import os
import random
import secrets
import threading
import time
import uuid

from flask import Flask, jsonify, render_template, request, send_from_directory, session

from engine.pokeapi_client import cached_pokemon_count, cached_ids_for_type, fetch_pokemon, reel_card
from engine.tournament import Tournament

mimetypes.add_type("image/webp", ".webp")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("RENDER") is not None,  # на Render всегда HTTPS
    JSON_AS_ASCII=False,
)

POKEMON_LIMIT = 500
MIN_TRAINERS, MAX_TRAINERS = 2, 10
MAX_NAME_LEN = 20
REEL_SIZE = 40
TERRAINS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "terrains")

# Игры хранятся в памяти процесса, по одной на браузер (cookie-сессия).
# Поэтому сервер запускается с одним воркером (см. render.yaml).
GAME_TTL = 6 * 3600
MAX_GAMES = 1000
GAMES: dict[str, "Game"] = {}
GAMES_LOCK = threading.Lock()


class Game:
    def __init__(self):
        self.trainers = []
        self.assigned_ids = set()
        self.pending = {}  # trainer_index -> pokemon_id, выбранный рулеткой
        self.tournament = None
        self.mode = "classic"
        self.phase = "setup"  # setup | roulette | tournament | final | bosses | done
        self.touched = time.time()
        self.lock = threading.Lock()

    def available_ids(self):
        reserved = self.assigned_ids | set(self.pending.values())
        pool = cached_ids_for_type("ice", POKEMON_LIMIT) if self.mode == "winter" else range(1, POKEMON_LIMIT + 1)
        return [i for i in pool if i not in reserved]


def _cleanup_games(now):
    expired = [gid for gid, g in GAMES.items() if now - g.touched > GAME_TTL]
    for gid in expired:
        del GAMES[gid]
    if len(GAMES) > MAX_GAMES:
        for gid, _ in sorted(GAMES.items(), key=lambda kv: kv[1].touched)[: len(GAMES) - MAX_GAMES]:
            del GAMES[gid]


def get_game(new=False):
    now = time.time()
    with GAMES_LOCK:
        gid = session.get("gid")
        game = None if new else GAMES.get(gid)
        if game is None:
            _cleanup_games(now)
            gid = uuid.uuid4().hex
            game = GAMES[gid] = Game()
            session["gid"] = gid
            session.permanent = True
        game.touched = now
        return game


def error(msg, code=400):
    return jsonify({"error": msg}), code


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


@app.route("/")
def index():
    get_game(new=True)  # каждая загрузка страницы — новый турнир
    return render_template("index.html")


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True, "pokemon_cached": cached_pokemon_count(), "games": len(GAMES)})


@app.route("/start_tournament", methods=["POST"])
def start_tournament():
    data = request.get_json(silent=True) or {}
    raw = data.get("names")
    if not isinstance(raw, list):
        return error("Неверный запрос")
    names = [str(n).strip()[:MAX_NAME_LEN] for n in raw if str(n).strip()]
    if len(names) < MIN_TRAINERS:
        return error(f"Нужно минимум {MIN_TRAINERS} тренера")
    if len(names) > MAX_TRAINERS:
        return error(f"Максимум {MAX_TRAINERS} тренеров")
    if len({n.casefold() for n in names}) != len(names):
        return error("Имена тренеров должны быть разными")
    mode = data.get("mode", "classic")
    if mode not in ("classic", "winter"):
        return error("Неизвестный режим турнира")
    if mode == "winter" and len(cached_ids_for_type("ice", POKEMON_LIMIT)) <= len(names):
        return error("Недостаточно ледяных покемонов в кэше")

    game = get_game(new=True)
    game.mode = mode
    game.trainers = [{"name": n, "pokemon": None} for n in names]
    game.phase = "roulette"
    return jsonify({"ok": True, "trainers": names, "count": len(names), "mode": mode})


def _trainer_index(game, data):
    idx = data.get("trainer_index")
    if not isinstance(idx, int) or not 0 <= idx < len(game.trainers):
        return None
    return idx


@app.route("/get_roulette_data", methods=["POST"])
def get_roulette_data():
    game = get_game()
    data = request.get_json(silent=True) or {}
    with game.lock:
        if game.phase != "roulette":
            return error("Рулетка недоступна")
        idx = _trainer_index(game, data)
        if idx is None or game.trainers[idx]["pokemon"] is not None:
            return error("Неверный тренер")

        available = game.available_ids() + ([game.pending[idx]] if idx in game.pending else [])
        pokemon_id = game.pending.get(idx) or random.choice(available)
        game.pending[idx] = pokemon_id
        fillers = random.sample([i for i in available if i != pokemon_id], min(REEL_SIZE, len(available) - 1))

    return jsonify({
        "trainer_index": idx,
        "trainer": game.trainers[idx]["name"],
        "final_id": pokemon_id,
        "reel": [reel_card(i) for i in fillers],
    })


@app.route("/confirm_pokemon", methods=["POST"])
def confirm_pokemon():
    game = get_game()
    data = request.get_json(silent=True) or {}
    with game.lock:
        idx = _trainer_index(game, data)
        if idx is None or idx not in game.pending:
            return error("Сначала крутите рулетку")
        pokemon_id = game.pending.pop(idx)
        game.assigned_ids.add(pokemon_id)
        pokemon = fetch_pokemon(pokemon_id)
        game.trainers[idx]["pokemon"] = pokemon

        all_assigned = all(t["pokemon"] for t in game.trainers)
        if all_assigned:
            game.phase = "tournament"
            game.tournament = Tournament(game.trainers, mode=game.mode)

    return jsonify({"ok": True, "trainer": game.trainers[idx]["name"], "pokemon": pokemon, "all_assigned": all_assigned})


@app.route("/tournament_status")
def tournament_status():
    game = get_game()
    t = game.tournament
    if not t:
        return jsonify({"phase": game.phase})
    return jsonify({
        "phase": game.phase,
        "standings": t.get_standings(),
        "matches_done": len(t.completed_matches),
        "matches_total": len(t.matches),
        "champion": t.champion,
        "all_done": t.all_matches_done(),
        "mode": game.mode,
        "boss_results": t.get_boss_results(),
    })


@app.route("/simulate_battle", methods=["POST"])
def simulate_battle_route():
    game = get_game()
    t = game.tournament
    if not t:
        return error("Турнир не начат")

    data = request.get_json(silent=True) or {}
    is_final = bool(data.get("is_final"))
    is_boss = bool(data.get("is_boss"))
    with game.lock:
        if is_boss:
            if game.phase != "bosses":
                return error("Битва с боссами недоступна")
            match = t.run_next_boss()
            if t.bosses_done():
                game.phase = "done"
        elif is_final:
            if not t.all_matches_done():
                return error("Групповой этап не завершён")
            match = t.run_final()
            if game.phase == "final":
                game.phase = "bosses" if game.mode == "winter" else "done"
        else:
            match = t.run_next_match()
            if not match:
                return error("Все матчи сыграны")
            if t.all_matches_done():
                game.phase = "final"

    return jsonify({
        "match_idx": match.get("idx"),
        "terrain": match.get("terrain"),
        "trainer1": match["trainer1"]["name"],
        "trainer2": match["trainer2"]["name"],
        "pokemon1": match["trainer1"]["pokemon"],
        "pokemon2": match["trainer2"]["pokemon"],
        "winner": match["result"],
        "log": match["log"],
        "is_final": match.get("is_final", False),
        "is_boss": match.get("is_boss", False),
        "boss_index": match.get("boss_index"),
        "boss_results": t.get_boss_results(),
        "mode": game.mode,
        "standings": t.get_standings(),
        "matches_done": len(t.completed_matches),
        "matches_total": len(t.matches),
        "champion": t.champion,
        "phase": game.phase,
    })


@app.route("/reset", methods=["POST"])
def reset():
    get_game(new=True)
    return jsonify({"ok": True})


@app.route("/terrains/<path:filename>")
def terrains(filename):
    return send_from_directory(TERRAINS_DIR, filename, max_age=7 * 24 * 3600)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Pokemon Tournament is running on http://localhost:{port}")
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", host="0.0.0.0", port=port)
