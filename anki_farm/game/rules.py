"""Game rules. Every change to FarmState goes through here.

Functions raise GameError for moves that aren't allowed; the UI simply
re-renders the current state when that happens.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from .catalog import (
    BAG_UPGRADES,
    BUILDINGS,
    EXPANSIONS,
    LEVEL_UP_COINS,
    MASTERY_BONUS,
    MASTERY_PRICE_BONUS,
    MATURE_RARITY_BOOST,
    MAX_TIER,
    ORDER_COIN_FACTOR,
    ORDER_MAX_TIER,
    ORDER_SLOTS,
    ORDER_XP_PER_TIER,
    PACKET_GUARANTEED_RARITY,
    PACKET_SIZE,
    PACKETS_PER_DAY,
    RARITIES,
    RARITY_BASE_PRICE,
    SPECIES,
    SPECIES_BY_ID,
    TIER_PRICE_MULTIPLIER,
    TRADE_UP_COST,
    TRADE_UP_NEXT_RARITY_CHANCE,
    TROPHY_BAG_SLOTS,
    TROPHY_BONUS_SEED_PCT,
    TROPHY_PACKET_SEEDS,
    TROPHY_PAIR_PCT,
    TROPHY_PRICE_PCT,
    TROPHY_RARE_ODDS_FROM,
    TROPHY_RARE_ODDS_PCT,
    VILLAGERS,
    species_in_rarity,
)
from .state import CATCH_UP_DAYS, RECENT_REWARDS_KEPT, FarmState, Plant


class GameError(Exception):
    pass


@dataclass
class MoveResult:
    kind: str  # "move" | "swap" | "merge" | "plant"
    tile: str
    new_discovery: bool = False
    # coins paid out by this move (mastery bonus when a golden crop is grown)
    coins: int = 0
    # XP gained and any level-up (see gain_xp)
    xp: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "tile": self.tile, "new": self.new_discovery}
        if self.coins:
            out["coins"] = self.coins
            out["mastered"] = True
        out.update(self.xp)
        return out


# ---- rewards -----------------------------------------------------------


def earns_seed(*, ease: int, review_type: int, ivl: int, time_ms: int, min_ms: float) -> bool:
    """Does this review-log entry earn a seed? Only answers that *complete*
    a card do: afterwards it sits in the review queue (a passed review, or a
    card graduating from learning). The revlog's ivl is the new interval:
    positive = days, negative = seconds for a (re)learning step.

    Used for live rewards and for catching up on phone reviews, so the two
    always agree on what counts.
    """
    real_answer = ease > 0 and 0 <= review_type <= 3  # not a manual reschedule
    return real_answer and ivl > 0 and time_ms >= min_ms


def roll_rarity(
    rng: random.Random,
    mature: bool = False,
    min_rarity: str | None = None,
    rare_boost_pct: float = 0,
) -> str:
    """rare_boost_pct: extra weight (in %) for Rare-and-better seeds, from
    Rare trophies in the garden."""
    order = list(RARITIES)
    allowed = order[order.index(min_rarity) :] if min_rarity else order
    boosted_from = order.index(TROPHY_RARE_ODDS_FROM)
    weights = []
    for rarity in allowed:
        weight = RARITIES[rarity][1]
        if mature and rarity != "common":
            weight *= MATURE_RARITY_BOOST
        if order.index(rarity) >= boosted_from:
            weight *= 1 + rare_boost_pct / 100
        weights.append(weight)
    return rng.choices(allowed, weights=weights)[0]


def seeded_rng(state: FarmState, *key: Any) -> random.Random:
    """A random generator that always gives the same rolls for the same key.

    Seeds are rolled from (collection salt, card id, how many times that card
    has been answered), so undoing a review and answering again gives exactly
    the same seed: no re-rolling for a rarer one with Ctrl+Z.
    """
    if state.salt is None:
        state.salt = random.getrandbits(32)
    return random.Random(":".join(map(str, (state.salt, *key))))


def review_rng(state: FarmState, card_id: int, answer_no: int) -> random.Random:
    """The generator for the seed earned by a card's answer_no-th answer."""
    return seeded_rng(state, "review", card_id, answer_no)


def roll_species(
    rng: random.Random,
    mature: bool = False,
    min_rarity: str | None = None,
    rare_boost_pct: float = 0,
) -> str:
    rarity = roll_rarity(rng, mature, min_rarity, rare_boost_pct)
    return rng.choice(species_in_rarity(rarity)).id


# ---- trophy garden bonuses ------------------------------------------------


