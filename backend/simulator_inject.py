import requests
import json
import time
from datetime import datetime, timezone

# We will simulate a wire breaking at Pole P-000010
payload = {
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
res = requests.post("http://127.0.0.1:8000/api/telemetry", json=payload)
print("Response:", res.status_code, res.json())
