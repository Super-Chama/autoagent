SELECT COUNT(*) AS count
FROM (
  SELECT j.employee_key, MAX(j.job_effective_from) AS last_join_date
  FROM v_pbi_job_state_change_v1 j
  WHERE j.job_event = 'Joined'
  GROUP BY j.employee_key
) joined
INNER JOIN v_pbi_employee_v1 e ON joined.employee_key = e.employee_key
WHERE joined.last_join_date >= DATE_FORMAT(CURDATE(), '%Y-01-01')
  AND joined.last_join_date <= CURDATE()
  AND TRIM(e.emp_gender) = 'Male'
