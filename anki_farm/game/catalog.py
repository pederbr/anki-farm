"""Static game data: species, rarities and tiers.

Kept free of any Anki imports so it can be unit-tested outside Anki.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_TIER = 7

TIER_NAMES = {
    1: "Seed",
    2: "Sprout",
    3: "Seedling",
    4: "Young plant",
    5: "Mature crop",
    6: "Bountiful crop",
    7: "Golden crop",
}

# rarity id -> (display name, drop weight)
RARITIES: dict[str, tuple[str, float]] = {
    "common": ("Common", 60.0),
    "uncommon": ("Uncommon", 25.0),
    "rare": ("Rare", 11.0),
    "epic": ("Epic", 3.5),
    "legendary": ("Legendary", 0.5),
}

# Reviews of mature cards (interval >= MATURE_IVL days before the review)
# multiply the weight of every non-common rarity by this factor.
MATURE_IVL = 21
MATURE_RARITY_BOOST = 1.5

# Daily seed packet for clearing a deck: PACKET_SIZE seeds, the last one
# guaranteed PACKET_GUARANTEED_RARITY or better. A deck only pays out once a
# day, only after PACKET_MIN_REVIEWS reviews in it that day (so a tiny deck
# can't be farmed), and at most PACKETS_PER_DAY packets are given per day.
PACKET_SIZE = 5
PACKET_GUARANTEED_RARITY = "rare"
PACKET_MIN_REVIEWS = 10
PACKETS_PER_DAY = 3

# ---- economy (M3) --------------------------------------------------------
# Sale price = RARITY_BASE_PRICE × TIER_PRICE_MULTIPLIER[tier]. Each tier is
# worth more than the two plants merged into it, so merging always pays.
RARITY_BASE_PRICE = {"common": 1, "uncommon": 2, "rare": 4, "epic": 8, "legendary": 20}
TIER_PRICE_MULTIPLIER = {1: 1, 2: 3, 3: 7, 4: 16, 5: 36, 6: 80, 7: 200}

# Growing the golden crop of a species "masters" it: a one-time bonus of
# MASTERY_BONUS × its base price, and its plants sell for MASTERY_PRICE_BONUS more.
MASTERY_BONUS = 100
MASTERY_PRICE_BONUS = 0.25

# Farm expansions in order: (new side length, price in coins).
EXPANSIONS = ((6, 500), (7, 1500), (8, 4000))

# Trade up: seeds of a mastered species can be traded instead of kept. Every
# TRADE_UP_COST traded seeds of one rarity become one seed of a species that
# isn't mastered yet: usually the same rarity, sometimes the next one up.
TRADE_UP_COST = 3
TRADE_UP_NEXT_RARITY_CHANCE = 0.3

# Trophy garden: golden crops put on display instead of sold. There is no
# limit on how many can be shown; each *bonus* has a cap instead.
# What one trophy of each rarity gives: rarity -> (per trophy, cap).
TROPHY_PRICE_PCT = (1, 25)  # common: +% sale price on everything
TROPHY_BAG_SLOTS = (2, 40)  # uncommon: extra seed bag slots
TROPHY_RARE_ODDS_PCT = (2, 50)  # rare: +% weight of Rare-and-better seeds
TROPHY_PACKET_SEEDS = (1, 3)  # epic: extra seeds in the daily packet
TROPHY_BONUS_SEED_PCT = (1, 10)  # legendary: % chance of a bonus random seed per review
# Any trophy: % chance that new seeds of that same species come as a pair.
TROPHY_PAIR_PCT = (10, 50)
# Rare-odds trophies boost this rarity and everything above it.
TROPHY_RARE_ODDS_FROM = "rare"

# Seed bag: holds BAG_START seeds at first. Seeds earned while it is full are
# sold automatically at the seed price (a study reward is never lost), which
# is worth less than planting and merging them. Upgrades in order:
# (new capacity, price in coins); each is cheaper than the matching expansion.
BAG_START = 30
BAG_UPGRADES = ((50, 150), (80, 400), (120, 900), (200, 2000))


@dataclass(frozen=True)
class Species:
    id: str
    name: str
    rarity: str
    # index in the josehzz "Farming Crops 16x16" spritesheet (reading order)
    sheet_index: int


SPECIES: tuple[Species, ...] = (
    Species("turnip", "Turnip", "common", 0),
    Species("rose", "Rose", "rare", 1),
    Species("cucumber", "Cucumber", "uncommon", 2),
    Species("tulip", "Tulip", "uncommon", 3),
    Species("tomato", "Tomato", "uncommon", 4),
    Species("melon", "Melon", "rare", 5),
    Species("eggplant", "Eggplant", "uncommon", 6),
    Species("lemon", "Lemon", "epic", 7),
    Species("pineapple", "Pineapple", "epic", 8),
    Species("rice", "Rice", "common", 9),
    Species("wheat", "Wheat", "common", 10),
    Species("grapes", "Grapes", "rare", 11),
    Species("strawberry", "Strawberry", "rare", 12),
    Species("cassava", "Cassava", "uncommon", 13),
    Species("potato", "Potato", "common", 14),
    Species("coffee", "Coffee", "legendary", 15),
    Species("orange", "Orange", "epic", 16),
    Species("avocado", "Avocado", "epic", 17),
    Species("corn", "Corn", "common", 18),
    Species("sunflower", "Sunflower", "rare", 19),
)

SPECIES_BY_ID: dict[str, Species] = {s.id: s for s in SPECIES}

# Display order for the almanac: by rarity, then name.
ALMANAC_ORDER: tuple[Species, ...] = tuple(
    sorted(SPECIES, key=lambda s: (list(RARITIES).index(s.rarity), s.name))
)


def species_in_rarity(rarity: str) -> list[Species]:
    return [s for s in SPECIES if s.rarity == rarity]


def seeds_for_tier(tier: int) -> int:
    """How many tier-1 seeds a plant of this tier is worth."""
    return 2 ** (tier - 1)


# ---- goals (M4) ------------------------------------------------------------
# Farmer level. Every merge gives XP equal to the tier it made minus one
# (a sprout 1, a golden crop 6), and every finished order gives more.
# Going from level L to L+1 takes XP_PER_LEVEL × L XP. Each new level pays
# LEVEL_UP_COINS × that level in coins.
XP_PER_LEVEL = 40
LEVEL_UP_COINS = 20

# Orders board: villagers ask for plants and pay well for them. A new set
# arrives every day; unfinished orders leave with the day. The board grows
# with your level: (farmer level, order slots).
ORDER_SLOTS = ((1, 2), (3, 3), (6, 4))
# An order pays ORDER_COIN_FACTOR × what its plants would sell for (base
# prices, before trophy and mastery bonuses), plus ORDER_XP_PER_TIER XP for
# every tier asked for (2× a Mature crop is 10 tiers = 30 XP).
ORDER_COIN_FACTOR = 2
ORDER_XP_PER_TIER = 3
# The highest tier an order asks for: 2 + level // 2, never above this, and
# never more than one tier past what you've grown of that plant.
ORDER_MAX_TIER = 6
VILLAGERS = (
    "Old Maple",
    "Bram the miller",
    "Juniper",
    "Tilly",
    "Hollis the baker",
    "Fern",
    "Mossy Pete",
    "Wren",
)

# Buildings: bought in the Shop once your farmer level is high enough, then
# upgraded. id -> (name, level needed, ((value at that level, price), ...)).
#   barn: plant slots off the board, for plants of any tier
#   greenhouse: +% weight of Rare-and-better seeds (on top of trophies)
BUILDINGS: dict[str, tuple[str, int, tuple[tuple[int, int], ...]]] = {
    "barn": ("Barn", 2, ((4, 300), (8, 900), (12, 2400))),
    "greenhouse": ("Greenhouse", 4, ((5, 600), (10, 1800), (15, 4500))),
}
