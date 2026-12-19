import random
from itertools import combinations

from engine.battle_engine import simulate_battle

TERRAINS = [
    {"id": "grassland", "name_ru": "Луг"},
    {"id": "forest", "name_ru": "Лес"},
    {"id": "cave", "name_ru": "Пещера"},
    {"id": "beach", "name_ru": "Пляж"},
    {"id": "mountain", "name_ru": "Горы"},
    {"id": "city", "name_ru": "Город"},
    {"id": "volcano", "name_ru": "Вулкан"},
    {"id": "icefield", "name_ru": "Ледяная равнина"},
    {"id": "dojo", "name_ru": "Додзё"},
    {"id": "powerplant", "name_ru": "Электростанция"},
]

FINAL_TERRAIN = {"id": "champion_arena", "name_ru": "Арена Чемпиона"}
WINTER_TERRAIN = {"id": "icefield", "name_ru": "Новогодняя снежная арена"}

WINTER_BOSSES = [
    ("Эльф", "elf", "Снежный помощник", ["ice", "fairy"], (65, 65, 65, 75),
     [("Снежки", "ice", 50), ("Удар колокольчиком", "fairy", 55)]),
    ("Санта", "santa", "Повелитель подарков", ["ice"], (95, 80, 80, 45),
     [("Подарочный вихрь", "ice", 65), ("Мешок подарков", "normal", 70)]),
    ("Гринч", "grinch", "Похититель Нового года", ["ice", "dark"], (110, 95, 85, 70),
     [("Ледяная буря", "ice", 80), ("Кража подарков", "dark", 75)]),
]


