Answer this HR analytics question using the OrangeHRM database.

**Question:** What is the attrition rate in the sales department in 2024?

**Database connection:**
- Host: 127.0.0.1, Port: 3306
- Database: lts_analytics
- User: readonly, Password: asdeIa8$

Write your final results as a JSON array of objects to `/app/output/results.json`.
Each object must use column names as keys (use this exact casing). The result must include at minimum the columns: `attrition_rate_pct`, `leavers`.
