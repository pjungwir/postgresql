# FOR PORTION OF following: a period moved before the split
#
# s2 moves entity 1's row from [0,10) to [20,30) with a plain UPDATE, then
# splits it with UPDATE FOR PORTION OF over [20,25).  s1, waiting to update
# all of [0,100), follows the row to [20,25), then compares the period of
# the version it first saw, [0,10), with the latest one.  It concludes the
# lost history is [0,10) and searches there, where s2 wrote nothing.  The
# leftover [20,30) minus [20,25), that is [25,30), lies outside that window,
# so s1 leaves it unchanged.  The same happens to a leftover that s2 moves
# and then splits: s1 follows the leftover to its new period but misses the
# second split's leftover.
#
# Status: NOT FIXED.
# s1 silently leaves the second leftover at n = 0 where serial order gives
# n = 1.  The code compares only the first and latest versions of our row, so
# history a middle step lost is never searched for.  The per-step walk
# prototype, proto-hop.diff, computes the lost history at each step and gives
# the serial result.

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
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1q_bug_row	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at| n
	-- -----+--------+--
	-- [1,2)|[20,25) |11
	-- [1,2)|[25,30) | 1
	-- (2 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}
step s1q_bug_leftover	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at|  n
	-- -----+--------+---
	-- [1,2)|[0,5)   | 11
	-- [1,2)|[20,25) |101
	-- [1,2)|[25,50) |  1
	-- (3 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2move	{ UPDATE t SET valid_at = '[20,30)'; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 20 TO 25 SET n = n + 10; }
step s2split1	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10; }
step s2moveL	{ UPDATE t SET valid_at = '[20,50)' WHERE valid_at = '[5,10)'; }
step s2splitL	{ UPDATE t FOR PORTION OF valid_at FROM 20 TO 25 SET n = n + 100 WHERE valid_at = '[20,50)'; }
step s2c	{ COMMIT; }

# Serial order: s1 updates both pieces of the moved row.
permutation s2rc s2move s2split s2c s1rc s1upd s1c s1q

# NOT FIXED: s1 misses the leftover [25,30).
permutation s2rc s2move s2split s1rc s1upd s2c s1c s1q_bug_row

# Serial order: s2 splits, moves the leftover to [20,50) and splits it
# again; s1 updates all three pieces.
permutation s2rc s2split1 s2moveL s2splitL s2c s1rc s1upd s1c s1q

# NOT FIXED: s1 follows the moved leftover to [20,25) but misses the second
# leftover [25,50).
permutation s2rc s2split1 s2moveL s2splitL s1rc s1upd s2c s1c s1q_bug_leftover
