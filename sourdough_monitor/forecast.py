# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import statistics


MIN_SAMPLES = 5
MIN_SPAN_SECONDS = 20 * 60
MAX_FORECAST_SECONDS = 6 * 3600
HISTORY_SAMPLES = 720


def estimate(samples, baseline, target, now, interval_seconds):
    observed = [
        {"at": at, "rise": 100 * (height - baseline) / baseline} for at, height in samples
    ]
    result = {"observed": observed, "projected": [], "target_at": None, "reached": False}
    for point in observed:
        if point["rise"] >= target:
            result.update(target_at=point["at"], reached=True)
            break
    if not observed:
        return {**result, "status": "collecting"}

    latest = observed[-1]
    max_gap = max(5 * 60, 3 * interval_seconds)
    if now - latest["at"] > max_gap:
        return {**result, "status": "stale"}

    window = max(90 * 60, 6 * interval_seconds)
    recent = [latest]
    for point in reversed(observed[:-1]):
        if latest["at"] - point["at"] > window or recent[-1]["at"] - point["at"] > max_gap:
            break
        recent.append(point)
    recent.reverse()
    span = latest["at"] - recent[0]["at"]
    if len(recent) < MIN_SAMPLES or span < MIN_SPAN_SECONDS:
        return {**result, "status": "collecting"}

    rises = [point["rise"] for point in recent]
    group_size = min(len(rises) // 2, max(2, round(15 * 60 / interval_seconds)))
    recent_gain = statistics.median(rises[-group_size:]) - statistics.median(
        rises[-2 * group_size : -group_size]
    )
    total_gain = statistics.median(rises[-2:]) - statistics.median(rises[:2])
    slope, _ = statistics.linear_regression(
        [point["at"] - latest["at"] for point in recent], rises
    )
    if (
        slope <= 0
        or total_gain < 2
        or recent_gain <= 0
        or latest["rise"] < max(rises[-2 * group_size :]) - 1
    ):
        return {**result, "status": "no_rise"}

    duration = min(2 * 3600, 50 / slope)
    if not result["reached"]:
        remaining = (target - latest["rise"]) / slope
        if now - latest["at"] < remaining <= MAX_FORECAST_SECONDS:
            result["target_at"] = latest["at"] + remaining
            duration = remaining
    result["projected"] = [
        latest,
        {"at": latest["at"] + duration, "rise": latest["rise"] + duration * slope},
    ]
    return {**result, "status": "ready"}
