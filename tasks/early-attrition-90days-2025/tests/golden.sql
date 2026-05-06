SELECT
  ROUND(100.0 * (
    SELECT COUNT(DISTINCT cohort.employee_key)
    FROM (
      SELECT employee_key, job_effective_from AS cohort_join_date
      FROM v_pbi_job_state_change_v1
      WHERE job_event IN ('Joined', 'Employment Activated')
        AND job_effective_from >= '2025-01-01'
        AND job_effective_from < '2026-01-01'
    ) cohort
    JOIN v_pbi_job_state_change_v1 t
      ON t.employee_key = cohort.employee_key
     AND t.job_event = 'Employment Terminated'
     AND DATEDIFF(DATE_SUB(t.job_effective_from, INTERVAL 1 DAY), cohort.cohort_join_date) BETWEEN 0 AND 90
  ) / NULLIF((
    SELECT COUNT(DISTINCT employee_key)
    FROM v_pbi_job_state_change_v1
    WHERE job_event IN ('Joined', 'Employment Activated')
      AND job_effective_from >= '2025-01-01'
      AND job_effective_from < '2026-01-01'
  ), 0), 2) AS early_attrition_rate_pct,
  (
    SELECT COUNT(DISTINCT cohort.employee_key)
    FROM (
      SELECT employee_key, job_effective_from AS cohort_join_date
      FROM v_pbi_job_state_change_v1
      WHERE job_event IN ('Joined', 'Employment Activated')
        AND job_effective_from >= '2025-01-01'
        AND job_effective_from < '2026-01-01'
    ) cohort
    JOIN v_pbi_job_state_change_v1 t
      ON t.employee_key = cohort.employee_key
     AND t.job_event = 'Employment Terminated'
     AND DATEDIFF(DATE_SUB(t.job_effective_from, INTERVAL 1 DAY), cohort.cohort_join_date) BETWEEN 0 AND 90
  ) AS early_exits
