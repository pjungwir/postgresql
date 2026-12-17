# FOR PORTION OF following: leftover routed to a sibling partition
#
# The table is partitioned on its range column.  The root has no temporal
# primary key; each partition has its own.  The row [1,10) lies in the lower
# partition.  s2 updates [1,6) of it, so its leftover [6,10) is inserted
# through the root and routed to the upper partition.  s1, waiting on the
# row to update all of [0,10), must either follow that leftover or give up.
# The search looked only in s1's own partition, through that partition's
# key, found nothing, and skipped the leftover without a word, so [6,10)
# kept n = 0 where serial order gives 1.
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# Only a key on the partitioned table keeps an entity in one partition, so a
# partition whose parent has no temporal key no longer qualifies for
# following, and s1 raises a serialization failure instead.

setup
{
  CREATE TABLE rp (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL) PARTITION BY RANGE (valid_at);
  CREATE TABLE rp_lo PARTITION OF rp
	(PRIMARY KEY (id, valid_at WITHOUT OVERLAPS))
	FOR VALUES FROM (MINVALUE) TO ('[5,6)');
  CREATE TABLE rp_hi PARTITION OF rp
	(PRIMARY KEY (id, valid_at WITHOUT OVERLAPS))
	FOR VALUES FROM ('[5,6)') TO (MAXVALUE);
  INSERT INTO rp VALUES ('[1,2)', '[1,10)', 0);
}

teardown
{
  DROP TABLE rp;
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE rp FOR PORTION OF valid_at FROM 0 TO 10 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1q	{ SELECT tableoid::regclass, * FROM rp ORDER BY id, valid_at; }

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2upd	{ UPDATE rp FOR PORTION OF valid_at FROM 1 TO 6 SET n = n + 10; }
step s2c	{ COMMIT; }

# Serial order: s1 sees s2's leftover in rp_hi and updates both rows.
permutation s2rc s2upd s2c s1rc s1upd s1c s1q

# s1 waits on the row s2 narrowed, then raises rather than miss the leftover
# s2 put in rp_hi.
permutation s1rc s2rc s2upd s1upd s2c s1c s1q
