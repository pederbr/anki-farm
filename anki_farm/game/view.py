"""Build the JSON the web UI renders from."""

from __future__ import annotations

from typing import Any

from .catalog import (
    ALMANAC_ORDER,
    BAG_START,
    BAG_UPGRADES,
    BUILDINGS,
    EXPANSIONS,
    LEVEL_UP_COINS,
    MASTERY_BONUS,
    MASTERY_PRICE_BONUS,
    MATURE_IVL,
    MATURE_RARITY_BOOST,
    MAX_TIER,
    ORDER_COIN_FACTOR,
    ORDER_SLOTS,
    ORDER_XP_PER_TIER,
    PACKET_GUARANTEED_RARITY,
    PACKET_MIN_REVIEWS,
    PACKET_SIZE,
    PACKETS_PER_DAY,
    RARITIES,
    RARITY_BASE_PRICE,
    SPECIES,
    TIER_NAMES,
    TIER_PRICE_MULTIPLIER,
    TRADE_UP_COST,
    TRADE_UP_NEXT_RARITY_CHANCE,
    TROPHY_BAG_SLOTS,
    TROPHY_BONUS_SEED_PCT,
    TROPHY_PACKET_SEEDS,
    TROPHY_PAIR_PCT,
    TROPHY_PRICE_PCT,
    TROPHY_RARE_ODDS_PCT,
    XP_PER_LEVEL,
)
from .rules import (
    next_bag_upgrade,
    next_building,
    next_expansion,
    order_reward,
    order_slots,
    pair_chance_pct,
    plant_price,
    rare_boost_pct,
    trophy_bonuses,
)
from .state import CATCH_UP_DAYS, FarmState, xp_for_level


def catalog_json() -> dict[str, Any]:
    return {
        "maxTier": MAX_TIER,
        "tierNames": TIER_NAMES,
        "rarities": {k: name for k, (name, _w) in RARITIES.items()},
        "species": {
            s.id: {"name": s.name, "rarity": s.rarity, "sheet": s.sheet_index}
            for s in SPECIES
        },
        "almanacOrder": [s.id for s in ALMANAC_ORDER],
        # numbers quoted by the How to play panel, so it never goes stale
        "rules": {
            "dropWeights": {k: w for k, (_name, w) in RARITIES.items()},
            "matureIvl": MATURE_IVL,
            "matureBoost": MATURE_RARITY_BOOST,
            "packetSize": PACKET_SIZE,
            "packetRarity": RARITIES[PACKET_GUARANTEED_RARITY][0],
            "packetMinReviews": PACKET_MIN_REVIEWS,
            "packetsPerDay": PACKETS_PER_DAY,
            "catchUpDays": CATCH_UP_DAYS,
            "masteryBonus": MASTERY_BONUS,
            "masteryPriceBonusPct": round(MASTERY_PRICE_BONUS * 100),
            "basePrices": dict(RARITY_BASE_PRICE),
            "tierMultipliers": dict(TIER_PRICE_MULTIPLIER),
            "expansions": [list(e) for e in EXPANSIONS],
            "tradeUpCost": TRADE_UP_COST,
            "tradeUpNextRarityPct": round(TRADE_UP_NEXT_RARITY_CHANCE * 100),
            # trophy garden: bonus key -> [rarity that gives it, per trophy, cap]
            "trophy": {
                "price_pct": ["common", *TROPHY_PRICE_PCT],
                "bag_slots": ["uncommon", *TROPHY_BAG_SLOTS],
                "rare_odds_pct": ["rare", *TROPHY_RARE_ODDS_PCT],
                "packet_seeds": ["epic", *TROPHY_PACKET_SEEDS],
                "bonus_seed_pct": ["legendary", *TROPHY_BONUS_SEED_PCT],
            },
            "trophyPair": list(TROPHY_PAIR_PCT),
            "bagStart": BAG_START,
            "bagUpgrades": [list(u) for u in BAG_UPGRADES],
            "xpPerLevel": XP_PER_LEVEL,
            "levelUpCoins": LEVEL_UP_COINS,
            "orderSlots": [list(o) for o in ORDER_SLOTS],
            "orderCoinFactor": ORDER_COIN_FACTOR,
            "orderXpPerTier": ORDER_XP_PER_TIER,
        },
        # id -> {"name", "level": farmer level needed, "levels": [[value, price], ...]}
        "buildings": {
            b: {"name": name, "level": need, "levels": [list(lv) for lv in levels]}
            for b, (name, need, levels) in BUILDINGS.items()
        },
    }


def state_json(state: FarmState) -> dict[str, Any]:
    bag_upgrade = next_bag_upgrade(state)
    bonuses = trophy_bonuses(state)
    level = state.level()
    return {
        "w": state.width,
        "h": state.height,
        "tiles": {k: p.to_list() for k, p in state.tiles.items()},
        "bag": dict(state.bag),
        "almanac": dict(state.almanac),
        "stats": dict(state.stats),
        "coins": state.coins,
        # sale price per species and tier (index 0 = tier 1), computed here so
        # the UI always shows exactly what a sale will pay
        "prices": {
            s.id: [plant_price(state, s.id, t) for t in range(1, MAX_TIER + 1)] for s in SPECIES
        },
        "lastSale": state.last_sale,
        "nextExpansion": list(next_expansion(state) or []) or None,
        # what the bag holds right now, trophy slots included
        "bagCapacity": state.bag_limit(),
        "trophies": dict(state.trophies),
        "trophyBonuses": bonuses,
        "pairChances": {sp: pair_chance_pct(state, sp) for sp in state.trophies},
        "tradeUp": sorted(state.trade_up),
        # rarity -> seeds traded towards the next trade
        "tradeProgress": {k: v[0] for k, v in state.trade.items()},
        "nextBagUpgrade": (
            [bag_upgrade[0] + bonuses["bag_slots"], bag_upgrade[1]] if bag_upgrade else None
        ),
        "xp": state.xp,
        "level": level,
        # XP at the start of this level and at the next one
        "levelXp": [xp_for_level(level), xp_for_level(level + 1)],
        "orders": [
            {**o, "reward": list(order_reward(o))} for o in state.orders.get("list", [])
        ],
        "orderSlots": order_slots(state),
        "buildings": dict(state.buildings),
        # building id -> [value, price] of the next level, or None at max
        "nextBuildings": {b: list(next_building(state, b) or []) or None for b in BUILDINGS},
        "barn": [p.to_list() for p in state.barn],
        "barnSlots": state.barn_slots(),
        "rareBoostPct": rare_boost_pct(state),
    }


def almanac_progress(state: FarmState) -> tuple[int, int]:
    """(tiers discovered, total tiers) across all species."""
    found = sum(min(t, MAX_TIER) for t in state.almanac.values())
    return found, len(SPECIES) * MAX_TIER
