-- Mock SQL script for JOB_RECON_ADJUST
UPDATE ledger_entries SET recon_flag = 'VERIFIED', updated_at = NOW()
WHERE trade_date = CURRENT_DATE;
