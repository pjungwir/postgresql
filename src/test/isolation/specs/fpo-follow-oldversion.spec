# FOR PORTION OF following rechecks the latest version of a leftover
#
# s2 runs FOR PORTION OF 0 TO 5 SET n = 7 on [0,10), which leaves [5,10) as
# a leftover, and in the same transaction sets that leftover's n to 9.  s1's
# UPDATE ... FOR PORTION OF 2 TO 8 ... WHERE n <> 9 waits for s2.  When s2
# commits, s1 finds the leftover's versions, then stops in its WHERE clause
# while it rechecks the narrowed row.  Meanwhile another transaction sets the
# leftover's n back to 0 and commits.  The follow code ran EvalPlanQual on
# the version its search had found, n = 9, without locking the latest one,
# so the leftover failed WHERE and s1 skipped [5,8), though its current
# version, n = 0, qualifies.
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# ExecForPortionOfFollow() now locks the latest version of each row it
# follows, as the TM_Updated paths do, and runs EvalPlanQual on that version,
# so [5,8) gets n = 1 as in serial order.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 0);

  -- Waits for advisory lock 1 when it sees the narrowed row, n = 7, which
  -- s1 rechecks after finding the leftovers and before following them.
  CREATE FUNCTION gate(n int) RETURNS bool LANGUAGE plpgsql AS $$
  BEGIN
	IF n = 7 THEN
	  PERFORM pg_advisory_lock(1);
	  PERFORM pg_advisory_unlock(1);
	END IF;
	RETURN true;
  END $$;
}

teardown
{
  DROP TABLE t;
  DROP FUNCTION gate(int);
}

session s1
step s1upd	{
  UPDATE t FOR PORTION OF valid_at FROM 2 TO 8 SET n = n + 1
	WHERE id = '[1,2)' AND n <> 9 AND gate(n)
	RETURNING valid_at, n;
}
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }

session s2
step s2b	{ BEGIN; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 5 SET n = 7 WHERE id = '[1,2)'; }
step s2n9	{ UPDATE t SET n = 9 WHERE valid_at = '[5,10)'; }
step s2c	{ COMMIT; }

session s3
step s3n0	{ UPDATE t SET n = 0 WHERE valid_at = '[5,10)'; }

session w
step wlock	{ SELECT pg_advisory_lock(1); }
step wunlock	{ SELECT pg_advisory_unlock(1); }

# Serial order: s2, then the reset to 0, then s1, which gives [2,5) n = 8
# and [5,8) n = 1.
permutation s2b s2split s2n9 s2c s3n0 s1upd s1q

# Concurrent: s1 finds the leftover with n = 9 and stops; the reset commits
# before s1 follows it.  The same result.
permutation wlock s2b s2split s2n9 s1upd s2c s3n0 wunlock s1q
