import random
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "anki_farm"))

from game import actions, rules, settings  # noqa: E402
from game.catalog import (  # noqa: E402
    BAG_START,
    BAG_UPGRADES,
    BUILDINGS,
    EXPANSIONS,
    LEVEL_UP_COINS,
    MASTERY_BONUS,
    MAX_TIER,
    ORDER_COIN_FACTOR,
    ORDER_MAX_TIER,
    ORDER_XP_PER_TIER,
    PACKET_SIZE,
    PACKETS_PER_DAY,
    RARITY_BASE_PRICE,
    SPECIES_BY_ID,
    TIER_PRICE_MULTIPLIER,
    TRADE_UP_COST,
)
from game.state import FarmState, Plant, level_for_xp, xp_for_level  # noqa: E402


class RewardTests(unittest.TestCase):
    def test_seed_goes_to_bag_by_default(self):
        s = FarmState()
        tile = rules.grant_seed(s, "wheat", revlog_id=1)
        self.assertIsNone(tile)
        self.assertEqual(s.bag, {"wheat": 1})
        self.assertEqual(s.almanac, {"wheat": 1})

    def test_auto_plant_uses_empty_tile_then_bag(self):
        s = FarmState(width=1, height=1)
        self.assertEqual(rules.grant_seed(s, "wheat", auto_plant=True), "0,0")
        self.assertIsNone(rules.grant_seed(s, "wheat", auto_plant=True))
        self.assertEqual(s.bag, {"wheat": 1})

    def test_revoke_from_bag_and_tile(self):
        s = FarmState()
        rules.grant_seed(s, "corn", revlog_id=1)
        rules.grant_seed(s, "corn", revlog_id=2, auto_plant=True, rng=random.Random(0))
        r1, r2 = s.recent_rewards
        self.assertTrue(rules.revoke_reward(s, r2))
        self.assertEqual(s.tiles, {})
        self.assertTrue(rules.revoke_reward(s, r1))
        self.assertEqual(s.bag, {})
        self.assertEqual(s.recent_rewards, [])

    def test_revoke_after_merge_is_best_effort(self):
        s = FarmState()
        rules.grant_seed(s, "corn", revlog_id=1)
        rules.grant_seed(s, "corn", revlog_id=2)
        rules.plant_from_bag(s, "corn", "0,0")
        rules.plant_from_bag(s, "corn", "0,0")  # merges into a sprout
        self.assertFalse(rules.revoke_reward(s, s.recent_rewards[0]))
        self.assertEqual(s.tiles["0,0"], Plant("corn", 2))

    def test_rarity_distribution_is_roughly_right(self):
        rng = random.Random(42)
        counts = Counter(
            SPECIES_BY_ID[rules.roll_species(rng)].rarity for _ in range(20000)
        )
        self.assertAlmostEqual(counts["common"] / 20000, 0.60, delta=0.02)
        self.assertGreater(counts["legendary"], 0)

    def test_mature_boost_shifts_rarity(self):
        rng = random.Random(1)
        normal = sum(rules.roll_rarity(rng) != "common" for _ in range(20000))
        boosted = sum(rules.roll_rarity(rng, mature=True) != "common" for _ in range(20000))
        self.assertGreater(boosted, normal)


class EarnsSeedTests(unittest.TestCase):
    """Only answers that complete a card earn a seed."""

    def earns(self, ease=3, review_type=1, ivl=5, time_ms=4000):
        return rules.earns_seed(
            ease=ease, review_type=review_type, ivl=ivl, time_ms=time_ms, min_ms=1500
        )

    def test_passed_review(self):
        self.assertTrue(self.earns())

    def test_graduating_new_card(self):
        self.assertTrue(self.earns(review_type=0, ivl=1))

    def test_learning_step_earns_nothing(self):
        self.assertFalse(self.earns(review_type=0, ivl=-600))  # next step in 10 min

    def test_lapse_into_relearning_earns_nothing(self):
        self.assertFalse(self.earns(ease=1, review_type=1, ivl=-600))

    def test_relearned_card_back_in_review(self):
        self.assertTrue(self.earns(review_type=2, ivl=1))

    def test_every_button_is_equal_when_it_completes(self):
        for ease in (1, 2, 3, 4):
            self.assertTrue(self.earns(ease=ease, ivl=3))

    def test_too_fast_or_manual(self):
        self.assertFalse(self.earns(time_ms=800))
        self.assertFalse(self.earns(ease=0, review_type=4))  # manual reschedule
        self.assertFalse(self.earns(review_type=3, ivl=0))  # filtered-deck preview


class NoRerollTests(unittest.TestCase):
    """Ctrl+Z and answering again must give the same seed."""

    def test_same_card_same_answer_same_seed(self):
        s = FarmState(salt=1234)
        first = [rules.roll_species(rules.review_rng(s, 42, 7)) for _ in range(3)]
        self.assertEqual(len(set(first)), 1)

    def test_rolls_vary_between_cards_and_answers(self):
        s = FarmState(salt=1234)
        rolls = {rules.roll_species(rules.review_rng(s, cid, n)) for cid in range(40) for n in (1, 2)}
        self.assertGreater(len(rolls), 5)

    def test_salt_is_created_once_and_saved(self):
        s = FarmState()
        rules.ensure_started(s, now_rid=1)
        salt = s.salt
        self.assertIsNotNone(salt)
        rules.ensure_started(s, now_rid=2)
        self.assertEqual(s.salt, salt)
        self.assertEqual(FarmState.from_dict(s.to_dict()).salt, salt)

    def test_undo_then_answer_again(self):
        s = FarmState(salt=99)
        roll = lambda: rules.roll_species(rules.review_rng(s, 5, 3))  # noqa: E731
        species = roll()
        rules.grant_seed(s, species, revlog_id=1000)
        rules.revoke_reward(s, s.recent_rewards[-1])  # Ctrl+Z
        again = roll()  # same card, same answer number after the undo
        self.assertEqual(again, species)

    def test_packet_is_fixed_per_deck_and_day(self):
        a = rules.claim_packet(FarmState(salt=7), day=3, deck_id=11)
        b = rules.claim_packet(FarmState(salt=7), day=3, deck_id=11)
        self.assertEqual(a, b)

    def test_phone_catch_up_rolls_like_live(self):
        live = FarmState(salt=5, start_rid=0)
        species = rules.roll_species(rules.review_rng(live, 77, 4))
        phone = FarmState(salt=5, start_rid=0)
        self.assertEqual(rules.catch_up(phone, [(500, 10, False, 77, 4)], today=10), [species])