def _capped(per_and_cap: tuple[int, int], count: int) -> int:
    per, cap = per_and_cap
    return min(cap, per * count)


def trophy_bonuses(state: FarmState) -> dict[str, int]:
    """What the golden crops on display currently give (all already capped)."""
    return {
        "price_pct": _capped(TROPHY_PRICE_PCT, state.trophies_of("common")),
        "bag_slots": _capped(TROPHY_BAG_SLOTS, state.trophies_of("uncommon")),
        "rare_odds_pct": _capped(TROPHY_RARE_ODDS_PCT, state.trophies_of("rare")),
        "packet_seeds": _capped(TROPHY_PACKET_SEEDS, state.trophies_of("epic")),
        "bonus_seed_pct": _capped(TROPHY_BONUS_SEED_PCT, state.trophies_of("legendary")),
    }


def rare_boost_pct(state: FarmState) -> int:
    """Extra weight (%) for Rare-and-better seeds: Rare trophies plus the
    Greenhouse."""
    return trophy_bonuses(state)["rare_odds_pct"] + state.building_value("greenhouse")


def pair_chance_pct(state: FarmState, species: str) -> int:
    """Chance that a new seed of this species comes as a pair."""
    return _capped(TROPHY_PAIR_PCT, state.trophies.get(species, 0))


def reward_review(
    state: FarmState,
    card_id: int,
    answer_no: int,
    *,
    mature: bool = False,
    revlog_id: int | None = None,
    auto_plant: bool = False,
    review_day: int | None = None,
    rng: random.Random | None = None,
    info: dict[str, Any] | None = None,
) -> list[str]:
    """Pay out one completed review: its seed, plus any bonus seeds the trophy
    garden gives. Every roll comes from the card's own generator, so undoing
    and answering again gives exactly the same result. Returns all seeds
    granted, the review's own seed first; `info` describes that first seed
    (see grant_seed) and lists the bonus ones under "bonus"."""
    luck = review_rng(state, card_id, answer_no)
    bonuses = trophy_bonuses(state)
    boost = rare_boost_pct(state)
    species = roll_species(luck, mature=mature, rare_boost_pct=boost)
    # roll the luck before granting, so the order of rolls never depends on
    # where seeds end up
    pair = luck.random() * 100 < pair_chance_pct(state, species)
    extra = luck.random() * 100 < bonuses["bonus_seed_pct"]
    extra_species = roll_species(luck, mature=mature, rare_boost_pct=boost)

    first: dict[str, Any] = {}
    tile = grant_seed(
        state,
        species,
        revlog_id=revlog_id,
        auto_plant=auto_plant,
        rng=rng,
        review_day=review_day,
        info=first,
    )
    seeds = [species]
    bonus = ([species] if pair else []) + ([extra_species] if extra else [])
    for bonus_species in bonus:
        # same revlog id, so an undo takes these back too; no review_day,
        # because they don't count as another rewarded review
        grant_seed(state, bonus_species, revlog_id=revlog_id, auto_plant=auto_plant, rng=rng)
        state.bump_stat("bonus_seeds")
        seeds.append(bonus_species)
    if info is not None:
        info.update(first)
        info["tile"] = tile
        if bonus:
            info["bonus"] = bonus
    return seeds


def grant_seed(
    state: FarmState,
    species: str,
    *,
    revlog_id: int | None = None,
    auto_plant: bool = False,
    rng: random.Random | None = None,
    packet_deck: int | None = None,
    review_day: int | None = None,
    info: dict[str, Any] | None = None,
) -> str | None:
    """Give the player one seed. Returns the tile it was planted on, or None
    if it went into the bag, was sold because the bag is full, or was traded
    up. Pass review_day when the seed pays for a review, so catch_up() knows
    that review has been rewarded. If `info` is given it is filled with what
    happened, for messages: "sold" (coins) and/or "trade" (see _trade_in)."""
    _check_species(species)
    tile = None
    sold = 0
    trade: dict[str, Any] | None = None
    if species in state.trade_up:
        trade = _trade_in(state, species, auto_plant, rng)
        sold = trade.pop("sold_instead", 0)
    else:
        tile, sold = _place_seed(state, species, auto_plant, rng)
    state.discover(species, 1)
    state.bump_stat("seeds_earned")
    if review_day is not None:
        state.review_days[review_day] = state.review_days.get(review_day, 0) + 1
    if revlog_id is not None:
        reward: dict[str, Any] = {"rid": revlog_id, "species": species, "tile": tile}
        if packet_deck is not None:
            reward["packet"] = packet_deck
        if review_day is not None:
            reward["day"] = review_day
        if sold:
            reward["sold"] = sold
        if trade:
            reward["trade"] = trade
        state.recent_rewards.append(reward)
        del state.recent_rewards[:-RECENT_REWARDS_KEPT]
    if info is not None:
        if sold:
            info["sold"] = sold
        if trade:
            info["trade"] = dict(trade)
    return tile


