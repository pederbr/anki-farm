"""Turn reviews into seeds, and take them back when a review is undone."""

from __future__ import annotations

import time

from anki.cards import Card
from anki.utils import ids2str
from aqt import mw
from aqt.utils import tooltip

from . import farm_dialog, storage
from .game import rules
from .game.catalog import MATURE_IVL, PACKET_MIN_REVIEWS, RARITIES, SPECIES_BY_ID
from .game.state import CATCH_UP_DAYS


def on_answer(reviewer, card: Card, ease: int) -> None:
    # Only answers that complete a card (it leaves learning, or passes a
    # review) earn a seed; which button you pressed doesn't change the reward.
    row = mw.col.db.first(
        "select id, time, lastIvl, ivl, type from revlog where cid = ? order by id desc limit 1",
        card.id,
    )
    if not row:
        return
    revlog_id, time_ms, last_ivl, ivl, review_type = row
    conf = storage.addon_config()
    min_ms = float(conf.get("min_answer_seconds", 1.5)) * 1000
    if not rules.earns_seed(
        ease=ease, review_type=review_type, ivl=ivl, time_ms=time_ms, min_ms=min_ms
    ):
        return

    auto_plant = bool(conf.get("auto_plant", False))
    state = storage.load()
    rules.ensure_started(state, revlog_id)
    # The seed depends only on the card and how many times it has been
    # answered, so Ctrl+Z and answering again gives the very same seed.
    answer_no = mw.col.db.scalar("select count() from revlog where cid = ?", card.id)
    info: dict = {}
    seeds = rules.reward_review(
        state,
        card.id,
        answer_no,
        mature=last_ivl >= MATURE_IVL,
        revlog_id=revlog_id,
        auto_plant=auto_plant,
        review_day=mw.col.sched.today,
        info=info,
    )
    species = seeds[0]
    tile = info.get("tile")
    sold_for = info.get("sold", 0)  # > 0 when the bag was full
    trade = info.get("trade")
    bonus = info.get("bonus", [])  # extra seeds from the trophy garden

    packet = None
    if _deck_cleared():
        deck_id = mw.col.decks.get_current_id()
        if _reviews_today(deck_id) >= PACKET_MIN_REVIEWS:
            packet = rules.claim_packet(
                state,
                day=mw.col.sched.today,
                deck_id=deck_id,
                revlog_id=revlog_id,
                auto_plant=auto_plant,
            )
    storage.save(state)

    if conf.get("show_tooltips", True):
        s = SPECIES_BY_ID[species]
        if tile:
            where = "planted"
        elif trade and "gave" in trade:
            got = SPECIES_BY_ID[trade["gave"]]
            where = f"traded up: you got a {got.name} seed ({RARITIES[got.rarity][0]})"
        elif trade:
            where = f"traded up ({trade['progress']}/{trade['cost']})"
        elif sold_for:
            where = f"bag full, sold for {sold_for} coin{'s' if sold_for != 1 else ''}"
        else:
            where = "added to bag"
        rarity = RARITIES[s.rarity][0]
        msg = f"🌱 {s.name} seed ({rarity}) — {where}"
        if bonus:
            names = ", ".join(SPECIES_BY_ID[b].name for b in bonus)
            msg += f"<br>🏆 Trophy bonus: +{names} seed{'s' if len(bonus) != 1 else ''}"
        if packet:
            names = ", ".join(SPECIES_BY_ID[p].name for p in packet)
            msg += f"<br>🎁 Deck cleared! Seed packet: {names}"
        tooltip(msg, period=3000 if packet else 1500)
    if packet:
        farm_dialog.refresh_if_open({"kind": "packet", "species": packet})
    else:
        farm_dialog.refresh_if_open(
            {
                "kind": "reward",
                "species": species,
                "tile": tile,
                "sold": sold_for,
                "trade": trade,
                "bonus": bonus,
            }
        )


def catch_up() -> None:
    """Pay out reviews done on other devices (phones) once they've synced in.
    Runs when the profile opens and after every sync."""
    if not mw.col:
        return
    conf = storage.addon_config()
    state = storage.load()
    rules.ensure_started(state, int(time.time() * 1000))
    sched = mw.col.sched
    cutoff_ms = sched.day_cutoff * 1000
    since_ms = max(state.start_rid or 0, cutoff_ms - CATCH_UP_DAYS * 86_400_000)
    min_ms = float(conf.get("min_answer_seconds", 1.5)) * 1000
    rows = mw.col.db.all(
        # answer_no: how many times the card had been answered up to and
        # including this entry, the same number the live hook rolls with
        "select id, cid, lastIvl, ivl, ease, type, time, "
        "(select count() from revlog r2 where r2.cid = revlog.cid and r2.id <= revlog.id) "
        "from revlog where id >= ?",
        since_ms,
    )
    reviews = [
        (
            rid,
            sched.today - (cutoff_ms - rid - 1) // 86_400_000,
            last_ivl >= MATURE_IVL,
            cid,
            answer_no,
        )
        for rid, cid, last_ivl, ivl, ease, review_type, time_ms, answer_no in rows
        if rules.earns_seed(
            ease=ease, review_type=review_type, ivl=ivl, time_ms=time_ms, min_ms=min_ms
        )
    ]
    coins_before = state.coins
    seeds = rules.catch_up(
        state,
        reviews,
        today=sched.today,
        auto_plant=bool(conf.get("auto_plant", False)),
    )
    storage.save(state)
    if not seeds:
        return
    sold_for = state.coins - coins_before
    if conf.get("show_tooltips", True):
        n = len(seeds)
        msg = f"🌱 +{n} seed{'s' if n != 1 else ''} from reviews on your other devices"
        if sold_for:
            msg += f"<br>Some were sold automatically for {sold_for} coins"
        tooltip(msg, period=3000)
    farm_dialog.refresh_if_open({"kind": "catch_up", "species": seeds, "sold": sold_for})
    if mw.state == "deckBrowser":
        mw.deckBrowser.refresh()


def _deck_cleared() -> bool:
    """Nothing left to study in the current deck right now."""
    return sum(mw.col.sched.counts()) == 0


def _reviews_today(deck_id: int) -> int:
    day_start_ms = (mw.col.sched.day_cutoff - 86400) * 1000
    dids = ids2str(mw.col.decks.deck_and_child_ids(deck_id))
    return mw.col.db.scalar(
        f"select count() from revlog where id > ? and cid in "
        f"(select id from cards where did in {dids})",
        day_start_ms,
    )


def on_undo(_changes) -> None:
    if not mw.col:
        return
    state = storage.load()
    if not state.recent_rewards:
        return
    ids = [r["rid"] for r in state.recent_rewards]
    still_there = set(mw.col.db.list(f"select id from revlog where id in {ids2str(ids)}"))
    undone = [r for r in state.recent_rewards if r["rid"] not in still_there]
    if not undone:
        return
    for reward in undone:
        rules.revoke_reward(state, reward)
    storage.save(state)
    if storage.addon_config().get("show_tooltips", True):
        tooltip("↩︎ Review undone — seed returned", period=1500)
    farm_dialog.refresh_if_open()