class Tournament:
    def __init__(self, trainers, mode="classic"):
        self.trainers = trainers
        self.mode = mode
        self.standings = {
            t["name"]: {
                "wins": 0,
                "losses": 0,
                "trainer": t,
                # Secondary stats for tie-breaks:
                # Sum of (remaining_hp_pct - opponent_remaining_hp_pct) across matches
                "hp_diff": 0.0,
            }
            for t in trainers
        }
        self.matches = []
        self.completed_matches = []
        self.final_match = None
        self.champion = None
        self.boss_matches = []
        self._generate_schedule()
    
    def _generate_schedule(self):
        pairs = list(combinations(self.trainers, 2))
        # Shuffle so no single trainer plays all their matches back to back
        random.shuffle(pairs)
        # Further interleave: ensure consecutive matches don't share a trainer if possible
        interleaved = []
        remaining = pairs[:]
        last_trainers = set()
        while remaining:
            # Find first match that doesn't repeat last trainers
            found = False
            for i, (t1, t2) in enumerate(remaining):
                names = {t1["name"], t2["name"]}
                if not names & last_trainers:
                    interleaved.append(remaining.pop(i))
                    last_trainers = names
                    found = True
                    break
            if not found:
                # No ideal match, just take next
                interleaved.append(remaining.pop(0))
                last_trainers = {interleaved[-1][0]["name"], interleaved[-1][1]["name"]}

        for idx, (t1, t2) in enumerate(interleaved, start=1):
            terrain = WINTER_TERRAIN if self.mode == "winter" else random.choice(TERRAINS)
            self.matches.append({
                "idx": idx,
                "terrain": terrain,
                "trainer1": t1,
                "trainer2": t2,
                "result": None,
            })
    
    def run_next_match(self):
        pending = [m for m in self.matches if m["result"] is None]
        if not pending:
            return None
        
        match = pending[0]
        winner_name, log, hp1_pct_end, hp2_pct_end = simulate_battle(match["trainer1"], match["trainer2"])
        
        match["result"] = winner_name
        match["log"] = log
        match["hp1_pct_end"] = hp1_pct_end
        match["hp2_pct_end"] = hp2_pct_end
        
        loser_name = match["trainer1"]["name"] if winner_name == match["trainer2"]["name"] else match["trainer2"]["name"]
        self.standings[winner_name]["wins"] += 1
        self.standings[loser_name]["losses"] += 1

        # hp_diff: positive means "finished fights with more HP left than opponents"
        t1_name = match["trainer1"]["name"]
        t2_name = match["trainer2"]["name"]
        self.standings[t1_name]["hp_diff"] += float(hp1_pct_end - hp2_pct_end)
        self.standings[t2_name]["hp_diff"] += float(hp2_pct_end - hp1_pct_end)
        
        self.completed_matches.append(match)
        return match
    
    def all_matches_done(self):
        return all(m["result"] is not None for m in self.matches)
    
    def get_top2(self):
        ordered = self._ordered_trainers()
        return ordered[0], ordered[1]
    
    def run_final(self):
        if self.final_match:
            return self.final_match
        t1, t2 = self.get_top2()
        winner_name, log, hp1_pct_end, hp2_pct_end = simulate_battle(t1, t2)
        self.final_match = {
            "trainer1": t1,
            "trainer2": t2,
            "result": winner_name,
            "log": log,
            "is_final": True,
            "idx": len(self.matches) + 1,
            "terrain": WINTER_TERRAIN if self.mode == "winter" else FINAL_TERRAIN,
            "hp1_pct_end": hp1_pct_end,
            "hp2_pct_end": hp2_pct_end,
        }
        self.champion = winner_name
        return self.final_match

    def run_next_boss(self):
        champion = next(t for t in self.trainers if t["name"] == self.champion)
        index = len(self.boss_matches)
        name, slug, title, types, stats, moves = WINTER_BOSSES[index]
        hp, attack, defense, speed = stats
        boss = {
            "name": name if name != self.champion else f"Босс {name}",
            "pokemon": {
                "id": slug, "name": slug, "name_ru": title, "types": types,
                "hp": hp, "attack": attack, "defense": defense, "speed": speed,
                "sprite": f"/static/holiday/{slug}.png",
                "moves": [{"name": move, "name_ru": move, "type": kind,
                           "power": power, "accuracy": 95} for move, kind, power in moves],
            },
        }
        winner, log, hp1, hp2 = simulate_battle(champion, boss)
        match = {
            "trainer1": champion, "trainer2": boss, "result": winner, "log": log,
            "is_boss": True, "boss_index": index + 1,
            "idx": len(self.matches) + 2 + index, "terrain": WINTER_TERRAIN,
            "hp1_pct_end": hp1, "hp2_pct_end": hp2,
        }
        self.boss_matches.append(match)
        return match

    def bosses_done(self):
        return len(self.boss_matches) == len(WINTER_BOSSES)

    def get_boss_results(self):
        return [{"name": match["trainer2"]["name"],
                 "sprite": match["trainer2"]["pokemon"]["sprite"],
                 "won": match["result"] == self.champion}
                for match in self.boss_matches]
    
    def get_standings(self):
        ordered = self._ordered_trainers()
        rows = []
        for t in ordered:
            v = self.standings[t["name"]]
            rows.append({
                "name": v["trainer"]["name"],
                "pokemon": v["trainer"]["pokemon"]["name_ru"],
                "sprite": v["trainer"]["pokemon"]["sprite"],
                "wins": v["wins"],
                "losses": v["losses"],
                "hp_diff": round(v.get("hp_diff", 0.0), 1),
            })
        return rows

    def _ordered_trainers(self):
        """
        Ordering with tie-breaks:
        1) wins desc
        2) head-to-head among tied (for 2-way ties; for 3+ uses mini-wins)
        3) hp_diff desc
        4) name asc (stable fallback)
        """
        names = [t["name"] for t in self.trainers]

        # Build head-to-head win map from completed matches
        h2h_wins = {a: {b: 0 for b in names} for a in names}
        mini_wins = {a: 0 for a in names}  # used for 3+ ties (wins inside tied group)
        for m in self.completed_matches:
            a = m["trainer1"]["name"]
            b = m["trainer2"]["name"]
            w = m.get("result")
            if w == a:
                h2h_wins[a][b] += 1
            elif w == b:
                h2h_wins[b][a] += 1

        # Primary sort by wins groups
        grouped = {}
        for n in names:
            grouped.setdefault(self.standings[n]["wins"], []).append(n)

        ordered_names = []
        for wins in sorted(grouped.keys(), reverse=True):
            group = grouped[wins]
            if len(group) == 1:
                ordered_names.extend(group)
                continue

            # Compute mini-league wins among the tied group
            for n in group:
                mini_wins[n] = 0
            for m in self.completed_matches:
                a = m["trainer1"]["name"]
                b = m["trainer2"]["name"]
                if a in group and b in group:
                    w = m.get("result")
                    if w in group:
                        mini_wins[w] += 1

            # Sort within group:
            # - if 2-way tie and the match between them exists, head-to-head decides
            # - otherwise use mini_wins (for 3+ ties or unplayed), then hp_diff, then name
            def tie_key(n):
                return (-mini_wins.get(n, 0), -self.standings[n].get("hp_diff", 0.0), n.lower())

            group_sorted = sorted(group, key=tie_key)
            if len(group) == 2:
                a, b = group
                if h2h_wins[a][b] != h2h_wins[b][a]:
                    group_sorted = [a, b] if h2h_wins[a][b] > h2h_wins[b][a] else [b, a]

            ordered_names.extend(group_sorted)

        # Return trainer dicts in order
        by_name = {t["name"]: t for t in self.trainers}
        return [by_name[n] for n in ordered_names]
