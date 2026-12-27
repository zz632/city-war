import json

import pytest

from game.mapmode import data as mdata
from game.mapmode import engine


def _region(owner, **overrides):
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


def _playing(game):
    game.phase = "playing"


@pytest.mark.parametrize("give", [{}, {"money": None}, {"money": 0}])
def test_intel_accepts_free_and_missing_price(game, give):
    _playing(game)
    game.players["player-a"].money = 25.0
    game.players["player-b"].money = 40.0

    ok, proposal = game.dip_propose(
        "player-a", "player-b", "intel", give, {}, term=60
    )
    assert ok is True
    assert proposal["give"] == {"money": 0}
    assert proposal["want"] == {}

    accepted, result = game.dip_respond("player-b", proposal["id"], True)

    assert accepted is True
    assert result["action"] == "accepted"
    assert game.players["player-a"].money == 25.0
    assert game.players["player-b"].money == 40.0
    assert proposal["id"] not in game.proposals
    assert len(game.intel) == 1
    entitlement = next(iter(game.intel.values()))
    assert entitlement == {
        "about": "player-a", "viewer": "player-b", "left": 60.0
    }


def test_intel_paid_acceptance_transfers_exact_price(game):
    _playing(game)
    game.players["player-a"].money = 25.0
    game.players["player-b"].money = 40.0

    ok, proposal = game.dip_propose(
        "player-a", "player-b", "intel", {"money": 12}, {}, term=90
    )
    assert ok is True
    assert game.players["player-a"].money == 25.0
    assert game.players["player-b"].money == 40.0

    accepted, result = game.dip_respond("player-b", proposal["id"], True)

    assert accepted is True
    assert result["action"] == "accepted"
    assert game.players["player-a"].money == 37.0
    assert game.players["player-b"].money == 28.0
    assert proposal["id"] not in game.proposals
    assert next(iter(game.intel.values()))["left"] == 90.0


def test_intel_rejects_negative_price_without_creating_proposal(game):
    _playing(game)

    ok, error = game.dip_propose(
        "player-a", "player-b", "intel", {"money": -1}, {}, term=60
    )

    assert ok is False
    assert error == "情报价格不能为负数"
    assert game.proposals == {}
    assert game.intel == {}


@pytest.mark.parametrize("money", ["invalid", True, 1.5, [], {}])
def test_intel_rejects_invalid_price_types_as_business_error(game, money):
    _playing(game)

    ok, error = game.dip_propose(
        "player-a", "player-b", "intel", {"money": money}, {}, term=60
    )

    assert ok is False
    assert "情报价格必须是整数" == error
    assert game.proposals == {}
    assert game.intel == {}


@pytest.mark.parametrize(
    "give,want",
    [
        ({"money": 1, "troops": 2}, {}),
        ({"money": 1, "region": 10}, {}),
        ({"money": 1}, {"money": 1}),
        ({"money": 1}, {"troops": 1}),
    ],
)
def test_intel_rejects_unsettled_resource_fields_and_want(game, give, want):
    _playing(game)

    ok, error = game.dip_propose(
        "player-a", "player-b", "intel", give, want, term=60
    )

    assert ok is False
    assert "情报提案" in error
    assert game.proposals == {}
    assert game.intel == {}


@pytest.mark.parametrize(
    "field,value",
    [
        ("give", {"money": -5}),
        ("give", {"money": 5, "troops": 1}),
        ("want", {"money": 1}),
        ("term", "invalid"),
    ],
)
def test_intel_acceptance_revalidates_stored_proposal(game, field, value):
    _playing(game)
    game.players["player-a"].money = 10.0
    game.players["player-b"].money = 20.0
    ok, proposal = game.dip_propose(
        "player-a", "player-b", "intel", {"money": 5}, {}, term=60
    )
    assert ok is True
    proposal[field] = value
    before = (game.players["player-a"].money, game.players["player-b"].money)

    accepted, error = game.dip_respond("player-b", proposal["id"], True)

    assert accepted is False
    assert "情报提案数据无效" in error
    assert (game.players["player-a"].money, game.players["player-b"].money) == before
    assert proposal["id"] in game.proposals
    assert game.intel == {}


