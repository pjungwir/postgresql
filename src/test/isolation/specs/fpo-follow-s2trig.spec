# FOR PORTION OF loses a leftover when a trigger rekeys and widens the row
#
# Entity [1,2) has one row covering [0,10).  s2 updates [0,5) of it with FOR
# PORTION OF and sets n = 99.  A BEFORE UPDATE trigger sees n = 99 and moves
# the new row to entity [2,3), widening it back to [0,10).  FOR PORTION OF
# still inserts the leftover [1,2) [5,10) with n = 0.
#
# Meanwhile s1 updates entity [1,2) over [0,10).  It waits for s2, then finds
# that its row now belongs to [2,3), which its WHERE clause rejects.  The new
# version still covers [0,10), so s1 sees no lost history and searches for no
# leftovers.  It never reaches [1,2) [5,10), which keeps n = 0.  Run after
# s2, s1 finds that leftover and sets n = 1.
#
# Status: NOT FIXED.
# The leftover [1,2) [5,10) keeps n = 0; serial order gives n = 1.  The
# per-step walk prototype, proto-hop.diff, treats history a key change takes
# from the row as renamed, follows the rows the updater inserted under the old
# key, and gives n = 1.

setup
{
  CREATE TABLE fpo_rk (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_rk VALUES ('[1,2)', '[0,10)', 0);

  CREATE FUNCTION fpo_rk_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF NEW.n = 99 THEN
	  NEW.id := '[2,3)';
	  NEW.valid_at := '[0,10)';
	END IF;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_rk_trig BEFORE UPDATE ON fpo_rk
	FOR EACH ROW EXECUTE FUNCTION fpo_rk_trig();
}

teardown
{
  DROP TABLE fpo_rk;
  DROP FUNCTION fpo_rk_trig();
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{
  UPDATE fpo_rk FOR PORTION OF valid_at FROM 0 TO 10
	SET n = n + 1 WHERE id = '[1,2)';
}
step s1c	{ COMMIT; }
step s1check	{ SELECT * FROM fpo_rk ORDER BY id, valid_at; }
step s1check_bug	{
  -- NOT FIXED: serial order gives:
  -- id   |valid_at| n
  -- -----+--------+--
  -- [1,2)|[5,10)  | 1
  -- [2,3)|[0,10)  |99
  SELECT * FROM fpo_rk ORDER BY id, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2upd	{ UPDATE fpo_rk FOR PORTION OF valid_at FROM 0 TO 5 SET n = 99; }
step s2c	{ COMMIT; }

# Serial order: s1 finds the leftover and updates it.
permutation s2rc s2upd s2c s1rc s1upd s1c s1check

# NOT FIXED: s1 waits for s2 and misses the leftover.
permutation s1rc s2rc s2upd s1upd s2c s1c s1check_bug
