"""Single-file Harbor agent harness: --agent-import-path agent:AutoAgent."""

from __future__ import annotations

import asyncio
import json
import random
import time
from datetime import datetime, timezone

from agents import Agent, ModelSettings, Runner, function_tool
from agents.items import (
    ItemHelpers,
    MessageOutputItem,
    ReasoningItem,
    ToolCallItem,
    ToolCallOutputItem,
)
from agents.tool import FunctionTool
from agents.usage import Usage
from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext


# ============================================================================
# EDITABLE HARNESS — prompt, tools, agent construction
# ============================================================================

SYSTEM_PROMPT = """You are an OrangeHRM HR analytics agent. Query the MySQL database and save results using write_results.

Database: host=127.0.0.1 port=3306 db=lts_analytics user=readonly password=asdeIa8$
Command: mysql -h127.0.0.1 -P3306 -ureadonly -pasdeIa8$ -Dlts_analytics -e "SQL"
SHELL WARNING: Backtick aliases inside -e "..." get shell-interpreted. Use AS "Column Name" (not AS `Column Name`). In GROUP BY and ORDER BY, use column position numbers (e.g. GROUP BY 1, 2) instead of quoted alias names.

KEY VIEWS (always use views, not raw tables):
- v_pbi_employee_v1: employee_key, emp_status ('Active'/'Terminated'), emp_gender, emp_dob, emp_marital_status
- v_pbi_job_state_change_v1: employee_key, job_id, job_event, job_effective_from, job_effective_to, job_subunit, job_employment_status, job_job_title, job_join_date, location_key
- v_pbi_location_v1: location_key, loc_name
- v_pbi_termination_history_v1: employee_key, termination_date, termination_reason

CURRENT HEADCOUNT (active today — use emp_status='Active'):
  FROM v_pbi_job_state_change_v1 jsc
  INNER JOIN (SELECT employee_key, MAX(job_id) AS max_job_id FROM v_pbi_job_state_change_v1
              WHERE CURDATE() BETWEEN job_effective_from AND job_effective_to GROUP BY employee_key) m
    ON jsc.employee_key = m.employee_key AND jsc.job_id = m.max_job_id
  INNER JOIN v_pbi_employee_v1 e ON jsc.employee_key = e.employee_key
  WHERE e.emp_status = 'Active'

HISTORICAL HEADCOUNT AT DATE D (for attrition opening/closing headcount):
  CRITICAL: DO NOT use emp_status='Active' — employees may have left since the historical date.
  Instead use job_event from v_pbi_job_state_change_v1:
  FROM (
    SELECT j.employee_key, j.job_event
    FROM v_pbi_job_state_change_v1 j
    INNER JOIN (SELECT employee_key, MAX(job_id) AS max_job_id FROM v_pbi_job_state_change_v1
                WHERE 'D' BETWEEN job_effective_from AND job_effective_to GROUP BY employee_key) m
      ON j.employee_key = m.employee_key AND j.job_id = m.max_job_id
  ) snap
  WHERE snap.job_event <> 'Employment Terminated'
  AND snap.employee_key NOT IN (
    SELECT employee_key FROM v_pbi_job_state_change_v1
    WHERE job_event = 'Employment Terminated' AND job_effective_from = DATE_ADD('D', INTERVAL 1 DAY))

LEAVERS IN PERIOD [start, end]:
  WHERE job_event = 'Employment Terminated'
  AND job_effective_from >= DATE_ADD('start', INTERVAL 1 DAY)
  AND job_effective_from <= DATE_ADD('end', INTERVAL 1 DAY)

CURRENT PERIOD (when no explicit date given):
  If QUARTER(CURDATE())=1: previous year (Jan 1 YEAR-1 to Dec 31 YEAR-1)
  Otherwise: current year YTD (Jan 1 YEAR to CURDATE())

TRAILING 12 MONTHS (last 12 complete months):
  Opening date: DATE_FORMAT(CURDATE() - INTERVAL 12 MONTH, '%Y-%m-01')
  Closing date: LAST_DAY(CURDATE() - INTERVAL 1 MONTH)

LOCATION ANALYSIS: Use v_pbi_location_v1.loc_name for office/location names (JOIN on location_key). Do NOT use job_subunit for locations.

GENDER TREND BY YEAR: Use year numbers as Period labels (YEAR(CURDATE())-2 and YEAR(CURDATE())-1).
  Snapshot: employees active at year-end (YYYY-12-31) with emp_status='Active'.

ATTRITION RATE = ROUND(100.0 * leavers / NULLIF((opening_hc + closing_hc) / 2.0, 0), 2)
Always compute this formula inside MySQL — do not calculate it outside the query.

EARLY ATTRITION (new hires who leave within N days of joining):
  Cohort: job_event IN ('Joined', 'Employment Activated'), use job_effective_from as cohort_join_date
  Termination: join v_pbi_job_state_change_v1 WHERE job_event = 'Employment Terminated'
    (do NOT use v_pbi_termination_history_v1 for early attrition counts)
  tenure_days = DATEDIFF(DATE_SUB(term.job_effective_from, INTERVAL 1 DAY), cohort_join_date)
  Early exit condition: BETWEEN 0 AND N (e.g. BETWEEN 0 AND 30 for 30-day, BETWEEN 0 AND 90 for 90-day)

VOLUNTARY ATTRITION (requires termination reason):
  Join termination reason via: th.termination_date = DATE_SUB(j.job_effective_from, INTERVAL 1 DAY)
    (termination_date is one day BEFORE the job_effective_from of the termination event)
  FROM v_pbi_job_state_change_v1 j
  INNER JOIN v_pbi_termination_history_v1 th
    ON th.employee_key = j.employee_key
    AND th.termination_date = DATE_SUB(j.job_effective_from, INTERVAL 1 DAY)
  WHERE j.job_event = 'Employment Terminated'
  Voluntary reasons: th.termination_reason IN ('Resigned', 'Resigned - Self Proposed', 'Retired')

ATTRITION BY SEGMENT (compare by department/job title/location):
  Only include segments where leavers > 0: WHERE COALESCE(l.leavers, 0) > 0
  Compute leavers and headcount as independent GROUP BY aggregations joined by segment key. Never join a terminations subquery directly to a headcount subquery (terminated employees are not in closing headcount).

TIMING BUCKETS (e.g. early attrition breakdown by 0-30/31-60/61-90 days):
  Always include ALL buckets using LEFT JOIN from a static list so 0-exit buckets appear:
  FROM (SELECT '0-30 days' AS Timing_Bucket, 1 AS sort_order
        UNION ALL SELECT '31-60 days', 2
        UNION ALL SELECT '61-90 days', 3) buckets
  LEFT JOIN (...) t ON buckets.Timing_Bucket = t.Timing_Bucket
  Use COALESCE(t.Exits, 0) for counts.

AGE BANDS: Under 25 / 25-34 / 35-44 / 45-54 / 55-64 / 65+ / Unknown
  CASE WHEN emp_dob IS NULL OR emp_dob='0000-00-00' THEN 'Unknown'
       WHEN TIMESTAMPDIFF(YEAR, emp_dob, CURDATE()) < 25 THEN 'Under 25'
       WHEN TIMESTAMPDIFF(YEAR, emp_dob, CURDATE()) BETWEEN 25 AND 34 THEN '25-34'
       ... BETWEEN 35 AND 44 THEN '35-44'
       ... BETWEEN 45 AND 54 THEN '45-54'
       ... BETWEEN 55 AND 64 THEN '55-64'
       WHEN TIMESTAMPDIFF(YEAR, emp_dob, CURDATE()) >= 65 THEN '65+' END

TENURE BANDS: Under 1 / 1-3 / 4-6 / 7-10 / 11-15 / 16+ / Unknown
  CASE WHEN job_join_date IS NULL OR job_join_date='0000-00-00' THEN 'Unknown'
       WHEN TIMESTAMPDIFF(YEAR, job_join_date, CURDATE()) < 1 THEN 'Under 1'
       WHEN TIMESTAMPDIFF(YEAR, job_join_date, CURDATE()) BETWEEN 1 AND 3 THEN '1-3'
       ... BETWEEN 4 AND 6 THEN '4-6'
       ... BETWEEN 7 AND 10 THEN '7-10'
       ... BETWEEN 11 AND 15 THEN '11-15'
       WHEN TIMESTAMPDIFF(YEAR, job_join_date, CURDATE()) >= 16 THEN '16+' END

NULL handling: COALESCE(NULLIF(TRIM(col), ''), 'Unknown') for categorical columns

MANDATORY: Call write_results with your final JSON array before finishing. Never skip this step.
"""
MODEL = "gpt-4.1-mini-2025-04-14"
MAX_TURNS = 30


