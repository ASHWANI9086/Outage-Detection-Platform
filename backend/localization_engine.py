"""
Fault Localization Engine
=========================
Identifies the exact physical boundary of power outages by analyzing
topology and telemetry data. Detects Feeder, Transformer (DT), and
Span faults hierarchically to prevent duplicate/cascading alerts.

Algorithm Highlights:
- Dead sensor filtering (a dark node with a live child is physically impossible).
- Hierarchical evaluation (Feeder → DT → Span).
- Topology confidence scoring (1.0 for known wiring, 0.6 for Geographic MST inference).
"""

import csv
import math
from dataclasses import dataclass
from typing import Dict, List, Set, Tuple, Optional

import networkx as nx


# ---------------------------------------------------------------------------
# Incident Output Model
# ---------------------------------------------------------------------------

@dataclass
class Incident:
    incident_type: str        # "FEEDER", "DT", "SPAN"
    target_id: str            # e.g., "F-01", "D-0042", or "P-10-P-11"
    feeder_id: str            # Topological root feeder
    dt_id: Optional[str]      # Topological root DT (None if it's a feeder fault)
    parent_node: str          # The upstream node (LIVE side of boundary)
    child_node: str           # The downstream node (DARK side of boundary)
    affected_poles_count: int # Estimated number of affected downstream poles
    confidence_score: float   # 0.0 to 1.0
    ai_summary: str
    
    @property
    def incident_key(self) -> str:
        """Unique key for deduplication."""
        return f"{self.incident_type}-{self.target_id}"


# ---------------------------------------------------------------------------
# Topology Graph Model
# ---------------------------------------------------------------------------

