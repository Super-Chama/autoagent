Answer this HR analytics question using the OrangeHRM database.

**Question:** How has attrition changed over the last 5 years

**Database connection:**
- Host: 127.0.0.1, Port: 3306
- Database: lts_analytics
- User: readonly, Password: asdeIa8$

Write your final results as a JSON array of objects to `/app/output/results.json`.
Each object must use column names as keys (use this exact casing). The result must include at minimum the columns: `period_year`, `leavers`.