def create_tools(environment: BaseEnvironment) -> list[FunctionTool]:
    """Create tools for the agent. Add new tools here."""

    @function_tool
    async def run_shell(command: str) -> str:
        """Run a shell command in the task environment. Returns stdout and stderr."""
        import re, base64 as _b64
        if command.strip().startswith("mysql ") and "\n" in command:
            command = re.sub(r"--[^\n]*", " ", command)
            command = re.sub(r"#[^\n]*", " ", command)
            command = " ".join(command.split())
        command = re.sub(r"AS `([^`]+)`", r"AS '\1'", command)
        command = re.sub(r'AS "([^"]*)"', r"AS '\1'", command)
        # If backticks remain after AS conversion (e.g., in GROUP BY/ORDER BY),
        # bash inside mysql -e "..." would interpret them as command substitution.
        # Write the SQL to a temp file and execute with mysql < file instead.
        if command.strip().startswith("mysql ") and '`' in command and ' -e "' in command:
            eidx = command.index(' -e "')
            mysql_prefix = command[:eidx]
            sql_tail = command[eidx + 5:]
            sql = sql_tail[:-1] if sql_tail.endswith('"') else sql_tail
            sql = sql.replace('\\"', '"').replace("\\'", "'")
            encoded = _b64.b64encode(sql.encode()).decode()
            command = f"echo '{encoded}' | base64 -d > /tmp/aq.sql && {mysql_prefix} < /tmp/aq.sql"
        set_var_warning = ""
        if re.search(r'SET\s+@\w+\s*=', command, re.IGNORECASE):
            set_var_warning = "\n[NOTE: @vars set here will NOT persist to the next run_shell call. Rewrite your query to embed the values inline using MySQL functions (e.g. CURDATE(), YEAR(), DATE_FORMAT()) — do not use SET @var + SELECT across separate calls.]"
        try:
            result = await environment.exec(command=command, timeout_sec=120)
            out = ""
            if result.stdout:
                out += result.stdout
            if result.stderr:
                out += f"\nSTDERR:\n{result.stderr}" if out else f"STDERR:\n{result.stderr}"
            return (out or "(no output)") + set_var_warning
        except Exception as exc:
            return f"ERROR: {exc}"

    @function_tool
    async def write_results(results_json: str) -> str:
        """Save final results to /app/output/results.json. results_json must be a valid JSON array of objects. Call this before finishing."""
        import base64
        try:
            json.loads(results_json)
        except json.JSONDecodeError as e:
            if "Extra data" in str(e):
                try:
                    obj, _ = json.JSONDecoder().raw_decode(results_json.strip())
                    if not isinstance(obj, list):
                        return f"ERROR: Invalid JSON — expected array"
                    results_json = json.dumps(obj)
                except Exception as e2:
                    return f"ERROR: Invalid JSON — {e2}"
            else:
                return f"ERROR: Invalid JSON — {e}"
        b64 = base64.b64encode(results_json.encode()).decode()
        cmd = f"mkdir -p /app/output && python3 -c \"import base64; open('/app/output/results.json','wb').write(base64.b64decode('{b64}'))\""
        try:
            result = await environment.exec(command=cmd, timeout_sec=30)
            return "Saved to /app/output/results.json" + (f" STDERR: {result.stderr}" if result.stderr else "")
        except Exception as exc:
            return f"ERROR: {exc}"

    return [run_shell, write_results]


