# FOR PORTION OF following: a leftover moved into the lost window
#
# Entity 1 has one row, [0,100) with n = 0.  s1 takes its snapshot and waits
# on an advisory lock before it changes anything.  Meanwhile one transaction
# updates [40,60) with FOR PORTION OF (n = 10) and deletes [0,40) the same
# way, leaving the row [40,60) and the leftover [60,100).  A second
# transaction then moves that leftover to [0,40) and widens the row to
# [40,100), both with plain UPDATEs.  s1 follows its row to [40,100) and
# computes the lost history as its target minus the latest period, [0,40).
# The leftover the first transaction wrote there it deleted again, and the
# row now in [0,40) is a version the second transaction wrote, which s1 does
# not count as written in place of its row.  So s1 does not follow it, and
# leaves that history unchanged.
#
# Status: NOT FIXED.
# s1 silently leaves [0,40) at n = 0 after an update, and leaves it in place
# after a delete, where serial order gives n = 1 or no rows.  The code
# compares only the first and latest versions of our row, so it never sees
# that the first transaction's step lost [60,100) and that the leftover
# written there moved.  The per-step walk prototype, proto-hop.diff, searches
# each step's lost history, follows the leftover to [0,40) and gives the
# serial result.
#
# The last permutation narrows s1's target to [0,50) and moves the leftover
# without widening the row.  The leftover was outside the target when the
# first transaction wrote it, so s1 does not follow it into [0,40).  That is a
# limitation by design, not a bug: plain READ COMMITTED does not see rows
# that move into its target either.  The prototype does the same.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,100)', 0);

  -- Holds s1 after it has taken its snapshot, while s4 holds lock 1.
  CREATE FUNCTION wait_s4() RETURNS bool LANGUAGE plpgsql VOLATILE AS $$
  BEGIN
	PERFORM pg_advisory_xact_lock(1);
	RETURN true;
  END $$;
}

teardown
{
  DROP TABLE t;
  DROP FUNCTION wait_s4();
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + 1 WHERE wait_s4(); }
step s1upd50	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 50 SET n = n + 1 WHERE wait_s4(); }
step s1del	{ DELETE FROM t FOR PORTION OF valid_at FROM 0 TO 100 WHERE wait_s4(); }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1q_bug_upd	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at| n
	-- -----+--------+--
	-- [1,2)|[0,40)  | 1
	-- [1,2)|[40,100)|11
	-- (2 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}
step s1q_bug_del	{
	-- NOT FIXED: serial order gives:
	-- id|valid_at|n
	-- --+--------+-
	-- (0 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}
step s1q_limit	{
	-- LIMITATION, by design: serial order gives:
	-- id   |valid_at| n
	-- -----+--------+--
	-- [1,2)|[0,40)  | 1
	-- [1,2)|[40,50) |11
	-- [1,2)|[50,60) |10
	-- (3 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}

session s2
step s2split	{
	BEGIN;
	UPDATE t FOR PORTION OF valid_at FROM 40 TO 60 SET n = n + 10;
	DELETE FROM t FOR PORTION OF valid_at FROM 0 TO 40;
	COMMIT;
}

session s3
step s3widen	{
	BEGIN;
	UPDATE t SET valid_at = '[0,40)' WHERE valid_at = '[60,100)';
	UPDATE t SET valid_at = '[40,100)' WHERE valid_at = '[40,60)';
	COMMIT;
}
step s3move	{ UPDATE t SET valid_at = '[0,40)' WHERE valid_at = '[60,100)'; }

session s4
step s4lock	{ SELECT pg_advisory_lock(1); }
step s4unlock	{ SELECT pg_advisory_unlock(1); }

# Serial order: s1 updates both rows.
permutation s2split s3widen s1rc s1upd s1c s1q

# NOT FIXED: s1 misses the moved leftover [0,40).
permutation s4lock s1rc s1upd s2split s3widen s4unlock s1c s1q_bug_upd

# Serial order: s1 deletes both rows.
permutation s2split s3widen s1rc s1del s1c s1q

# NOT FIXED: the moved leftover [0,40) survives s1's delete.
permutation s4lock s1rc s1del s2split s3widen s4unlock s1c s1q_bug_del

# Without the widening, the first transaction's step lost [60,100) and s1
# follows the leftover from there to [0,40), as in serial order.
permutation s4lock s1rc s1upd s2split s3move s4unlock s1c s1q

# Serial order for the narrower target: s1 updates the moved leftover too.
permutation s2split s3move s1rc s1upd50 s1c s1q

# LIMITATION, by design: matches plain READ COMMITTED, which does not see
# rows that move into its target.  s1 leaves [0,40) at n = 0.
permutation s4lock s1rc s1upd50 s2split s3move s4unlock s1c s1q_limit