def test_intel_acceptance_rechecks_buyer_funds(game):
    _playing(game)
    game.players["player-a"].money = 10.0
    game.players["player-b"].money = 20.0
    ok, proposal = game.dip_propose(
        "player-a", "player-b", "intel", {"money": 15}, {}, term=60
    )
    assert ok is True
    game.players["player-b"].money = 3.0

    accepted, error = game.dip_respond("player-b", proposal["id"], True)

    assert accepted is False
    assert error == "买方资金不足"
    assert game.players["player-a"].money == 10.0
    assert game.players["player-b"].money == 3.0
    assert proposal["id"] in game.proposals
    assert game.intel == {}


def test_alliance_accept_grants_passage(game, fake_regions):
    _playing(game)

    ok, proposal = game.dip_propose(
        "player-a", "player-b", "alliance", {}, {}
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)

    pair = game._tpair("player-a", "player-b")
    assert ok is True
    assert result["action"] == "accepted"
    assert pair in game.allies
    assert game._can_pass("player-b", "player-a") is True

    game.regions = {
        10: _region("player-a", troops=100),
        20: _region("player-b"),
    }
    blocked_with_alliance = {
        region_id
        for region_id, region in game.regions.items()
        if region["owner"] is not None
        and region["owner"] != "player-a"
        and not game._can_pass(region["owner"], "player-a")
    }
    blocked_without_alliance = {20}

    assert blocked_with_alliance == set()
    assert mdata.find_path(10, 30, blocked_with_alliance) == [10, 20, 30]
    assert mdata.find_path(10, 30, blocked_without_alliance) is None
    assert game.regions[10]["troops"] == 100


def test_nap_blocks_attack_until_war_is_declared(game, fake_regions):
    _playing(game)
    game.sec = engine.PEACE_SECONDS + 1
    game.regions = {
        10: _region("player-a", troops=100),
        20: _region("player-b", troops=20),
    }
    pair = game._tpair("player-a", "player-b")

    ok, proposal = game.dip_propose("player-a", "player-b", "nap", {}, {})
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    assert result["action"] == "accepted"
    assert pair in game.naps

    rejected, reason = game.send_troops("player-a", 10, 20, 10)
    assert rejected is False
    assert reason == "受互不侵犯条约保护（先在外交页撕毁条约）"
    assert game.regions[10]["troops"] == 100
    assert game.armies == []

    declared, war_result = game.declare_war("player-a", "player-b")
    assert declared is True
    assert war_result["target"] == "player-b"
    assert "nap" in war_result["broken"]
    assert pair not in game.naps
    assert pair in game.wars

    accepted, reason = game.send_troops("player-a", 10, 20, 10)
    assert accepted is True, reason
    assert game.regions[10]["troops"] == 90
    assert len(game.armies) == 1
    assert game.armies[0]["pid"] == "player-a"
    assert game.armies[0]["troops"] == 10
    assert game.armies[0]["path"] == [10, 20]


def test_declaring_war_breaks_alliance_and_pays_configured_penalty(game):
    _playing(game)
    game.players["player-a"].money = 500.0
    game.players["player-b"].money = 200.0
    pair = game._tpair("player-a", "player-b")

    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "alliance",
        {"money": 120},
        {"money": 80},
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    assert result["action"] == "accepted"
    assert pair in game.allies
    assert game.penalties[("alliance", pair)] == {
        "player-a": 120.0,
        "player-b": 80.0,
    }
    assert game.players["player-a"].money == 500.0
    assert game.players["player-b"].money == 200.0

    declared, war_result = game.declare_war("player-a", "player-b")

    assert declared is True
    assert "alliance" in war_result["broken"]
    assert pair not in game.allies
    assert pair in game.wars
    # A is the breaker: A pays A's configured 120 to B; B's 80 is not charged.
    assert game.players["player-a"].money == pytest.approx(380.0)
    assert game.players["player-b"].money == pytest.approx(320.0)
    assert ("alliance", pair) not in game.penalties
    assert game.war_cd["player-a"] == pytest.approx(
        game.sec + engine.WAR_CD_SECS
    )


