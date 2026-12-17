# FOR PORTION OF follows a row a third transaction inserted
#
# s1 takes its snapshot, when entity [1,2) is one row covering [0,100), and
# then waits.  Four transactions commit in the meantime:
#
#   U0 updates [40,60), leaving leftovers [0,40) and [60,100);
#   U1 deletes [0,20), leaving leftover [20,40);
#   T  inserts new history ([0,20), n = 100) into the gap U1 left;
#   U2 updates [10,30), which splits both T's row and U1's leftover.
#
# s1 then updates all of [0,100).  It follows the history U0 took from its row
# into U0's leftovers, and from there into U1's leftover and U2's rows.  A READ
# COMMITTED statement does not see rows inserted after its snapshot, except as
# new versions of rows it is changing.  T's row is neither, so it should keep
# n = 100, as it does when U2 does not run.  But when U2 runs, s1 also follows
# U2's rows derived from T's insert, because U2 changed a row s1 was
# following, and adds 1 to [0,10) and [10,20) as well.  Whether s1 changes T's
# history then depends on whether an unrelated later transaction happened to
# touch it.
#
# Serial order is no guide here: run after all the others, s1 sees T's row
# and changes it in both permutations.  The control permutation, without U2,
# shows the rule HEAD means to follow.
#
# Status: NOT FIXED.
# s1 gives [0,10) n = 101 and [10,20) n = 1101; it should leave them at 100
# and 1100.  The per-step walk prototype, proto-hop.diff, follows from each
# version only the rows its own updater wrote, and gives 100 and 1100.

setup
{
  CREATE TABLE fpo_of (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_of VALUES ('[1,2)', '[0,100)', 0);

  -- s1 calls this in its WHERE clause, so it waits after taking its snapshot
  -- until s3 releases advisory lock 42.
  CREATE FUNCTION fpo_of_pause() RETURNS bool LANGUAGE plpgsql AS $$
  BEGIN
	PERFORM pg_advisory_xact_lock(42);
	RETURN true;
  END;
  $$;
}

teardown
{
  DROP TABLE fpo_of;
  DROP FUNCTION fpo_of_pause();
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{
  UPDATE fpo_of FOR PORTION OF valid_at FROM 0 TO 100
	SET n = n + 1 WHERE id = '[1,2)' AND fpo_of_pause();
}
step s1c	{ COMMIT; }
step s1check	{ SELECT * FROM fpo_of ORDER BY id, valid_at; }
step s1check_bug	{
  -- NOT FIXED: EvalPlanQual's rule, as in the control permutation, gives:
  -- id   |valid_at|   n
  -- -----+--------+----
  -- [1,2)|[0,10)  | 100
  -- [1,2)|[10,20) |1100
  -- [1,2)|[20,30) |1001
  -- [1,2)|[30,40) |   1
  -- [1,2)|[40,60) |  11
  -- [1,2)|[60,100)|   1
  SELECT * FROM fpo_of ORDER BY id, valid_at;
}

# Each step commits on its own.
session s2
step u0		{ UPDATE fpo_of FOR PORTION OF valid_at FROM 40 TO 60 SET n = n + 10; }
step u1		{ DELETE FROM fpo_of FOR PORTION OF valid_at FROM 0 TO 20; }
step tins	{ INSERT INTO fpo_of VALUES ('[1,2)', '[0,20)', 100); }
step u2		{ UPDATE fpo_of FOR PORTION OF valid_at FROM 10 TO 30 SET n = n + 1000; }

session s3
step s3lock	{ SELECT pg_advisory_lock(42); }
step s3unlock	{ SELECT pg_advisory_unlock(42); }

# Control: without U2, s1 leaves T's row alone.
permutation s3lock s1rc s1upd u0 u1 tins s3unlock s1c s1check

# NOT FIXED: U2 touches T's row, and s1 changes it too.
permutation s3lock s1rc s1upd u0 u1 tins u2 s3unlock s1c s1check_bug