class PacketTests(unittest.TestCase):
    def test_packet_once_per_deck_per_day(self):
        s = FarmState()
        seeds = rules.claim_packet(s, day=100, deck_id=1, revlog_id=9, rng=random.Random(3))
        self.assertEqual(len(seeds), PACKET_SIZE)
        self.assertEqual(s.bag_total(), PACKET_SIZE)
        self.assertIsNone(rules.claim_packet(s, day=100, deck_id=1))
        self.assertIsNotNone(rules.claim_packet(s, day=101, deck_id=1))

    def test_packet_has_a_rare_or_better(self):
        rng = random.Random(7)
        for day in range(200):
            seeds = rules.claim_packet(FarmState(), day=day, deck_id=1, rng=rng)
            self.assertIn(SPECIES_BY_ID[seeds[-1]].rarity, ("rare", "epic", "legendary"))

    def test_daily_packet_limit(self):
        s = FarmState()
        for deck in range(PACKETS_PER_DAY):
            self.assertIsNotNone(rules.claim_packet(s, day=5, deck_id=deck))
        self.assertIsNone(rules.claim_packet(s, day=5, deck_id=99))

    def test_undo_takes_packet_back_and_reopens_it(self):
        s = FarmState()
        rules.claim_packet(s, day=5, deck_id=1, revlog_id=42)
        for reward in [r for r in s.recent_rewards if r["rid"] == 42]:
            rules.revoke_reward(s, reward)
        self.assertEqual(s.bag, {})
        self.assertEqual(s.stats.get("packets"), 0)
        self.assertIsNotNone(rules.claim_packet(s, day=5, deck_id=1))

    def test_packet_state_survives_save(self):
        s = FarmState()
        rules.claim_packet(s, day=5, deck_id=1)
        again = FarmState.from_dict(s.to_dict())
        self.assertIsNone(rules.claim_packet(again, day=5, deck_id=1))


