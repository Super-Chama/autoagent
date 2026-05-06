#!/usr/bin/env python3
"""Generate the autoagent task suite from citra hr_analytics_golden.yml.

Reads a curated allowlist of golden scenarios and emits the standard
six-file task structure that Harbor + the autoagent verifier expect.

Run with::

    uv run --with pyyaml python scripts/generate_tasks_from_citra.py \
        --golden /home/chamara/Development/citra-analytics/services/inference/app/agent_hr_analytics/evals/datasets/hr_analytics_golden.yml \
        --out tasks/

Per scenario the script produces:

  tasks/<slug>/instruction.md          NL question + DB creds + JSON output spec
  tasks/<slug>/task.toml               Harbor metadata (citra/<slug>)
  tasks/<slug>/tests/golden.sql        verbatim citra golden_sql
  tasks/<slug>/tests/test.py           generic verifier with COMPARE_COLS swapped
  tasks/<slug>/tests/test.sh           generic harness entrypoint (verbatim)
  tasks/<slug>/environment/Dockerfile  FROM autoagent-analytics-base

Idempotent: pass --reset to rm -rf the output dir before regenerating. A
manifest is written to <out>/_manifest.tsv listing slug, category, and the
COMPARE_COLS for breadth verification.

NOTE: chart_rules / final_answer_judge_prompt fields from citra are intentionally
dropped — autoagent's verifier scores numeric output only.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import yaml


# (scenario_id, category_label, compare_columns_override)
# Override is needed only when the citra YAML omits compare_columns; in that
# case we list the SELECT aliases from the golden_sql so the verifier knows
# which columns to assert on.
ALLOWLIST: list[tuple[str, str, list[str] | None]] = [
    # --- Attrition single-value (incl. CURDATE-relative) ----------------
    ("golden_attrition_rate_2024",                    "attrition-single",   None),
    ("golden_attrition_rate_q3_2024",                 "attrition-single",   None),
    ("golden_attrition_rate_this_year",               "attrition-single",   None),
    ("golden_attrition_rate_last_12_months",          "attrition-single",   None),
    ("golden_attrition_rate_december_2025",           "attrition-single",   None),
    ("golden_voluntary_attrition_2024",               "attrition-single",   ["attrition_rate_pct", "leavers"]),
    ("golden_attrition_synonym_turnover_2024",        "attrition-single",   None),

    # --- Attrition compare/breakdown -----------------------------------
    ("golden_attrition_compare_by_department",        "attrition-compare",  ["Department",        "Attrition Rate (%)"]),
    ("golden_attrition_compare_by_location_2024",     "attrition-compare",  ["Location",          "Attrition Rate (%)"]),
    ("golden_attrition_compare_by_job_title_2025",    "attrition-compare",  ["Job Title",         "Attrition Rate (%)"]),
    ("golden_attrition_compare_by_employment_status", "attrition-compare",  ["Employment Status", "Attrition Rate (%)"]),

    # --- Attrition trend over time -------------------------------------
    ("golden_attrition_trend_last_5_years",           "attrition-trend",    None),
    ("golden_attrition_trend_this_year_vs_last_year", "attrition-trend",    None),
    # Citra's [period_year, leavers] doesn't cover the rate, but the question
    # literally asks for "annual turnover rates" — without attrition_rate_pct
    # the agent could submit wrong rates and still score 1.0.
    ("golden_attrition_trend_annual_turnover_rates",  "attrition-trend",    ["period_year", "attrition_rate_pct", "leavers"]),

    # --- Attrition with single filter ----------------------------------
    ("golden_attrition_filtered_us_office_2024",      "attrition-filtered", None),
    ("golden_attrition_filtered_sales_dept_2024",     "attrition-filtered", None),

    # --- Headcount / joiners -------------------------------------------
    ("golden_gender_breakdown",                       "headcount",          ["Gender", "Headcount"]),
    ("golden_male_joiners_this_year_ytd",             "headcount",          None),

    # --- New-hire / early attrition ------------------------------------
    ("golden_early_attrition_30days_2025",            "new-hire-attrition", None),
    ("golden_early_attrition_90days_2025",            "new-hire-attrition", None),
    ("golden_early_attrition_by_job_title_2025",      "new-hire-attrition", None),
    # Citra omits the Timing_Bucket dimension from compare_columns; without it,
    # row tuples can collide between buckets and produce false positives.
    ("golden_early_attrition_timing_breakdown",       "new-hire-attrition", ["Timing_Bucket", "Exits", "Percentage_of_Early_Exits"]),

    # --- Distributions (single dimension) ------------------------------
    ("golden_age_distribution_basic",                 "distribution",       ["Age Band", "Headcount"]),
    ("golden_tenure_distribution_basic",              "distribution",       ["Tenure Band", "Headcount"]),
    ("golden_geography_distribution_basic",           "distribution",       None),
    ("golden_employment_type_distribution_basic",     "distribution",       None),
    ("golden_marital_status_distribution_basic",      "distribution",       None),

    # --- Multi-dim / trend distributions -------------------------------
    ("golden_age_distribution_by_department",         "distribution-multi", ["Department", "Age Band", "Headcount"]),
    ("golden_gender_ratio_trend_last_year",           "distribution-multi", None),
    # Citra's upstream compare_columns is [New Hires, Early Exits] but rows are
    # keyed by (Year, Sub Unit); without those dimensions two cells with the
    # same (NH, EE) tuple collapse and the verifier passes false positives.
    ("golden_early_attrition_trend_by_subunit_location", "distribution-multi", ["Year", "Sub Unit", "New Hires", "Early Exits"]),
]


# Generic verifier (test.py) — only COMPARE_COLS varies per task.
TEST_PY_TEMPLATE = '''\
#!/usr/bin/env python3
"""Compare agent results against golden SQL output. Writes reward to /logs/verifier/reward.txt."""
import json, sys, os

REWARD_FILE = "/logs/verifier/reward.txt"
COMPARE_COLS = {compare_cols!r}


def write_reward(score: float):
    os.makedirs(os.path.dirname(REWARD_FILE), exist_ok=True)
    with open(REWARD_FILE, "w") as f:
        f.write(str(score))


def parse_tsv(path: str) -> list[dict]:
    rows = []
    with open(path) as f:
        lines = [l.rstrip("\\n") for l in f if l.strip()]
    if not lines:
        return rows
    headers = lines[0].split("\\t")
    for line in lines[1:]:
        vals = line.split("\\t")
        rows.append({{h: (None if v == "NULL" else v) for h, v in zip(headers, vals)}})
    return rows


def norm(v) -> str:
    """Normalize a value to a canonical string for comparison."""
    if v is None:
        return "NULL"
    s = str(v).strip()
    try:
        f = float(s)
        return f"{{round(f, 2):.2f}}"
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
    lower_map = {{k.lower(): v for k, v in agent_row.items()}}
    if cols is None:
        return agent_row
    return {{c: lower_map.get(c.lower()) for c in cols}}


def compare(agent_rows: list[dict], golden_rows: list[dict], compare_cols: list[str] | None) -> float:
    if not golden_rows:
        return 1.0 if not agent_rows else 0.0

    golden_keys = sorted([row_key(r, compare_cols) for r in golden_rows])
    agent_keys = sorted([row_key(match_cols(r, compare_cols), compare_cols) for r in agent_rows])

    if agent_keys == golden_keys:
        return 1.0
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
        print(f"score={{score}} agent_rows={{len(agent_data)}} golden_rows={{len(golden_data)}}", file=sys.stderr)
        write_reward(score)
    except Exception as e:
        print(f"Test error: {{e}}", file=sys.stderr)
        write_reward(0.0)
'''


TEST_SH = '''\
#!/bin/bash
set -e

REWARD_FILE="/logs/verifier/reward.txt"
mkdir -p /logs/verifier /app/output

# Wait for MariaDB if not yet ready
for i in $(seq 1 15); do
    mysqladmin -h 127.0.0.1 -u root ping --silent 2>/dev/null && break
    sleep 2
done

if [ ! -f "/app/output/results.json" ]; then
    echo "Agent produced no results.json" >&2
    echo "0.0" > "$REWARD_FILE"
    exit 0
fi

# Run golden SQL -> TSV
MYSQL_PWD="asdeIa8\\$" mysql -h 127.0.0.1 -u readonly --batch lts_analytics < /tests/golden.sql > /tmp/golden.tsv 2>/tmp/golden_err.txt
if [ $? -ne 0 ]; then
    echo "Golden SQL failed: $(cat /tmp/golden_err.txt)" >&2
    echo "0.0" > "$REWARD_FILE"
    exit 0
fi

python3 /tests/test.py /app/output/results.json /tmp/golden.tsv
'''


DOCKERFILE = "FROM autoagent-analytics-base\n"


TASK_TOML_TEMPLATE = '''\
schema_version = "1.2"

[task]
name = "citra/{slug}"
description = "{desc}"
keywords = ["hr", "analytics", "{category}", "sql"]

[agent]
timeout_sec = 600.0

[verifier]
timeout_sec = 120.0

[environment]
memory_mb = 2048
storage_mb = 20480

[environment.healthcheck]
command = "mysqladmin -h localhost -u root --socket=/var/run/mysqld/mysqld.sock ping --silent 2>/dev/null || mysqladmin -h 127.0.0.1 -u root ping --silent"
interval_sec = 5.0
start_period_sec = 30.0
retries = 12
'''


def slug_of(scenario_id: str) -> str:
    return scenario_id.removeprefix("golden_").replace("_", "-")


def first_user_message(conversation: list[dict]) -> str:
    for turn in conversation:
        if turn.get("role") == "user":
            return str(turn.get("content", "")).strip()
    raise ValueError("no user message in conversation")


def build_instruction(question: str, compare_cols: list[str]) -> str:
    keys = ", ".join(f"`{c}`" for c in compare_cols)
    return f"""Answer this HR analytics question using the OrangeHRM database.

