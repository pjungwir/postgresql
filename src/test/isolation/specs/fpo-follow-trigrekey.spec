# FOR PORTION OF does not follow a leftover a trigger moved
#
# Entity [1,2) has one row covering [0,10).  s2 updates [0,5) of it with FOR
# PORTION OF, which inserts the leftover [5,10).  A BEFORE INSERT trigger
# changes that leftover as it goes in: in one permutation it gives it key
# [2,3), in another it moves its period to [105,110).
#
# Meanwhile s1 updates every entity over [0,200).  It waits for s2, follows
# its row to the new version covering [0,5), and searches entity [1,2) for
# rows s2 inserted in the lost history [5,10).  The rekeyed leftover lies
# outside that entity and the shifted one outside that history, so s1 finds
# neither, and each keeps n = 0.  Run after s2, s1 sees the moved row like
# any other and sets n = 1.
#
# A trigger that only narrows or widens the leftover leaves it overlapping
# the lost history, and s1 follows it; the last two permutations show that.
#
# Status: NOT FIXED.
# The moved leftover keeps n = 0 where serial order gives n = 1.  This is to
# be documented rather than fixed: a trigger that changes a leftover's key
# or moves its period makes a different row, which is not followed, as a
# delete and re-insert by a concurrent transaction is not.  Raising an error
# instead would break ordinary triggers that coalesce adjacent periods.

setup
{
  CREATE TABLE fpo_tr (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_tr VALUES ('[1,2)', '[0,10)', 0);

  -- Changes each inserted row as fpo.tr says.
  CREATE FUNCTION fpo_tr_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	CASE current_setting('fpo.tr', true)
	  WHEN 'key' THEN
		NEW.id := '[2,3)';
	  WHEN 'shift' THEN
		NEW.valid_at := int4range(lower(NEW.valid_at) + 100,
								  upper(NEW.valid_at) + 100);
	  WHEN 'narrow' THEN
		NEW.valid_at := int4range(lower(NEW.valid_at),
								  upper(NEW.valid_at) - 3);
	  WHEN 'widen' THEN
		NEW.valid_at := int4range(lower(NEW.valid_at),
								  upper(NEW.valid_at) + 3);
	  ELSE
		NULL;
	END CASE;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_tr_trig BEFORE INSERT ON fpo_tr
	FOR EACH ROW EXECUTE FUNCTION fpo_tr_trig();
}

teardown
{
  DROP TABLE fpo_tr;
  DROP FUNCTION fpo_tr_trig();
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE fpo_tr FOR PORTION OF valid_at FROM 0 TO 200 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1check	{ SELECT * FROM fpo_tr ORDER BY id, valid_at; }
step s1check_keybug	{
  -- NOT FIXED (to be documented): serial order gives:
  -- id   |valid_at| n
  -- -----+--------+--
  -- [1,2)|[0,5)   |11
  -- [2,3)|[5,10)  | 1
  SELECT * FROM fpo_tr ORDER BY id, valid_at;
}
step s1check_shiftbug	{
  -- NOT FIXED (to be documented): serial order gives:
  -- id   |valid_at | n
  -- -----+---------+--
  -- [1,2)|[0,5)    |11
  -- [1,2)|[105,110)| 1
  SELECT * FROM fpo_tr ORDER BY id, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2key	{ SET LOCAL fpo.tr = key; }
step s2shift	{ SET LOCAL fpo.tr = shift; }
step s2narrow	{ SET LOCAL fpo.tr = narrow; }
step s2widen	{ SET LOCAL fpo.tr = widen; }
step s2upd	{ UPDATE fpo_tr FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10; }
step s2c	{ COMMIT; }

# Serial order: s1 updates the rekeyed leftover.
permutation s2rc s2key s2upd s2c s1rc s1upd s1c s1check

# NOT FIXED: s1 waits for s2 and misses the rekeyed leftover.
permutation s1rc s2rc s2key s2upd s1upd s2c s1c s1check_keybug

# Serial order: s1 updates the moved leftover.
permutation s2rc s2shift s2upd s2c s1rc s1upd s1c s1check

# NOT FIXED: s1 waits for s2 and misses the moved leftover.
permutation s1rc s2rc s2shift s2upd s1upd s2c s1c s1check_shiftbug

# A narrowed or widened leftover still overlaps the lost history, and s1
# follows it, as serial order would update it.
permutation s1rc s2rc s2narrow s2upd s1upd s2c s1c s1check
permutation s1rc s2rc s2widen s2upd s1upd s2c s1c s1check
