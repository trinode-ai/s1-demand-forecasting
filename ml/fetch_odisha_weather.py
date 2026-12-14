"""Fetch public hourly Odisha weather (Open-Meteo Archive API) for Oct 2025 - Oct 2026."""

import pandas as pd
import requests
from config import OUT_DIR


def main() -> None:
    # Central Odisha (Bhubaneswar) representative coordinates
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": 20.2961,
        "longitude": 85.8245,
        "start_date": "2025-09-01",
        "end_date": "2026-11-01",
        "hourly": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation",
        "timezone": "Asia/Kolkata",
    }
    print("Fetching public Open-Meteo hourly weather for Odisha...")
    resp = requests.get(url, params=params, timeout=60)
    resp.raise_for_status()
    hourly = resp.json()["hourly"]
    df = pd.DataFrame(hourly)
    df["weather_ts"] = pd.to_datetime(df["time"])
    df = df.drop(columns=["time"])
    for c in ["temperature_2m", "relative_humidity_2m", "apparent_temperature", "precipitation"]:
        df[c] = df[c].astype("float32")

    out_path = OUT_DIR / "odisha_weather_hourly.parquet"
    df.to_parquet(out_path, index=False)
    print(f"Saved {len(df):,} hourly weather rows to {out_path}")


if __name__ == "__main__":
    main()
