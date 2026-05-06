SELECT
  CASE
    WHEN jsc.job_join_date IS NULL OR jsc.job_join_date = '0000-00-00' THEN 'Unknown'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) < 1 THEN 'Under 1'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) BETWEEN 1 AND 3 THEN '1-3'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) BETWEEN 4 AND 6 THEN '4-6'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) BETWEEN 7 AND 10 THEN '7-10'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) BETWEEN 11 AND 15 THEN '11-15'
    WHEN TIMESTAMPDIFF(YEAR, jsc.job_join_date, CURDATE()) >= 16 THEN '16+'
  END AS `Tenure Band`,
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
GROUP BY `Tenure Band`
HAVING COUNT(*) > 0
ORDER BY FIELD(`Tenure Band`, 'Under 1', '1-3', '4-6', '7-10', '11-15', '16+', 'Unknown')
