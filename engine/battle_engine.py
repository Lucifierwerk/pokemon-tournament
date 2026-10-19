import random

from engine.pokeapi_client import DEFAULT_MOVE, get_move_name_ru, get_type_multiplier

MAX_ROUNDS = 50
CRIT_CHANCE = 0.0625


def _pct(p):
    return round(p["current_hp"] / p["hp"] * 100, 1)


def calc_damage(attacker, defender, move):
    """Возвращает (урон, крит, множитель типа)."""
    power = move.get("power") or 40
    raw = power * attacker["attack"] / max(1, defender["defense"]) * random.uniform(0.85, 1.15)

    # Не больше ~21% макс. HP за удар — бой длится минимум 5 атак
    max_dmg = max(10, int(defender["hp"] * 0.21))
    dmg = min(raw * 0.52, max_dmg)

    crit = random.random() < CRIT_CHANCE
    if crit:
        dmg *= 1.5

    mult = get_type_multiplier(move.get("type", "normal"), defender.get("types", ["normal"]))
    if mult == 0:
        return 0, False, 0.0
    return max(2, int(dmg * mult)), crit, mult


def simulate_battle(trainer1, trainer2):
    """Симулирует бой. Возвращает (имя победителя, лог, hp1% в конце, hp2% в конце).

    Каждая запись лога: message, hp1_pct, hp2_pct, event, attacker (1|2|None).
    """
    sides = {
        1: (trainer1, dict(trainer1["pokemon"], current_hp=trainer1["pokemon"]["hp"])),
        2: (trainer2, dict(trainer2["pokemon"], current_hp=trainer2["pokemon"]["hp"])),
    }
    p1, p2 = sides[1][1], sides[2][1]
    log = []

    def add_log(msg, event, attacker=None):
        log.append({"message": msg, "hp1_pct": _pct(p1), "hp2_pct": _pct(p2), "event": event, "attacker": attacker})

    add_log(
        f"⚔️ Бой начинается! {trainer1['name']} ({p1['name_ru']}) против {trainer2['name']} ({p2['name_ru']})!",
        "start",
    )

    # Порядок хода по скорости (при равенстве — случайно), не меняется в течение боя
    if p1["speed"] != p2["speed"]:
        order = (1, 2) if p1["speed"] > p2["speed"] else (2, 1)
    else:
        order = random.choice([(1, 2), (2, 1)])

    round_num = 1
    while p1["current_hp"] > 0 and p2["current_hp"] > 0 and round_num <= MAX_ROUNDS:
        for att_side in order:
            def_side = 3 - att_side
            att_trainer, att_poke = sides[att_side]
            _, def_poke = sides[def_side]

            moves = [m for m in att_poke["moves"] if m.get("power")] or [DEFAULT_MOVE]
            move = random.choice(moves)
            move_ru = move.get("name_ru") or get_move_name_ru(move["name"])
            who = f"{att_trainer['name']} ({att_poke['name_ru']})"

            if random.randint(1, 100) > (move.get("accuracy") or 90):
                add_log(f"💨 {who} использует {move_ru}, но промахивается!", "miss", att_side)
                continue

            dmg, crit, mult = calc_damage(att_poke, def_poke, move)
            if mult == 0:
                add_log(f"🛡️ {who} применяет {move_ru} — не действует!", "miss", att_side)
                continue

            def_poke["current_hp"] = max(0, def_poke["current_hp"] - dmg)
            msg = f"⚡ {who} применяет {move_ru} — {dmg} урона!"
            if crit:
                msg += " 💥 КРИТИЧЕСКИЙ УДАР!"
            if mult >= 2.0:
                msg += " Очень эффективно!"
            elif mult <= 0.5:
                msg += " Не очень эффективно..."
            add_log(msg, "critical" if crit else "attack", att_side)

            if def_poke["current_hp"] <= 0:
                add_log(f"💀 {def_poke['name_ru']} не выдерживает удар и падает!", "faint", att_side)
                break
        round_num += 1

    hp1_end, hp2_end = _pct(p1), _pct(p2)
    # По лимиту раундов побеждает тот, у кого больше % HP; при полном равенстве — более быстрый
    if hp1_end != hp2_end:
        win_side = 1 if hp1_end > hp2_end else 2
    else:
        win_side = order[0]
    winner, loser = sides[win_side][0], sides[3 - win_side][0]

    add_log(
        f"🏆 {winner['name']} ({winner['pokemon']['name_ru']}) ПОБЕДИЛ! "
        f"{loser['name']} ({loser['pokemon']['name_ru']}) повержен!",
        "victory",
    )
    return winner["name"], log, hp1_end, hp2_end
