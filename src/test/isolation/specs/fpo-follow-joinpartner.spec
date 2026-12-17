# FOR PORTION OF following with a second join partner
#
# s1 runs UPDATE t FOR PORTION OF 0 TO 100 ... FROM adj, and the one row of t
# joins two rows of adj: [0,50) with x = 1 and [50,100) with x = 1000.  s2
# splits the row first with FOR PORTION OF 30 TO 60, and s1 waits for it.
# When s2 commits, the first subplan row (t, first partner) updates the
# narrowed row and follows the two leftovers, but EvalPlanQual accepts only
# the leftover its partner overlaps.  The second subplan row (t, second
# partner) then reaches the narrowed row, which this command has already
# updated, and gets TM_SelfModified.  That path returned without searching
# the moved history, so the leftover only the second partner overlaps was
# never updated.  Which piece was lost depended on the join order.
#
# The same gap opened without a join.  s2 deletes [2,5), splits [5,10) with
# FOR PORTION OF 5 TO 6, and moves the new [5,6) to [3,6).  s1's seq scan
# reaches the leftover [6,10)'s ancestor after it has updated [3,6) as a
# holder, gets TM_SelfModified, and never looked for [6,10).  A BEFORE ROW
# trigger takes the same path through GetTupleForTrigger().
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# A subplan row whose target this command has already changed now searches
# the moved history too, in ExecUpdate() and in GetTupleForTrigger(), so each
# leftover is rechecked against every partner and updated by the first one
# it joins, as serial order gives.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[0,100)', 0);
  CREATE TABLE adj (r int4range, x int);
  INSERT INTO adj VALUES ('[0,50)', 1), ('[50,100)', 1000);

  CREATE TABLE h (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO h VALUES ('[1,2)', '[2,5)', 0), ('[1,2)', '[5,10)', 0);

  CREATE FUNCTION h_noop() RETURNS trigger LANGUAGE plpgsql AS
	$$ BEGIN RETURN NEW; END $$;
}

teardown
{
  DROP TABLE t, adj, h;
  DROP FUNCTION h_noop();
}

session s1
setup		{ SET enable_hashjoin = off; SET enable_mergejoin = off;
			  SET enable_indexscan = off; SET enable_bitmapscan = off; }
step s1asc	{
  UPDATE t FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + a.x
	FROM (SELECT * FROM adj ORDER BY x OFFSET 0) a
	WHERE t.id = '[1,2)' AND t.valid_at && a.r
	RETURNING t.valid_at, t.n, a.x;
}
step s1desc	{
  UPDATE t FOR PORTION OF valid_at FROM 0 TO 100 SET n = n + a.x
	FROM (SELECT * FROM adj ORDER BY x DESC OFFSET 0) a
	WHERE t.id = '[1,2)' AND t.valid_at && a.r
	RETURNING t.valid_at, t.n, a.x;
}
step s1h	{
  UPDATE h FOR PORTION OF valid_at FROM 0 TO 10 SET n = n + 1
	WHERE id = '[1,2)' RETURNING valid_at, n;
}
step s1trig	{ CREATE TRIGGER h_noop BEFORE UPDATE ON h FOR EACH ROW EXECUTE FUNCTION h_noop(); }
step s1t	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1hq	{ SELECT * FROM h ORDER BY id, valid_at; }

session s2
step s2b	{ BEGIN; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 30 TO 60 SET n = n + 10 WHERE id = '[1,2)'; }
step s2h	{
  DELETE FROM h WHERE valid_at = '[2,5)';
  UPDATE h FOR PORTION OF valid_at FROM 5 TO 6 SET n = n + 20 WHERE id = '[1,2)';
  UPDATE h SET valid_at = '[3,6)' WHERE valid_at = '[5,6)';
}
step s2c	{ COMMIT; }

# Serial order: each piece gets the x of the first partner it joins.
permutation s2b s2split s2c s1asc s1t
permutation s2b s2split s2c s1desc s1t
# Concurrent, both join orders: the same results.
permutation s2b s2split s1asc s2c s1t
permutation s2b s2split s1desc s2c s1t

# Without a join, serial order: [3,6) = 21 and [6,10) = 1.
permutation s2b s2h s2c s1h s1hq
# Concurrent: the same, with and without a BEFORE ROW trigger.
permutation s2b s2h s1h s2c s1hq
permutation s1trig s2b s2h s1h s2c s1hq
