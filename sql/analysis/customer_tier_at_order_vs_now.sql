-- Why SCD2 matters: revenue by loyalty tier AS IT WAS when the order happened versus the
-- customer's tier NOW. With SCD1 you could only answer the second question.
SELECT
    loyalty_tier_at_order,
    loyalty_tier_current,
    count(DISTINCT customer_id)  AS customers,
    sum(net_amount)              AS net_sales
FROM mart.obt_sales
WHERE customer_id <> '-1'
GROUP BY ALL
ORDER BY loyalty_tier_at_order, loyalty_tier_current
