"""
Synthetic Electricity Distribution Network Generator
=====================================================
Generates a physically plausible radial-tree distribution network
with realistic GPS coordinates, branching topology, and controlled
data quality degradation.

Output: data/transformers.csv, data/poles.csv
Compatible with algorithm.py and main.py CSV schemas.

Algorithm:
    1. Generate feeder service zones (angular slices around city center)
    2. Scatter DTs within feeder zones using Gaussian clustering
    3. Build radial pole trees per DT (trunk + T-junction branches)
    4. Apply data quality degradation (missing topology, devices, pincodes)
    5. Export CSVs
"""

import csv
import math
import os
import random
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SEED = 42

# Network scale
N_FEEDERS = 4                       # 3-5 feeders
N_DTS_TOTAL = 30                    # 20-40 transformers
TARGET_POLE_RANGE = (2000, 5000)    # Total pole count target

# DT placement
CENTER_LAT = 12.9716                # Bengaluru city center
CENTER_LON = 77.5946
FEEDER_RADIUS_KM = (1.0, 3.5)      # DT distance from feeder origin

# Pole tree geometry
TRUNK_LENGTH_RANGE = (15, 40)       # Poles on the main trunk
SPAN_METERS_RANGE = (30, 50)        # Real Indian LT span: 30-50m
BEARING_DRIFT_DEG = (-12, 12)       # Road curvature per step

# Branching
BRANCH_PROBABILITY = 0.18           # Per-trunk-pole chance of T-junction
BRANCH_LENGTH_RANGE = (3, 15)       # Poles per branch
MAX_BRANCH_DEPTH = 2                # Sub-branching depth
BRANCH_ANGLE_DEG = (55, 95)         # Fork angle off trunk

# Data quality degradation
MISSING_TOPOLOGY_RATIO = 0.60       # 60% of DTs lose wiring order
MISSING_DEVICE_RATIO = 0.09         # 9% of poles lose device
MISSING_PINCODE_RATIO = 0.03        # 3% of poles lose pincode

# Pole type distribution (weighted)
POLE_TYPES = [
    ("LT-9m-PCC", 0.70),
    ("LT-8m-RSJ", 0.15),
    ("LT-11m-PSC", 0.10),
    ("LT-9m-Wooden", 0.05),
]

# DT capacity distribution (weighted)
DT_CAPACITIES = [
    (63,   0.10),
    (100,  0.35),
    (250,  0.30),
    (500,  0.20),
    (1000, 0.05),
]

# Ward codes per feeder
WARD_POOL = [
    "W-084", "W-085", "W-086", "W-087", "W-088",
    "W-110", "W-111", "W-112", "W-150", "W-151",
    "W-160", "W-161", "W-175", "W-176", "W-198",
]

PINCODE_POOL = ["560078", "560034", "560037", "560043", "560085", "560001"]

# ---------------------------------------------------------------------------
# Geo Utilities
# ---------------------------------------------------------------------------

METERS_PER_DEG_LAT = 111_320.0     # ~111.32 km per degree of latitude


def step_coordinate(lat: float, lon: float, bearing_deg: float,
                    distance_m: float) -> Tuple[float, float]:
    """
    Move from (lat, lon) by distance_m meters along bearing_deg.
    Uses equirectangular approximation — accurate at city scale.
    """
    bearing_rad = math.radians(bearing_deg)
    d_lat = (distance_m * math.cos(bearing_rad)) / METERS_PER_DEG_LAT
    d_lon = (distance_m * math.sin(bearing_rad)) / (
        METERS_PER_DEG_LAT * math.cos(math.radians(lat))
    )
    return round(lat + d_lat, 6), round(lon + d_lon, 6)


def weighted_choice(options: list):
    """Pick from a list of (value, weight) tuples."""
    values, weights = zip(*options)
    return random.choices(values, weights=weights, k=1)[0]


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class Feeder:
    feeder_id: str
    bearing_deg: float          # Central bearing of the angular zone
    spread_deg: float           # Half-width of the angular zone
    origin_lat: float
    origin_lon: float
    wards: List[str] = field(default_factory=list)
    pincodes: List[str] = field(default_factory=list)


@dataclass
class DT:
    dt_id: str
    feeder_id: str
    lat: float
    lon: float
    capacity_kva: int
    households_served: int


