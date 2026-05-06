SELECT
  scaffold.yr AS `Year`,
  scaffold.subunit AS `Sub Unit`,
  COALESCE(h.`New Hires`, 0) AS `New Hires`,
  COALESCE(e.`Early Exits`, 0) AS `Early Exits`,
  CASE
    WHEN COALESCE(h.`New Hires`, 0) = 0 THEN NULL
    ELSE ROUND(100.0 * COALESCE(e.`Early Exits`, 0) / h.`New Hires`, 2)
  END AS `Early Attrition (%)`
FROM (
  SELECT 2021 AS yr, 'Engineering' AS subunit UNION ALL SELECT 2021, 'Sales'
  UNION ALL SELECT 2022, 'Engineering' UNION ALL SELECT 2022, 'Sales'
  UNION ALL SELECT 2023, 'Engineering' UNION ALL SELECT 2023, 'Sales'
  UNION ALL SELECT 2024, 'Engineering' UNION ALL SELECT 2024, 'Sales'
  UNION ALL SELECT 2025, 'Engineering' UNION ALL SELECT 2025, 'Sales'
) scaffold
LEFT JOIN (
  SELECT
    YEAR(h_raw.job_effective_from) AS yr,
    h_raw.first_sub AS subunit,
    COUNT(*) AS `New Hires`
  FROM (
    SELECT
      cohort.job_effective_from,
      cohort.employee_key,
      (
        SELECT ev.job_subunit
        FROM v_pbi_job_state_change_v1 ev
        WHERE ev.employee_key = cohort.employee_key
          AND ev.job_subunit IS NOT NULL
          AND TRIM(ev.job_subunit) != ''
        ORDER BY ev.job_effective_from, ev.job_id
        LIMIT 1
      ) AS first_sub
    FROM v_pbi_job_state_change_v1 cohort
    JOIN v_pbi_location_v1 loc ON cohort.location_key = loc.location_key
    WHERE cohort.job_event IN ('Joined', 'Employment Activated')
      AND cohort.job_effective_from BETWEEN '2021-01-01' AND '2025-12-31'
      AND loc.loc_name = 'Australia office'
  ) h_raw
  WHERE h_raw.first_sub IN ('Engineering', 'Sales')
  GROUP BY YEAR(h_raw.job_effective_from), h_raw.first_sub
) h ON h.yr = scaffold.yr AND h.subunit = scaffold.subunit
LEFT JOIN (
  SELECT
    YEAR(cohort.job_effective_from) AS yr,
    term.job_subunit AS subunit,
    COUNT(*) AS `Early Exits`
  FROM v_pbi_job_state_change_v1 cohort
  JOIN v_pbi_location_v1 loc ON cohort.location_key = loc.location_key
  JOIN v_pbi_job_state_change_v1 term
    ON term.employee_key = cohort.employee_key
   AND term.job_event = 'Employment Terminated'
   AND term.job_subunit IN ('Engineering', 'Sales')
   AND term.job_effective_from BETWEEN
       DATE_ADD(cohort.job_effective_from, INTERVAL 1 DAY)
       AND DATE_ADD(cohort.job_effective_from, INTERVAL 91 DAY)
  WHERE cohort.job_event IN ('Joined', 'Employment Activated')
    AND cohort.job_effective_from BETWEEN '2021-01-01' AND '2025-12-31'
    AND loc.loc_name = 'Australia office'
  GROUP BY YEAR(cohort.job_effective_from), term.job_subunit
) e ON e.yr = scaffold.yr AND e.subunit = scaffold.subunit
ORDER BY scaffold.yr, scaffold.subunit