def _place_seed(
    state: FarmState, species: str, auto_plant: bool, rng: random.Random | None
) -> tuple[str | None, int]:
    """Put a seed where seeds go. Returns (tile it was planted on or None,
    coins it was sold for if the bag was full)."""
    empty = state.empty_tiles()
    if auto_plant and empty:
        tile = (rng or random).choice(empty)
        state.tiles[tile] = Plant(species, 1)
        return tile, 0
    if state.bag_full():
        # never lose a study reward: sell it at the seed price instead
        return None, _auto_sell_seed(state, species)
    state.bag[species] = state.bag.get(species, 0) + 1
    return None, 0


def _trade_in(
    state: FarmState, species: str, auto_plant: bool, rng: random.Random | None
) -> dict[str, Any]:
    """Trade a seed of a mastered species towards a seed of an unmastered one.

    Returns {"rarity", "progress", "cost"} and, when this seed completed a
    trade, also {"gave": species, "gave_tile": tile | None, "gave_sold": coins}.
    If every species is mastered there is nothing to trade for, so the seed is
    sold: {"sold_instead": coins}.
    """
    if all(state.mastered(s) for s in SPECIES_BY_ID):
        return {"sold_instead": _auto_sell_seed(state, species)}
    rarity = SPECIES_BY_ID[species].rarity
    progress = state.trade.setdefault(rarity, [0, 0])
    progress[0] += 1
    state.bump_stat("traded")
    result: dict[str, Any] = {"rarity": rarity, "progress": progress[0], "cost": TRADE_UP_COST}
    if progress[0] < TRADE_UP_COST:
        return result
    # fixed per rarity and trade number, so undo can't re-roll what you get
    target = _trade_target(state, rarity, seeded_rng(state, "trade", rarity, progress[1]))
    progress[0] = 0
    progress[1] += 1
    tile, sold = _place_seed(state, target, auto_plant, rng)
    state.discover(target, 1)
    result.update(gave=target, gave_tile=tile, gave_sold=sold)
    return result


def _trade_target(state: FarmState, rarity: str, rng: random.Random) -> str:
    """An unmastered species: the same rarity, sometimes the next one up. If
    that rarity is fully mastered, look upwards and then downwards."""
    order = list(RARITIES)
    i = order.index(rarity)
    if rng.random() < TRADE_UP_NEXT_RARITY_CHANCE and i + 1 < len(order):
        i += 1
    for j in [i, *range(i + 1, len(order)), *range(i - 1, -1, -1)]:
        pool = [s.id for s in species_in_rarity(order[j]) if not state.mastered(s.id)]
        if pool:
            return rng.choice(pool)
    raise GameError("every species is mastered")  # caller checks this first


def claim_packet(
    state: FarmState,
    *,
    day: int,
    deck_id: int,
    revlog_id: int | None = None,
    auto_plant: bool = False,
    rng: random.Random | None = None,
) -> list[str] | None:
    """Give the daily seed packet for clearing a deck, unless this deck has
    already paid out today or the daily limit is reached. Returns the seeds.
    The contents are fixed per deck and day, so undo can't re-roll them."""
    rng = rng or seeded_rng(state, "packet", day, deck_id)
    if state.daily.get("day") != day:
        state.daily = {"day": day, "decks": []}
    claimed = state.daily["decks"]
    if deck_id in claimed or len(claimed) >= PACKETS_PER_DAY:
        return None
    bonuses = trophy_bonuses(state)
    size = PACKET_SIZE + bonuses["packet_seeds"]  # Epic trophies add seeds
    boost = rare_boost_pct(state)
    seeds = [roll_species(rng, rare_boost_pct=boost) for _ in range(size - 1)]
    seeds.append(roll_species(rng, min_rarity=PACKET_GUARANTEED_RARITY, rare_boost_pct=boost))
    for species in seeds:
        grant_seed(
            state,
            species,
            revlog_id=revlog_id,
            auto_plant=auto_plant,
            rng=rng,
            packet_deck=deck_id,
        )
    claimed.append(deck_id)
    state.bump_stat("packets")
    return seeds