def test_ceasefire_acceptance_ends_battle_and_creates_nap(game, fake_regions):
    _playing(game)
    pair = game._tpair("player-a", "player-b")
    game.wars.add(pair)
    region = _region("player-b", troops=0, garrison="player-b")
    game.regions = {10: region}
    battle = {
        "atk": {
            "player-a": {
                "troops": 30.0,
                "t0": 40.0,
                "path": [20, 10],
                "legs": [{"mode": "land", "km": 100.0}],
            }
        },
        "def_pid": "player-b",
        "def_troops": 45.0,
        "def_t0": 60.0,
        "def_real": 60.0,
    }
    game.battles[10] = battle

    ok, proposal = game.dip_propose(
        "player-a", "player-b", "ceasefire", {}, {}
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)

    assert ok is True
    assert result["action"] == "accepted"
    assert result["ended"] == 1
    assert game.battles == {}
    assert pair not in game.wars
    assert pair in game.naps
    assert region["owner"] == "player-b"
    assert region["garrison"] == "player-b"
    assert region["troops"] == pytest.approx(45.0)
    assert game.pending_regions == {10}
    assert len(game.armies) == 1
    retreat = game.armies[0]
    assert retreat["pid"] == "player-a"
    assert retreat["troops"] == pytest.approx(30.0)
    assert retreat["path"] == [10, 20]
    assert retreat["legs"] == [{"mode": "land", "km": 100.0}]
    assert retreat["pos_km"] == 0.0


def test_ultimatum_acceptance_executes_requested_transfer(game):
    _playing(game)
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 150.0

    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "ultimatum",
        {},
        {"money": 100},
        term=30,
    )
    assert ok is True
    assert proposal["want"]["money"] == 100
    assert proposal["deadline"] == pytest.approx(30.0)

    # Model funds changing after proposal creation; acceptance must revalidate.
    game.players["player-b"].money = 80.0
    accepted, reason = game.dip_respond("player-b", proposal["id"], True)
    assert accepted is False
    assert "资金不足" in reason
    assert proposal["id"] in game.proposals
    assert game.players["player-a"].money == 100.0
    assert game.players["player-b"].money == 80.0

    game.players["player-b"].money = 150.0
    accepted, result = game.dip_respond("player-b", proposal["id"], True)

    assert accepted is True
    assert result["action"] == "accepted"
    assert proposal["id"] not in game.proposals
    assert game.players["player-a"].money == pytest.approx(200.0)
    assert game.players["player-b"].money == pytest.approx(50.0)


def test_ultimatum_timeout_declares_war_on_game_clock(game):
    _playing(game)
    game.players["player-b"].money = 10.0
    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "ultimatum",
        {},
        {"money": 1},
        term=2,
    )
    assert ok is True
    pair = game._tpair("player-a", "player-b")
    deadline = proposal["deadline"]

    game.tick(1.0)
    assert game.sec == pytest.approx(1.0)
    assert proposal["id"] in game.proposals
    assert pair not in game.wars

    game.paused = True
    paused_sec = game.sec
    paused_deadline = game.proposals[proposal["id"]]["deadline"]
    assert game.tick(10.0) is None
    assert game.sec == paused_sec
    assert game.proposals[proposal["id"]]["deadline"] == paused_deadline
    assert pair not in game.wars

    game.paused = False
    game.tick(deadline - game.sec + 0.25)

    assert game.sec == pytest.approx(deadline + 0.25)
    assert proposal["id"] not in game.proposals
    assert pair in game.wars
    assert game.war_cd["player-a"] == pytest.approx(
        game.sec + engine.WAR_CD_SECS
    )