class CatchUpTests(unittest.TestCase):
    """Reviews done on a phone arrive later through sync."""

    def test_phone_reviews_earn_seeds_once(self):
        s = FarmState(start_rid=0)
        phone = [(100 + i, 10, False, 100 + i, 1) for i in range(5)]
        self.assertEqual(len(rules.catch_up(s, phone, today=10)), 5)
        self.assertEqual(rules.catch_up(s, phone, today=10), [])
        self.assertEqual(s.bag_total(), 5)

    def test_desktop_reviews_are_not_paid_twice(self):
        s = FarmState(start_rid=0)
        rules.grant_seed(s, "corn", revlog_id=500, review_day=10)  # live, desktop
        reviews = [(500, 10, False, 500, 1), (90, 10, False, 90, 1), (91, 10, False, 91, 1)]  # + 2 from phone
        self.assertEqual(len(rules.catch_up(s, reviews, today=10)), 2)
        self.assertEqual(s.bag_total(), 3)

    def test_late_sync_from_earlier_day(self):
        s = FarmState(start_rid=0)
        rules.grant_seed(s, "corn", revlog_id=900, review_day=11)
        # phone reviews from yesterday only sync today
        reviews = [(800, 10, False, 800, 1), (801, 10, True, 801, 1), (900, 11, False, 900, 1)]
        self.assertEqual(len(rules.catch_up(s, reviews, today=11)), 2)

    def test_reviews_before_install_ignored(self):
        s = FarmState()
        rules.ensure_started(s, now_rid=1000)
        rules.ensure_started(s, now_rid=5000)  # only the first call counts
        reviews = [(999, 10, False, 999, 1), (1000, 10, False, 1000, 1)]
        self.assertEqual(len(rules.catch_up(s, reviews, today=10)), 1)

    def test_undo_of_live_review_frees_the_count(self):
        s = FarmState(start_rid=0)
        rules.grant_seed(s, "corn", revlog_id=5, review_day=10)
        rules.revoke_reward(s, s.recent_rewards[0])
        self.assertEqual(s.review_days.get(10), 0)
        self.assertEqual(rules.catch_up(s, [], today=10), [])

    def test_old_days_pruned(self):
        s = FarmState(start_rid=0, review_days={1: 4, 50: 2})
        rules.catch_up(s, [], today=50)
        self.assertEqual(s.review_days, {50: 2})

    def test_round_trip_keeps_counts(self):
        s = FarmState(start_rid=7, review_days={10: 3})
        again = FarmState.from_dict(s.to_dict())
        self.assertEqual((again.start_rid, again.review_days), (7, {10: 3}))


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.s = FarmState()

    def test_merge_two_identical(self):
        self.s.tiles = {"0,0": Plant("tomato", 3), "1,0": Plant("tomato", 3)}
        result = rules.move(self.s, "0,0", "1,0")
        self.assertEqual(result.kind, "merge")
        self.assertTrue(result.new_discovery)
        self.assertEqual(self.s.tiles, {"1,0": Plant("tomato", 4)})
        self.assertEqual(self.s.almanac["tomato"], 4)

    def test_different_plants_swap(self):
        self.s.tiles = {"0,0": Plant("tomato", 3), "1,0": Plant("tomato", 2)}
        self.assertEqual(rules.move(self.s, "0,0", "1,0").kind, "swap")
        self.assertEqual(self.s.tiles["0,0"], Plant("tomato", 2))

    def test_golden_crops_do_not_merge(self):
        self.s.tiles = {"0,0": Plant("corn", MAX_TIER), "1,0": Plant("corn", MAX_TIER)}
        self.assertEqual(rules.move(self.s, "0,0", "1,0").kind, "swap")

    def test_move_to_empty(self):
        self.s.tiles = {"0,0": Plant("corn", 1)}
        self.assertEqual(rules.move(self.s, "0,0", "4,4").kind, "move")
        self.assertEqual(list(self.s.tiles), ["4,4"])

    def test_out_of_bounds_rejected(self):
        self.s.tiles = {"0,0": Plant("corn", 1)}
        for bad in ("5,0", "-1,0", "nonsense", ""):
            with self.assertRaises(rules.GameError):
                rules.move(self.s, "0,0", bad)

    def test_plant_needs_seed_in_bag(self):
        with self.assertRaises(rules.GameError):
            rules.plant_from_bag(self.s, "corn", "0,0")

    def test_plant_all_fills_board(self):
        self.s = FarmState(width=2, height=2)
        self.s.bag = {"corn": 3, "coffee": 2}
        self.assertEqual(rules.plant_all(self.s, random.Random(0)), 4)
        self.assertEqual(self.s.bag, {"corn": 1})  # rarest planted first

    def test_return_seed_to_bag(self):
        self.s.tiles = {"0,0": Plant("corn", 1), "1,0": Plant("corn", 2)}
        rules.return_to_bag(self.s, "0,0")
        self.assertEqual(self.s.bag, {"corn": 1})
        with self.assertRaises(rules.GameError):
            rules.return_to_bag(self.s, "1,0")

    def test_full_chain_to_golden_takes_64_seeds(self):
        s = FarmState(width=8, height=8)
        s.bag = {"wheat": 64}
        rules.plant_all(s)
        while len(s.tiles) > 1:
            by_tier = {}
            for key, p in sorted(s.tiles.items()):
                if p.tier in by_tier:
                    rules.move(s, key, by_tier.pop(p.tier))
                    break
                by_tier[p.tier] = key
        self.assertEqual(list(s.tiles.values()), [Plant("wheat", MAX_TIER)])
        self.assertEqual(s.stats["golden_crops"], 1)


class EconomyTests(unittest.TestCase):
    def test_merging_always_raises_value(self):
        for tier in range(1, MAX_TIER):
            self.assertGreater(TIER_PRICE_MULTIPLIER[tier + 1], 2 * TIER_PRICE_MULTIPLIER[tier])

    def test_sell_plant_and_seed(self):
        s = FarmState(tiles={"0,0": Plant("tomato", 3)}, bag={"corn": 2})
        sold = rules.sell_tile(s, "0,0")
        self.assertEqual(sold["coins"], RARITY_BASE_PRICE["uncommon"] * TIER_PRICE_MULTIPLIER[3])
        rules.sell_seed(s, "corn")
        self.assertEqual(s.coins, 14 + 1)
        self.assertEqual((s.tiles, s.bag), ({}, {"corn": 1}))
        with self.assertRaises(rules.GameError):
            rules.sell_tile(s, "0,0")

    def test_undo_sale_puts_plant_back(self):
        s = FarmState(tiles={"2,2": Plant("rose", 5)})
        rules.sell_tile(s, "2,2")
        rules.undo_sale(s)
        self.assertEqual((s.tiles, s.coins, s.last_sale), ({"2,2": Plant("rose", 5)}, 0, None))
        with self.assertRaises(rules.GameError):
            rules.undo_sale(s)  # only once

    def test_undo_sale_when_tile_reused(self):
        s = FarmState(tiles={"0,0": Plant("rose", 4)}, bag={"corn": 1})
        rules.sell_tile(s, "0,0")
        rules.plant_from_bag(s, "corn", "0,0")
        rules.undo_sale(s)
        self.assertEqual(s.tiles["0,0"], Plant("corn", 1))
        self.assertIn(Plant("rose", 4), s.tiles.values())

    def test_undo_seed_sale_returns_to_bag(self):
        s = FarmState(bag={"corn": 1})
        rules.sell_seed(s, "corn")
        rules.undo_sale(s)
        self.assertEqual(s.bag, {"corn": 1})

    def test_expansion_path(self):
        s = FarmState(coins=10_000, tiles={"4,4": Plant("corn", 2)})
        sizes = []
        while rules.next_expansion(s):
            sizes.append(rules.expand(s)["size"])
        self.assertEqual(sizes, [size for size, _ in EXPANSIONS])
        self.assertEqual(s.coins, 10_000 - sum(p for _, p in EXPANSIONS))
        self.assertEqual(s.tiles, {"4,4": Plant("corn", 2)})  # plants stay put
        self.assertTrue(s.in_bounds("7,7"))
        with self.assertRaises(rules.GameError):
            rules.expand(s)

    def test_expansion_needs_coins(self):
        s = FarmState(coins=EXPANSIONS[0][1] - 1)
        with self.assertRaises(rules.GameError):
            rules.expand(s)
        self.assertEqual(s.width, 5)

    def test_mastery_bonus_once_and_price_boost(self):
        s = FarmState(tiles={"0,0": Plant("corn", 6), "1,0": Plant("corn", 6)})
        before = rules.plant_price(s, "corn", 5)
        result = rules.move(s, "0,0", "1,0")
        self.assertEqual(result.coins, MASTERY_BONUS * RARITY_BASE_PRICE["common"])
        self.assertTrue(s.mastered("corn"))
        self.assertGreater(rules.plant_price(s, "corn", 5), before)
        # a second golden corn pays no bonus
        s.tiles.update({"2,0": Plant("corn", 6), "3,0": Plant("corn", 6)})
        self.assertEqual(rules.move(s, "2,0", "3,0").coins, 0)

    def test_coins_survive_save(self):
        s = FarmState(coins=42, tiles={"0,0": Plant("rose", 2)})
        rules.sell_tile(s, "0,0")
        again = FarmState.from_dict(s.to_dict())
        self.assertEqual((again.coins, again.last_sale), (s.coins, s.last_sale))


