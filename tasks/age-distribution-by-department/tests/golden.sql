SELECT
  COALESCE(NULLIF(TRIM(jsc.job_subunit), ''), 'Unknown') AS Department,
  CASE
    WHEN e.emp_dob IS NULL OR e.emp_dob = '0000-00-00' THEN 'Unknown'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) < 25 THEN 'Under 25'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) BETWEEN 25 AND 34 THEN '25-34'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) BETWEEN 35 AND 44 THEN '35-44'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) BETWEEN 45 AND 54 THEN '45-54'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) BETWEEN 55 AND 64 THEN '55-64'
    WHEN TIMESTAMPDIFF(YEAR, e.emp_dob, CURDATE()) >= 65 THEN '65+'
  END AS `Age Band`,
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
GROUP BY Department, `Age Band`
ORDER BY Department, FIELD(`Age Band`, 'Under 25', '25-34', '35-44', '45-54', '55-64', '65+', 'Unknown')
