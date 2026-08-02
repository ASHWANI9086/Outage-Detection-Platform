import os
import csv
import time
import logging
import psycopg2
from psycopg2.extras import execute_batch

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://propel:propelpassword@db:5432/propel_grid")

def seed_database():
    retries = 5
    conn = None
    while retries > 0:
        try:
            conn = psycopg2.connect(DATABASE_URL)
            break
        except psycopg2.OperationalError:
            logger.warning("Database not ready yet, retrying in 2 seconds...")
            time.sleep(2)
            retries -= 1

    if not conn:
        logger.error("Could not connect to database.")
        return

    cur = conn.cursor()

    # Seed Feeders (Dummy data since CSV doesn't have feeder names)
    cur.execute("INSERT INTO feeders (feeder_id, name, substation_id) VALUES ('F-01', 'North Feeder', 'SUB-1') ON CONFLICT DO NOTHING;")
    cur.execute("INSERT INTO feeders (feeder_id, name, substation_id) VALUES ('F-02', 'South Feeder', 'SUB-1') ON CONFLICT DO NOTHING;")
    cur.execute("INSERT INTO feeders (feeder_id, name, substation_id) VALUES ('F-03', 'East Feeder', 'SUB-2') ON CONFLICT DO NOTHING;")
    
    # Read Transformers
    dts = []
    with open('data/transformers.csv', 'r') as f:
        reader = csv.DictReader(f)
        for row in reader:
            lon = row.get('lon') or row.get('lng')
            dts.append((row['dt_id'], row['feeder_id'], float(row['lat']), float(lon)))
    
    execute_batch(cur, """
        INSERT INTO distribution_transformers (dt_id, feeder_id, lat, lng)
        VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING;
    """, dts)

    # Read Poles
    poles = []
    devices = []
    with open('data/poles.csv', 'r') as f:
        reader = csv.DictReader(f)
        for row in reader:
            parent = row['parent_pole_id'] if row['parent_pole_id'] else None
            lon = row.get('lon') or row.get('lng')
            poles.append((row['pole_id'], row['dt_id'], parent, float(row['lat']), float(lon)))
            # Assume every pole has a device for seeding (simulator skips 9%)
            devices.append((f"DEV-{row['pole_id']}", row['pole_id'], f"MAC-{row['pole_id']}"))

    execute_batch(cur, """
        INSERT INTO poles (pole_id, dt_id, parent_pole_id, lat, lng)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING;
    """, poles)

    execute_batch(cur, """
        INSERT INTO devices (device_id, pole_id, mac_address)
        VALUES (%s, %s, %s) ON CONFLICT DO NOTHING;
    """, devices)

    conn.commit()
    cur.close()
    conn.close()
    logger.info("Database successfully seeded with synthetic network data!")

if __name__ == "__main__":
    seed_database()