@dataclass
class Pole:
    pole_id: str
    lat: float
    lon: float
    feeder_id: str
    dt_id: str
    seq_on_line: Optional[int]       # None if topology missing
    parent_pole_id: Optional[str]    # None if topology missing or first pole
    pole_type: str
    ward: str
    pincode: str
    device_id: str                   # "" if missing


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

class NetworkGenerator:
    """Generates a synthetic radial-tree distribution network."""

    def __init__(self, seed: int = SEED):
        random.seed(seed)
        self.feeders: List[Feeder] = []
        self.dts: List[DT] = []
        self.poles: List[Pole] = []
        self._pole_counter = 0
        self._dt_counter = 0

    # -- Step 1: Feeders -------------------------------------------------------

    def _generate_feeders(self):
        """
        Place feeders in angular slices around the city center.
        Each feeder owns a pie-slice of the service area.
        """
        slice_deg = 360.0 / N_FEEDERS
        for i in range(N_FEEDERS):
            feeder_id = f"F-{str(i + 1).zfill(2)}"
            bearing = i * slice_deg + random.uniform(-10, 10)

            # Feeder origin is ~0.5 km from center along its bearing
            origin_lat, origin_lon = step_coordinate(
                CENTER_LAT, CENTER_LON, bearing, random.uniform(300, 700)
            )

            # Assign 2-4 wards and 1-2 pincodes per feeder
            wards = random.sample(WARD_POOL, k=random.randint(2, 4))
            pincodes = random.sample(PINCODE_POOL, k=random.randint(1, 2))

            self.feeders.append(Feeder(
                feeder_id=feeder_id,
                bearing_deg=bearing,
                spread_deg=slice_deg / 2,
                origin_lat=origin_lat,
                origin_lon=origin_lon,
                wards=wards,
                pincodes=pincodes,
            ))

    # -- Step 2: Distribution Transformers ------------------------------------

    def _generate_dts(self):
        """
        Scatter DTs within each feeder's angular zone using Gaussian
        distance from the feeder origin. DTs cluster near the origin
        (denser residential areas) and thin out toward the periphery.
        """
        # Distribute DTs across feeders roughly evenly, with jitter
        base_per_feeder = N_DTS_TOTAL // N_FEEDERS
        remainder = N_DTS_TOTAL % N_FEEDERS
        counts = [base_per_feeder] * N_FEEDERS
        for i in range(remainder):
            counts[i] += 1
        random.shuffle(counts)

        for feeder, count in zip(self.feeders, counts):
            for _ in range(count):
                self._dt_counter += 1
                dt_id = f"D-{str(self._dt_counter).zfill(4)}"

                # Random bearing within the feeder's slice
                angle = feeder.bearing_deg + random.gauss(0, feeder.spread_deg * 0.5)

                # Distance: Gaussian centered at ~1.5km, clipped to range
                dist_km = max(
                    FEEDER_RADIUS_KM[0],
                    min(FEEDER_RADIUS_KM[1], random.gauss(1.8, 0.8))
                )

                lat, lon = step_coordinate(
                    feeder.origin_lat, feeder.origin_lon,
                    angle, dist_km * 1000
                )

                capacity = weighted_choice(DT_CAPACITIES)
                # Households roughly proportional to capacity
                hh_base = capacity * random.uniform(0.3, 0.7)
                households = max(30, int(hh_base + random.gauss(0, 20)))

                self.dts.append(DT(
                    dt_id=dt_id,
                    feeder_id=feeder.feeder_id,
                    lat=lat,
                    lon=lon,
                    capacity_kva=capacity,
                    households_served=households,
                ))

    # -- Step 3: Pole Tree Generation -----------------------------------------

    def _get_feeder_for_dt(self, dt: DT) -> Feeder:
        """Lookup the Feeder object for a DT."""
        for f in self.feeders:
            if f.feeder_id == dt.feeder_id:
                return f
        raise ValueError(f"No feeder found for {dt.feeder_id}")

    def _next_pole_id(self) -> str:
        self._pole_counter += 1
        return f"P-{str(self._pole_counter).zfill(6)}"

    def _generate_branch(
        self,
        dt: DT,
        feeder: Feeder,
        start_lat: float,
        start_lon: float,
        parent_pole_id: str,
        bearing: float,
        seq_start: int,
        depth: int,
    ) -> Tuple[List[Pole], int]:
        """
        Recursively generate a branch of poles.
        Returns (list_of_poles, next_seq_number).
        """
        branch_len = random.randint(*BRANCH_LENGTH_RANGE)
        poles = []
        cur_lat, cur_lon = start_lat, start_lon
        cur_bearing = bearing
        cur_parent = parent_pole_id
        seq = seq_start

        for i in range(branch_len):
            # Drift the bearing slightly (road curvature)
            cur_bearing += random.uniform(*BEARING_DRIFT_DEG)

            # Step forward
            span_m = random.uniform(*SPAN_METERS_RANGE)
            cur_lat, cur_lon = step_coordinate(cur_lat, cur_lon, cur_bearing, span_m)

            pole_id = self._next_pole_id()
            pole = Pole(
                pole_id=pole_id,
                lat=cur_lat,
                lon=cur_lon,
                feeder_id=dt.feeder_id,
                dt_id=dt.dt_id,
                seq_on_line=seq,
                parent_pole_id=cur_parent,
                pole_type=weighted_choice(POLE_TYPES),
                ward=random.choice(feeder.wards),
                pincode=random.choice(feeder.pincodes),
                device_id=f"KSPDB-{pole_id}",  # Device assigned; degraded later
            )
            poles.append(pole)
            cur_parent = pole_id
            seq += 1

            # Possibly spawn a sub-branch (if not too deep)
            if depth < MAX_BRANCH_DEPTH and random.random() < BRANCH_PROBABILITY * 0.5:
                sub_bearing = cur_bearing + random.choice([-1, 1]) * random.uniform(
                    *BRANCH_ANGLE_DEG
                )
                sub_poles, seq = self._generate_branch(
                    dt, feeder, cur_lat, cur_lon, pole_id,
                    sub_bearing, seq, depth + 1,
                )
                poles.extend(sub_poles)

        return poles, seq

    def _generate_poles_for_dt(self, dt: DT) -> List[Pole]:
        """
        Build a radial pole tree for one DT:
          - A main trunk line exits the DT in a random bearing.
          - T-junction branches fork off the trunk at intervals.
          - Sub-branches fork off branches (depth-limited).
        """
        feeder = self._get_feeder_for_dt(dt)

        # Primary trunk direction
        trunk_bearing = random.uniform(0, 360)
        trunk_length = random.randint(*TRUNK_LENGTH_RANGE)

        all_poles: List[Pole] = []
        cur_lat, cur_lon = dt.lat, dt.lon
        cur_bearing = trunk_bearing
        parent_pole_id: Optional[str] = None
        seq = 1

        for i in range(trunk_length):
            # Drift bearing slightly for road curvature
            cur_bearing += random.uniform(*BEARING_DRIFT_DEG)

            # Step forward along the trunk
            span_m = random.uniform(*SPAN_METERS_RANGE)
            cur_lat, cur_lon = step_coordinate(cur_lat, cur_lon, cur_bearing, span_m)

            pole_id = self._next_pole_id()
            pole = Pole(
                pole_id=pole_id,
                lat=cur_lat,
                lon=cur_lon,
                feeder_id=dt.feeder_id,
                dt_id=dt.dt_id,
                seq_on_line=seq,
                parent_pole_id=parent_pole_id,
                pole_type=weighted_choice(POLE_TYPES),
                ward=random.choice(feeder.wards),
                pincode=random.choice(feeder.pincodes),
                device_id=f"KSPDB-{pole_id}",
            )
            all_poles.append(pole)
            parent_pole_id = pole_id
            seq += 1

            # T-junction: possibly spawn a branch
            if random.random() < BRANCH_PROBABILITY:
                branch_bearing = cur_bearing + random.choice([-1, 1]) * random.uniform(
                    *BRANCH_ANGLE_DEG
                )
                branch_poles, seq = self._generate_branch(
                    dt, feeder, cur_lat, cur_lon, pole_id,
                    branch_bearing, seq, depth=1,
                )
                all_poles.extend(branch_poles)

        return all_poles

    def _generate_all_poles(self):
        """
        Generate poles for all DTs, adaptively scaling trunk/branch sizes
        to hit the target total pole count.
        """
        # First pass: generate all poles
        for dt in self.dts:
            dt_poles = self._generate_poles_for_dt(dt)
            self.poles.extend(dt_poles)

        total = len(self.poles)
        target_min, target_max = TARGET_POLE_RANGE

        # If we're below the minimum, extend some DTs with extra branches
        if total < target_min:
            deficit = target_min - total
            # Pick random DTs and add extra trunk extensions
            while len(self.poles) < target_min:
                dt = random.choice(self.dts)
                feeder = self._get_feeder_for_dt(dt)
                # Find the last pole of this DT to extend from
                dt_poles = [p for p in self.poles if p.dt_id == dt.dt_id]
                if not dt_poles:
                    continue
                tip = dt_poles[-1]
                ext_bearing = random.uniform(0, 360)
                extra, _ = self._generate_branch(
                    dt, feeder, tip.lat, tip.lon, tip.pole_id,
                    ext_bearing, seq_start=len(dt_poles) + 1, depth=1,
                )
                self.poles.extend(extra)

        # If we're above the maximum, trim poles from the largest DTs
        if len(self.poles) > target_max:
            # Group by DT, trim from the biggest
            while len(self.poles) > target_max:
                dt_groups = {}
                for p in self.poles:
                    dt_groups.setdefault(p.dt_id, []).append(p)
                largest_dt = max(dt_groups, key=lambda k: len(dt_groups[k]))
                # Remove the last pole from the largest DT
                last_pole = dt_groups[largest_dt][-1]
                self.poles.remove(last_pole)
                self._pole_counter -= 1

    # -- Step 4: Data Quality Degradation -------------------------------------

    def _degrade_topology(self):
        """
        Strip topology (seq_on_line, parent_pole_id) from ~60% of DTs.
        The GPS coordinates remain — only the explicit wiring order is lost.
        This simulates real-world asset management data gaps.
        """
        dt_ids = [dt.dt_id for dt in self.dts]
        n_missing = int(len(dt_ids) * MISSING_TOPOLOGY_RATIO)
        missing_dts = set(random.sample(dt_ids, n_missing))

        for pole in self.poles:
            if pole.dt_id in missing_dts:
                pole.seq_on_line = None
                pole.parent_pole_id = None

    def _degrade_devices(self):
        """
        Remove device_id from ~9% of poles. Slightly biased toward
        branch tips (higher index within each DT) since exposed
        endpoints fail more often in the field.
        """
        # Group poles by DT, sort by seq to identify tips
        dt_groups = {}
        for i, pole in enumerate(self.poles):
            dt_groups.setdefault(pole.dt_id, []).append(i)

        # Build a weighted list: later poles in a DT are slightly more
        # likely to lose devices
        indices_with_weight = []
        for dt_id, idx_list in dt_groups.items():
            for rank, idx in enumerate(idx_list):
                # Weight increases linearly toward the end of the DT's poles
                weight = 1.0 + (rank / max(len(idx_list), 1)) * 0.5
                indices_with_weight.append((idx, weight))

        n_remove = int(len(self.poles) * MISSING_DEVICE_RATIO)

        # Weighted sampling without replacement
        idxs = [iw[0] for iw in indices_with_weight]
        wts = [iw[1] for iw in indices_with_weight]
        chosen = set()
        while len(chosen) < n_remove:
            pick = random.choices(idxs, weights=wts, k=1)[0]
            chosen.add(pick)

        for idx in chosen:
            self.poles[idx].device_id = ""

    def _degrade_pincodes(self):
        """Remove pincode from ~3% of poles at random."""
        n_remove = int(len(self.poles) * MISSING_PINCODE_RATIO)
        chosen = random.sample(range(len(self.poles)), n_remove)
        for idx in chosen:
            self.poles[idx].pincode = ""

    # -- Step 5: Renumber poles sequentially -----------------------------------

    def _renumber_poles(self):
        """
        After trimming/extending, renumber all poles sequentially so IDs
        are contiguous (P-000001 through P-NNNNNN). Also fix parent refs
        and device_id references.
        """
        old_to_new = {}
        for i, pole in enumerate(self.poles, start=1):
            old_id = pole.pole_id
            new_id = f"P-{str(i).zfill(6)}"
            old_to_new[old_id] = new_id
            pole.pole_id = new_id
            # Update device_id if it was present
            if pole.device_id:
                pole.device_id = f"KSPDB-{new_id}"

        # Fix parent references
        for pole in self.poles:
            if pole.parent_pole_id and pole.parent_pole_id in old_to_new:
                pole.parent_pole_id = old_to_new[pole.parent_pole_id]

        # Re-sequence within each DT (for poles that still have topology)
        dt_groups = {}
        for pole in self.poles:
            dt_groups.setdefault(pole.dt_id, []).append(pole)

        for dt_id, poles_in_dt in dt_groups.items():
            seq = 1
            for pole in poles_in_dt:
                if pole.seq_on_line is not None:
                    pole.seq_on_line = seq
                    seq += 1

    # -- Export ----------------------------------------------------------------

    def _export_csvs(self, output_dir: str):
        """Write transformers.csv and poles.csv matching the existing schema."""
        os.makedirs(output_dir, exist_ok=True)

        # transformers.csv
        dt_path = os.path.join(output_dir, "transformers.csv")
        with open(dt_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "dt_id", "feeder_id", "lat", "lon",
                "capacity_kva", "households_served",
            ])
            for dt in self.dts:
                writer.writerow([
                    dt.dt_id, dt.feeder_id, dt.lat, dt.lon,
                    dt.capacity_kva, dt.households_served,
                ])

        # poles.csv
        pole_path = os.path.join(output_dir, "poles.csv")
        with open(pole_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "pole_id", "lat", "lon", "feeder_id", "dt_id",
                "seq_on_line", "parent_pole_id", "pole_type",
                "ward", "pincode", "device_id",
            ])
            for pole in self.poles:
                writer.writerow([
                    pole.pole_id,
                    pole.lat,
                    pole.lon,
                    pole.feeder_id,
                    pole.dt_id,
                    pole.seq_on_line if pole.seq_on_line is not None else "",
                    pole.parent_pole_id if pole.parent_pole_id else "",
                    pole.pole_type,
                    pole.ward,
                    pole.pincode,
                    pole.device_id,
                ])

    # -- Stats -----------------------------------------------------------------

    def _print_stats(self):
        """Print generation statistics for verification."""
        total_poles = len(self.poles)
        total_dts = len(self.dts)
        total_feeders = len(self.feeders)

        # Topology stats
        dts_with_topology = set()
        dts_without_topology = set()
        for pole in self.poles:
            if pole.seq_on_line is not None:
                dts_with_topology.add(pole.dt_id)
            else:
                dts_without_topology.add(pole.dt_id)
        # DTs that appear only in the "without" set
        pure_missing = dts_without_topology - dts_with_topology

        # Device stats
        poles_without_device = sum(1 for p in self.poles if not p.device_id)
        device_pct = (poles_without_device / total_poles) * 100 if total_poles else 0

        # Pincode stats
        poles_without_pincode = sum(1 for p in self.poles if not p.pincode)
        pincode_pct = (poles_without_pincode / total_poles) * 100 if total_poles else 0

        # Poles per DT distribution
        dt_counts = {}
        for p in self.poles:
            dt_counts[p.dt_id] = dt_counts.get(p.dt_id, 0) + 1
        avg_poles = total_poles / total_dts if total_dts else 0
        min_poles = min(dt_counts.values()) if dt_counts else 0
        max_poles = max(dt_counts.values()) if dt_counts else 0

        print("=" * 60)
        print("  SYNTHETIC NETWORK GENERATION COMPLETE")
        print("=" * 60)
        print(f"  Feeders:              {total_feeders}")
        print(f"  Transformers (DTs):   {total_dts}")
        print(f"  Poles:                {total_poles}")
        print(f"  Poles/DT:             avg={avg_poles:.0f}, "
              f"min={min_poles}, max={max_poles}")
        print("-" * 60)
        print(f"  DTs missing topology: {len(pure_missing)}/{total_dts} "
              f"({len(pure_missing)/total_dts*100:.1f}%)")
        print(f"  Poles without device: {poles_without_device}/{total_poles} "
              f"({device_pct:.1f}%)")
        print(f"  Poles without pincode:{poles_without_pincode}/{total_poles} "
              f"({pincode_pct:.1f}%)")
        print("=" * 60)

    # -- Orchestrator ----------------------------------------------------------

    def generate(self, output_dir: str = "data"):
        """Run the full generation pipeline."""
        print("Generating Synthetic Network...")

        print("  [1/6] Generating feeders...")
        self._generate_feeders()

        print("  [2/6] Placing distribution transformers...")
        self._generate_dts()

        print("  [3/6] Building radial pole trees...")
        self._generate_all_poles()

        print("  [4/6] Renumbering poles...")
        self._renumber_poles()

        print("  [5/6] Applying data quality degradation...")
        self._degrade_topology()
        self._degrade_devices()
        self._degrade_pincodes()

        print("  [6/6] Exporting CSVs...")
        self._export_csvs(output_dir)

        self._print_stats()


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

def generate_network():
    """Legacy entry point matching the original simulator API."""
    gen = NetworkGenerator(seed=SEED)
    gen.generate(output_dir="data")


if __name__ == "__main__":
    generate_network()
