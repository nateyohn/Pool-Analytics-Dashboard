-- Question: How strongly do daily check-ins track daily concession revenue?
-- Pearson correlation across days with both check-ins and sales.
WITH daily_checkins AS (
    SELECT checkin_date AS date, COUNT(*) AS total_checkins
    FROM checkins
    GROUP BY checkin_date
),
daily_sales AS (
    SELECT date, SUM(net_sales) AS snack_revenue
    FROM snack_shack_sales
    GROUP BY date
)
SELECT CORR(c.total_checkins, s.snack_revenue) AS checkins_vs_snack_sales
FROM daily_checkins c
JOIN daily_sales s ON s.date = c.date;