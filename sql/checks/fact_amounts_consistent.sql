-- Measure sanity: net = gross - discount, no negative quantities slipped through.
SELECT order_id, line_number
FROM dw.fact_sales
WHERE net_amount <> gross_amount - discount_amount
   OR quantity <= 0
   OR net_amount < 0