class SeedBagTests(unittest.TestCase):
    def full_bag(self, **kw):
        return FarmState(bag={"corn": BAG_START}, **kw)

    def test_full_bag_sells_new_seeds(self):
        s = self.full_bag()
        tile = rules.grant_seed(s, "rose", revlog_id=7)
        self.assertIsNone(tile)
        self.assertEqual(s.bag, {"corn": BAG_START})  # not added
        self.assertEqual(s.coins, rules.plant_price(s, "rose", 1))
        self.assertEqual(s.almanac.get("rose"), 1)  # still discovered
        self.assertEqual(s.recent_rewards[-1]["sold"], s.coins)

    def test_auto_plant_still_uses_empty_tiles_first(self):
        s = self.full_bag()
        self.assertEqual(rules.grant_seed(s, "rose", auto_plant=True, rng=random.Random(1)) is not None, True)
        self.assertEqual(s.coins, 0)

    def test_undo_of_auto_sold_seed_takes_coins(self):
        s = self.full_bag()
        rules.grant_seed(s, "rose", revlog_id=7)
        self.assertTrue(rules.revoke_reward(s, s.recent_rewards[-1]))
        self.assertEqual((s.coins, s.bag), (0, {"corn": BAG_START}))

    def test_cannot_pick_seed_up_into_full_bag(self):
        s = self.full_bag(tiles={"0,0": Plant("rose", 1)})
        with self.assertRaises(rules.GameError):
            rules.return_to_bag(s, "0,0")
        self.assertIn("0,0", s.tiles)

    def test_undo_seed_sale_into_full_bag_goes_to_a_tile(self):
        s = FarmState(bag={"corn": BAG_START})
        rules.sell_seed(s, "corn")
        s.bag["corn"] += 1  # bag filled up again meanwhile
        rules.undo_sale(s)
        self.assertEqual(list(s.tiles.values()), [Plant("corn", 1)])

    def test_upgrade_path(self):
        s = FarmState(coins=10_000)
        caps = []
        while rules.next_bag_upgrade(s):
            caps.append(rules.upgrade_bag(s)["capacity"])
        self.assertEqual(caps, [c for c, _ in BAG_UPGRADES])
        self.assertEqual(s.coins, 10_000 - sum(p for _, p in BAG_UPGRADES))
        with self.assertRaises(rules.GameError):
            rules.upgrade_bag(s)

    def test_upgrade_needs_coins(self):
        s = FarmState(coins=BAG_UPGRADES[0][1] - 1)
        with self.assertRaises(rules.GameError):
            rules.upgrade_bag(s)
        self.assertEqual(s.bag_capacity, BAG_START)

    def test_bag_upgrades_cheaper_than_field(self):
        for (_cap, bag_price), (_size, field_price) in zip(BAG_UPGRADES, EXPANSIONS):
            self.assertLess(bag_price, field_price)

    def test_old_saves_keep_oversized_bag(self):
        s = FarmState.from_dict({"bag": {"corn": 45}})  # saved before the cap existed
        self.assertEqual((s.bag_total(), s.bag_capacity), (45, BAG_START))
        rules.grant_seed(s, "corn")
        self.assertEqual(s.bag_total(), 45)  # nothing lost, nothing added

    def test_capacity_survives_save(self):
        s = FarmState(coins=500)
        rules.upgrade_bag(s)
        self.assertEqual(FarmState.from_dict(s.to_dict()).bag_capacity, BAG_UPGRADES[0][0])


