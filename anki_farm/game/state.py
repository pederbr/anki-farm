"""Farm state and its JSON (de)serialization.

The whole state is stored in the collection config, which syncs through
AnkiWeb and should stay small, so the representation is deliberately compact:
the seed bag is a count per species and tiles are keyed by "x,y".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog import BAG_START, BUILDINGS, MAX_TIER, SPECIES_BY_ID, TROPHY_BAG_SLOTS, XP_PER_LEVEL

SCHEMA_VERSION = 1
START_SIZE = 5
# how many recent rewards we remember so an undo can take them back
RECENT_REWARDS_KEPT = 30
# how far back reviews synced from other devices (phones) are paid out
CATCH_UP_DAYS = 30


@dataclass
class Plant:
    species: str
    tier: int

    def to_list(self) -> list[Any]:
        return [self.species, self.tier]


@dataclass
class FarmState:
    width: int = START_SIZE
    height: int = START_SIZE
    tiles: dict[str, Plant] = field(default_factory=dict)
    bag: dict[str, int] = field(default_factory=dict)
    # species id -> highest tier ever reached
    almanac: dict[str, int] = field(default_factory=dict)
    stats: dict[str, int] = field(default_factory=dict)
    # [{"rid": revlog id, "species": str, "tile": "x,y" | None,
    #   "packet": deck id (only for seeds from a daily packet)}, ...]
    recent_rewards: list[dict[str, Any]] = field(default_factory=list)
    # {"day": scheduler day number, "decks": [deck ids that paid a packet]}
    daily: dict[str, Any] = field(default_factory=dict)
    # scheduler day -> number of reviews that have earned their seed. Used to
    # pay out reviews synced from phones, which the add-on never sees live.
    review_days: dict[int, int] = field(default_factory=dict)
    # reviews older than this revlog id (the add-on's install time) earn nothing
    start_rid: int | None = None
    # secret per-collection value mixed into every seed roll (see
    # rules.seeded_rng), so rolls are repeatable but not predictable
    salt: int | None = None
    coins: int = 0
    bag_capacity: int = BAG_START
    # mastered species whose new seeds are traded up (player's choice)
    trade_up: set[str] = field(default_factory=set)
    # rarity -> [seeds traded towards the next trade, trades completed]
    trade: dict[str, list[int]] = field(default_factory=dict)
    # trophy garden: species -> golden crops on display
    trophies: dict[str, int] = field(default_factory=dict)
    # the most recent sale, so a mis-drop can be undone:
    # {"species": str, "tier": int, "tile": "x,y" | None (from bag), "coins": int}
    last_sale: dict[str, Any] | None = None
    # farmer experience; the level is worked out from it (see level())
    xp: int = 0
    # {"day": scheduler day, "list": [{"who": villager, "want": [[species,
    #   tier, count, delivered], ...], "done": bool}, ...]}
    orders: dict[str, Any] = field(default_factory=dict)
    # building id -> level bought (absent = not built)
    buildings: dict[str, int] = field(default_factory=dict)
    # plants stored in the barn, in slot order
    barn: list[Plant] = field(default_factory=list)

    # ---- helpers -------------------------------------------------------

    def in_bounds(self, key: str) -> bool:
        x, y = parse_key(key)
        return 0 <= x < self.width and 0 <= y < self.height

    def empty_tiles(self) -> list[str]:
        return [
            tile_key(x, y)
            for y in range(self.height)
            for x in range(self.width)
            if tile_key(x, y) not in self.tiles
        ]

    def bag_total(self) -> int:
        return sum(self.bag.values())

    def trophies_of(self, rarity: str) -> int:
        """How many trophies of this rarity are on display."""
        return sum(n for sp, n in self.trophies.items() if SPECIES_BY_ID[sp].rarity == rarity)

    def bag_limit(self) -> int:
        """Bought capacity plus the slots Uncommon trophies add."""
        per, cap = TROPHY_BAG_SLOTS
        return self.bag_capacity + min(cap, per * self.trophies_of("uncommon"))

    def bag_full(self) -> bool:
        return self.bag_total() >= self.bag_limit()

    def bump_stat(self, name: str, amount: int = 1) -> None:
        self.stats[name] = self.stats.get(name, 0) + amount

    def level(self) -> int:
        return level_for_xp(self.xp)

    def building_value(self, building: str) -> int:
        """What a building gives at its current level (0 if not built)."""
        lvl = self.buildings.get(building, 0)
        return BUILDINGS[building][2][lvl - 1][0] if lvl else 0

    def barn_slots(self) -> int:
        return self.building_value("barn")

    def mastered(self, species: str) -> bool:
        """Golden crop grown: the species' Almanac row is complete."""
        return self.almanac.get(species, 0) >= MAX_TIER

    def discover(self, species: str, tier: int) -> bool:
        """Record a tier in the almanac. Returns True if it is new."""
        if tier > self.almanac.get(species, 0):
            self.almanac[species] = tier
            return True
        return False

    # ---- serialization -------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": SCHEMA_VERSION,
            "w": self.width,
            "h": self.height,
            "tiles": {k: p.to_list() for k, p in self.tiles.items()},
            "bag": {k: n for k, n in self.bag.items() if n > 0},
            "almanac": dict(self.almanac),
            "stats": dict(self.stats),
            "recent": list(self.recent_rewards),
            "daily": dict(self.daily),
            "days": {str(d): n for d, n in self.review_days.items()},
            "start": self.start_rid,
            "salt": self.salt,
            "coins": self.coins,
            "bagcap": self.bag_capacity,
            "tradeup": sorted(self.trade_up),
            "trade": {k: list(v) for k, v in self.trade.items()},
            "trophies": {k: n for k, n in self.trophies.items() if n > 0},
            "sale": self.last_sale,
            "xp": self.xp,
            "orders": self.orders,
            "build": dict(self.buildings),
            "barn": [p.to_list() for p in self.barn],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FarmState:
        if not data:
            return cls()
        data = migrate(data)
        state = cls(
            width=int(data.get("w", START_SIZE)),
            height=int(data.get("h", START_SIZE)),
        )
        for key, value in (data.get("tiles") or {}).items():
            species, tier = value
            if species in SPECIES_BY_ID and 1 <= tier <= MAX_TIER:
                state.tiles[key] = Plant(species, int(tier))
        state.bag = {
            k: int(n)
            for k, n in (data.get("bag") or {}).items()
            if k in SPECIES_BY_ID and n > 0
        }
        state.almanac = {
            k: int(t) for k, t in (data.get("almanac") or {}).items() if k in SPECIES_BY_ID
        }
        state.stats = {k: int(n) for k, n in (data.get("stats") or {}).items()}
        state.recent_rewards = list(data.get("recent") or [])[-RECENT_REWARDS_KEPT:]
        state.daily = dict(data.get("daily") or {})
        state.review_days = {int(d): int(n) for d, n in (data.get("days") or {}).items()}
        start = data.get("start")
        state.start_rid = int(start) if start is not None else None
        salt = data.get("salt")
        state.salt = int(salt) if salt is not None else None
        state.coins = max(0, int(data.get("coins") or 0))
        state.bag_capacity = max(BAG_START, int(data.get("bagcap") or BAG_START))
        # "autosell" was this switch's earlier form; carry the choice over
        chosen = list(data.get("tradeup") or []) + list(data.get("autosell") or [])
        state.trade_up = {k for k in chosen if k in SPECIES_BY_ID and state.mastered(k)}
        state.trade = {
            k: [int(v[0]), int(v[1])] for k, v in (data.get("trade") or {}).items() if len(v) == 2
        }
        state.trophies = {
            k: int(n) for k, n in (data.get("trophies") or {}).items() if k in SPECIES_BY_ID and n > 0
        }
        sale = data.get("sale")
        state.last_sale = dict(sale) if isinstance(sale, dict) else None
        # saves from before farmer levels: one XP per merge made so far
        state.xp = max(0, int(data["xp"] if "xp" in data else state.stats.get("merges", 0)))
        orders = data.get("orders")
        state.orders = _clean_orders(orders) if isinstance(orders, dict) and orders else {}
        state.buildings = {
            k: min(int(n), len(BUILDINGS[k][2]))
            for k, n in (data.get("build") or {}).items()
            if k in BUILDINGS and int(n) > 0
        }
        for value in data.get("barn") or []:
            species, tier = value
            if species in SPECIES_BY_ID and 1 <= tier <= MAX_TIER:
                state.barn.append(Plant(species, int(tier)))
        return state


def _clean_orders(data: dict[str, Any]) -> dict[str, Any]:
    out: list[dict[str, Any]] = []
    for order in data.get("list") or []:
        want = [
            [sp, int(tier), int(count), min(int(got), int(count))]
            for sp, tier, count, got in order.get("want") or []
            if sp in SPECIES_BY_ID and 1 <= tier <= MAX_TIER and count > 0
        ]
        if want:
            out.append({"who": str(order.get("who", "")), "want": want, "done": bool(order.get("done"))})
    return {"day": data.get("day"), "list": out}


def xp_for_level(level: int) -> int:
    """Total XP needed to reach a level (level 1 needs none)."""
    return XP_PER_LEVEL * level * (level - 1) // 2


def level_for_xp(xp: int) -> int:
    level = 1
    while xp >= xp_for_level(level + 1):
        level += 1
    return level


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older saves to SCHEMA_VERSION. Nothing to do yet."""
    return data


def tile_key(x: int, y: int) -> str:
    return f"{x},{y}"


def parse_key(key: str) -> tuple[int, int]:
    x, y = key.split(",")
    return int(x), int(y)