def test_lease_payment_control_transfer_and_expiry_return(game, fake_regions):
    _playing(game)
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 500.0
    region = _region(
        "player-a",
        troops=30,
        conquest=True,
        recruited=12.0,
    )
    game.regions = {10: region}

    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "lease",
        {"region": 10, "money": 75},
        {},
        term=2,
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)

    assert ok is True
    assert result["action"] == "accepted"
    assert game.players["player-a"].money == pytest.approx(175.0)
    assert game.players["player-b"].money == pytest.approx(425.0)
    assert proposal["id"] not in game.proposals
    assert region["owner"] == "player-b"
    assert region["garrison"] == "player-b"
    assert region["conquest"] is False
    assert region["recruited"] == 0.0
    assert region["troops"] == 30
    assert game.leases[10] == {
        "left": 2.0,
        "orig": "player-a",
        "lessee": "player-b",
    }
    assert game.pending_regions == {10}

    game.tick(2.0)

    assert 10 not in game.leases
    assert region["owner"] == "player-a"
    assert region["garrison"] == "player-a"
    # Expiry leaves recruited at the value set on grant and retains the
    # existing troops while changing the garrison label.
    assert region["conquest"] is False
    assert region["recruited"] == 0.0
    assert region["troops"] == 30
    # The tenant pays upkeep during the final lease tick before reversion.
    assert game.players["player-b"].money == pytest.approx(
        425.0 - 30 * engine.UPKEEP_SOLDIER * 2.0
    )
    assert game.pending_regions == {10}


def test_sanction_tick_charges_members_and_reduces_target_income(fake_regions):
    game = engine.MapGame(
        "sanction-income-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
        },
    )
    _playing(game)
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 100.0
    game.players["player-c"].money = 0.0
    game.regions = {30: _region("player-c", pop=6000.0)}

    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "sanction",
        {"money": 1},
        {"money": 1},
        term=5,
        target="player-c",
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    sanction_id = result["sid"]
    assert game.sanctions[sanction_id] == {
        "members": {"player-a": 1.0, "player-b": 1.0},
        "target": "player-c",
        "left": 5.0,
    }
    assert game._player_income_rate("player-c") == pytest.approx(10.0)
    assert game._sanction_pct("player-c") == pytest.approx(0.2)

    game.tick(1.0)

    assert game.players["player-a"].money == pytest.approx(99.0)
    assert game.players["player-b"].money == pytest.approx(99.0)
    assert game.players["player-c"].money == pytest.approx(8.0)
    assert game.sanctions[sanction_id]["left"] == pytest.approx(4.0)
    assert game.sanctions[sanction_id]["members"] == {
        "player-a": 1.0,
        "player-b": 1.0,
    }


def test_multiple_sanctions_share_target_cap():
    game = engine.MapGame(
        "sanction-cap-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
            "player-d": {"name": "Player D", "color": "#9d6e4a"},
        },
    )
    _playing(game)
    game.regions = {30: _region("player-c", pop=6000.0)}
    game.sanctions = {
        1: {
            "members": {"player-a": 2.0},
            "target": "player-c",
            "left": 10.0,
        },
        2: {
            "members": {"player-b": 4.0},
            "target": "player-c",
            "left": 20.0,
        },
        3: {
            "members": {"player-d": 9.0},
            "target": "player-d",
            "left": 10.0,
        },
    }

    assert game._player_income_rate("player-c") == pytest.approx(10.0)
    assert game._sanction_pct("player-c") == pytest.approx(
        engine.SANCTION_PCT_CAP
    )
    assert game._sanction_pct("player-b") == 0.0


def test_unaffordable_sanction_member_is_removed_without_partial_payment():
    game = engine.MapGame(
        "sanction-funds-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
        },
    )
    _playing(game)
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 100.0
    game.players["player-c"].money = 0.0
    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "sanction",
        {"money": 1},
        {"money": 1},
        term=5,
        target="player-c",
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    sanction_id = result["sid"]
    game.players["player-a"].money = 0.5

    game.tick(1.0)

    sanction = game.sanctions[sanction_id]
    assert sanction["members"] == {"player-b": 1.0}
    assert sanction["left"] == pytest.approx(4.0)
    assert game.players["player-a"].money == pytest.approx(0.5)
    assert game.players["player-b"].money == pytest.approx(99.0)


