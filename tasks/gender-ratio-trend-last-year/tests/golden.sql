SELECT y.period_label AS `Period`, COALESCE(NULLIF(TRIM(gender_stats.Gender), ''), 'Unknown') AS `Gender`, gender_stats.Headcount
FROM (SELECT '2024' AS period_label UNION ALL SELECT '2025') y
LEFT JOIN (
  SELECT CASE WHEN TRIM(e.emp_gender) = '' OR e.emp_gender IS NULL THEN 'Unknown' ELSE TRIM(e.emp_gender) END AS Gender,
         COUNT(*) AS Headcount,
         '2025' AS period_label
  FROM v_pbi_employee_v1 e
  JOIN (
    SELECT j1.employee_key, j1.job_job_title, j1.job_status
    FROM v_pbi_job_state_change_v1 j1
    INNER JOIN (
      SELECT employee_key, MAX(job_id) AS max_job_id
      FROM v_pbi_job_state_change_v1
      WHERE '2025-12-31' BETWEEN job_effective_from AND job_effective_to
      GROUP BY employee_key
    ) dedup ON j1.employee_key = dedup.employee_key AND j1.job_id = dedup.max_job_id
  ) j ON e.employee_key = j.employee_key
  WHERE e.emp_status = 'Active'
  GROUP BY Gender
  UNION ALL
  SELECT CASE WHEN TRIM(e2.emp_gender) = '' OR e2.emp_gender IS NULL THEN 'Unknown' ELSE TRIM(e2.emp_gender) END AS Gender,
         COUNT(*) AS Headcount,
         '2024' AS period_label
  FROM v_pbi_employee_v1 e2
  JOIN (
    SELECT j2.employee_key, j2.job_job_title, j2.job_status
    FROM v_pbi_job_state_change_v1 j2
    INNER JOIN (
      SELECT employee_key, MAX(job_id) AS max_job_id
      FROM v_pbi_job_state_change_v1
      WHERE '2024-12-31' BETWEEN job_effective_from AND job_effective_to
      GROUP BY employee_key
    ) dedup2 ON j2.employee_key = dedup2.employee_key AND j2.job_id = dedup2.max_job_id
  ) j2 ON e2.employee_key = j2.employee_key
  WHERE e2.emp_status = 'Active'
  GROUP BY Gender
) gender_stats ON y.period_label = gender_stats.period_label
ORDER BY y.period_label, CASE WHEN gender_stats.Gender = 'Male' THEN 1 WHEN gender_stats.Gender = 'Female' THEN 2 ELSE 3 END;