def revoke_reward(state: FarmState, reward: dict[str, Any]) -> bool:
    """Take back a seed after its review was undone. Best effort: if the seed
    has already been merged away there is nothing left to take."""
    trade = reward.get("trade")
    if trade:
        removed = True
        progress = state.trade.setdefault(trade["rarity"], [0, 0])
        state.bump_stat("traded", -1)
        if "gave" in trade:
            # this seed completed a trade: take back what the trade gave
            _take_back_seed(state, trade["gave"], trade.get("gave_tile"), trade.get("gave_sold", 0))
            progress[0] = TRADE_UP_COST - 1
            progress[1] = max(0, progress[1] - 1)
        else:
            progress[0] = max(0, progress[0] - 1)
    else:
        removed = _take_back_seed(
            state, reward["species"], reward.get("tile"), reward.get("sold", 0)
        )
    if removed:
        state.bump_stat("seeds_earned", -1)
    if reward in state.recent_rewards:
        state.recent_rewards.remove(reward)
    day = reward.get("day")
    if day is not None and state.review_days.get(day, 0) > 0:
        state.review_days[day] -= 1
    # undoing the review that cleared a deck makes its packet claimable again
    deck = reward.get("packet")
    claimed = state.daily.get("decks", [])
    if deck is not None and deck in claimed:
        claimed.remove(deck)
        state.bump_stat("packets", -1)
    return removed


def _take_back_seed(state: FarmState, species: str, tile: str | None, sold: int) -> bool:
    """Remove one seed that was handed out: its coins if it was sold, else
    from its tile, the bag, or any tile still holding that seed."""
    if sold:
        coins = min(sold, state.coins)
        state.coins -= coins
        state.bump_stat("coins_earned", -coins)
        state.bump_stat("auto_sold", -1)
        return True
    if tile and state.tiles.get(tile) == Plant(species, 1):
        del state.tiles[tile]
        return True
    if state.bag.get(species, 0) > 0:
        _take_from_bag(state, species)
        return True
    for key, plant in list(state.tiles.items()):
        if plant == Plant(species, 1):
            del state.tiles[key]
            return True
    return False


def ensure_started(state: FarmState, now_rid: int) -> None:
    """Remember when the add-on started paying out, so reviews from before
    it was installed don't flood the bag on first sync."""
    if state.start_rid is None:
        state.start_rid = now_rid
    if state.salt is None:
        state.salt = random.getrandbits(32)


def catch_up(
    state: FarmState,
    reviews: list[tuple[int, int, bool, int, int]],
    *,
    today: int,
    auto_plant: bool = False,
    rng: random.Random | None = None,
) -> list[str]:
    """Pay out reviews the add-on didn't see live (done on a phone, then
    synced). `reviews` is every eligible review of the last CATCH_UP_DAYS
    days as (revlog id, scheduler day, was mature, card id, answer number of
    that card). For each day, anything beyond the number already rewarded
    earns a seed, rolled exactly as it would have been live. Returns the seeds."""
    rng = rng or random  # only picks tiles for auto-plant
    by_day: dict[int, list[tuple[bool, int, int]]] = {}
    for rid, day, mature, card_id, answer_no in sorted(reviews):
        if state.start_rid is not None and rid < state.start_rid:
            continue
        by_day.setdefault(day, []).append((mature, card_id, answer_no))
    seeds = []
    for day, day_reviews in sorted(by_day.items()):
        done = state.review_days.get(day, 0)
        for mature, card_id, answer_no in day_reviews[done:]:
            seeds += reward_review(
                state,
                card_id,
                answer_no,
                mature=mature,
                auto_plant=auto_plant,
                review_day=day,
                rng=rng,
            )
    for day in [d for d in state.review_days if d <= today - CATCH_UP_DAYS]:
        del state.review_days[day]
    return seeds


# ---- player actions ----------------------------------------------------


def plant_from_bag(state: FarmState, species: str, tile: str) -> MoveResult:
    _check_tile(state, tile)
    if state.bag.get(species, 0) <= 0:
        raise GameError(f"no {species} seeds in the bag")
    target = state.tiles.get(tile)
    seed = Plant(species, 1)
    if target is None:
        _take_from_bag(state, species)
        state.tiles[tile] = seed
        return MoveResult("plant", tile)
    if target == seed:
        # dropping a seed on an identical seed merges straight away
        _take_from_bag(state, species)
        return _merge_into(state, tile, target)
    raise GameError("tile is occupied")


