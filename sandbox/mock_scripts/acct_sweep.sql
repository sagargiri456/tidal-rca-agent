-- Mock SQL for JOB_ACCT_SWEEP
UPDATE account_balances SET swept=TRUE WHERE active=TRUE;