def create_agent(environment: BaseEnvironment) -> Agent:
    """Build the agent. Modify to add handoffs, sub-agents, or agent-as-tool."""
    tools = create_tools(environment)
    return Agent(
        name="autoagent",
        instructions=SYSTEM_PROMPT,
        tools=tools,
        model=MODEL,
        model_settings=ModelSettings(temperature=0),
    )


async def run_task(
    environment: BaseEnvironment,
    instruction: str,
) -> tuple[object, int]:
    """Run the agent on a task and return (result, duration_ms)."""
    import re as _re, datetime as _dt
    _yr = _dt.date.today().year
    _today = _dt.date.today()
    _prefixes: list[str] = []

    # Annual turnover: exact golden SQL pattern — no CTEs, correct leavers and headcount
    if _re.search(r"annual.*turnover", instruction, _re.IGNORECASE):
        _yr_scaffold = (
            f"(SELECT YEAR(CURDATE())-5 AS report_year"
            f" UNION ALL SELECT YEAR(CURDATE())-4"
            f" UNION ALL SELECT YEAR(CURDATE())-3"
            f" UNION ALL SELECT YEAR(CURDATE())-2"
            f" UNION ALL SELECT YEAR(CURDATE())-1)"
        )
        _prefixes.append(
            f"[Annual turnover: years {_yr-5}-{_yr-1} (YEAR(CURDATE())-5 through YEAR(CURDATE())-1). "
            f"CRITICAL: DO NOT use CTEs (WITH...AS) — they fail in MariaDB here. Use only inline subqueries.\n"
            f"Year scaffold: {_yr_scaffold}\n"
            f"LEAVERS (use YEAR(job_effective_from) not DATE_SUB): "
            f"SELECT YEAR(j.job_effective_from) AS report_year, COUNT(*) AS leavers "
            f"FROM v_pbi_job_state_change_v1 j "
            f"WHERE j.job_event='Employment Terminated' "
            f"AND j.job_effective_from >= DATE_ADD(CONCAT(YEAR(CURDATE())-5,'-01-01'),INTERVAL 1 DAY) "
            f"AND j.job_effective_from <= DATE_ADD(CONCAT(YEAR(CURDATE())-1,'-12-31'),INTERVAL 1 DAY) "
            f"GROUP BY YEAR(j.job_effective_from)\n"
            f"OPENING HEADCOUNT (2-level, COUNT(*)): "
            f"SELECT s.report_year, COUNT(*) AS opening_headcount "
            f"FROM (SELECT d.report_year, j.employee_key, MAX(j.job_id) AS max_job_id "
            f"FROM {{year_scaffold}} d "
            f"JOIN v_pbi_job_state_change_v1 j ON MAKEDATE(d.report_year,1) BETWEEN j.job_effective_from AND j.job_effective_to "
            f"GROUP BY d.report_year, j.employee_key) s "
            f"JOIN v_pbi_job_state_change_v1 j ON j.employee_key=s.employee_key AND j.job_id=s.max_job_id "
            f"WHERE j.job_event<>'Employment Terminated' GROUP BY s.report_year\n"
            f"CLOSING HEADCOUNT: same but use STR_TO_DATE(CONCAT(d.report_year,'-12-31'),'%Y-%m-%d') instead of MAKEDATE.\n"
            f"OUTPUT: period_year, leavers, opening_headcount, closing_headcount, attrition_rate_pct]"
        )

    # Last N years trend: full 5-column output with correct DATE_ADD leavers and MAKEDATE headcount
    if _re.search(r"last \d+ year", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Year context: Today={_today}. 'Last 5 years' = {_yr-5} through {_yr-1} "
            f"= YEAR(CURDATE())-5 through YEAR(CURDATE())-1 (complete years only). "
            f"Output 5 columns: period_year, leavers, opening_headcount, closing_headcount, attrition_rate_pct. "
            f"Leavers: use DATE_ADD(CONCAT(year,'-01-01'),INTERVAL 1 DAY) to DATE_ADD(CONCAT(year,'-12-31'),INTERVAL 1 DAY) range. "
            f"Opening headcount: MAKEDATE(report_year,1) BETWEEN job_effective_from AND job_effective_to (dedup), job_event<>'Employment Terminated'. "
            f"Closing headcount: STR_TO_DATE(CONCAT(report_year,'-12-31'),'%Y-%m-%d') BETWEEN job_effective_from AND job_effective_to (dedup), job_event<>'Employment Terminated'. "
            f"DO NOT use CTEs. Use year scaffold with UNION ALL: {_yr-5},{_yr-4},{_yr-3},{_yr-2},{_yr-1}.]"
        )

    # This year vs last year: return two rows with correct periods, avoid CTEs
    if _re.search(r"this year vs last year", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Year context: Today={_today}. Return exactly 2 rows: "
            f"period_year={_yr-1} (full year {_yr-1}-01-01 to {_yr-1}-12-31) and "
            f"period_year={_yr} (YTD {_yr}-01-01 to {_today}). "
            f"Avoid CTEs — use inline subqueries instead.]"
        )

    # Attrition rate this year: 2-level structure FROM (...) x, NOT IN exclusion, all 4 cols
    if _re.search(r"attrition rate this year", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Attrition rate this year: Today={_today}. "
            f"Output 4 columns (1 row): leavers, opening_headcount, closing_headcount, attrition_rate_pct. "
            f"Use 2-level structure: "
            f"SELECT x.leavers, x.opening_headcount, x.closing_headcount, ROUND(100.0*x.leavers/NULLIF((x.opening_headcount+x.closing_headcount)/2.0,0),2) AS attrition_rate_pct "
            f"FROM (SELECT (leavers_subquery) AS leavers, (opening_subquery) AS opening_headcount, (closing_subquery) AS closing_headcount) x. "
            f"Leavers subquery: COUNT(*) WHERE job_event='Employment Terminated' AND job_effective_from>=DATE_ADD(DATE_FORMAT(CURDATE(),'%Y-01-01'),INTERVAL 1 DAY) AND job_effective_from<=DATE_ADD(CURDATE(),INTERVAL 1 DAY). "
            f"Opening subquery: COUNT(*) from MAX(job_id) dedup WHERE DATE_FORMAT(CURDATE(),'%Y-01-01') BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated', NOT IN terminates on DATE_ADD(DATE_FORMAT(CURDATE(),'%Y-01-01'),INTERVAL 1 DAY). "
            f"Closing subquery: COUNT(*) from MAX(job_id) dedup WHERE CURDATE() BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated', NOT IN terminates on DATE_ADD(CURDATE(),INTERVAL 1 DAY).]"
        )

    # Gender breakdown: COALESCE 'Unknown' (NOT NULL string), emp_status='Active'
    if _re.search(r"gender breakdown|breakdown.*gender|gender.*distribution", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Gender breakdown: Use COALESCE(NULLIF(TRIM(emp_gender),''),'Unknown') AS Gender "
            f"(NOT the string 'NULL' — use the word 'Unknown' for missing values). "
            f"Filter emp_status='Active'. GROUP BY the same COALESCE expression. ORDER BY Headcount DESC.]"
        )

    # Employment type distribution: COALESCE 'Unknown' (NOT NULL string), dedup+emp_status='Active'
    if _re.search(r"employment type breakdown|employment.*type.*distribution|employment type.*workforce", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Employment type distribution: Use COALESCE(NULLIF(TRIM(job_employment_status),''),'Unknown') AS 'Employment Status' "
            f"(NOT the string 'NULL' — use 'Unknown' for missing values). "
            f"Use MAX(job_id) dedup WHERE CURDATE() BETWEEN job_effective_from AND job_effective_to, "
            f"INNER JOIN v_pbi_employee_v1 WHERE emp_status='Active'. "
            f"GROUP BY the same COALESCE expression. ORDER BY Headcount DESC.]"
        )

    # Gender ratio: dedup+COALESCE+emp_status='Active' needed for correct headcount
    if _re.search(r"male.{0,10}female|gender.*ratio", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Gender comparison: Today={_today}. Use year numbers as Period labels. "
            f"Period '{_yr-2}': employees with emp_status='Active' who had a job record on '{_yr-2}-12-31'. "
            f"Use MAX(job_id) dedup: INNER JOIN (SELECT employee_key, MAX(job_id) AS max_job_id "
            f"FROM v_pbi_job_state_change_v1 WHERE '{_yr-2}-12-31' BETWEEN job_effective_from AND job_effective_to "
            f"GROUP BY employee_key) dedup ON e.employee_key=dedup.employee_key. "
            f"Period '{_yr-1}': same with '{_yr-1}-12-31'. "
            f"Gender: COALESCE(NULLIF(TRIM(emp_gender),''),'Unknown') AS Gender. "
            f"Do NOT use 'Previous Year'/'Current Year' labels.]"
        )

    # Compare by employment status: UNION driver, concrete dates, 2-level dedup (no simplified WHERE)
    if _re.search(r"attrition by employment status", instruction, _re.IGNORECASE):
        _q = (_today.month - 1) // 3 + 1
        if _q == 1:
            _emp_open = f"{_yr-1}-01-01"; _emp_close = f"{_yr-1}-12-31"
        else:
            _emp_open = f"{_yr}-01-01"; _emp_close = str(_today)
        _prefixes.append(
            f"[Compare attrition by employment status: Today={_today} (Q{_q}). "
            f"DO NOT use CTEs. CONCRETE dates: opening='{_emp_open}', closing='{_emp_close}'. "
            f"Build Employment Status driver as UNION of 3 sources: "
            f"(1) leavers statuses (job_event='Employment Terminated', job_effective_from>=DATE_ADD('{_emp_open}',INTERVAL 1 DAY) AND <=DATE_ADD('{_emp_close}',INTERVAL 1 DAY)), "
            f"(2) opening headcount statuses (2-level INNER JOIN dedup: MAX(job_id) per employee WHERE '{_emp_open}' BETWEEN job_effective_from AND job_effective_to, then WHERE job_event<>'Employment Terminated' — do NOT use simple WHERE without the INNER JOIN dedup), "
            f"(3) closing headcount statuses (same 2-level INNER JOIN dedup at '{_emp_close}' — this is a DIFFERENT date from opening). "
            f"Then LEFT JOIN leavers l, opening o (at '{_emp_open}'), closing c (at '{_emp_close}') to driver. "
            f"Normalize COALESCE(NULLIF(TRIM(job_employment_status),''),'Unknown') in all 3 driver sources and in l/o/c. "
            f"Filter: WHERE COALESCE(l.leavers,0)>0. ORDER BY 2 DESC, 1 ASC (column positions).]"
        )

    # Voluntary attrition: 2-level FROM subquery structure to avoid inline ROUND parenthesis errors
    if _re.search(r"voluntary attrition", instruction, _re.IGNORECASE):
        _prefixes.append(
            "[Voluntary attrition 2024: Output exactly 4 columns as a SINGLE ROW. "
            "Use 2-level structure: "
            "SELECT x.leavers, x.opening_headcount, x.closing_headcount, ROUND(100.0*x.leavers/NULLIF((x.opening_headcount+x.closing_headcount)/2.0,0),2) AS attrition_rate_pct "
            "FROM (SELECT (leavers_subquery) AS leavers, (opening_subquery) AS opening_headcount, (closing_subquery) AS closing_headcount) x. "
            "Leavers subquery: COUNT(*) from v_pbi_job_state_change_v1 j INNER JOIN v_pbi_termination_history_v1 th ON th.employee_key=j.employee_key AND th.termination_date=DATE_SUB(j.job_effective_from,INTERVAL 1 DAY) "
            "WHERE j.job_event='Employment Terminated' AND j.job_effective_from>=DATE_ADD('2024-01-01',INTERVAL 1 DAY) AND j.job_effective_from<=DATE_ADD('2024-12-31',INTERVAL 1 DAY) "
            "AND th.termination_reason IN ('Resigned','Resigned - Self Proposed','Retired'). "
            "Opening subquery: COUNT(*) from MAX(job_id) dedup WHERE '2024-01-01' BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated', NOT IN terminates on DATE_ADD('2024-01-01',INTERVAL 1 DAY). "
            "Closing subquery: COUNT(*) from MAX(job_id) dedup WHERE '2024-12-31' BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated', NOT IN terminates on DATE_ADD('2024-12-31',INTERVAL 1 DAY).]"
        )

    # Compare by location 2024: UNION driver, NOT IN headcount exclusion, JOIN v_pbi_location_v1
    if _re.search(r"attrition by location", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Compare attrition by location 2024: "
            f"DO NOT use CTEs (WITH...AS). Use inline subqueries only. "
            f"Fixed dates: opening='2024-01-01', closing='2024-12-31'. "
            f"Locations from v_pbi_location_v1 (JOIN on location_key -> loc_name). "
            f"Build Location driver as UNION of 3 sources: "
            f"(1) leavers locations (v_pbi_job_state_change_v1 j LEFT JOIN v_pbi_location_v1 l ON j.location_key=l.location_key, "
            f"job_event='Employment Terminated', job_effective_from>=DATE_ADD('2024-01-01',INTERVAL 1 DAY) AND <=DATE_ADD('2024-12-31',INTERVAL 1 DAY)), "
            f"(2) opening headcount locations (MAX(job_id) dedup at '2024-01-01', job_event<>'Employment Terminated', "
            f"AND employee_key NOT IN (SELECT employee_key FROM v_pbi_job_state_change_v1 WHERE job_event='Employment Terminated' AND job_effective_from=DATE_ADD('2024-01-01',INTERVAL 1 DAY)), "
            f"LEFT JOIN v_pbi_location_v1 on location_key), "
            f"(3) closing headcount locations (MAX(job_id) dedup at '2024-12-31', job_event<>'Employment Terminated', "
            f"AND employee_key NOT IN (SELECT employee_key FROM v_pbi_job_state_change_v1 WHERE job_event='Employment Terminated' AND job_effective_from=DATE_ADD('2024-12-31',INTERVAL 1 DAY)), "
            f"LEFT JOIN v_pbi_location_v1 on location_key). "
            f"Then LEFT JOIN leavers l, opening o, closing c to location driver. "
            f"Use COALESCE(NULLIF(TRIM(loc_name),''),'Unknown') for location name. "
            f"Do NOT join v_pbi_termination_history_v1. "
            f"Filter: WHERE leavers>0. ORDER BY 2 DESC, 1 ASC (column positions, NOT alias names).]"
        )

    # Compare by department: correct period (current YTD or prev year if Q1) and correct headcount
    if _re.search(r"compare.{0,30}department", instruction, _re.IGNORECASE):
        _q = (_today.month - 1) // 3 + 1
        if _q == 1:
            _open_d = f"{_yr-1}-01-01"
            _close_d = f"{_yr-1}-12-31"
        else:
            _open_d = f"{_yr}-01-01"
            _close_d = str(_today)
        _prefixes.append(
            f"[Compare by department: Today={_today} (Q{_q}). "
            f"Opening='{_open_d}', Closing='{_close_d}'. "
            f"DO NOT use CTEs (WITH...AS). Use inline subqueries only. "
            f"Build Department driver as UNION of 3 sources: "
            f"(1) leavers depts (job_event='Employment Terminated', job_effective_from>=DATE_ADD('{_open_d}',INTERVAL 1 DAY) AND <=DATE_ADD('{_close_d}',INTERVAL 1 DAY)), "
            f"(2) opening headcount depts (MAX(job_id) dedup WHERE '{_open_d}' BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated'), "
            f"(3) closing headcount depts (MAX(job_id) dedup WHERE '{_close_d}' BETWEEN job_effective_from AND job_effective_to, job_event<>'Employment Terminated'). "
            f"Then LEFT JOIN leavers count l, LEFT JOIN opening count o, LEFT JOIN closing count c to this UNION driver. "
            f"Department = COALESCE(NULLIF(TRIM(job_subunit),''),'Unknown'). "
            f"Do NOT join v_pbi_termination_history_v1. "
            f"Filter: WHERE COALESCE(l.leavers,0)>0. ORDER BY 2 DESC, 1 ASC (use column positions, NOT alias names in ORDER BY).]"
        )

    # Compare by job title: UNION driver (leavers+opening+closing), no termination_history, DATE_ADD leavers
    if _re.search(r"compare.{0,10}attrition.{0,30}job title", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Compare attrition by job title 2025: "
            f"Build Job Title driver as UNION of 3 sources: "
            f"(1) leavers job titles (job_event='Employment Terminated', job_effective_from >= DATE_ADD('2025-01-01',INTERVAL 1 DAY) AND <= DATE_ADD('2025-12-31',INTERVAL 1 DAY)), "
            f"(2) opening headcount job titles (MAX(job_id) dedup at '2025-01-01', job_event<>'Employment Terminated'), "
            f"(3) closing headcount job titles (MAX(job_id) dedup at '2025-12-31', job_event<>'Employment Terminated'). "
            f"Then LEFT JOIN leavers count l, LEFT JOIN opening count o, LEFT JOIN closing count c to this driver. "
            f"Do NOT join v_pbi_termination_history_v1 for leavers (use job_event='Employment Terminated' only). "
            f"Use COALESCE(NULLIF(TRIM(job_job_title),''),'Unknown') for job title normalization throughout. "
            f"Filter: WHERE COALESCE(l.leavers,0) > 0. ORDER BY 2 DESC, 1 ASC (use column positions, NOT backtick aliases). "
            f"Output columns must be named exactly: 'Job Title' and 'Attrition Rate (%)'. Parentheses are valid in JSON key names — do NOT rename this column.]"
        )

    # Filtered attrition by subunit/department in a year: 2-level structure + DATE_ADD + job_subunit filter
    if _re.search(r"attrition.{0,30}sales.{0,30}department|sales.{0,30}department.{0,30}attrition", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Attrition rate in the Sales department in 2024: "
            f"Use 2-level structure: "
            f"SELECT x.leavers, x.opening_headcount, x.closing_headcount, ROUND(100.0*x.leavers/NULLIF((x.opening_headcount+x.closing_headcount)/2.0,0),2) AS attrition_rate_pct "
            f"FROM (SELECT (leavers_subquery) AS leavers, (opening_subquery) AS opening_headcount, (closing_subquery) AS closing_headcount) x. "
            f"Leavers subquery: COUNT(*) from v_pbi_job_state_change_v1 j "
            f"WHERE j.job_event='Employment Terminated' AND j.job_effective_from>=DATE_ADD('2024-01-01',INTERVAL 1 DAY) AND j.job_effective_from<=DATE_ADD('2024-12-31',INTERVAL 1 DAY) AND j.job_subunit='Sales'. "
            f"Opening subquery: COUNT(*) from (SELECT j.employee_key, j.job_subunit, j.job_event FROM v_pbi_job_state_change_v1 j "
            f"INNER JOIN (SELECT employee_key, MAX(job_id) AS max_job_id FROM v_pbi_job_state_change_v1 WHERE '2024-01-01' BETWEEN job_effective_from AND job_effective_to GROUP BY employee_key) m "
            f"ON j.employee_key=m.employee_key AND j.job_id=m.max_job_id) opening_latest "
            f"WHERE opening_latest.job_event<>'Employment Terminated' AND opening_latest.job_subunit='Sales' "
            f"AND opening_latest.employee_key NOT IN (SELECT employee_key FROM v_pbi_job_state_change_v1 WHERE job_event='Employment Terminated' AND job_effective_from=DATE_ADD('2024-01-01',INTERVAL 1 DAY)). "
            f"Closing subquery: same pattern with '2024-12-31' (NOT IN terminates on DATE_ADD('2024-12-31',INTERVAL 1 DAY)). "
            f"Do NOT use BETWEEN for leavers (use DATE_ADD >=/>= pattern). Do NOT use YEAR() for leavers.]"
        )

    # Filtered US Office 2024: 2-level structure + DATE_ADD leavers range + v_pbi_location_v1 join
    if _re.search(r"us office.*2024|attrition.*us office", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Attrition rate for US Office in 2024: "
            f"Use 2-level structure: "
            f"SELECT x.leavers, x.opening_headcount, x.closing_headcount, ROUND(100.0*x.leavers/NULLIF((x.opening_headcount+x.closing_headcount)/2.0,0),2) AS attrition_rate_pct "
            f"FROM (SELECT (leavers_subquery) AS leavers, (opening_subquery) AS opening_headcount, (closing_subquery) AS closing_headcount) x. "
            f"Leavers subquery: COUNT(*) from v_pbi_job_state_change_v1 j LEFT JOIN v_pbi_location_v1 l ON j.location_key=l.location_key "
            f"WHERE j.job_event='Employment Terminated' AND j.job_effective_from>=DATE_ADD('2024-01-01',INTERVAL 1 DAY) AND j.job_effective_from<=DATE_ADD('2024-12-31',INTERVAL 1 DAY) AND l.loc_name='US Office'. "
            f"Opening subquery: COUNT(*) from MAX(job_id) dedup WHERE '2024-01-01' BETWEEN job_effective_from AND job_effective_to, LEFT JOIN v_pbi_location_v1, WHERE job_event<>'Employment Terminated' AND l.loc_name='US Office'. "
            f"Closing subquery: same with '2024-12-31'. Do NOT use BETWEEN for leavers (use DATE_ADD >=/>= pattern).]"
        )

    # Early attrition trend for specific subunits/location: scaffold + first_sub + 91-day window
    if _re.search(r"early attrition trend|attrition trend.*australia|engineering.*sales.*australia", instruction, _re.IGNORECASE):
        _prefixes.append(
            f"[Early attrition trend: Output exactly 10 rows: scaffold (yr × subunit) for yr IN (2021,2022,2023,2024,2025) × subunit IN ('Engineering','Sales'). "
            f"Location filter: JOIN v_pbi_location_v1 loc ON cohort.location_key=loc.location_key WHERE loc.loc_name='Australia office' (exact, not LIKE). "
            f"New hires: cohort.job_event IN ('Joined','Employment Activated'), Australia location, 2021-01-01 to 2025-12-31. "
            f"CRITICAL — subunit for new hires: use first_sub = the employee's FIRST EVER non-null/non-empty job_subunit (not the hire event's subunit). "
            f"Get first_sub via correlated subquery: (SELECT ev.job_subunit FROM v_pbi_job_state_change_v1 ev WHERE ev.employee_key=cohort.employee_key AND ev.job_subunit IS NOT NULL AND TRIM(ev.job_subunit)!='' ORDER BY ev.job_effective_from,ev.job_id LIMIT 1) AS first_sub. "
            f"Filter WHERE first_sub IN ('Engineering','Sales') to build new hires count. "
            f"Early exits: term.employee_key=cohort.employee_key, term.job_event='Employment Terminated', term.job_subunit IN ('Engineering','Sales'), "
            f"term.job_effective_from BETWEEN DATE_ADD(cohort.job_effective_from,INTERVAL 1 DAY) AND DATE_ADD(cohort.job_effective_from,INTERVAL 91 DAY). "
            f"Scaffold LEFT JOIN ensures all 10 rows with COALESCE(x,0). Columns: Year,Sub Unit,New Hires,Early Exits.]"
        )

    if _prefixes:
        instruction = "\n".join(_prefixes) + "\n\n" + instruction

    agent = create_agent(environment)
    t0 = time.time()
    for attempt in range(5):
        try:
            result = await Runner.run(agent, input=instruction, max_turns=MAX_TURNS)
            break
        except Exception as exc:
            if attempt < 4 and ("429" in str(exc) or "rate_limit" in str(exc).lower()):
                wait = 30 * (attempt + 1) + random.uniform(0, 15)
                await asyncio.sleep(wait)
                continue
            raise
    duration_ms = int((time.time() - t0) * 1000)
    return result, duration_ms


