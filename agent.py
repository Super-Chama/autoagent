"""Single-file Harbor agent harness: --agent-import-path agent:AutoAgent."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from agents import Agent, Runner, function_tool, set_default_openai_client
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
from openai import AsyncOpenAI

set_default_openai_client(AsyncOpenAI(max_retries=8))

# ============================================================================
# EDITABLE HARNESS — prompt, tools, agent construction
# ============================================================================

SYSTEM_PROMPT = """\
You are an HR analytics agent. Query the MariaDB database and write results to JSON.

MySQL: mysql -h 127.0.0.1 -P 3306 -u readonly -pasdeIa8$ lts_analytics -e "SQL"

Use these Power BI views (accessible to readonly user):
- v_pbi_job_state_change_v1: employee_key, job_event ('Joined'/'Employment Terminated'), job_effective_from, job_effective_to, job_id, job_job_title
- v_pbi_employee_v1: employee_key, emp_gender ('Male'/'Female'/'Other'/'Unknown'), emp_status ('Active'/'Terminated'), emp_termination_date

Key SQL patterns:
- Leavers (for attrition rate): COUNT(*) WHERE job_event='Employment Terminated' AND job_effective_from >= DATE_ADD('period_start', INTERVAL 1 DAY) AND job_effective_from <= DATE_ADD('period_end', INTERVAL 1 DAY)
- Leavers (simple count, e.g. "how many left in 2024"): COUNT(DISTINCT employee_key) WHERE job_event='Employment Terminated' AND job_effective_from BETWEEN start AND end
- Hires in period: COUNT(DISTINCT employee_key) WHERE job_event='Joined' AND job_effective_from >= 'Y-01-01' AND job_effective_from < 'Y+1-01-01'
- Headcount as of date D (opening or closing for attrition rate) — use this EXACT pattern:
    SELECT COUNT(*) FROM (
      SELECT j.employee_key, j.job_event FROM v_pbi_job_state_change_v1 j
      INNER JOIN (SELECT employee_key, MAX(job_id) AS max_job_id FROM v_pbi_job_state_change_v1
                  WHERE 'D' BETWEEN job_effective_from AND job_effective_to GROUP BY employee_key) m
      ON j.employee_key=m.employee_key AND j.job_id=m.max_job_id
    ) t WHERE t.job_event != 'Employment Terminated'
      AND t.employee_key NOT IN (
        SELECT employee_key FROM v_pbi_job_state_change_v1
        WHERE job_event='Employment Terminated' AND job_effective_from = DATE_ADD('D', INTERVAL 1 DAY))
- Attrition rate: leavers / ((opening_headcount + closing_headcount) / 2.0) * 100
- Early attrition rate (new hires): early_exits / total_hires_in_period * 100 — denominator is total_hires NOT headcount
- Early exit within N days: DATEDIFF(e.emp_termination_date, j.job_effective_from) BETWEEN 0 AND N (join v_pbi_employee_v1 e on employee_key, filter e.emp_status='Terminated')
- Job title: filter on termination event's job_job_title (e.g. term.job_job_title='Software Engineer' where term is Employment Terminated event)
- Gender breakdown as of D: SELECT COALESCE(NULLIF(TRIM(emp_gender),''),'Unknown') AS Gender, COUNT(*) AS Headcount FROM v_pbi_employee_v1 e INNER JOIN (SELECT employee_key FROM v_pbi_job_state_change_v1 WHERE 'D' BETWEEN job_effective_from AND job_effective_to GROUP BY employee_key) j ON e.employee_key=j.employee_key WHERE e.emp_status='Active' GROUP BY Gender ORDER BY Headcount DESC
- Timing buckets MUST use: '0-30 days', '31-60 days', '61-90 days' (include " days")

MANDATORY FINAL STEP — you MUST run this shell command to write the results (just printing is NOT enough):
  python3 -c "import json; open('/app/output/results.json','w').write(json.dumps([{'col': val, ...}]))"
Then verify: cat /app/output/results.json
Use exact column names from the task. Do NOT add extra columns. Round percentages to 2 decimal places.
"""
MODEL = "gpt-4.1-mini-2025-04-14"
MAX_TURNS = 30


def create_tools(environment: BaseEnvironment) -> list[FunctionTool]:
    """Create tools for the agent. Add new tools here."""

    @function_tool
    async def run_shell(command: str) -> str:
        """Run a shell command in the task environment. Returns stdout and stderr."""
        try:
            result = await environment.exec(command=command, timeout_sec=120)
            out = ""
            if result.stdout:
                out += result.stdout
            if result.stderr:
                out += f"\nSTDERR:\n{result.stderr}" if out else f"STDERR:\n{result.stderr}"
            return out or "(no output)"
        except Exception as exc:
            return f"ERROR: {exc}"

    return [run_shell]


def create_agent(environment: BaseEnvironment) -> Agent:
    """Build the agent. Modify to add handoffs, sub-agents, or agent-as-tool."""
    tools = create_tools(environment)
    return Agent(
        name="autoagent",
        instructions=SYSTEM_PROMPT,
        tools=tools,
        model=MODEL,
    )


async def run_task(
    environment: BaseEnvironment,
    instruction: str,
) -> tuple[object, int]:
    """Run the agent on a task and return (result, duration_ms)."""
    agent = create_agent(environment)
    t0 = time.time()
    result = await Runner.run(agent, input=instruction, max_turns=MAX_TURNS)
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