def test_sanction_last_member_leave_removes_sanction():
    game = engine.MapGame(
        "sanction-leave-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
        },
    )
    _playing(game)
    game.regions = {30: _region("player-c", pop=6000.0)}
    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "sanction",
        {"money": 1},
        {"money": 1},
        term=10,
        target="player-c",
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    sanction_id = result["sid"]

    ok, leave_result = game.sanction_leave("player-a", sanction_id)

    assert ok is True
    assert leave_result["target"] == "player-c"
    assert game.sanctions[sanction_id]["members"] == {"player-b": 1.0}
    assert game._sanction_pct("player-c") == pytest.approx(0.1)

    ok, leave_result = game.sanction_leave("player-b", sanction_id)

    assert ok is True
    assert leave_result["target"] == "player-c"
    assert sanction_id not in game.sanctions
    assert game._sanction_pct("player-c") == 0.0


def test_sanction_expiry_charges_final_tick_before_removal():
    game = engine.MapGame(
        "sanction-expiry-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
        },
    )
    _playing(game)
    game.players["player-a"].money = 10.0
    game.players["player-b"].money = 10.0
    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "sanction",
        {"money": 2},
        {"money": 3},
        term=1,
        target="player-c",
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    sanction_id = result["sid"]

    game.tick(1.0)

    assert sanction_id not in game.sanctions
    assert game.players["player-a"].money == pytest.approx(8.0)
    assert game.players["player-b"].money == pytest.approx(7.0)
    assert game._sanction_pct("player-c") == 0.0


def test_basing_accept_parks_guest_army_and_allows_base_march(
    game, fake_regions
):
    _playing(game)
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 100.0
    game.regions = {
        10: _region("player-a"),
        20: _region("player-b"),
    }

    ok, proposal = game.dip_propose(
        "player-a",
        "player-b",
        "basing",
        {"region": 10},
        {"money": 25},
    )
    assert ok is True
    ok, result = game.dip_respond("player-b", proposal["id"], True)
    assert ok is True
    assert result["action"] == "accepted"
    assert game.players["player-a"].money == pytest.approx(125.0)
    assert game.players["player-b"].money == pytest.approx(75.0)
    assert game.basing[10] == {"host": "player-a", "stantee": "player-b"}

    army = {
        "id": 1,
        "pid": "player-b",
        "troops": 40,
        "path": [20, 10],
        "legs": [{"mode": "land", "km": 100.0}],
        "pos_km": 100.0,
        "total_km": 100.0,
        "spd_mult": 1.0,
        "atk_b": 0.0,
    }
    dirty_regions = set()
    game._army_arrive(army, dirty_regions)

    assert army["parked"] is True
    assert army in game.armies
    assert game.regions[10]["owner"] == "player-a"
    assert game.regions[10]["troops"] == 0

    ok, march_result = game.base_march("player-b", army["id"], 20)

    assert ok is True
    assert march_result == {"region": 10}
    assert army["parked"] is False
    assert army["path"] == [10, 20]
    assert army["legs"] == [
        {"mode": "land", "km": mdata.segment_km(10, 20)}
    ]
    assert army["pos_km"] == 0.0
    assert army["total_km"] == pytest.approx(mdata.segment_km(10, 20))
    assert army["troops"] == 40


def test_base_leave_prefers_original_home_then_uses_nearest_owned_region(
    game, fake_regions
):
    _playing(game)
    game.regions = {
        10: _region("player-b"),
        20: _region("player-a"),
        30: _region("player-b"),
    }
    original_home_army = {
        "id": 1,
        "pid": "player-a",
        "troops": 20,
        "path": [20, 10],
        "legs": [{"mode": "land", "km": 100.0}],
        "pos_km": 100.0,
        "total_km": 100.0,
        "parked": True,
    }
    fallback_home_army = {
        "id": 2,
        "pid": "player-a",
        "troops": 15,
        "path": [30, 10],
        "legs": [{"mode": "land", "km": 200.0}],
        "pos_km": 200.0,
        "total_km": 200.0,
        "parked": True,
    }
    game.armies = [original_home_army, fallback_home_army]

    ok, result = game.base_leave("player-a", 1)

    assert ok is True
    assert result == {"dissolved": False}
    assert original_home_army["parked"] is False
    assert original_home_army["path"] == [10, 20]
    assert original_home_army["pos_km"] == 0.0
    assert original_home_army["total_km"] == pytest.approx(
        mdata.segment_km(10, 20)
    )

    ok, result = game.base_leave("player-a", 2)

    assert ok is True
    assert result == {"dissolved": False}
    assert fallback_home_army["parked"] is False
    assert fallback_home_army["path"] == [10, 20]
    assert fallback_home_army["pos_km"] == 0.0
    assert fallback_home_army["total_km"] == pytest.approx(
        mdata.segment_km(10, 20)
    )


