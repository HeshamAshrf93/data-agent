-- Top 5 branches by deposits this month

-- BEFORE: runs, no error, wrong numbers
SELECT b.name, SUM(t.amount) AS deposits
FROM transactions t
JOIN accounts a ON a.account_id = t.account_id
CROSS JOIN branches b
WHERE t.direction = 'credit' AND t.txn_at >= '2026-12-01'
  AND t.txn_at < '2026-12-16' AND t.txn_type IN
  ('cash_deposit', 'salary', 'transfer_domestic')
GROUP BY b.name ORDER BY deposits DESC LIMIT 5;

-- AFTER: linked through the customer
SELECT b.name, SUM(t.amount) AS deposits
FROM transactions t
JOIN accounts a ON a.account_id = t.account_id
JOIN customers c ON c.customer_id = a.customer_id
JOIN branches b ON b.branch_id = c.branch_id
WHERE t.direction = 'credit' AND t.txn_at >= '2026-12-01'
  AND t.txn_at < '2026-12-16' AND t.txn_type IN
  ('cash_deposit', 'salary', 'transfer_domestic')
GROUP BY b.name ORDER BY deposits DESC LIMIT 5;
