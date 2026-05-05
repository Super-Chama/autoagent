SELECT COUNT(DISTINCT employee_key) AS Leavers
FROM v_pbi_job_state_change_v1
WHERE job_event = 'Employment Terminated'
  AND job_effective_from >= '2024-01-01'
  AND job_effective_from <= '2024-12-31';
