SELECT
  buckets.Timing_Bucket,
  COALESCE(t.Exits, 0) AS Exits,
  ROUND(100.0 * COALESCE(t.Exits, 0) / NULLIF((
    SELECT COUNT(DISTINCT cohort2.employee_key)
    FROM (
      SELECT employee_key, job_effective_from AS cohort_join_date
      FROM v_pbi_job_state_change_v1
      WHERE job_event IN ('Joined', 'Employment Activated')
        AND job_effective_from >= '2025-01-01'
        AND job_effective_from < '2026-01-01'
    ) cohort2
    JOIN v_pbi_job_state_change_v1 t2
      ON t2.employee_key = cohort2.employee_key
     AND t2.job_event = 'Employment Terminated'
     AND DATEDIFF(DATE_SUB(t2.job_effective_from, INTERVAL 1 DAY), cohort2.cohort_join_date) BETWEEN 0 AND 90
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
      cohort.employee_key,
      DATEDIFF(
        DATE_SUB(term.job_effective_from, INTERVAL 1 DAY),
        cohort.cohort_join_date
      ) AS day_elapsed
    FROM (
      SELECT employee_key, job_effective_from AS cohort_join_date
      FROM v_pbi_job_state_change_v1
      WHERE job_event IN ('Joined', 'Employment Activated')
        AND job_effective_from >= '2025-01-01'
        AND job_effective_from < '2026-01-01'
    ) cohort
    JOIN v_pbi_job_state_change_v1 term
      ON term.employee_key = cohort.employee_key
     AND term.job_event = 'Employment Terminated'
     AND DATEDIFF(DATE_SUB(term.job_effective_from, INTERVAL 1 DAY), cohort.cohort_join_date) BETWEEN 0 AND 90
  ) timing_data
  GROUP BY Timing_Bucket
) t ON buckets.Timing_Bucket = t.Timing_Bucket
ORDER BY buckets.sort_order