class TradeUpTests(unittest.TestCase):
    """Seeds of a mastered plant can be traded for unmastered ones."""

    def farm(self, **kw):
        s = FarmState(almanac={"corn": MAX_TIER}, salt=11, **kw)
        rules.set_trade_up(s, "corn", True)
        return s

    def test_only_mastered_plants(self):
        s = FarmState(almanac={"corn": MAX_TIER - 1})
        with self.assertRaises(rules.GameError):
            rules.set_trade_up(s, "corn", True)
        self.assertEqual(s.trade_up, set())

    def test_three_seeds_become_one_unmastered_seed(self):
        s = self.farm()
        infos = []
        for rid in (1, 2, 3):
            info = {}
            self.assertIsNone(rules.grant_seed(s, "corn", revlog_id=rid, info=info))
            infos.append(info["trade"])
        self.assertEqual([t["progress"] for t in infos], [1, 2, TRADE_UP_COST])
        self.assertNotIn("gave", infos[1])
        got = infos[2]["gave"]
        self.assertNotEqual(got, "corn")
        self.assertFalse(s.mastered(got))
        self.assertIn(SPECIES_BY_ID[got].rarity, ("common", "uncommon"))  # same or next
        self.assertEqual(s.bag, {got: 1})  # the corn itself never reaches the bag
        self.assertEqual(s.coins, 0)
        self.assertEqual(s.trade["common"], [0, 1])

    def test_rarities_count_separately(self):
        s = FarmState(almanac={"corn": MAX_TIER, "lemon": MAX_TIER}, salt=1)
        rules.set_trade_up(s, "corn", True)
        rules.set_trade_up(s, "lemon", True)
        rules.grant_seed(s, "corn")
        rules.grant_seed(s, "corn")
        rules.grant_seed(s, "lemon")  # an epic must not finish the common trade
        self.assertEqual(s.bag, {})
        self.assertEqual((s.trade["common"][0], s.trade["epic"][0]), (2, 1))

    def test_other_plants_and_owned_seeds_unaffected(self):
        s = self.farm(bag={"corn": 4})
        rules.grant_seed(s, "rose")
        self.assertEqual(s.bag, {"corn": 4, "rose": 1})

    def test_skips_fully_mastered_rarities(self):
        commons = {sp: MAX_TIER for sp, v in SPECIES_BY_ID.items() if v.rarity == "common"}
        uncommons = {sp: MAX_TIER for sp, v in SPECIES_BY_ID.items() if v.rarity == "uncommon"}
        s = FarmState(almanac={**commons, **uncommons}, salt=3)
        rules.set_trade_up(s, "corn", True)
        for _ in range(TRADE_UP_COST):
            rules.grant_seed(s, "corn")
        (got,) = s.bag
        self.assertEqual(SPECIES_BY_ID[got].rarity, "rare")  # next rarity with work left

    def test_everything_mastered_sells_instead(self):
        s = FarmState(almanac={sp: MAX_TIER for sp in SPECIES_BY_ID})
        rules.set_trade_up(s, "corn", True)
        info = {}
        rules.grant_seed(s, "corn", info=info)
        self.assertEqual(info, {"sold": rules.plant_price(s, "corn", 1)})
        self.assertEqual(s.coins, info["sold"])

    def test_result_goes_through_normal_placement(self):
        s = self.farm(bag={"rose": BAG_START})  # bag full
        for _ in range(TRADE_UP_COST):
            rules.grant_seed(s, "corn")
        self.assertEqual(s.bag, {"rose": BAG_START})
        self.assertGreater(s.coins, 0)  # the traded-for seed was sold, bag-full rule

    def test_undo_of_partial_trade(self):
        s = self.farm()
        rules.grant_seed(s, "corn", revlog_id=1)
        rules.grant_seed(s, "corn", revlog_id=2)
        rules.revoke_reward(s, s.recent_rewards[-1])
        self.assertEqual(s.trade["common"], [1, 0])

    def test_undo_of_completing_seed_takes_result_back_and_redo_matches(self):
        s = self.farm()
        for rid in (1, 2, 3):
            rules.grant_seed(s, "corn", revlog_id=rid)
        (got,) = s.bag
        rules.revoke_reward(s, s.recent_rewards[-1])  # Ctrl+Z
        self.assertEqual((s.bag, s.trade["common"]), ({}, [TRADE_UP_COST - 1, 0]))
        rules.grant_seed(s, "corn", revlog_id=4)  # answer again
        self.assertEqual(s.bag, {got: 1})  # same plant: no re-rolling

    def test_turning_it_off(self):
        s = self.farm()
        rules.set_trade_up(s, "corn", False)
        rules.grant_seed(s, "corn")
        self.assertEqual(s.bag, {"corn": 1})

    def test_choice_and_progress_survive_save(self):
        s = self.farm()
        rules.grant_seed(s, "corn")
        again = FarmState.from_dict(s.to_dict())
        self.assertEqual((again.trade_up, again.trade), ({"corn"}, {"common": [1, 0]}))
        # the earlier auto-sell choice carries over; unmastered claims are ignored
        old = FarmState.from_dict({"almanac": {"corn": MAX_TIER}, "autosell": ["corn", "rose"]})
        self.assertEqual(old.trade_up, {"corn"})


