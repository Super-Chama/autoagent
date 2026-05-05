Answer this HR analytics question using the OrangeHRM database.

**Question:** When within the first 90 days are we losing most new hires in 2025? Show me the breakdown by 0-30, 31-60, and 61-90 days.

**Database connection:**
- Host: 127.0.0.1, Port: 3306
- Database: lts_analytics
- User: readonly, Password: asdeIa8$

Write your final results as a JSON array of objects to `/app/output/results.json`.
Each object must use column names as keys. Results must include `Timing_Bucket`, `Exits`, and `Percentage_of_Early_Exits`, with exactly three rows (one per bucket), ordered 0-30 first.
