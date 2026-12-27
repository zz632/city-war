import json

import pytest

from game.mapmode import engine


def _region(owner="player-a", **overrides):
    region = {
        "owner": owner,
        "pop": 0.0,
        "troops": 0,
        "garrison": owner,
        "conquest": False,
        "recruited": 0.0,
        "b": {},
        "queue": [],
        "public_mil": False,
    }
    region.update(overrides)
    return region


def _playing(game, regions=None):
    game.phase = "playing"
    game.regions = regions or {}


def test_research_requires_lab_prerequisite_and_funds(game):
    _playing(game, {10: _region(b={})})
    player = game.players["player-a"]
    node = engine.TECH_TREE["tax_reform"]
    player.money = node["cost"]

    ok, reason = game.start_research("player-a", "tax_reform")

    assert ok is False
    assert "研究院" in reason
    assert player.money == node["cost"]
    assert game.tree["player-a"]["tech_prog"] is None

    game.regions[10]["b"]["lab"] = 1
    player.money = node["cost"] - 1

    ok, reason = game.start_research("player-a", "tax_reform")

    assert ok is False
    assert "资金不足" in reason
    assert player.money == node["cost"] - 1
    assert game.tree["player-a"]["tech_prog"] is None

    player.money += 1
    ok, reason = game.start_research("player-a", "tax_reform")

    assert ok is True, reason
    assert player.money == 0
    assert game.tree["player-a"]["tech_prog"]["id"] == "tax_reform"


@pytest.mark.parametrize(
    ("lab_level", "expected_duration"),
    [(1, 120.0), (2, 80.0), (3, 60.0)],
)
def test_research_cost_and_duration_follow_lab_level(
    game, lab_level, expected_duration
):
    _playing(game, {10: _region(b={"lab": lab_level})})
    player = game.players["player-a"]
    node = engine.TECH_TREE["tax_reform"]
    player.money = node["cost"] + 25

    ok, reason = game.start_research("player-a", "tax_reform")

    assert ok is True, reason
    assert player.money == 25
    assert game.tree["player-a"]["tech_prog"] == {
        "id": "tax_reform",
        "end_at": expected_duration,
        "total": expected_duration,
    }


def test_one_research_and_one_focus_can_progress_in_parallel(game):
    _playing(game, {10: _region(b={"lab": 1, "administration": 1})})
    game.players["player-a"].money = 20_000

    tech_ok, tech_reason = game.start_research("player-a", "tax_reform")
    focus_ok, focus_reason = game.start_focus("player-a", "war_economy")

    assert tech_ok is True, tech_reason
    assert focus_ok is True, focus_reason
    state = game.tree["player-a"]
    assert state["tech_prog"]["id"] == "tax_reform"
    assert state["focus_prog"]["id"] == "war_economy"
    assert game.players["player-a"].money == 6_000


def test_research_pause_freezes_and_completes_once(game):
    _playing(game, {10: _region(b={"lab": 1})})
    game.players["player-a"].money = 8_000
    assert game.start_research("player-a", "tax_reform")[0] is True

    game.tick(50)
    state = game.tree["player-a"]
    assert game.sec == 50
    assert state["tech_prog"]["end_at"] == 120
    assert state["techs_done"] == []

    game.paused = True
    game.tick(100)
    assert game.sec == 50
    assert state["tech_prog"]["end_at"] == 120
    assert state["techs_done"] == []

    game.paused = False
    game.tick(70)
    assert state["tech_prog"] is None
    assert state["techs_done"] == ["tax_reform"]
    game.tick(1)
    assert state["techs_done"] == ["tax_reform"]


def test_focus_requires_admin_and_prerequisite(game):
    _playing(game, {10: _region(b={})})
    game.players["player-a"].money = 30_000

    ok, reason = game.start_focus("player-a", "war_economy")
    assert ok is False
    assert "行政院" in reason
    assert game.tree["player-a"]["focus_prog"] is None

    game.regions[10]["b"]["administration"] = 1
    ok, reason = game.start_focus("player-a", "mobilization")
    assert ok is False
    assert "前置国策" in reason
    assert game.players["player-a"].money == 30_000
    assert game.tree["player-a"]["focus_prog"] is None


def test_focus_completion_adds_diplomatic_free_action_once(game):
    _playing(game, {10: _region()})
    state = game._tstate("player-a")
    state["focus_done"] = ["ally_spirit"]
    state["focus_prog"] = {"id": "gazette", "end_at": 1, "total": 1}

    game.tick(1)

    assert state["focus_prog"] is None
    assert state["focus_done"] == ["ally_spirit", "gazette"]
    assert state["dip_free"] == 1
    game.tick(1)
    assert state["dip_free"] == 1


def test_completed_income_effects_add_across_tech_and_focus(game):
    region = _region(pop=10_000.0)
    _playing(game, {10: region})
    state = game._tstate("player-a")
    state["techs_done"] = ["tax_reform"]
    state["focus_done"] = ["war_economy"]

    game.tick(1)

    base_income = 10_000.0 / engine.INCOME_DIVISOR
    assert game._income_mult("player-a") == pytest.approx(1.25)
    assert game.players["player-a"].money == pytest.approx(base_income * 1.25)


def test_population_effects_add_before_region_slowdown(game):
    region = _region(pop=1_000.0, b={"farm": 1, "barracks": 1})
    _playing(game, {10: region})
    state = game._tstate("player-a")
    state["techs_done"] = ["immigration"]
    state["focus_done"] = ["war_economy"]

    game.tick(1)

    local_slowdown = engine.BARRACKS_POP_SLOW[0]
    tree_growth = 1 + 0.25 - 0.10
    expected_growth = engine.FARM_POP_PER_MIN[0] / 60 * (1 - local_slowdown) * tree_growth
    assert region["pop"] == pytest.approx(1_000 + expected_growth)


