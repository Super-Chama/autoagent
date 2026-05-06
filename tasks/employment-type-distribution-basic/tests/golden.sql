SELECT
  COALESCE(NULLIF(TRIM(jsc.job_employment_status), ''), 'Unknown') AS `Employment Status`,
  COUNT(*) AS Headcount
FROM v_pbi_job_state_change_v1 jsc
INNER JOIN (
  SELECT employee_key, MAX(job_id) AS max_job_id
  FROM v_pbi_job_state_change_v1
  WHERE CURDATE() BETWEEN job_effective_from AND job_effective_to
  GROUP BY employee_key
) m ON jsc.employee_key = m.employee_key AND jsc.job_id = m.max_job_id
INNER JOIN v_pbi_employee_v1 e ON jsc.employee_key = e.employee_key
WHERE e.emp_status = 'Active'
GROUP BY `Employment Status`
ORDER BY Headcount DESC
