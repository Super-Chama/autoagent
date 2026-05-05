SELECT
  buckets.Timing_Bucket,
  COALESCE(t.Exits, 0) AS Exits,
  ROUND(100.0 * COALESCE(t.Exits, 0) / NULLIF((
    SELECT COUNT(DISTINCT j2.employee_key)
    FROM v_pbi_job_state_change_v1 j2
    INNER JOIN v_pbi_job_state_change_v1 t2
      ON t2.employee_key = j2.employee_key
     AND t2.job_event = 'Employment Terminated'
    WHERE j2.job_event = 'Joined'
      AND j2.job_effective_from >= '2025-01-01'
      AND j2.job_effective_from < '2026-01-01'
      AND DATEDIFF(
            DATE_SUB(t2.job_effective_from, INTERVAL 1 DAY),
            j2.job_effective_from
          ) BETWEEN 0 AND 90
  ), 0), 2) AS Percentage_of_Early_Exits
FROM (
  SELECT '0-30 days' AS Timing_Bucket, 1 AS sort_order
  UNION ALL SELECT '31-60 days', 2
  UNION ALL SELECT '61-90 days', 3
) buckets
LEFT JOIN (
  SELECT
    CASE
      WHEN day_elapsed <= 30 THEN '0-30 days'
      WHEN day_elapsed <= 60 THEN '31-60 days'
      WHEN day_elapsed <= 90 THEN '61-90 days'
    END AS Timing_Bucket,
    COUNT(DISTINCT employee_key) AS Exits
  FROM (
    SELECT
      j.employee_key,
      DATEDIFF(
        DATE_SUB(t.job_effective_from, INTERVAL 1 DAY),
        j.job_effective_from
      ) AS day_elapsed
    FROM v_pbi_job_state_change_v1 j
    INNER JOIN v_pbi_job_state_change_v1 t
      ON t.employee_key = j.employee_key
     AND t.job_event = 'Employment Terminated'
    WHERE j.job_event = 'Joined'
      AND j.job_effective_from >= '2025-01-01'
      AND j.job_effective_from < '2026-01-01'
      AND DATEDIFF(
            DATE_SUB(t.job_effective_from, INTERVAL 1 DAY),
            j.job_effective_from
          ) BETWEEN 0 AND 90
  ) timing_data
  GROUP BY Timing_Bucket
) t ON buckets.Timing_Bucket = t.Timing_Bucket
ORDER BY buckets.sort_order;
