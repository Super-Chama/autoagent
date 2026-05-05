SELECT COUNT(*) AS early_exit_count
FROM v_pbi_job_state_change_v1 hired
JOIN v_pbi_job_state_change_v1 term
  ON term.employee_key = hired.employee_key
 AND term.job_event = 'Employment Terminated'
WHERE hired.job_event = 'Joined'
  AND hired.job_effective_from BETWEEN '2025-01-01' AND '2025-12-31'
  AND term.job_job_title = 'Software Engineer'
  AND DATEDIFF(
        DATE_SUB(term.job_effective_from, INTERVAL 1 DAY),
        hired.job_effective_from
      ) BETWEEN 0 AND 90;
