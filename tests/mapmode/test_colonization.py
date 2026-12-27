from game.mapmode import engine


def _start_game(game, fake_regions):
    assert game.pick("player-a", 10) == (True, "")
    assert game.pick("player-b", 30) == (True, "")
    started, result = game.try_start({"player-a", "player-b"})
    assert started is True
    assert result == {}


def _unowned_region(garrison=None, troops=0):
    return {
        "owner": None,
        "pop": 1000.0,
        "troops": troops,
        "garrison": garrison,
        "conquest": False,
        "recruited": 0.0,
        "b": {},
        "queue": [],
        "public_mil": False,
    }


def test_colonize_unowned_region_without_garrison(game, fake_regions):
    _start_game(game, fake_regions)
    player = game.players["player-a"]
    player.money = 10_000.0
    price = game._colonize_price("player-a", fake_regions[20]["a"])
    before_money = player.money

    ok, error = game.colonize("player-a", 20)

    assert (ok, error) == (True, "")
    assert player.money == before_money - price
    assert game.regions[20]["owner"] == "player-a"
    assert game.regions[20]["garrison"] == "player-a"
    assert game.regions[20]["troops"] == 0


def test_colonize_unowned_region_with_own_garrison(game, fake_regions):
    _start_game(game, fake_regions)
    player = game.players["player-a"]
    player.money = 10_000.0
    game.regions[20] = _unowned_region(garrison="player-a", troops=7)
    price = game._colonize_price("player-a", fake_regions[20]["a"])
    before_money = player.money

    ok, error = game.colonize("player-a", 20)

    assert (ok, error) == (True, "")
    assert player.money == before_money - price
    assert game.regions[20]["owner"] == "player-a"
    assert game.regions[20]["garrison"] == "player-a"
    assert game.regions[20]["troops"] == 7


def test_colonize_rejects_unowned_region_with_other_players_garrison(
    game, fake_regions
):
    _start_game(game, fake_regions)
    player = game.players["player-a"]
    player.money = 10_000.0
    game.regions[20] = _unowned_region(garrison="player-b", troops=5)
    before_money = player.money
    before_region = dict(game.regions[20])
    before_pending = set(game.pending_regions)

    ok, error = game.colonize("player-a", 20)

    assert ok is False
    assert "其他玩家驻军" in error
    assert player.money == before_money
    assert game.regions[20] == before_region
    assert game.regions[20]["owner"] is None
    assert game.regions[20]["garrison"] == "player-b"
    assert game.regions[20]["troops"] == 5
    assert game.pending_regions == before_pending


def test_existing_colonization_conditions_remain_enforced(game, fake_regions):
    _start_game(game, fake_regions)
    player = game.players["player-a"]
    game.regions[20] = _unowned_region()

    # Funds are checked before any ownership or region-state mutation.
    player.money = 0.0
    ok, error = game.colonize("player-a", 20)
    assert ok is False
    assert "资金不足" in error
    assert game.regions[20]["owner"] is None

    # Existing owned-region and map-range restrictions remain in force.
    player.money = 10_000.0
    ok, error = game.colonize("player-a", 999)
    assert (ok, error) == (False, "地块不存在")

    ok, error = game.colonize("player-a", 30)
    assert (ok, error) == (False, "该地块已被占领")

    fake_regions[40] = {
        "c": "Testland D",
        "n": "Test Region D",
        "g": "test-d",
        "a": 1000.0,
        "lon": 3.0,
        "lat": 0.0,
        "adj": [],
    }
    ok, error = game.colonize("player-a", 40)
    assert (ok, error) == (False, "只能殖民相邻或军队已到达的无人土地")
    assert 40 not in game.regions

    player.alive = False
    ok, error = game.colonize("player-a", 20)
    assert (ok, error) == (False, "玩家不存在")
    player.alive = True

    game.paused = True
    ok, error = game.colonize("player-a", 20)
    assert (ok, error) == (False, "游戏未开始或已暂停")
    assert game.regions[20]["owner"] is None
