Answer this HR analytics question using the OrangeHRM database.

**Question:** What percentage of new hires in 2025 left within their first 30 days?

**Database connection:**
- Host: 127.0.0.1, Port: 3306
- Database: lts_analytics
- User: readonly, Password: asdeIa8$

Write your final results as a JSON array of objects to `/app/output/results.json`.
Each object must use column names as keys (use this exact casing). The result must include at minimum the columns: `early_attrition_rate_pct`, `early_exits`.
