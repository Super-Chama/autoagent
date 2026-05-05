SELECT x.leavers, x.opening_headcount, x.closing_headcount,
       ROUND(100.0 * x.leavers / NULLIF((x.opening_headcount + x.closing_headcount) / 2.0, 0), 2) AS attrition_rate_pct
FROM (
  SELECT
    (SELECT COUNT(*) FROM v_pbi_job_state_change_v1 j
     WHERE j.job_event = 'Employment Terminated'
       AND j.job_effective_from >= DATE_ADD('2024-01-01', INTERVAL 1 DAY)
       AND j.job_effective_from <= DATE_ADD('2024-12-31', INTERVAL 1 DAY)) AS leavers,
    (SELECT COUNT(*) FROM (
       SELECT j.employee_key, j.job_event
       FROM v_pbi_job_state_change_v1 j
       INNER JOIN (
         SELECT employee_key, MAX(job_id) AS max_job_id
         FROM v_pbi_job_state_change_v1
         WHERE '2024-01-01' BETWEEN job_effective_from AND job_effective_to
         GROUP BY employee_key
       ) m ON j.employee_key = m.employee_key AND j.job_id = m.max_job_id
     ) opening_latest
     WHERE opening_latest.job_event <> 'Employment Terminated'
       AND opening_latest.employee_key NOT IN (
         SELECT employee_key FROM v_pbi_job_state_change_v1
         WHERE job_event = 'Employment Terminated'
           AND job_effective_from = DATE_ADD('2024-01-01', INTERVAL 1 DAY)
       )
    ) AS opening_headcount,
    (SELECT COUNT(*) FROM (
       SELECT j.employee_key, j.job_event
       FROM v_pbi_job_state_change_v1 j
       INNER JOIN (
         SELECT employee_key, MAX(job_id) AS max_job_id
         FROM v_pbi_job_state_change_v1
         WHERE '2024-12-31' BETWEEN job_effective_from AND job_effective_to
         GROUP BY employee_key
       ) m ON j.employee_key = m.employee_key AND j.job_id = m.max_job_id
     ) closing_latest
     WHERE closing_latest.job_event <> 'Employment Terminated'
       AND closing_latest.employee_key NOT IN (
         SELECT employee_key FROM v_pbi_job_state_change_v1
         WHERE job_event = 'Employment Terminated'
           AND job_effective_from = DATE_ADD('2024-12-31', INTERVAL 1 DAY)
       )
    ) AS closing_headcount
) x;
