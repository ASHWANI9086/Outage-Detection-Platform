import requests
import json
import time
from datetime import datetime, timezone

# 1. Inject power fault
fault_payload = {
    "device_id": "KSPDB-P-000010",
    "pole_id": "P-000010",
    "event": "power_lost",
    "energized": False,
    "ts": datetime.now(timezone.utc).isoformat(),
    "seq": 100,
    "battery_mv": 3480,
    "rssi": -91,
    "fw": "1.4.2"
}

print("Injecting fault at pole P-000010...")
res = requests.post("http://127.0.0.1:8000/api/telemetry", json=fault_payload)
print("Response:", res.status_code, res.json())

# 2. Wait 30 seconds and send power_restored telemetry
print("Waiting 30 seconds before restoring power...")
time.sleep(30)

restore_payload = {
    "device_id": "KSPDB-P-000010",
    "pole_id": "P-000010",
    "event": "power_restored",
    "energized": True,
    "ts": datetime.now(timezone.utc).isoformat(),
    "seq": 101,
    "battery_mv": 3500,
    "rssi": -90,
    "fw": "1.4.2"
}

print("Injecting power restoration at pole P-000010...")
res = requests.post("http://127.0.0.1:8000/api/telemetry", json=restore_payload)
print("Response:", res.status_code, res.json())

