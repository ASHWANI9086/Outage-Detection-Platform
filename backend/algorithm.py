import csv
import math
import networkx as nx
from typing import Dict, List, Tuple

class GridTopology:
    def __init__(self, poles_csv: str, dt_csv: str):
        self.poles = {}
        self.dts = {}
        self.graph = nx.DiGraph()
        
        self.load_data(poles_csv, dt_csv)
        self.build_topology()
        
    def load_data(self, poles_csv, dt_csv):
        with open(dt_csv, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                self.dts[row['dt_id']] = row
                
        with open(poles_csv, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                self.poles[row['pole_id']] = row
                self.poles[row['pole_id']]['device_id'] = row.get('device_id', '')

    def get_distance(self, lat1, lon1, lat2, lon2):
        # Simple Euclidean distance for local inference
        return math.sqrt((float(lat1) - float(lat2))**2 + (float(lon1) - float(lon2))**2)

    def build_topology(self):
        # Group poles by DT
        dt_to_poles = {dt_id: [] for dt_id in self.dts.keys()}
        for p_id, p_data in self.poles.items():
            dt_to_poles[p_data['dt_id']].append(p_id)
            self.graph.add_node(p_id, **p_data)
            
        for dt_id, dt_data in self.dts.items():
            self.graph.add_node(dt_id, **dt_data)
            poles_in_dt = dt_to_poles[dt_id]
            
            # Check if this DT has missing topology by checking first pole
            if not poles_in_dt:
                continue
                
            has_topology = bool(self.poles[poles_in_dt[0]]['parent_pole_id'])
            
            if has_topology:
                for p_id in poles_in_dt:
                    parent = self.poles[p_id]['parent_pole_id']
                    if parent:
                        self.graph.add_edge(parent, p_id)
                    else:
                        self.graph.add_edge(dt_id, p_id) # Direct to DT if no parent but has topology (seq 1)
            else:
                # 60% Missing Topology -> Minimum Spanning Tree Inference based on Geography
                complete_graph = nx.Graph()
                nodes_to_connect = [dt_id] + poles_in_dt
                
                # We need coords
                coords = {}
                for n in nodes_to_connect:
                    if n.startswith('D-'):
                        coords[n] = (float(self.dts[n]['lat']), float(self.dts[n]['lon']))
                    else:
                        coords[n] = (float(self.poles[n]['lat']), float(self.poles[n]['lon']))
                        
                for i in range(len(nodes_to_connect)):
                    for j in range(i+1, len(nodes_to_connect)):
                        n1 = nodes_to_connect[i]
                        n2 = nodes_to_connect[j]
                        dist = self.get_distance(coords[n1][0], coords[n1][1], coords[n2][0], coords[n2][1])
                        complete_graph.add_edge(n1, n2, weight=dist)
                        
                mst = nx.minimum_spanning_tree(complete_graph)
                
                # Make it directed outward from the DT
                bfs_edges = list(nx.bfs_edges(mst, source=dt_id))
                self.graph.add_edges_from(bfs_edges)

    def localize_fault(self, dark_poles: set, live_poles: set) -> List[Tuple[str, str]]:
        # This function takes current known dark poles and live poles and finds the exact span(s)
        # Returns list of (parent, child) representing the span.
        faults = []
        
        # We look for edges where parent is LIVE and child is DARK
        # OR parent is DT and child is DARK (meaning span off the transformer)
        # OR DT is dead (feeder/transformer fault)
        
        for u, v in self.graph.edges():
            # If child is in dark_poles
            if v in dark_poles:
                # Is parent explicitly live? 
                # If parent is a DT, we assume it's live unless all poles on it are dead and we have feeder info
                if u.startswith('D-'):
                    faults.append((u, v))
                elif u not in dark_poles:
                    faults.append((u, v))
                    
        return faults
