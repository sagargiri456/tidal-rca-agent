-- Mock SQL script for JOB_RISK_SUMMARY_REPORT
SELECT desk_id, SUM(margin_exposure) AS total_exposure
FROM daily_risk_snapshot
GROUP BY desk_id;