class TrophyGardenTests(unittest.TestCase):
    def test_only_golden_crops(self):
        s = FarmState(tiles={"0,0": Plant("corn", 6)})
        with self.assertRaises(rules.GameError):
            rules.place_trophy(s, "0,0")
        self.assertEqual(s.trophies, {})

    def test_place_many_and_take_back(self):
        s = FarmState(tiles={f"{x},0": Plant("corn", MAX_TIER) for x in range(3)})
        for x in range(3):
            rules.place_trophy(s, f"{x},0")
        self.assertEqual((s.trophies, s.tiles), ({"corn": 3}, {}))  # duplicates allowed
        back = rules.take_trophy(s, "corn")
        self.assertEqual(s.tiles[back["tile"]], Plant("corn", MAX_TIER))
        self.assertEqual(s.trophies, {"corn": 2})

    def test_take_back_needs_room_and_a_trophy(self):
        s = FarmState(width=1, height=1, tiles={"0,0": Plant("rose", 1)}, trophies={"corn": 1})
        with self.assertRaises(rules.GameError):
            rules.take_trophy(s, "corn")
        with self.assertRaises(rules.GameError):
            rules.take_trophy(FarmState(), "corn")

    def test_no_limit_on_display_but_bonuses_are_capped(self):
        s = FarmState(trophies={"corn": 500, "tomato": 500, "rose": 500, "lemon": 500, "coffee": 500})
        self.assertEqual(
            rules.trophy_bonuses(s),
            {"price_pct": 25, "bag_slots": 40, "rare_odds_pct": 50, "packet_seeds": 3, "bonus_seed_pct": 10},
        )
        self.assertEqual(rules.pair_chance_pct(s, "corn"), 50)

    def test_each_rarity_gives_its_own_bonus(self):
        none = {"price_pct": 0, "bag_slots": 0, "rare_odds_pct": 0, "packet_seeds": 0, "bonus_seed_pct": 0}
        cases = {
            "corn": {"price_pct": 1},  # common
            "tomato": {"bag_slots": 2},  # uncommon
            "rose": {"rare_odds_pct": 2},  # rare
            "lemon": {"packet_seeds": 1},  # epic
            "coffee": {"bonus_seed_pct": 1},  # legendary
        }
        for species, expected in cases.items():
            self.assertEqual(rules.trophy_bonuses(FarmState(trophies={species: 1})), {**none, **expected})

    def test_common_trophies_raise_prices(self):
        plain = rules.plant_price(FarmState(), "rose", 5)
        boosted = rules.plant_price(FarmState(trophies={"corn": 10}), "rose", 5)
        self.assertEqual(boosted, round(plain * 1.10))

    def test_uncommon_trophies_grow_the_bag(self):
        s = FarmState(bag={"corn": BAG_START}, trophies={"tomato": 1})
        self.assertFalse(s.bag_full())
        rules.grant_seed(s, "corn")
        rules.grant_seed(s, "corn")
        self.assertEqual((s.bag_total(), s.coins), (BAG_START + 2, 0))
        self.assertTrue(s.bag_full())

    def test_rare_trophies_shift_odds(self):
        rng = random.Random(4)
        base = sum(rules.roll_rarity(rng) in ("rare", "epic", "legendary") for _ in range(20000))
        rng = random.Random(4)
        boosted = sum(
            rules.roll_rarity(rng, rare_boost_pct=50) in ("rare", "epic", "legendary")
            for _ in range(20000)
        )
        self.assertGreater(boosted, base * 1.3)

    def test_epic_trophies_add_packet_seeds(self):
        s = FarmState(salt=1, trophies={"lemon": 2}, bag_capacity=200)
        self.assertEqual(len(rules.claim_packet(s, day=1, deck_id=1)), PACKET_SIZE + 2)

    def test_legendary_trophies_give_bonus_seeds(self):
        s = FarmState(salt=1, trophies={"coffee": 10}, bag_capacity=200)  # 10% chance
        seeds = sum(len(rules.reward_review(s, card, 1)) for card in range(2000))
        self.assertTrue(2000 * 1.06 < seeds < 2000 * 1.14, seeds)

    def test_own_species_seeds_come_in_pairs(self):
        s = FarmState(salt=2, trophies={"corn": 5}, bag_capacity=200)  # 50% for corn
        corn_reviews = pairs = 0
        for card in range(3000):
            before = dict(s.bag)
            got = rules.reward_review(s, card, 1)
            s.bag = before  # keep the bag from filling up
            if got[0] == "corn":
                corn_reviews += 1
                pairs += got.count("corn") == 2
            else:
                self.assertEqual(len(got), 1)  # other plants are unaffected
        self.assertTrue(0.42 < pairs / corn_reviews < 0.58, (pairs, corn_reviews))

    def test_review_reward_is_repeatable_and_undoable(self):
        s = FarmState(salt=3, trophies={"coffee": 10, "corn": 5}, bag_capacity=200)
        card = next(c for c in range(5000) if len(rules.reward_review(FarmState(salt=3, trophies=dict(s.trophies), bag_capacity=200), c, 1)) > 1)
        info = {}
        first = rules.reward_review(s, card, 1, revlog_id=77, review_day=9, info=info)
        self.assertEqual(info["bonus"], first[1:])
        self.assertEqual(s.review_days, {9: 1})  # bonus seeds aren't extra reviews
        for reward in [r for r in s.recent_rewards if r["rid"] == 77]:
            rules.revoke_reward(s, reward)  # Ctrl+Z takes all of them back
        self.assertEqual((s.bag, s.review_days), ({}, {9: 0}))
        self.assertEqual(rules.reward_review(s, card, 1), first)  # and no re-roll

    def test_trophies_survive_save(self):
        s = FarmState(trophies={"corn": 2, "coffee": 1})
        self.assertEqual(FarmState.from_dict(s.to_dict()).trophies, s.trophies)
        self.assertEqual(FarmState.from_dict({"trophies": {"dragonfruit": 3}}).trophies, {})


