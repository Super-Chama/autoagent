#!/usr/bin/env python3
"""Compare agent results against golden SQL output. Writes reward to /logs/verifier/reward.txt."""
import json, sys, os

REWARD_FILE = "/logs/verifier/reward.txt"
COMPARE_COLS = ["early_attrition_rate_pct", "early_exits"]  


def write_reward(score: float):
    os.makedirs(os.path.dirname(REWARD_FILE), exist_ok=True)
    with open(REWARD_FILE, "w") as f:
        f.write(str(score))


def parse_tsv(path: str) -> list[dict]:
    rows = []
    with open(path) as f:
        lines = [l.rstrip("\n") for l in f if l.strip()]
    if not lines:
        return rows
    headers = lines[0].split("\t")
    for line in lines[1:]:
        vals = line.split("\t")
        rows.append({h: (None if v == "NULL" else v) for h, v in zip(headers, vals)})
    return rows


def norm(v) -> str:
    """Normalize a value to a canonical string for comparison."""
    if v is None:
        return "NULL"
    s = str(v).strip()
    try:
        f = float(s)
        return f"{round(f, 2):.2f}"
    except (ValueError, TypeError):
        return s.lower()


def row_key(row: dict, cols: list[str] | None) -> tuple:
    keys = cols if cols else sorted(row.keys(), key=str.lower)
    def _get(r, k):
        for key in (k, k.lower(), k.upper()):
            if key in r:
                return r[key]
        return None
    return tuple(norm(_get(row, k)) for k in keys)


def match_cols(agent_row: dict, cols: list[str] | None) -> dict:
    """Case-insensitive key lookup."""
    lower_map = {k.lower(): v for k, v in agent_row.items()}
    if cols is None:
        return agent_row
    return {c: lower_map.get(c.lower()) for c in cols}


def compare(agent_rows: list[dict], golden_rows: list[dict], compare_cols: list[str] | None) -> float:
    if not golden_rows:
        return 1.0 if not agent_rows else 0.0

    golden_keys = sorted([row_key(r, compare_cols) for r in golden_rows])
    agent_keys = sorted([row_key(match_cols(r, compare_cols), compare_cols) for r in agent_rows])

    if agent_keys == golden_keys:
        return 1.0
    # Partial credit: fraction of golden rows matched
    matched = sum(1 for g in golden_keys if g in agent_keys)
    return round(matched / len(golden_keys), 2)


if __name__ == "__main__":
    agent_path = sys.argv[1] if len(sys.argv) > 1 else "/app/output/results.json"
    golden_path = sys.argv[2] if len(sys.argv) > 2 else "/tmp/golden.tsv"

    try:
        with open(agent_path) as f:
            agent_data = json.load(f)
        if not isinstance(agent_data, list):
            agent_data = [agent_data]
        golden_data = parse_tsv(golden_path)
        score = compare(agent_data, golden_data, COMPARE_COLS)
        print(f"score={score} agent_rows={len(agent_data)} golden_rows={len(golden_data)}", file=sys.stderr)
        write_reward(score)
    except Exception as e:
        print(f"Test error: {e}", file=sys.stderr)
        write_reward(0.0)