**Question:** {question}

**Database connection:**
- Host: 127.0.0.1, Port: 3306
- Database: lts_analytics
- User: readonly, Password: asdeIa8$

Write your final results as a JSON array of objects to `/app/output/results.json`.
Each object must use column names as keys (use this exact casing). The result must include at minimum the columns: {keys}.
"""


def build_description(question: str, category: str) -> str:
    # Trim and escape for TOML double-quoted string.
    q = question.replace("\\", "\\\\").replace('"', '\\"').strip()
    if len(q) > 110:
        q = q[:107] + "..."
    return f"HR Analytics ({category}): {q}"


def emit_task(out_dir: Path, scenario: dict, category: str, override_cols: list[str] | None) -> tuple[str, list[str]]:
    sid = scenario["id"]
    slug = slug_of(sid)
    task_dir = out_dir / slug

    # Override wins over the YAML so we can fix scenarios where citra's
    # compare_columns is too narrow (e.g. omits a row-key dimension and lets
    # different rows collide to the same comparison tuple).
    compare_cols = override_cols if override_cols is not None else scenario.get("compare_columns")
    if compare_cols is None:
        raise SystemExit(
            f"scenario {sid}: no compare_columns in YAML and no override in ALLOWLIST — "
            f"add an override (list of SELECT aliases from golden_sql)"
        )

    question = first_user_message(scenario["conversation"])
    golden_sql = scenario["golden_sql"]
    if not golden_sql.endswith("\n"):
        golden_sql += "\n"

    # Write files
    (task_dir / "tests").mkdir(parents=True, exist_ok=True)
    (task_dir / "environment").mkdir(parents=True, exist_ok=True)

    (task_dir / "instruction.md").write_text(build_instruction(question, list(compare_cols)))
    (task_dir / "task.toml").write_text(
        TASK_TOML_TEMPLATE.format(
            slug=slug,
            desc=build_description(question, category),
            category=category,
        )
    )
    (task_dir / "tests" / "golden.sql").write_text(golden_sql)
    (task_dir / "tests" / "test.py").write_text(
        TEST_PY_TEMPLATE.format(compare_cols=list(compare_cols))
    )
    test_sh_path = task_dir / "tests" / "test.sh"
    test_sh_path.write_text(TEST_SH)
    test_sh_path.chmod(0o755)
    (task_dir / "environment" / "Dockerfile").write_text(DOCKERFILE)

    return slug, list(compare_cols)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--golden", required=True, type=Path, help="path to hr_analytics_golden.yml")
    ap.add_argument("--out", required=True, type=Path, help="output tasks directory")
    ap.add_argument("--reset", action="store_true", help="rm -rf <out> before generating")
    args = ap.parse_args()

    if not args.golden.is_file():
        sys.exit(f"golden file not found: {args.golden}")

    if args.reset and args.out.exists():
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True, exist_ok=True)

    scenarios_by_id = {s["id"]: s for s in yaml.safe_load(args.golden.read_text())}

    missing = [sid for sid, _, _ in ALLOWLIST if sid not in scenarios_by_id]
    if missing:
        sys.exit(f"allowlist references missing scenario IDs: {missing}")

    manifest_lines = ["slug\tcategory\tcompare_cols"]
    for sid, category, override in ALLOWLIST:
        slug, cols = emit_task(args.out, scenarios_by_id[sid], category, override)
        manifest_lines.append(f"{slug}\t{category}\t{','.join(cols)}")

    (args.out / "_manifest.tsv").write_text("\n".join(manifest_lines) + "\n")
    print(f"Generated {len(ALLOWLIST)} tasks under {args.out}/", file=sys.stderr)
    print(f"Manifest: {args.out}/_manifest.tsv", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
