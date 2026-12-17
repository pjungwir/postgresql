# FOR PORTION OF follows a row its deleter inserted in the same transaction
#
# s2 deletes the row [0,10) and inserts a new row with the same key and
# period, n = 50, in one transaction, with no FOR PORTION OF at all.  s1's
# UPDATE ... FOR PORTION OF 2 TO 8 waits for s2.  When s2 commits, s1 finds
# its row deleted, searches the key for history written in its place, and
# updates [2,8) of the new row as if it were a leftover.  A plain UPDATE in
# the same schedule never sees the new row: EvalPlanQual skips a deleted row
# and does not look for rows inserted after the snapshot, so the new row
# keeps n = 50, the result of running s1 before s2.  The follow code cannot
# tell such a row from a leftover, since it decides by the inserting
# transaction alone.
#
# The decision is made by xid, so a subtransaction changes it.  With a
# SAVEPOINT between the delete and the insert, the new row's xmin is the
# subtransaction's xid, not the deleting xid, and s1 leaves the row alone,
# as a plain UPDATE does.
#
# Status: NOT FIXED; documented as intended behaviour.
# mvcc.sgml says only rows written by a transaction that changed or deleted
# part of the targeted history are followed, which takes in this row.  It
# also says a concurrently deleted row whose history was not saved in
# leftovers is skipped as usual, which reads the other way, and it does not
# mention delete plus insert or subtransactions.  EvalPlanQual semantics give
# [0,10) with n = 50, untouched, as in the SAVEPOINT permutation.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 0);
}

teardown
{
  DROP TABLE t;
}

session s1
step s1fpo	{ UPDATE t FOR PORTION OF valid_at FROM 2 TO 8 SET n = n + 1 WHERE id = '[1,2)'; }
step s1plain	{ UPDATE t SET n = n + 1 WHERE id = '[1,2)'; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1check_bug	{
  -- NOT FIXED: EvalPlanQual semantics give:
  -- id   |valid_at| n
  -- -----+--------+--
  -- [1,2)|[0,10)  |50
  SELECT * FROM t ORDER BY id, valid_at;
}

session s2
step s2b	{ BEGIN; }
step s2delins	{
  DELETE FROM t WHERE id = '[1,2)';
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 50);
}
step s2cte	{
  WITH d AS (DELETE FROM t WHERE id = '[1,2)' RETURNING *)
  INSERT INTO t SELECT id, valid_at, 50 FROM d;
}
step s2delsp	{
  DELETE FROM t WHERE id = '[1,2)';
  SAVEPOINT a;
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 50);
  RELEASE a;
}
step s2c	{ COMMIT; }

# A plain UPDATE skips the deleted row and leaves the new one alone.
permutation s2b s2delins s1plain s2c s1q

# NOT FIXED: FOR PORTION OF follows the new row and updates [2,8).
permutation s2b s2delins s1fpo s2c s1check_bug
# NOT FIXED: the same with both statements in one CTE.
permutation s2b s2cte s1fpo s2c s1check_bug

# With a SAVEPOINT between the delete and the insert, the new row is left
# alone.
permutation s2b s2delsp s1fpo s2c s1q
