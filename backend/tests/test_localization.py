"""
Unit Tests — Fault Localization Engine
======================================
Covers span faults, DT faults, feeder faults, dead sensor filtering,
and hierarchical fault suppression (preventing duplicates).

Run: python -m pytest tests/test_localization.py -v
"""

import sys
import os
import pytest
import networkx as nx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from localization_engine import FaultDetector, GridGraph, Incident


class MockGridGraph(GridGraph):
    """
    A GridGraph that can be constructed entirely in-memory for testing,
    bypassing the CSV loading.
    """
    def __init__(self):
        self.graph = nx.DiGraph()
        self.dts = {}
        self.poles = {}
        self.dt_has_topology = {}
        self.feeder_to_dts = {}

    def add_dt(self, dt_id: str, feeder_id: str, has_topology: bool = True):
        self.dts[dt_id] = {"dt_id": dt_id, "feeder_id": feeder_id}
        self.dt_has_topology[dt_id] = has_topology
        self.feeder_to_dts.setdefault(feeder_id, set()).add(dt_id)
        self.graph.add_node(dt_id, node_type="dt", dt_id=dt_id, feeder_id=feeder_id)

    def add_pole(self, pole_id: str, dt_id: str, parent: str):
        self.poles[pole_id] = {"pole_id": pole_id, "dt_id": dt_id}
        self.graph.add_node(pole_id, node_type="pole", dt_id=dt_id)
        if parent:
            self.graph.add_edge(parent, pole_id)


@pytest.fixture
def basic_grid():
    """
    Creates a simple known-topology grid:
    F-01
     └── D-01
          ├── P-1
          │    └── P-2
          │         └── P-3
          └── P-4
    """
    grid = MockGridGraph()
    grid.add_dt("D-01", "F-01")
    grid.add_pole("P-1", "D-01", parent="D-01")
    grid.add_pole("P-2", "D-01", parent="P-1")
    grid.add_pole("P-3", "D-01", parent="P-2")
    grid.add_pole("P-4", "D-01", parent="D-01")
    return grid


def test_span_fault_simple(basic_grid):
    """Span fault between P-1 and P-2."""
    detector = FaultDetector(basic_grid)
    
    live = {"P-1", "P-4"}
    dark = {"P-2", "P-3"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.incident_type == "SPAN"
    assert inc.parent_node == "P-1"
    assert inc.child_node == "P-2"
    assert inc.affected_poles_count == 2
    assert inc.confidence_score == 1.0


def test_dead_sensor_filtering(basic_grid):
    """
    P-2 reports dark, but P-3 is live. P-2 is physically impossible to be dead.
    It should be filtered out, resulting in NO incidents.
    """
    detector = FaultDetector(basic_grid)
    
    live = {"P-1", "P-3"}
    dark = {"P-2"}
    
    incidents = detector.evaluate(live, dark)
    assert len(incidents) == 0


def test_dt_fault_suppresses_span_faults(basic_grid):
    """
    If all poles under D-01 are dark, we should get ONE DT fault,
    not multiple span faults.
    """
    # Add a live DT to the same feeder so it doesn't trigger a feeder fault
    basic_grid.add_dt("D-02", "F-01")
    basic_grid.add_pole("P-99", "D-02", parent="D-02")
    
    detector = FaultDetector(basic_grid)
    
    live = {"P-99"}
    dark = {"P-1", "P-2", "P-3", "P-4"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 1
    assert incidents[0].incident_type == "DT"
    assert incidents[0].target_id == "D-01"


def test_feeder_fault_suppresses_dt_faults():
    """
    If multiple DTs on the same feeder all have entirely dark poles,
    we should get ONE feeder fault.
    """
    grid = MockGridGraph()
    grid.add_dt("D-01", "F-01")
    grid.add_pole("P-1", "D-01", parent="D-01")
    
    grid.add_dt("D-02", "F-01")
    grid.add_pole("P-2", "D-02", parent="D-02")
    
    detector = FaultDetector(grid)
    
    live = set()
    dark = {"P-1", "P-2"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 1
    assert incidents[0].incident_type == "FEEDER"
    assert incidents[0].target_id == "F-01"


def test_missing_topology_confidence_penalty():
    """
    If a DT is marked as inferred topology, span faults get a 0.6 confidence score.
    """
    grid = MockGridGraph()
    grid.add_dt("D-01", "F-01", has_topology=False)
    grid.add_pole("P-1", "D-01", parent="D-01")
    grid.add_pole("P-2", "D-01", parent="P-1")
    
    detector = FaultDetector(grid)
    
    live = {"P-1"}
    dark = {"P-2"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 1
    assert incidents[0].confidence_score == 0.6


def test_multiple_simultaneous_faults():
    """
    Two independent span faults on different branches should yield two incidents.
    F-01
     └── D-01
          ├── P-1 -> P-2 (dark) -> P-3 (dark)
          └── P-4 -> P-5 (dark)
    """
    grid = MockGridGraph()
    grid.add_dt("D-01", "F-01")
    grid.add_pole("P-1", "D-01", parent="D-01")
    grid.add_pole("P-2", "D-01", parent="P-1")
    grid.add_pole("P-3", "D-01", parent="P-2")
    
    grid.add_pole("P-4", "D-01", parent="D-01")
    grid.add_pole("P-5", "D-01", parent="P-4")
    
    detector = FaultDetector(grid)
    
    live = {"P-1", "P-4"}
    dark = {"P-2", "P-3", "P-5"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 2
    types = [inc.incident_type for inc in incidents]
    targets = {inc.target_id for inc in incidents}
    assert types == ["SPAN", "SPAN"]
    assert targets == {"P-1-P-2", "P-4-P-5"}


def test_no_devices_reporting():
    """If no devices report state, no incidents are generated."""
    grid = MockGridGraph()
    grid.add_dt("D-01", "F-01")
    grid.add_pole("P-1", "D-01", parent="D-01")
    
    detector = FaultDetector(grid)
    assert len(detector.evaluate(set(), set())) == 0


def test_poles_without_devices_skipped(basic_grid):
    """
    Poles without devices (neither live nor dark explicitly) shouldn't break the boundary.
    D-01 -> P-1 (live) -> P-2 (no device) -> P-3 (dark)
    The fault boundary is exactly P-1 to P-2 because P-2 is the first downstream node
    that might be dead (and we know its child P-3 is definitely dead).
    """
    detector = FaultDetector(basic_grid)
    
    # P-2 has no device, so it's not in live or dark sets
    live = {"P-1"}
    dark = {"P-3"}
    
    incidents = detector.evaluate(live, dark)
    
    assert len(incidents) == 1
    assert incidents[0].parent_node == "P-1"
    assert incidents[0].child_node == "P-2"
