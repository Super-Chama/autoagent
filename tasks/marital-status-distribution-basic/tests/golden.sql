SELECT
  COALESCE(NULLIF(TRIM(e.emp_marital_status), ''), 'Unknown') AS `Marital Status`,
  COUNT(*) AS Headcount
FROM v_pbi_employee_v1 e
INNER JOIN (
  SELECT employee_key, MAX(job_id) AS max_job_id
  FROM v_pbi_job_state_change_v1
  WHERE CURDATE() BETWEEN job_effective_from AND job_effective_to
  GROUP BY employee_key
) j ON e.employee_key = j.employee_key
WHERE e.emp_status = 'Active'
GROUP BY `Marital Status`
ORDER BY Headcount DESC