class LevelTests(unittest.TestCase):
    def test_level_curve(self):
        self.assertEqual([xp_for_level(n) for n in (1, 2, 3, 4)], [0, 40, 120, 240])
        self.assertEqual([level_for_xp(x) for x in (0, 39, 40, 119, 120)], [1, 1, 2, 2, 3])

    def test_merges_give_xp_by_tier(self):
        s = FarmState(tiles={"0,0": Plant("corn", 3), "1,0": Plant("corn", 3)})
        ev = rules.move(s, "0,0", "1,0").to_dict()
        self.assertEqual((s.xp, ev["xp"]), (3, 3))  # made a tier 4: 3 XP
        self.assertNotIn("level", ev)

    def test_level_up_pays_coins_and_reports_unlocks(self):
        s = FarmState(xp=39)
        out = rules.gain_xp(s, 100)  # 139 XP: straight to level 3
        self.assertEqual(out["level"], 3)
        self.assertEqual(out["level_coins"], LEVEL_UP_COINS * (2 + 3))
        self.assertEqual(s.coins, out["level_coins"])
        self.assertIn("Barn", out["unlocks"])
        self.assertIn("3 orders a day", out["unlocks"])

    def test_old_saves_get_xp_from_their_merges(self):
        s = FarmState.from_dict({"stats": {"merges": 130}})
        self.assertEqual((s.xp, s.level()), (130, 3))
        self.assertEqual(FarmState.from_dict({"xp": 5, "stats": {"merges": 130}}).xp, 5)


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.s = FarmState(salt=7, almanac={"wheat": 3, "corn": 2})

    def test_new_day_new_orders_and_repeatable(self):
        s = self.s
        self.assertTrue(rules.refresh_orders(s, 10))
        self.assertFalse(rules.refresh_orders(s, 10))  # looking again changes nothing
        self.assertEqual(len(s.orders["list"]), 2)
        first = [dict(o) for o in s.orders["list"]]
        again = FarmState(salt=7, almanac={"wheat": 3, "corn": 2})
        rules.refresh_orders(again, 10)
        self.assertEqual(again.orders["list"], first)
        rules.refresh_orders(s, 11)
        self.assertEqual(s.orders["day"], 11)

    def test_orders_ask_for_known_plants_at_sensible_tiers(self):
        for day in range(200):
            s = FarmState(salt=day, almanac={"wheat": 3, "rose": 1}, xp=xp_for_level(9))
            rules.refresh_orders(s, day)
            self.assertEqual(len(s.orders["list"]), 4)
            names = [o["who"] for o in s.orders["list"]]
            self.assertEqual(len(set(names)), len(names))
            for o in s.orders["list"]:
                for sp, tier, count, got in o["want"]:
                    self.assertIn(sp, ("wheat", "rose"))
                    self.assertGreaterEqual(tier, 2)
                    self.assertLessEqual(tier, s.almanac[sp] + 1 if s.almanac[sp] > 1 else 2)
                    self.assertLessEqual(tier, ORDER_MAX_TIER)
                    self.assertEqual(got, 0)

    def test_fresh_farm_gets_common_orders(self):
        s = FarmState()
        rules.refresh_orders(s, 1)
        for o in s.orders["list"]:
            for sp, tier, _n, _g in o["want"]:
                self.assertEqual(SPECIES_BY_ID[sp].rarity, "common")
                self.assertEqual(tier, 2)

    def test_deliver_bit_by_bit_then_paid(self):
        s = self.s
        s.orders = {"day": 1, "list": [{"who": "Fern", "want": [["corn", 2, 2, 0]], "done": False}]}
        s.tiles = {"0,0": Plant("corn", 2), "1,0": Plant("corn", 2), "2,0": Plant("corn", 3)}
        with self.assertRaises(rules.GameError):
            rules.deliver(s, 0, tile="2,0")  # wrong tier
        ev = rules.deliver(s, 0, tile="0,0")
        self.assertNotIn("done", ev)
        self.assertEqual(s.orders["list"][0]["want"][0][3], 1)
        ev = rules.deliver(s, 0, tile="1,0")
        coins, xp = rules.order_reward(s.orders["list"][0])
        self.assertEqual(coins, ORDER_COIN_FACTOR * 2 * TIER_PRICE_MULTIPLIER[2])
        self.assertEqual(xp, ORDER_XP_PER_TIER * 4)
        self.assertEqual((ev["done"], ev["coins"], ev["xp"]), (True, coins, xp))
        self.assertEqual((s.coins, s.xp, s.stats["orders"]), (coins, xp, 1))
        self.assertEqual(list(s.tiles), ["2,0"])
        with self.assertRaises(rules.GameError):
            rules.deliver(s, 0, tile="2,0")  # already done

    def test_fill_order_uses_farm_and_barn(self):
        s = self.s
        s.orders = {"day": 1, "list": [{"who": "Wren", "want": [["corn", 2, 2, 0], ["wheat", 3, 1, 0]], "done": False}]}
        s.tiles = {"0,0": Plant("corn", 2), "1,0": Plant("wheat", 2)}
        s.barn = [Plant("corn", 2), Plant("corn", 2)]
        ev = rules.fill_order(s, 0)
        self.assertEqual(ev["count"], 2)
        self.assertNotIn("done", ev)  # the wheat is still missing
        self.assertEqual(s.barn, [Plant("corn", 2)])  # only what was needed went
        with self.assertRaises(rules.GameError):
            rules.fill_order(s, 0)  # nothing more to give

    def test_level_up_mid_day_adds_an_order(self):
        s = self.s
        rules.refresh_orders(s, 3)
        rules.gain_xp(s, xp_for_level(3))
        self.assertEqual(len(s.orders["list"]), 3)

    def test_orders_survive_save(self):
        s = self.s
        rules.refresh_orders(s, 4)
        self.assertEqual(FarmState.from_dict(s.to_dict()).orders, s.orders)


