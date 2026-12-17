# FOR PORTION OF following: a key changed before the split
#
# s2 changes entity 1's id from [1,2) to [2,3) with a plain UPDATE, then
# splits the renamed row with UPDATE or DELETE FOR PORTION OF over [0,5).
# s1, waiting to update or delete all of the entity's history, follows the
# row it found along its update chain to [2,3) [0,5), but searches for
# leftovers under the key of the version it first saw, [1,2).  The leftover
# [2,3) [5,10) carries the new key, so the search never finds it and s1
# leaves it unchanged.  The same happens when s2 splits first, renames the
# leftover and then splits it again: the second leftover has the new key and
# no update chain leads to it.
#
# Status: NOT FIXED.
# s1 silently leaves the leftover alone: [2,3) [5,10) keeps n = 0 after an
# update, and survives a delete, where serial order gives n = 1 or no row.  The
# code compares only the first and latest versions of our row and searches
# under the first version's key.  The per-step walk prototype, proto-hop.diff,
# searches each step under that step's key and gives the serial result.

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
step s1del	{ DELETE FROM t FOR PORTION OF valid_at FROM 0 TO 100; }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1q_bug_upd	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at| n
	-- -----+--------+--
	-- [2,3)|[0,5)   |11
	-- [2,3)|[5,10)  | 1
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
step s1q_bug_upd2	{
	-- NOT FIXED: serial order gives:
	-- id   |valid_at|  n
	-- -----+--------+---
	-- [1,2)|[0,5)   | 11
	-- [2,3)|[5,7)   |101
	-- [2,3)|[7,10)  |  1
	-- (3 rows)
	SELECT * FROM t ORDER BY id, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2rekey	{ UPDATE t SET id = '[2,3)' WHERE id = '[1,2)'; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10 WHERE id = '[2,3)'; }
step s2del	{ DELETE FROM t FOR PORTION OF valid_at FROM 0 TO 5 WHERE id = '[2,3)'; }
step s2split1	{ UPDATE t FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10; }
step s2rekeyL	{ UPDATE t SET id = '[2,3)' WHERE valid_at = '[5,10)'; }
step s2split2	{ UPDATE t FOR PORTION OF valid_at FROM 5 TO 7 SET n = n + 100 WHERE id = '[2,3)'; }
step s2c	{ COMMIT; }

# Serial order: s1 updates both pieces under the new key.
permutation s2rc s2rekey s2split s2c s1rc s1upd s1c s1q

# NOT FIXED: s1 misses the leftover [2,3) [5,10).
permutation s2rc s2rekey s2split s1rc s1upd s2c s1c s1q_bug_upd

# Serial order: s1 deletes everything.
permutation s2rc s2rekey s2del s2c s1rc s1del s1c s1q

# NOT FIXED: the leftover [2,3) [5,10) survives s1's delete.
permutation s2rc s2rekey s2del s1rc s1del s2c s1c s1q_bug_del

# Serial order: s2 splits, renames the leftover and splits it again; s1
# updates all three pieces.
permutation s2rc s2split1 s2rekeyL s2split2 s2c s1rc s1upd s1c s1q

# NOT FIXED: s1 follows the renamed leftover to [2,3) [5,7) but misses the
# second leftover [2,3) [7,10).
permutation s2rc s2split1 s2rekeyL s2split2 s1rc s1upd s2c s1c s1q_bug_upd2
