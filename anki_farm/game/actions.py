"""Turn a message from the web UI ("move this onto that") into a rule call.

Shared by the Anki dialog and the dev preview server, so both always accept
exactly the same moves. Raises rules.GameError (or KeyError for a malformed
message) when the move isn't allowed.
"""

from __future__ import annotations

from typing import Any

from . import rules
from .state import FarmState


def apply(state: FarmState, msg: dict[str, Any]) -> dict[str, Any] | None:
    """Apply one player action. Returns the event the UI animates, or None
    for an unknown op."""
    op = msg.get("op")
    # a plant can come from a tile or from a barn slot
    src = {"tile": msg.get("tile"), "barn": msg.get("barn")}
    if op == "move":
        return rules.move(state, msg["src"], msg["dst"]).to_dict()
    if op == "plant":
        return rules.plant_from_bag(state, msg["species"], msg["tile"]).to_dict()
    if op == "plant_all":
        return {"kind": "plant_all", "count": rules.plant_all(state)}
    if op == "to_bag":
        rules.return_to_bag(state, msg["tile"])
        return {"kind": "to_bag"}
    if op == "sell":
        if msg.get("barn") is not None:
            return rules.sell_barn(state, msg["barn"])
        if msg.get("tile") is not None:
            return rules.sell_tile(state, msg["tile"])
        return rules.sell_seed(state, msg["species"])
    if op == "undo_sale":
        return rules.undo_sale(state)
    if op == "expand":
        return rules.expand(state)
    if op == "upgrade_bag":
        return rules.upgrade_bag(state)
    if op == "trophy":
        return rules.place_trophy(state, **src)
    if op == "untrophy":
        return rules.take_trophy(state, msg["species"])
    if op == "trade_up":
        return rules.set_trade_up(state, msg["species"], bool(msg.get("value")))
    if op == "deliver":
        return rules.deliver(state, msg["order"], **src)
    if op == "fill_order":
        return rules.fill_order(state, msg["order"])
    if op == "build":
        return rules.build(state, msg["building"])
    if op == "store":
        return rules.store_in_barn(state, msg["tile"])
    if op == "from_barn":
        return rules.take_from_barn(state, msg["barn"], msg["tile"]).to_dict()
    return None