def plant_all(state: FarmState, rng: random.Random | None = None) -> int:
    """Fill empty tiles from the bag, rarest species first. Returns count."""
    rng = rng or random
    empty = state.empty_tiles()
    rng.shuffle(empty)
    rarity_rank = {r: i for i, r in enumerate(RARITIES)}
    order = sorted(
        state.bag, key=lambda s: -rarity_rank[SPECIES_BY_ID[s].rarity]
    )
    planted = 0
    for species in order:
        while state.bag.get(species, 0) > 0 and empty:
            _take_from_bag(state, species)
            state.tiles[empty.pop()] = Plant(species, 1)
            planted += 1
    return planted


def move(state: FarmState, src: str, dst: str) -> MoveResult:
    """Drag a plant from src to dst: move, merge, or swap."""
    _check_tile(state, src)
    _check_tile(state, dst)
    if src == dst:
        raise GameError("same tile")
    plant = state.tiles.get(src)
    if plant is None:
        raise GameError("nothing to move")
    target = state.tiles.get(dst)
    if target is None:
        state.tiles[dst] = state.tiles.pop(src)
        return MoveResult("move", dst)
    if can_merge(plant, target):
        del state.tiles[src]
        return _merge_into(state, dst, target)
    state.tiles[src], state.tiles[dst] = target, plant
    return MoveResult("swap", dst)


def can_merge(a: Plant, b: Plant) -> bool:
    return a == b and a.tier < MAX_TIER


def return_to_bag(state: FarmState, tile: str) -> None:
    """Pick a seed back up off the board (only tier-1 plants)."""
    _check_tile(state, tile)
    plant = state.tiles.get(tile)
    if plant is None or plant.tier != 1:
        raise GameError("only seeds can go back in the bag")
    if state.bag_full():
        raise GameError("the seed bag is full")
    del state.tiles[tile]
    state.bag[plant.species] = state.bag.get(plant.species, 0) + 1


# ---- economy -----------------------------------------------------------


def plant_price(state: FarmState, species: str, tier: int) -> int:
    base = RARITY_BASE_PRICE[SPECIES_BY_ID[species].rarity] * TIER_PRICE_MULTIPLIER[tier]
    factor = 1 + trophy_bonuses(state)["price_pct"] / 100
    if state.mastered(species):
        factor *= 1 + MASTERY_PRICE_BONUS
    return round(base * factor)


def sell_tile(state: FarmState, tile: str) -> dict[str, Any]:
    """Sell the plant on a tile at the market crate."""
    plant = _take_plant(state, tile=tile)
    return _sold(state, plant.species, plant.tier, tile)


def sell_barn(state: FarmState, index: int) -> dict[str, Any]:
    """Sell a plant stored in the barn."""
    plant = _take_plant(state, barn=index)
    return _sold(state, plant.species, plant.tier, None)


def sell_seed(state: FarmState, species: str) -> dict[str, Any]:
    """Sell one seed straight from the bag."""
    _check_species(species)
    if state.bag.get(species, 0) <= 0:
        raise GameError(f"no {species} seeds in the bag")
    _take_from_bag(state, species)
    return _sold(state, species, 1, None)


def undo_sale(state: FarmState) -> dict[str, Any]:
    """Buy back the most recent sale at the price it sold for."""
    sale = state.last_sale
    if not sale:
        raise GameError("nothing to undo")
    if state.coins < sale["coins"]:
        raise GameError("the coins from that sale are already spent")
    tile = sale.get("tile")
    if tile is not None and (tile in state.tiles or not state.in_bounds(tile)):
        tile = None  # its tile has been used since: return it to the bag / an empty tile
    if tile is None and (sale["tier"] > 1 or state.bag_full()):
        empty = state.empty_tiles()
        if not empty:
            raise GameError("no empty tile to put it back on")
        tile = empty[0]
    if tile is None:
        state.bag[sale["species"]] = state.bag.get(sale["species"], 0) + 1
    else:
        state.tiles[tile] = Plant(sale["species"], sale["tier"])
    state.coins -= sale["coins"]
    state.bump_stat("coins_earned", -sale["coins"])
    state.bump_stat("sold", -1)
    state.last_sale = None
    return {"kind": "unsell", "tile": tile, "coins": sale["coins"]}


def set_trade_up(state: FarmState, species: str, on: bool) -> dict[str, Any]:
    """Turn trading up of a species' new seeds on or off. Only for mastered
    species: once every stage is in the Almanac there is nothing left to
    discover, so their seeds can go towards plants that aren't finished yet."""
    _check_species(species)
    if on and not state.mastered(species):
        raise GameError("grow its golden crop first")
    if on:
        state.trade_up.add(species)
    else:
        state.trade_up.discard(species)
    return {"kind": "trade_up", "species": species, "on": on}


