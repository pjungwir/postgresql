# FOR PORTION OF following does not report rows that row-level security hides
#
# When a FOR PORTION OF command follows history into a row a concurrent
# transaction wrote, it logs "FOR PORTION OF history moved to the row with
# valid_at ..." at DEBUG1.  s2 splits [0,10) with FOR PORTION OF 4 TO 5,
# which leaves [0,4) and [5,10), and hides the leftover [5,10) from s1's role
# by changing its secret column.  s1, a role subject to the policy, updates
# FOR PORTION OF 2 TO 8 and waits for s2.  The follow code logged each row
# its search found before EvalPlanQual rechecked it, so s1 saw the range of
# [5,10), a row its policy hides, though it did not update it.
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# The message is now logged only after EvalPlanQual accepts the row, and
# EvalPlanQual applies the policy, so s1 sees [0,4) and not [5,10).

setup
{
  CREATE ROLE regress_fpo_rls;
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	secret text NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 0, 'public');
  ALTER TABLE t ENABLE ROW LEVEL SECURITY;
  CREATE POLICY p ON t USING (secret = 'public');
  GRANT SELECT, INSERT, UPDATE ON t TO regress_fpo_rls;
}

teardown
{
  DROP TABLE t;
  DROP ROLE regress_fpo_rls;
}

session s1
setup		{ SET ROLE regress_fpo_rls; }
step s1upd	{
  SET client_min_messages = debug1;
  UPDATE t FOR PORTION OF valid_at FROM 2 TO 8 SET n = n + 1
	WHERE id = '[1,2)' RETURNING valid_at, n;
  RESET client_min_messages;
}
step s1q	{ RESET ROLE; SELECT * FROM t ORDER BY id, valid_at; }

session s2
step s2b	{ BEGIN; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 4 TO 5 SET n = 7 WHERE id = '[1,2)'; }
step s2hide	{ UPDATE t SET secret = 'hidden' WHERE valid_at = '[5,10)'; }
step s2c	{ COMMIT; }

# Serial order: s1 cannot see [5,10) and leaves it alone.
permutation s2b s2split s2hide s2c s1upd s1q

# Concurrent: s1 follows [0,4) and reports only that row.
permutation s2b s2split s2hide s1upd s2c s1q