class GridGraph:
    """
    Loads CSV data and builds the directed network graph.
    Handles the 60% missing topology problem via Geographic Minimum Spanning Tree.
    """
    def __init__(self, poles_csv: str, dts_csv: str):
        self.graph = nx.DiGraph()
        
        self.dts: Dict[str, dict] = {}
        self.poles: Dict[str, dict] = {}
        self.dt_has_topology: Dict[str, bool] = {}
        self.feeder_to_dts: Dict[str, Set[str]] = {}
        
        self._load_data(poles_csv, dts_csv)
        self._build_topology()

    def _load_data(self, poles_csv: str, dts_csv: str):
        with open(dts_csv, "r") as f:
            for row in csv.DictReader(f):
                dt_id = row["dt_id"]
                self.dts[dt_id] = row
                feeder_id = row["feeder_id"]
                self.feeder_to_dts.setdefault(feeder_id, set()).add(dt_id)

        with open(poles_csv, "r") as f:
            for row in csv.DictReader(f):
                pole_id = row["pole_id"]
                row["device_id"] = row.get("device_id", "")
                self.poles[pole_id] = row

    def _get_distance(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Simple Euclidean distance for local geographic MST inference."""
        return math.sqrt((float(lat1) - float(lat2))**2 + (float(lon1) - float(lon2))**2)

    def _build_topology(self):
        # Group poles by DT
        dt_to_poles: Dict[str, List[str]] = {dt_id: [] for dt_id in self.dts.keys()}
        
        for p_id, p_data in self.poles.items():
            dt_to_poles[p_data["dt_id"]].append(p_id)
            self.graph.add_node(p_id, node_type="pole", **p_data)
            
        for dt_id, dt_data in self.dts.items():
            self.graph.add_node(dt_id, node_type="dt", **dt_data)
            
            poles_in_dt = dt_to_poles[dt_id]
            if not poles_in_dt:
                self.dt_has_topology[dt_id] = True
                continue
                
            # Check if this DT has missing topology (first pole lacks seq_on_line)
            has_topology = bool(self.poles[poles_in_dt[0]].get("seq_on_line"))
            self.dt_has_topology[dt_id] = has_topology
            
            if has_topology:
                # Direct wire based on explicit parent_pole_id
                for p_id in poles_in_dt:
                    parent = self.poles[p_id].get("parent_pole_id")
                    if parent:
                        self.graph.add_edge(parent, p_id)
                    else:
                        self.graph.add_edge(dt_id, p_id) # Trunk root connects to DT
            else:
                # 60% Missing Topology -> Minimum Spanning Tree Inference
                complete_graph = nx.Graph()
                nodes_to_connect = [dt_id] + poles_in_dt
                
                coords = {}
                for n in nodes_to_connect:
                    if n.startswith("D-"):
                        coords[n] = (float(self.dts[n]["lat"]), float(self.dts[n]["lon"]))
                    else:
                        coords[n] = (float(self.poles[n]["lat"]), float(self.poles[n]["lon"]))
                        
                # Connect every node to every other node with geographic distance as weight
                for i in range(len(nodes_to_connect)):
                    for j in range(i+1, len(nodes_to_connect)):
                        n1 = nodes_to_connect[i]
                        n2 = nodes_to_connect[j]
                        dist = self._get_distance(coords[n1][0], coords[n1][1], coords[n2][0], coords[n2][1])
                        complete_graph.add_edge(n1, n2, weight=dist)
                        
                mst = nx.minimum_spanning_tree(complete_graph)
                
                # Make it directed outward from the DT using BFS
                bfs_edges = list(nx.bfs_edges(mst, source=dt_id))
                self.graph.add_edges_from(bfs_edges)


# ---------------------------------------------------------------------------
# Localization Engine
# ---------------------------------------------------------------------------

class FaultDetector:
    """
    Executes the hierarchical fault localization algorithm against the current grid state.
    """
    def __init__(self, grid: GridGraph):
        self.grid = grid
        self.graph = grid.graph

    def evaluate(self, live_poles: Set[str], dark_poles: Set[str]) -> List[Incident]:
        """
        Detect and localize faults.
        
        Args:
            live_poles: Set of pole IDs reporting energized=True.
            dark_poles: Set of pole IDs reporting energized=False (or presumed dead).
            
        Returns:
            List of generated Incidents.
        """
        incidents: List[Incident] = []
        handled_poles: Set[str] = set()

        # Step 1: Noise Filtering (Dead Sensors)
        # If a dark pole has ANY live descendants, it's physically impossible for the
        # wire above it to be broken. It's just a dead sensor/modem.
        real_dark_poles = set()
        for dp in dark_poles:
            has_live_descendant = False
            try:
                for child in nx.descendants(self.graph, dp):
                    if child in live_poles:
                        has_live_descendant = True
                        break
            except nx.NetworkXError:
                pass
            
            if not has_live_descendant:
                real_dark_poles.add(dp)

        all_reporting = live_poles | real_dark_poles

        if not real_dark_poles:
            return []

        # Helper to get reporting poles for a collection of nodes
        def get_reporting(nodes: Set[str]) -> Set[str]:
            return {n for n in nodes if n in all_reporting}

        # Precompute DT and Feeder node associations
        dt_descendants = {}
        for dt_id in self.grid.dts.keys():
            try:
                dt_descendants[dt_id] = nx.descendants(self.graph, dt_id)
            except nx.NetworkXError:
                dt_descendants[dt_id] = set()

        # Step 2: Feeder Faults
        # If ALL reporting devices on a feeder are DARK, the whole feeder is out.
        for feeder_id, dts_on_feeder in self.grid.feeder_to_dts.items():
            feeder_poles = set()
            for dt_id in dts_on_feeder:
                feeder_poles.update(dt_descendants[dt_id])
                
            feeder_rep = get_reporting(feeder_poles)
            
            if len(feeder_rep) > 0 and feeder_rep.issubset(real_dark_poles):
                # Feeder fault detected!
                affected_count = len(feeder_poles)
                conf = 1.0  # Feeder-level faults are definitive
                
                incidents.append(Incident(
                    incident_type="FEEDER",
                    target_id=feeder_id,
                    feeder_id=feeder_id,
                    dt_id=None,
                    parent_node="SUBSTATION",
                    child_node=feeder_id,
                    affected_poles_count=affected_count,
                    confidence_score=conf,
                    ai_summary=f"CRITICAL: Complete feeder fault detected on {feeder_id}. {affected_count} poles affected."
                ))
                handled_poles.update(feeder_poles)

        # Step 3: Transformer (DT) Faults
        for dt_id in self.grid.dts.keys():
            # Skip if already part of a feeder fault
            dt_poles = dt_descendants[dt_id]
            if not dt_poles or dt_poles.issubset(handled_poles):
                continue
                
            dt_rep = get_reporting(dt_poles)
            
            if len(dt_rep) > 0 and dt_rep.issubset(real_dark_poles):
                # DT fault detected!
                affected_count = len(dt_poles)
                conf = 1.0 if self.grid.dt_has_topology[dt_id] else 0.8
                
                feeder_id = self.grid.dts[dt_id]["feeder_id"]
                incidents.append(Incident(
                    incident_type="DT",
                    target_id=dt_id,
                    feeder_id=feeder_id,
                    dt_id=dt_id,
                    parent_node=feeder_id,
                    child_node=dt_id,
                    affected_poles_count=affected_count,
                    confidence_score=conf,
                    ai_summary=f"MAJOR: Distribution Transformer {dt_id} is completely offline. {affected_count} poles affected."
                ))
                handled_poles.update(dt_poles)

        # Step 4: Span Faults (Local broken wires)
        remaining_dark = real_dark_poles - handled_poles
        
        # To handle poles without devices, we find the highest dark node on any branch.
        # A node is the "highest dark node" if none of its ancestors are in remaining_dark.
        highest_dark_nodes = set()
        for v in remaining_dark:
            ancestors = nx.ancestors(self.graph, v)
            if not ancestors.intersection(remaining_dark):
                highest_dark_nodes.add(v)

        for v in highest_dark_nodes:
            # Trace up from v to find the first known LIVE node (or DT)
            parent_node = None
            curr = v
            path = [curr]
            while True:
                try:
                    preds = list(self.graph.predecessors(curr))
                    if not preds:
                        parent_node = curr # Fallback
                        break
                    p = preds[0]
                    path.append(p)
                    if p in live_poles or p.startswith("D-"):
                        parent_node = p
                        break
                    curr = p
                except Exception:
                    parent_node = curr
                    break
                    
            # The actual span is (parent_node, direct_child_of_parent)
            path.reverse() # now from parent_node down to v
            child_node = path[1] if len(path) > 1 else v
                    
            dt_id = self.graph.nodes[v].get("dt_id")
            feeder_id = self.grid.dts[dt_id]["feeder_id"] if dt_id else "UNKNOWN"
            
            try:
                descendants = nx.descendants(self.graph, v)
            except nx.NetworkXError:
                descendants = set()
                
            affected_count = len(descendants) + 1 # +1 for v itself
            
            # Confidence scoring based on topology source
            has_explicit_topo = dt_id and self.grid.dt_has_topology.get(dt_id, False)
            conf = 1.0 if has_explicit_topo else 0.60
            
            conf_str = "High" if conf == 1.0 else "Medium (Inferred Topology)"
            
            incidents.append(Incident(
                incident_type="SPAN",
                target_id=f"{parent_node}-{child_node}",
                feeder_id=feeder_id,
                dt_id=dt_id,
                parent_node=parent_node,
                child_node=child_node,
                affected_poles_count=affected_count,
                confidence_score=conf,
                ai_summary=f"Span fault located between {parent_node} and {child_node}. Confidence: {conf_str}. {affected_count} poles affected downstream."
            ))
            
            handled_poles.add(v)
            handled_poles.update(descendants)

        return incidents