def place_trophy(
    state: FarmState, tile: str | None = None, barn: int | None = None
) -> dict[str, Any]:
    """Move a golden crop from the farm (or the barn) into the trophy garden."""
    if _peek_plant(state, tile=tile, barn=barn).tier != MAX_TIER:
        raise GameError("only golden crops can go in the trophy garden")
    plant = _take_plant(state, tile=tile, barn=barn)
    state.trophies[plant.species] = state.trophies.get(plant.species, 0) + 1
    state.last_sale = None  # prices may just have changed
    return {"kind": "trophy", "species": plant.species, "count": state.trophies[plant.species]}


def take_trophy(state: FarmState, species: str) -> dict[str, Any]:
    """Move a golden crop from the garden back onto the farm."""
    _check_species(species)
    if state.trophies.get(species, 0) <= 0:
        raise GameError("no such trophy on display")
    empty = state.empty_tiles()
    if not empty:
        raise GameError("no empty tile on the farm to put it on")
    state.trophies[species] -= 1
    if not state.trophies[species]:
        del state.trophies[species]
    state.tiles[empty[0]] = Plant(species, MAX_TIER)
    state.last_sale = None
    return {"kind": "untrophy", "species": species, "tile": empty[0]}


def next_bag_upgrade(state: FarmState) -> tuple[int, int] | None:
    """(new capacity, price) of the next seed bag upgrade, or None at max."""
    for capacity, price in BAG_UPGRADES:
        if capacity > state.bag_capacity:
            return capacity, price
    return None


def upgrade_bag(state: FarmState) -> dict[str, Any]:
    nxt = next_bag_upgrade(state)
    if nxt is None:
        raise GameError("the seed bag is already as big as it gets")
    capacity, price = nxt
    if state.coins < price:
        raise GameError(f"need {price} coins")
    state.coins -= price
    state.bag_capacity = capacity
    state.bump_stat("coins_spent", price)
    state.last_sale = None  # its coins may be what paid for this
    return {"kind": "bag_upgrade", "capacity": capacity, "coins": price}


def next_expansion(state: FarmState) -> tuple[int, int] | None:
    """(new side length, price) of the next farm expansion, or None at max."""
    for size, price in EXPANSIONS:
        if size > state.width:
            return size, price
    return None


def expand(state: FarmState) -> dict[str, Any]:
    """Buy the next expansion: the farm grows by a row and a column."""
    nxt = next_expansion(state)
    if nxt is None:
        raise GameError("the farm is already as big as it gets")
    size, price = nxt
    if state.coins < price:
        raise GameError(f"need {price} coins")
    state.coins -= price
    state.width = state.height = size
    state.bump_stat("coins_spent", price)
    state.last_sale = None  # its coins may be what paid for this
    return {"kind": "expand", "size": size, "coins": price}


def _auto_sell_seed(state: FarmState, species: str) -> int:
    price = plant_price(state, species, 1)
    state.coins += price
    state.bump_stat("coins_earned", price)
    state.bump_stat("auto_sold")
    return price


def _sold(state: FarmState, species: str, tier: int, tile: str | None) -> dict[str, Any]:
    price = plant_price(state, species, tier)
    state.coins += price
    state.bump_stat("coins_earned", price)
    state.bump_stat("sold")
    state.last_sale = {"species": species, "tier": tier, "tile": tile, "coins": price}
    return {"kind": "sell", "tile": tile, "species": species, "tier": tier, "coins": price}


# ---- farmer level (M4) -------------------------------------------------


def gain_xp(state: FarmState, amount: int) -> dict[str, Any]:
    """Add XP. Returns {"xp": amount} plus, on a level-up, {"level": new
    level, "level_coins": coins paid, "unlocks": [what opened up]}."""
    before = state.level()
    state.xp += amount
    after = state.level()
    out: dict[str, Any] = {"xp": amount}
    if after == before:
        return out
    coins = sum(LEVEL_UP_COINS * lvl for lvl in range(before + 1, after + 1))
    state.coins += coins
    state.bump_stat("coins_earned", coins)
    unlocks = [name for name, need, _ in BUILDINGS.values() if before < need <= after]
    if order_slots(state, after) > order_slots(state, before):
        unlocks.append(f"{order_slots(state, after)} orders a day")
    out.update(level=after, level_coins=coins, unlocks=unlocks)
    day = state.orders.get("day")
    if day is not None:
        refresh_orders(state, day)  # a bigger board fills straight away
    return out


# ---- orders board (M4) -------------------------------------------------


def order_slots(state: FarmState, level: int | None = None) -> int:
    level = state.level() if level is None else level
    return max(slots for need, slots in ORDER_SLOTS if level >= need)


