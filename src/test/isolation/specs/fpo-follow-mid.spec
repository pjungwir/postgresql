# FOR PORTION OF following: history lost at a middle step
#
# s2 splits entity 1's row [0,10) with UPDATE FOR PORTION OF over [0,5),
# moves the leftover [5,10) to [20,30) with a plain UPDATE, then widens the
# row from [0,5) back to [0,10).  s1, waiting to update or delete all of
# [0,100), follows its row to [0,10) and compares that period with the one
# it first saw, also [0,10).  It concludes no history was lost and does not
# search at all, although the split lost [5,10) and the leftover written
# there now sits at [20,30), inside s1's target.
#
# Status: NOT FIXED.
# s1 silently leaves [20,30) at n = 0 after an update, and leaves it in place
# after a delete, where serial order gives n = 1 or no rows.  The code
# compares only the first and latest versions of our row, so history lost at a
# middle step and covered again later is never searched for.  The per-step
# walk prototype, proto-hop.diff, computes the lost history at each step,
# follows the leftover to [20,30) and gives the serial result for both the
# update and the delete.
#
# The same schedule on a table without a temporal primary key goes wrong the
# same way.  Without a key there is nothing to search, so a FOR PORTION OF
# statement that finds lost history in its target is meant to raise a
# serialization failure.  s1 compares [0,10) with [0,10), finds no lost
# history, and silently leaves the leftover [5,10) at n = 0, where serial
# order gives n = 1.  The per-step walk prototype raises 40001 there.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,10)', 0);

  CREATE TABLE np (
	id int NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL);
  INSERT INTO np VALUES (1, '[0,10)', 0);
}

teardown
{
  DROP TABLE t, np;
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + 1; }
step s1del	{ DELETE FROM t FOR PORTION OF valid_at FROM 0 TO 100; }
step s1updnp	{ UPDATE np FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1qnp	{ SELECT * FROM np ORDER BY id, valid_at; }
step s1qnp_bug	{
	-- NOT FIXED: serial order gives:
	-- id|valid_at| n
	-- --+--------+--
	--  1|[0,10)  |11
	--  1|[5,10)  | 1
	-- (2 rows)
	-- A serialization failure in s1 would also be correct.
	SELECT * FROM np ORDER BY id, valid_at;
}
step s1q_bug_upd	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at| n
	-- -----+--------+--
	-- [1,2)|[0,10)  |11
	-- [1,2)|[20,30) | 1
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

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10; }
step s2moveL	{ UPDATE t SET valid_at = '[20,30)' WHERE valid_at = '[5,10)'; }
step s2widen	{ UPDATE t SET valid_at = '[0,10)' WHERE valid_at = '[0,5)'; }
step s2splitnp	{ UPDATE np FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10; }
step s2widennp	{ UPDATE np SET valid_at = '[0,10)' WHERE valid_at = '[0,5)'; }
step s2c	{ COMMIT; }

# Serial order: s1 updates both rows.
permutation s2rc s2split s2moveL s2widen s2c s1rc s1upd s1c s1q

# NOT FIXED: s1 misses the moved leftover [20,30).
permutation s2rc s2split s2moveL s2widen s1rc s1upd s2c s1c s1q_bug_upd

# Serial order: s1 deletes both rows.
permutation s2rc s2split s2moveL s2widen s2c s1rc s1del s1c s1q

# NOT FIXED: the moved leftover [20,30) survives s1's delete.
permutation s2rc s2split s2moveL s2widen s1rc s1del s2c s1c s1q_bug_del

# Serial order on the table without a key: s1 updates both overlapping rows.
permutation s2rc s2splitnp s2widennp s2c s1rc s1updnp s1c s1qnp

# NOT FIXED: s1 neither raises a serialization failure nor updates the
# leftover [5,10).
permutation s2rc s2splitnp s2widennp s1rc s1updnp s2c s1c s1qnp_bug
