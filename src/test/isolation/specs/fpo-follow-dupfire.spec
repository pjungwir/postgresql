# FOR PORTION OF fires a BEFORE ROW trigger twice on one row
#
# Entity [1,2) has two rows, [0,5) with n = 0 and [5,10) with n = 1.  s2
# deletes [0,5) with FOR PORTION OF, then widens the other row to [0,10) and
# sets n = 100.  The table's BEFORE UPDATE and BEFORE DELETE triggers treat a
# row with n >= 100 as frozen: the update trigger skips it, returning NULL,
# and the delete trigger marks it gone with its own UPDATE and returns NULL.
#
# Meanwhile s1 updates or deletes all of [0,10).  Its snapshot holds both of
# the old rows, and each leads to s2's merged row: [0,5) because s2 deleted it
# and the merged row now covers that history, [5,10) because the merged row is
# its own new version.  s1 visits the merged row once from each.  Had the
# first firing let the change through, the second visit would find the row
# already changed by this command and skip it.  But the first firing returned
# NULL, so s1 fires the trigger again: twice on one row, where run after s2 it
# fires once.  The update trigger logs two firings instead of one.  The delete
# trigger's second firing finds the row its first firing marked gone, and the
# statement fails with "tuple to be updated was already modified by an
# operation triggered by the current command" (27000).  Run after s2, the same
# delete succeeds.
#
# Core shows the same failure with a join and no FOR PORTION OF: when a
# DELETE ... USING joins a concurrently updated row to two partners, it
# rechecks the new version once for each partner, and a soft-delete trigger
# fails with 27000 on the second, where serial order succeeds.  The
# single-table case here comes from following history.
#
# Status: NOT FIXED.
# The update permutation logs two firings, where serial order logs one; the
# delete permutation fails with 27000, where serial order marks the row gone.
# The visited-set prototype, proto-dupfire.diff, skips a second visit to a row
# version already accepted for the same join partners, and gives the serial
# result.  So does the per-step walk prototype, proto-hop.diff, which visits
# each row version once per statement.

setup
{
  CREATE TABLE fpo_df (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	gone bool NOT NULL DEFAULT false,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_df VALUES ('[1,2)', '[0,5)', 0), ('[1,2)', '[5,10)', 1);

  -- Firings in sessions that set fpo.log, i.e. s1.
  CREATE TABLE fpo_df_log (op text, valid_at int4range, n int);

  CREATE FUNCTION fpo_df_upd() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	-- The delete trigger's own UPDATE passes through untouched.
	IF pg_trigger_depth() > 1 THEN
	  RETURN NEW;
	END IF;
	IF current_setting('fpo.log', true) = 'on' THEN
	  INSERT INTO fpo_df_log VALUES (TG_OP, OLD.valid_at, OLD.n);
	END IF;
	IF OLD.n >= 100 THEN
	  RETURN NULL;
	END IF;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_df_upd BEFORE UPDATE ON fpo_df
	FOR EACH ROW EXECUTE FUNCTION fpo_df_upd();

  CREATE FUNCTION fpo_df_del() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF current_setting('fpo.log', true) = 'on' THEN
	  INSERT INTO fpo_df_log VALUES (TG_OP, OLD.valid_at, OLD.n);
	END IF;
	IF OLD.n >= 100 THEN
	  UPDATE fpo_df SET gone = true
		WHERE id = OLD.id AND valid_at = OLD.valid_at;
	  RETURN NULL;
	END IF;
	RETURN OLD;
  END;
  $$;
  CREATE TRIGGER fpo_df_del BEFORE DELETE ON fpo_df
	FOR EACH ROW EXECUTE FUNCTION fpo_df_del();
}

teardown
{
  DROP TABLE fpo_df, fpo_df_log;
  DROP FUNCTION fpo_df_upd(), fpo_df_del();
}

session s1
setup		{ SET fpo.log = on; }
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE fpo_df FOR PORTION OF valid_at FROM 0 TO 10 SET n = n + 1; }
step s1del	{ DELETE FROM fpo_df FOR PORTION OF valid_at FROM 0 TO 10; }
step s1c	{ COMMIT; }
step s1check	{
  SELECT * FROM fpo_df ORDER BY id, valid_at;
  SELECT * FROM fpo_df_log ORDER BY op, valid_at;
}
step s1check_updbug	{
  -- NOT FIXED: serial order gives:
  -- id   |valid_at|  n|gone
  -- -----+--------+---+----
  -- [1,2)|[0,10)  |100|f
  --
  -- op    |valid_at|  n
  -- ------+--------+---
  -- UPDATE|[0,10)  |100
  SELECT * FROM fpo_df ORDER BY id, valid_at;
  SELECT * FROM fpo_df_log ORDER BY op, valid_at;
}
step s1check_delbug	{
  -- NOT FIXED: serial order lets s1del succeed and gives:
  -- id   |valid_at|  n|gone
  -- -----+--------+---+----
  -- [1,2)|[0,10)  |100|t
  --
  -- op    |valid_at|  n
  -- ------+--------+---
  -- DELETE|[0,10)  |100
  SELECT * FROM fpo_df ORDER BY id, valid_at;
  SELECT * FROM fpo_df_log ORDER BY op, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2merge	{
  DELETE FROM fpo_df FOR PORTION OF valid_at FROM 0 TO 5;
  UPDATE fpo_df SET valid_at = '[0,10)', n = 100 WHERE valid_at = '[5,10)';
}
step s2c	{ COMMIT; }

# Serial order: s1's update trigger fires once, on the merged row.
permutation s2rc s2merge s2c s1rc s1upd s1c s1check

# NOT FIXED: s1 reaches the merged row from both old rows, and its update
# trigger fires twice.
permutation s1rc s2rc s2merge s1upd s2c s1c s1check_updbug

# Serial order: s1's delete trigger marks the merged row gone.
permutation s2rc s2merge s2c s1rc s1del s1c s1check

# NOT FIXED: the delete trigger's second firing raises 27000.
permutation s1rc s2rc s2merge s1del s2c s1c s1check_delbug
