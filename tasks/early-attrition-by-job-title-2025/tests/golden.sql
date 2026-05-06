SELECT COUNT(*) AS early_exit_count
FROM (
  SELECT employee_key, job_effective_from AS cohort_join_date
  FROM v_pbi_job_state_change_v1
  WHERE job_event IN ('Joined', 'Employment Activated')
    AND job_effective_from BETWEEN '2025-01-01' AND '2025-12-31'
) cohort
JOIN v_pbi_job_state_change_v1 term
  ON term.employee_key = cohort.employee_key
 AND term.job_event = 'Employment Terminated'
 AND term.job_job_title = 'Software Engineer'
 AND DATEDIFF(
       DATE_SUB(term.job_effective_from, INTERVAL 1 DAY),
       cohort.cohort_join_date
     ) BETWEEN 0 AND 90