def test_colonization_discounts_respect_minimum_rate(game):
    _playing(game)
    state = game._tstate("player-a")
    state["techs_done"] = ["navigation", "governor", "overseas", "charter"]
    state["focus_done"] = ["fleet_plan", "imperialism"]

    assert game._fx("player-a", "colonize_price") > 1.0
    assert game._colonize_rate("player-a") == pytest.approx(0.05)


def test_military_tree_effects_add_and_apply_to_march_and_combat(game):
    _playing(game)
    state = game._tstate("player-a")
    state["techs_done"] = ["army_reform", "elite", "logistics"]
    state["focus_done"] = ["nat_hero", "patriotism", "blitz"]
    army = {
        "pid": "player-a",
        "path": [10, 20],
        "legs": [{"mode": "land", "km": 100.0}],
        "pos_km": 0.0,
        "spd_mult": 1.0,
    }

    assert game._combat_bonus("player-a") == pytest.approx(0.08 + 0.15 + 0.05 + 0.03)
    assert game._speed_at(army) == pytest.approx(engine.SPEED_LAND * (1 + 0.20 + 0.25))


def test_sanction_resist_halves_income_reduction(game):
    region = _region(pop=10_000.0)
    _playing(game, {10: region})
    game.players["player-b"].money = 100.0
    state = game._tstate("player-a")
    state["focus_done"] = ["sanction_res"]
    game.sanctions[1] = {
        "target": "player-a",
        "members": {"player-b": 1.0},
        "left": 10.0,
    }

    game.tick(1)

    base_income = 10_000.0 / engine.INCOME_DIVISOR
    assert game._sanction_pct("player-a") == pytest.approx(0.03)
    assert game.players["player-a"].money == pytest.approx(base_income * 0.97)


def test_tree_snapshot_roundtrip_preserves_progress_and_effects(game):
    _playing(game, {10: _region(pop=10_000.0)})
    state = game._tstate("player-a")
    state["techs_done"] = ["tax_reform"]
    state["focus_done"] = ["ally_spirit"]
    state["tech_prog"] = {"id": "fiscal", "end_at": 100.0, "total": 100.0}
    state["focus_prog"] = {"id": "gazette", "end_at": 200.0, "total": 200.0}
    state["dip_free"] = 2
    game.sec = 25.0

    restored = engine.MapGame.from_snapshot(json.loads(json.dumps(game.to_snapshot())))

    assert restored.tree["player-a"] == state
    assert restored._income_mult("player-a") == pytest.approx(1.10)
    assert restored._fx("player-a", "ally_atk") == pytest.approx(0.10)
    assert restored.sec == 25.0


def test_tree_effects_completed_during_tick_start_next_tick(game):
    region = _region(pop=10_000.0)
    _playing(game, {10: region})
    state = game._tstate("player-a")
    state["tech_prog"] = {"id": "tax_reform", "end_at": 1.0, "total": 1.0}
    base_income = 10_000.0 / engine.INCOME_DIVISOR

    game.tick(1)

    assert state["techs_done"] == ["tax_reform"]
    assert game.players["player-a"].money == pytest.approx(base_income)

    game.tick(1)
    assert game.players["player-a"].money == pytest.approx(base_income * (1 + 1.10))


def test_free_diplomatic_action_consumes_charge_without_extending_cooldown(game):
    _playing(game)
    game.sec = 20
    original_until = 50.0
    game.dip_cd["player-a"] = original_until
    game._tstate("player-a")["dip_free"] = 1

    ok, proposal = game.dip_propose("player-a", "player-b", "alliance", {}, {})

    assert ok is True
    assert proposal["id"] in game.proposals
    assert game.tree["player-a"]["dip_free"] == 0
    assert game.dip_cd["player-a"] == original_until


def test_free_diplomatic_action_is_not_consumed_by_invalid_proposal(game):
    _playing(game)
    game.sec = 20
    game.dip_cd["player-a"] = 50.0
    game._tstate("player-a")["dip_free"] = 1

    ok, _ = game.dip_propose("player-a", "player-b", "not-a-type", {}, {})

    assert ok is False
    assert game.tree["player-a"]["dip_free"] == 1
    assert game.dip_cd["player-a"] == 50.0
    assert game.proposals == {}


def test_paid_diplomatic_action_starts_normal_cooldown(game):
    _playing(game)
    game.sec = 20

    ok, proposal = game.dip_propose("player-a", "player-b", "alliance", {}, {})

    assert ok is True
    assert proposal["id"] in game.proposals
    assert game.dip_cd["player-a"] == pytest.approx(20 + engine.DIP_CD_SECS)
    assert game.tree.get("player-a", {}).get("dip_free", 0) == 0


def test_eliminated_player_tree_is_cleared_and_cannot_complete(game):
    _playing(game, {10: _region()})
    eliminated_state = game._tstate("player-a")
    eliminated_state["techs_done"] = ["tax_reform"]
    eliminated_state["tech_prog"] = {"id": "fiscal", "end_at": 1.0, "total": 1.0}
    eliminated_state["focus_prog"] = {"id": "gazette", "end_at": 1.0, "total": 1.0}
    other_state = game._tstate("player-b")
    other_state["techs_done"] = ["army_reform"]

    game.players["player-a"].alive = False
    game._cleanup_player("player-a")
    game.tick(1)
    snapshot = game.to_snapshot()

    assert "player-a" not in game.tree
    assert "player-a" not in snapshot["trees"]
    assert other_state["techs_done"] == ["army_reform"]
    assert game._fx("player-b", "atk") == pytest.approx(0.08)