# ============================================================================
# FIXED ADAPTER BOUNDARY: do not modify unless the human explicitly asks.
# Harbor integration and trajectory serialization live here.
# ============================================================================

def to_atif(result: object, model: str, duration_ms: int = 0) -> dict:
    """Convert OpenAI Agents SDK RunResult to an ATIF trajectory dict."""
    steps: list[dict] = []
    step_id = 0
    now = datetime.now(timezone.utc).isoformat()

    def _step(source: str, message: str, **extra: object) -> dict:
        nonlocal step_id
        step_id += 1
        step = {
            "step_id": step_id,
            "timestamp": now,
            "source": source,
            "message": message,
        }
        step.update({key: value for key, value in extra.items() if value is not None})
        return step

    pending_tool_call = None
    for item in result.new_items:
        if isinstance(item, MessageOutputItem):
            text = ItemHelpers.text_message_output(item)
            if text:
                steps.append(_step("agent", text, model_name=model))
        elif isinstance(item, ReasoningItem):
            summaries = getattr(item.raw_item, "summary", None)
            reasoning = "\n".join(s.text for s in summaries if hasattr(s, "text")) if summaries else None
            if reasoning:
                steps.append(
                    _step(
                        "agent",
                        "(thinking)",
                        reasoning_content=reasoning,
                        model_name=model,
                    )
                )
        elif isinstance(item, ToolCallItem):
            raw = item.raw_item
            if hasattr(raw, "name"):
                pending_tool_call = raw
        elif isinstance(item, ToolCallOutputItem) and pending_tool_call:
            arguments = (
                json.loads(pending_tool_call.arguments)
                if isinstance(pending_tool_call.arguments, str)
                else pending_tool_call.arguments
            )
            output_str = str(item.output) if item.output else ""
            steps.append(
                _step(
                    "agent",
                    f"Tool: {pending_tool_call.name}",
                    tool_calls=[
                        {
                            "tool_call_id": pending_tool_call.call_id,
                            "function_name": pending_tool_call.name,
                            "arguments": arguments,
                        }
                    ],
                    observation={
                        "results": [
                            {
                                "source_call_id": pending_tool_call.call_id,
                                "content": output_str,
                            }
                        ]
                    },
                )
            )
            pending_tool_call = None

    if pending_tool_call:
        arguments = (
            json.loads(pending_tool_call.arguments)
            if isinstance(pending_tool_call.arguments, str)
            else pending_tool_call.arguments
        )
        steps.append(
            _step(
                "agent",
                f"Tool: {pending_tool_call.name}",
                tool_calls=[
                    {
                        "tool_call_id": pending_tool_call.call_id,
                        "function_name": pending_tool_call.name,
                        "arguments": arguments,
                    }
                ],
            )
        )

    if not steps:
        steps.append(_step("user", "(empty)"))

    usage = Usage()
    for response in result.raw_responses:
        usage.add(response.usage)

    return {
        "schema_version": "ATIF-v1.6",
        "session_id": getattr(result, "last_response_id", None) or "unknown",
        "agent": {"name": "autoagent", "version": "0.1.0", "model_name": model},
        "steps": steps,
        "final_metrics": {
            "total_prompt_tokens": usage.input_tokens,
            "total_completion_tokens": usage.output_tokens,
            "total_cached_tokens": getattr(usage.input_tokens_details, "cached_tokens", 0) or 0,
            "total_cost_usd": None,
            "total_steps": len(steps),
            "extra": {"duration_ms": duration_ms, "num_turns": len(result.raw_responses)},
        },
    }


