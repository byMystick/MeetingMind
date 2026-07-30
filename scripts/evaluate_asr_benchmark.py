from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


def normalize_text(text: str) -> list[str]:
    normalized = text.lower().replace("ё", "е")
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return normalized.split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    expected = normalize_text(reference)
    actual = normalize_text(hypothesis)
    if not expected:
        return 0.0 if not actual else 1.0

    previous = list(range(len(actual) + 1))
    for expected_index, expected_word in enumerate(expected, start=1):
        current = [expected_index]
        for actual_index, actual_word in enumerate(actual, start=1):
            substitution = previous[actual_index - 1] + (expected_word != actual_word)
            insertion = current[actual_index - 1] + 1
            deletion = previous[actual_index] + 1
            current.append(min(substitution, insertion, deletion))
        previous = current
    return previous[-1] / len(expected)


def parse_whispercpp_timestamp(value: str) -> float:
    hours, minutes, seconds = value.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def load_result(path: Path, result_format: str) -> tuple[str, list[tuple[float, float]], int]:
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if result_format == "mlx":
        segments = payload["segments"]
        text = str(payload["text"])
        intervals = [(float(item["start"]), float(item["end"])) for item in segments]
        timestamp_items = sum(len(item.get("words", [])) for item in segments)
        return text, intervals, timestamp_items

    transcription = payload["transcription"]
    text = "".join(str(item["text"]) for item in transcription)
    intervals = [
        (
            parse_whispercpp_timestamp(item["timestamps"]["from"]),
            parse_whispercpp_timestamp(item["timestamps"]["to"]),
        )
        for item in transcription
    ]
    timestamp_items = sum(len(item.get("tokens", [])) for item in transcription)
    return text, intervals, timestamp_items


def timestamps_are_valid(intervals: list[tuple[float, float]], audio_duration: float) -> bool:
    previous_start = 0.0
    for start, end in intervals:
        if start < previous_start or end <= start or end > audio_duration + 1.0:
            return False
        previous_start = start
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--format", choices=("mlx", "whispercpp"), required=True)
    parser.add_argument("--duration", type=float, required=True)
    args = parser.parse_args()

    reference = args.reference.read_text(encoding="utf-8")
    hypothesis, intervals, timestamp_items = load_result(args.result, args.format)
    report = {
        "format": args.format,
        "wer": round(word_error_rate(reference, hypothesis), 4),
        "segments": len(intervals),
        "timestamp_items": timestamp_items,
        "timestamps_valid": timestamps_are_valid(intervals, args.duration),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
