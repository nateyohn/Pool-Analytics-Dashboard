-- Question: Which concession items generate the most revenue?
-- Supports the recommendation to expand capacity for top sellers.
SELECT item, SUM(qty) AS total_sold, SUM(net_sales) AS total_net_sales
FROM snack_shack_sales
GROUP BY item
ORDER BY total_net_sales DESC
LIMIT 10;