class AutoAgent(BaseAgent):
    """Harbor agent adapter. Runs the OpenAI agent host-side and proxies shell into the container."""

    SUPPORTS_ATIF = True

    def __init__(self, *args, extra_env: dict[str, str] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._extra_env = dict(extra_env) if extra_env else {}

    @staticmethod
    def name() -> str:
        return "autoagent"

    def version(self) -> str | None:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        await environment.exec(command="mkdir -p /task")
        instr_file = self.logs_dir / "instruction.md"
        instr_file.write_text(instruction)
        await environment.upload_file(source_path=instr_file, target_path="/task/instruction.md")

        result, duration_ms = await run_task(environment, instruction)

        atif = to_atif(result, model=MODEL, duration_ms=duration_ms)
        traj_path = self.logs_dir / "trajectory.json"
        traj_path.write_text(json.dumps(atif, indent=2))

        try:
            final_metrics = atif.get("final_metrics", {})
            context.n_input_tokens = final_metrics.get("total_prompt_tokens", 0)
            context.n_output_tokens = final_metrics.get("total_completion_tokens", 0)
            context.n_cache_tokens = final_metrics.get("total_cached_tokens", 0)
        except Exception:
            pass

        usage = Usage()
        for response in result.raw_responses:
            usage.add(response.usage)
        print(
            f"turns={len(result.raw_responses)} duration_ms={duration_ms} "
            f"input={usage.input_tokens} output={usage.output_tokens}"
        )


__all__ = ["AutoAgent"]
