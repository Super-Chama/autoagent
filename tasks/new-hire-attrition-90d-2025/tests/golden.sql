SELECT
  ROUND(100.0 * (
    SELECT COUNT(DISTINCT j.employee_key)
    FROM v_pbi_job_state_change_v1 j
    INNER JOIN v_pbi_employee_v1 e ON j.employee_key = e.employee_key
    WHERE j.job_event = 'Joined'
      AND j.job_effective_from >= '2025-01-01'
      AND j.job_effective_from < '2026-01-01'
      AND e.emp_status = 'Terminated'
      AND DATEDIFF(e.emp_termination_date, j.job_effective_from) <= 90
      AND DATEDIFF(e.emp_termination_date, j.job_effective_from) >= 0
  ) / NULLIF((
    SELECT COUNT(DISTINCT j.employee_key)
    FROM v_pbi_job_state_change_v1 j
    INNER JOIN v_pbi_employee_v1 e ON j.employee_key = e.employee_key
    WHERE j.job_event = 'Joined'
      AND j.job_effective_from >= '2025-01-01'
      AND j.job_effective_from < '2026-01-01'
  ), 0), 2) AS early_attrition_rate_pct,
  (SELECT COUNT(DISTINCT j.employee_key)
   FROM v_pbi_job_state_change_v1 j
   INNER JOIN v_pbi_employee_v1 e ON j.employee_key = e.employee_key
   WHERE j.job_event = 'Joined'
     AND j.job_effective_from >= '2025-01-01'
     AND j.job_effective_from < '2026-01-01'
     AND e.emp_status = 'Terminated'
     AND DATEDIFF(e.emp_termination_date, j.job_effective_from) <= 90
     AND DATEDIFF(e.emp_termination_date, j.job_effective_from) >= 0
  ) AS early_exits;
