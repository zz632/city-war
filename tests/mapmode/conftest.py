"""Isolated fixtures for Map Mode engine tests."""

from types import SimpleNamespace

import pytest

from game.mapmode import engine
from game.mapmode import data as mdata


@pytest.fixture
def synthetic_regions():
    """Small, deterministic region graph; contains no persisted game state."""
    return {
        10: {
            "c": "Testland A",
            "n": "Test Region A",
            "g": "test-a",
            "a": 2500.0,
            "lon": 0.0,
            "lat": 0.0,
            "adj": [20],
        },
        20: {
            "c": "Testland B",
            "n": "Test Region B",
            "g": "test-b",
            "a": 10000.0,
            "lon": 1.0,
            "lat": 0.0,
            "adj": [10, 30],
        },
        30: {
            "c": "Testland C",
            "n": "Test Region C",
            "g": "test-c",
            "a": 40000.0,
            "lon": 2.0,
            "lat": 0.0,
            "adj": [20],
        },
    }


@pytest.fixture
def fake_regions(monkeypatch, synthetic_regions):
    """Replace the module cache for one test and restore it automatically."""
    monkeypatch.setattr(mdata, "_regions", synthetic_regions)
    return synthetic_regions


@pytest.fixture
def game():
    """A new in-memory MapGame; does not construct or bind a manager."""
    return engine.MapGame(
        "test-room",
        {
            "player-a": {"name": "Player A", "color": "#d94a4a"},
            "player-b": {"name": "Player B", "color": "#4a72d9"},
        },
    )


@pytest.fixture
def fixed_start_time(monkeypatch):
    """Use a stable timestamp for MapGame._start_playing()."""
    timestamp = 1_700_000_000.0
    monkeypatch.setattr(engine, "time", SimpleNamespace(time=lambda: timestamp))
    return timestamp