def test_diplomacy_snapshot_roundtrip_preserves_relations_and_tick_behavior(
    fake_regions,
):
    game = engine.MapGame(
        "diplomacy-snapshot-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
            "player-c": {"name": "Player C", "color": "#4a9d6e"},
        },
    )
    _playing(game)
    game.sec = 10.0
    game.players["player-a"].money = 100.0
    game.players["player-b"].money = 100.0
    game.players["player-c"].money = 50.0
    game.regions = {
        10: _region("player-b"),
        20: _region("player-b"),
        30: _region("player-c", pop=6000.0),
    }
    pair_ab = game._tpair("player-a", "player-b")
    pair_bc = game._tpair("player-b", "player-c")
    pair_ac = game._tpair("player-a", "player-c")
    game.allies.add(pair_ab)
    game.naps.add(pair_bc)
    game.wars.add(pair_ac)
    game.leases[10] = {
        "left": 5.0,
        "orig": "player-a",
        "lessee": "player-b",
    }
    game.basing[20] = {"host": "player-b", "stantee": "player-a"}

    ok, proposal = game.dip_propose(
        "player-a",
        "player-c",
        "ultimatum",
        {},
        {"money": 5},
        term=20,
    )
    assert ok is True
    game.sanctions[7] = {
        "members": {"player-a": 1.0, "player-b": 1.0},
        "target": "player-c",
        "left": 5.0,
    }
    game.next_sanction_id = 8

    encoded = json.dumps(game.to_snapshot())
    restored = engine.MapGame.from_snapshot(json.loads(encoded))

    assert restored.sec == pytest.approx(10.0)
    assert restored.allies == {pair_ab}
    assert restored.naps == {pair_bc}
    assert restored.wars == {pair_ac}
    assert restored.leases == {
        10: {"left": 5.0, "orig": "player-a", "lessee": "player-b"}
    }
    assert restored.regions[10]["owner"] == "player-b"
    assert restored.basing == {
        20: {"host": "player-b", "stantee": "player-a"}
    }
    assert restored.sanctions == {
        7: {
            "members": {"player-a": 1.0, "player-b": 1.0},
            "target": "player-c",
            "left": 5.0,
        }
    }
    assert restored.next_sanction_id == 8
    restored_proposal = restored.proposals[proposal["id"]]
    assert restored_proposal["deadline"] == pytest.approx(30.0)
    assert restored._can_pass("player-b", "player-a") is True
    assert restored._sanction_pct("player-c") == pytest.approx(0.2)
    blocked = {
        region_id
        for region_id, region in restored.regions.items()
        if region["owner"] is not None
        and region["owner"] != "player-a"
        and not restored._can_pass(region["owner"], "player-a")
    }
    assert mdata.find_path(10, 30, blocked=blocked) == [10, 20, 30]

    restored.tick(1.0)

    assert restored.players["player-a"].money == pytest.approx(99.0)
    assert restored.players["player-b"].money == pytest.approx(99.0)
    assert restored.players["player-c"].money == pytest.approx(58.0)
    assert restored.sanctions[7]["left"] == pytest.approx(4.0)
    assert restored.leases[10]["left"] == pytest.approx(4.0)
    assert restored.proposals[proposal["id"]]["deadline"] == pytest.approx(30.0)
