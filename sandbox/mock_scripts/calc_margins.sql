-- Mock SQL script for JOB_CALC_MARGINS
SELECT account_id, SUM(pnl) / SUM(trade_volume) AS margin_ratio
FROM source_trades_staging
GROUP BY account_id;
