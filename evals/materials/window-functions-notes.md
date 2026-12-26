# Window functions: my notes

## PARTITION BY
A window function computes a value for each row from a set of related rows
without collapsing them like GROUP BY does. PARTITION BY splits the rows into
groups, and the function restarts for every group.

## ROW_NUMBER
ROW_NUMBER() gives each row a sequential integer inside its partition, in the
order set by ORDER BY. Use it to number rows within each group or to pick the
latest row per customer (filter on row_number = 1).

## RANK vs DENSE_RANK
RANK() leaves gaps after ties (1, 1, 3), while DENSE_RANK() does not (1, 1, 2).
Prefer DENSE_RANK when you need "top 3 distinct values" without skipping.

## LAG and LEAD
LAG(column) reads the value from the previous row in the window and LEAD(column)
from the next row. They are the standard way to compare a row with the one
before it, for example day-over-day revenue change.

## Running totals and frames
SUM(amount) OVER (ORDER BY day ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
produces a cumulative sum. The frame clause decides which rows are included;
without ROWS, the default RANGE frame groups rows with equal ORDER BY values.