def refresh_orders(state: FarmState, day: int) -> bool:
    """Bring the orders board up to date: a new set every day, and new slots
    as the farmer levels up. Returns True if anything changed. Orders are
    rolled from (salt, day, slot), so they don't change if you look twice."""
    changed = False
    if state.orders.get("day") != day:
        state.orders = {"day": day, "list": []}
        changed = True
    orders = state.orders["list"]
    while len(orders) < order_slots(state):
        orders.append(_new_order(state, day, len(orders)))
        changed = True
    return changed


def _new_order(state: FarmState, day: int, slot: int) -> dict[str, Any]:
    rng = seeded_rng(state, "order", day, slot)
    level = state.level()
    # only plants you've found, mostly common ones
    known = [s for s in SPECIES if state.almanac.get(s.id)] or species_in_rarity("common")
    lines = 1
    if level >= 2 and rng.random() < 0.5:
        lines += 1
    if level >= 5 and rng.random() < 0.4:
        lines += 1
    top = min(ORDER_MAX_TIER, 2 + level // 2)
    want = []
    pool = list(known)
    for _ in range(min(lines, len(pool))):
        sp = rng.choices(pool, weights=[RARITIES[s.rarity][1] for s in pool])[0]
        pool.remove(sp)
        hi = max(2, min(top, state.almanac.get(sp.id, 0) + 1))
        tier = rng.randint(2, hi)
        count = 2 if tier <= 4 and rng.random() < 0.4 else 1
        want.append([sp.id, tier, count, 0])
    taken = {o["who"] for o in state.orders.get("list", [])}
    who = rng.choice([v for v in VILLAGERS if v not in taken] or list(VILLAGERS))
    return {"who": who, "want": want, "done": False}


def order_reward(order: dict[str, Any]) -> tuple[int, int]:
    """(coins, xp) an order pays when it's complete."""
    coins = xp = 0
    for species, tier, count, _got in order["want"]:
        base = RARITY_BASE_PRICE[SPECIES_BY_ID[species].rarity] * TIER_PRICE_MULTIPLIER[tier]
        coins += ORDER_COIN_FACTOR * base * count
        xp += ORDER_XP_PER_TIER * tier * count
    return coins, xp


def deliver(
    state: FarmState, order: int, *, tile: str | None = None, barn: int | None = None
) -> dict[str, Any]:
    """Hand one plant (from a tile or the barn) to an order. Orders can be
    filled bit by bit; the last plant pays the reward."""
    o = _order(state, order)
    plant = _peek_plant(state, tile=tile, barn=barn)
    line = _open_line(o, plant)
    if line is None:
        raise GameError("this order doesn't need that")
    _take_plant(state, tile=tile, barn=barn)
    line[3] += 1
    state.bump_stat("delivered")
    out = {"kind": "deliver", "order": order, "species": plant.species, "tier": plant.tier}
    out.update(_finish_order(state, o))
    return out


def fill_order(state: FarmState, order: int) -> dict[str, Any]:
    """Deliver everything the order still needs that's on the farm or in the
    barn."""
    o = _order(state, order)
    count = 0
    for key in sorted(state.tiles):
        line = _open_line(o, state.tiles[key])
        if line is not None:
            del state.tiles[key]
            line[3] += 1
            count += 1
    for i in range(len(state.barn) - 1, -1, -1):
        line = _open_line(o, state.barn[i])
        if line is not None:
            del state.barn[i]
            line[3] += 1
            count += 1
    if not count:
        raise GameError("nothing on the farm that this order needs")
    state.bump_stat("delivered", count)
    out = {"kind": "deliver", "order": order, "count": count}
    out.update(_finish_order(state, o))
    return out


def _order(state: FarmState, index: Any) -> dict[str, Any]:
    orders = state.orders.get("list", [])
    if not isinstance(index, int) or not 0 <= index < len(orders):
        raise GameError(f"no order {index!r}")
    if orders[index]["done"]:
        raise GameError("that order is already done")
    return orders[index]


def _open_line(order: dict[str, Any], plant: Plant) -> list[Any] | None:
    for line in order["want"]:
        if line[0] == plant.species and line[1] == plant.tier and line[3] < line[2]:
            return line
    return None


def _finish_order(state: FarmState, order: dict[str, Any]) -> dict[str, Any]:
    if any(got < count for _sp, _t, count, got in order["want"]):
        return {}
    coins, xp = order_reward(order)
    order["done"] = True
    state.coins += coins
    state.bump_stat("coins_earned", coins)
    state.bump_stat("orders")
    return {"done": True, "coins": coins, **gain_xp(state, xp)}


# ---- buildings (M4) ----------------------------------------------------


def next_building(state: FarmState, building: str) -> tuple[int, int] | None:
    """(value at the next level, price) for a building, or None at max."""
    levels = BUILDINGS[building][2]
    have = state.buildings.get(building, 0)
    return levels[have] if have < len(levels) else None


def build(state: FarmState, building: str) -> dict[str, Any]:
    """Build a building, or upgrade it to its next level."""
    if building not in BUILDINGS:
        raise GameError(f"unknown building {building!r}")
    name, need, _levels = BUILDINGS[building]
    if state.level() < need:
        raise GameError(f"reach farmer level {need} first")
    nxt = next_building(state, building)
    if nxt is None:
        raise GameError(f"the {name.lower()} is already as big as it gets")
    value, price = nxt
    if state.coins < price:
        raise GameError(f"need {price} coins")
    state.coins -= price
    state.buildings[building] = state.buildings.get(building, 0) + 1
    state.bump_stat("coins_spent", price)
    state.last_sale = None  # its coins may be what paid for this
    return {
        "kind": "build",
        "building": building,
        # the building's new level ("level" alone means a farmer level-up)
        "building_level": state.buildings[building],
        "value": value,
        "coins": price,
    }


def store_in_barn(state: FarmState, tile: str) -> dict[str, Any]:
    """Move a plant off the board into a free barn slot."""
    _peek_plant(state, tile=tile)
    if not state.barn_slots():
        raise GameError("build a barn first")
    if len(state.barn) >= state.barn_slots():
        raise GameError("the barn is full")
    state.barn.append(_take_plant(state, tile=tile))
    return {"kind": "store", "slot": len(state.barn) - 1}


def take_from_barn(state: FarmState, index: int, tile: str) -> MoveResult:
    """Put a barn plant on a tile: onto empty soil, merged into an identical
    plant, or swapped with a different one (which goes into the barn)."""
    plant = _peek_plant(state, barn=index)
    _check_tile(state, tile)
    target = state.tiles.get(tile)
    if target is None:
        del state.barn[index]
        state.tiles[tile] = plant
        return MoveResult("plant", tile)
    if can_merge(plant, target):
        del state.barn[index]
        return _merge_into(state, tile, target)
    state.barn[index], state.tiles[tile] = target, plant
    return MoveResult("swap", tile)


# ---- internals ---------------------------------------------------------


def _peek_plant(state: FarmState, *, tile: str | None = None, barn: Any = None) -> Plant:
    """The plant on a tile or in a barn slot (exactly one must be given)."""
    if (tile is None) == (barn is None):
        raise GameError("say where the plant is")
    if barn is not None:
        if not isinstance(barn, int) or not 0 <= barn < len(state.barn):
            raise GameError(f"no barn slot {barn!r}")
        return state.barn[barn]
    _check_tile(state, tile)
    plant = state.tiles.get(tile)
    if plant is None:
        raise GameError("there's no plant there")
    return plant


def _take_plant(state: FarmState, *, tile: str | None = None, barn: Any = None) -> Plant:
    plant = _peek_plant(state, tile=tile, barn=barn)
    if barn is not None:
        del state.barn[barn]
    else:
        del state.tiles[tile]
    return plant



def _merge_into(state: FarmState, tile: str, target: Plant) -> MoveResult:
    merged = Plant(target.species, target.tier + 1)
    state.tiles[tile] = merged
    state.bump_stat("merges")
    xp = gain_xp(state, merged.tier - 1)
    new = state.discover(merged.species, merged.tier)
    bonus = 0
    if merged.tier == MAX_TIER:
        state.bump_stat("golden_crops")
        if new:  # first golden crop of this species: mastered
            bonus = MASTERY_BONUS * RARITY_BASE_PRICE[SPECIES_BY_ID[merged.species].rarity]
            state.coins += bonus
            state.bump_stat("coins_earned", bonus)
    return MoveResult("merge", tile, new_discovery=new, coins=bonus, xp=xp)


def _take_from_bag(state: FarmState, species: str) -> None:
    state.bag[species] -= 1
    if not state.bag[species]:
        del state.bag[species]


def _check_species(species: str) -> None:
    if species not in SPECIES_BY_ID:
        raise GameError(f"unknown species {species!r}")


def _check_tile(state: FarmState, key: str) -> None:
    try:
        ok = state.in_bounds(key)
    except (ValueError, AttributeError):
        ok = False
    if not ok:
        raise GameError(f"bad tile {key!r}")