class BuildingTests(unittest.TestCase):
    def test_locked_until_level_then_bought_in_steps(self):
        s = FarmState(coins=10_000)
        with self.assertRaises(rules.GameError):
            rules.build(s, "barn")
        s.xp = xp_for_level(2)
        ev = rules.build(s, "barn")
        self.assertEqual((ev["building_level"], ev["value"], s.barn_slots()), (1, 4, 4))
        rules.build(s, "barn")
        rules.build(s, "barn")
        self.assertIsNone(rules.next_building(s, "barn"))
        with self.assertRaises(rules.GameError):
            rules.build(s, "barn")
        spent = sum(price for _v, price in BUILDINGS["barn"][2])
        self.assertEqual(s.coins, 10_000 - spent)

    def test_needs_coins(self):
        s = FarmState(xp=xp_for_level(5), coins=10)
        with self.assertRaises(rules.GameError):
            rules.build(s, "greenhouse")
        self.assertEqual(s.buildings, {})

    def test_greenhouse_shifts_odds(self):
        s = FarmState(buildings={"greenhouse": 3})
        self.assertEqual(rules.rare_boost_pct(s), 15)
        s.trophies = {"rose": 2}
        self.assertEqual(rules.rare_boost_pct(s), 15 + 4)

    def test_barn_store_take_merge_swap_sell(self):
        s = FarmState(buildings={"barn": 1})
        s.tiles = {"0,0": Plant("corn", 3), "1,0": Plant("corn", 3), "2,0": Plant("wheat", 1)}
        rules.store_in_barn(s, "0,0")
        self.assertEqual(s.barn, [Plant("corn", 3)])
        ev = rules.take_from_barn(s, 0, "1,0").to_dict()  # identical: merges
        self.assertEqual((ev["kind"], s.tiles["1,0"], s.barn), ("merge", Plant("corn", 4), []))
        rules.store_in_barn(s, "1,0")
        rules.take_from_barn(s, 0, "2,0")  # different: swaps
        self.assertEqual((s.tiles["2,0"], s.barn), (Plant("corn", 4), [Plant("wheat", 1)]))
        rules.take_from_barn(s, 0, "4,4")  # empty soil
        self.assertEqual((s.tiles["4,4"], s.barn), (Plant("wheat", 1), []))
        rules.store_in_barn(s, "2,0")
        ev = rules.sell_barn(s, 0)
        self.assertEqual((ev["coins"], s.barn), (rules.plant_price(s, "corn", 4), []))

    def test_barn_needs_building_and_room(self):
        s = FarmState(tiles={f"{x},0": Plant("corn", 1) for x in range(5)})
        with self.assertRaises(rules.GameError):
            rules.store_in_barn(s, "0,0")
        s.buildings = {"barn": 1}
        for x in range(4):
            rules.store_in_barn(s, f"{x},0")
        with self.assertRaises(rules.GameError):
            rules.store_in_barn(s, "4,0")
        with self.assertRaises(rules.GameError):
            rules.take_from_barn(s, 9, "0,0")

    def test_golden_crop_from_barn_to_trophy_garden(self):
        s = FarmState(buildings={"barn": 1}, barn=[Plant("corn", MAX_TIER)])
        rules.place_trophy(s, barn=0)
        self.assertEqual((s.barn, s.trophies), ([], {"corn": 1}))

    def test_buildings_and_barn_survive_save(self):
        s = FarmState(buildings={"barn": 2}, barn=[Plant("rose", 5)], xp=99)
        again = FarmState.from_dict(s.to_dict())
        self.assertEqual((again.buildings, again.barn, again.xp), (s.buildings, s.barn, 99))
        self.assertEqual(FarmState.from_dict({"build": {"silo": 1, "barn": 9}}).buildings, {"barn": 3})


class ActionTests(unittest.TestCase):
    def test_dispatches_and_rejects(self):
        s = FarmState(tiles={"0,0": Plant("corn", 1), "1,0": Plant("corn", 1)})
        self.assertEqual(actions.apply(s, {"op": "move", "src": "0,0", "dst": "1,0"})["kind"], "merge")
        self.assertIsNone(actions.apply(s, {"op": "nope"}))
        with self.assertRaises(rules.GameError):
            actions.apply(s, {"op": "deliver", "order": 0, "tile": "1,0"})
        with self.assertRaises(rules.GameError):
            actions.apply(s, {"op": "sell", "tile": "1,0", "barn": 0})  # barn slot wins, and is empty


class SettingsTests(unittest.TestCase):
    def test_defaults_filled_in(self):
        current = settings.current({"sound": False})
        self.assertFalse(current["sound"])
        self.assertEqual(current["min_answer_seconds"], 1.5)

    def test_bad_input_rejected_or_clamped(self):
        with self.assertRaises(ValueError):
            settings.clean("seen_howto", True)  # not user-editable from the panel
        with self.assertRaises(ValueError):
            settings.clean("sound", "yes")
        with self.assertRaises(ValueError):
            settings.clean("min_answer_seconds", "abc")
        self.assertEqual(settings.clean("min_answer_seconds", 99), 10.0)
        self.assertEqual(settings.clean("min_answer_seconds", -3), 0.0)
        self.assertEqual(settings.clean("min_answer_seconds", "2.25"), 2.2)


class SerializationTests(unittest.TestCase):
    def test_round_trip(self):
        s = FarmState()
        rules.grant_seed(s, "rose", revlog_id=5)
        s.tiles["2,2"] = Plant("melon", 6)
        again = FarmState.from_dict(s.to_dict())
        self.assertEqual(again, s)

    def test_empty_and_garbage(self):
        self.assertEqual(FarmState.from_dict(None), FarmState())
        s = FarmState.from_dict({"tiles": {"0,0": ["dragonfruit", 1]}, "bag": {"x": 3}})
        self.assertEqual(s.tiles, {})
        self.assertEqual(s.bag, {})


if __name__ == "__main__":
    unittest.main()
