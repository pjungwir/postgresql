# FOR PORTION OF following: leftovers whose key is computed on insert
#
# Each table's primary key includes a column, half, computed from the start
# of the row's range: [0,1) below 50 and [1,2) from 50 up.  In g it is a
# generated column; in tr a BEFORE INSERT trigger sets it.  The row [10,100)
# has half [0,1).  s2 updates [10,60) of it, so its leftover [60,100) is
# inserted with half [1,2), a different key from the row it came from.  s1,
# waiting on the row to update [70,80), searched for leftovers under the old
# key, found nothing, and skipped [60,100), where serial order updates it.
#
# Status: half fixed.
# The generated column is FIXED by a6de849b515 ("Follow only the history
# concurrent transactions wrote").  A table whose temporal key has a generated
# column no longer qualifies for following, so s1 raises a serialization
# failure instead.
# The trigger is NOT FIXED.  Nothing in the table's definition says a
# trigger may change a leftover's key, so the table still qualifies for
# following.  s1 finds no row s2 inserted under the old key, misses the
# leftover, and leaves [70,80) at n = 0 where serial order gives 1.  The
# documentation in mvcc.sgml states this as a limit: a BEFORE INSERT trigger
# that gives a leftover a different key puts its history out of reach.

setup
{
  CREATE TABLE g (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	half int4range GENERATED ALWAYS AS
	  (int4range(lower(valid_at) / 50, lower(valid_at) / 50 + 1)) STORED,
	PRIMARY KEY (id, half, valid_at WITHOUT OVERLAPS));
  INSERT INTO g (id, valid_at, n) VALUES ('[1,2)', '[10,100)', 0);

  CREATE TABLE tr (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	half int4range NOT NULL,
	PRIMARY KEY (id, half, valid_at WITHOUT OVERLAPS));
  CREATE FUNCTION tr_half() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	NEW.half := int4range(lower(NEW.valid_at) / 50, lower(NEW.valid_at) / 50 + 1);
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER tr_half BEFORE INSERT ON tr
	FOR EACH ROW EXECUTE FUNCTION tr_half();
  INSERT INTO tr (id, valid_at, n, half) VALUES ('[1,2)', '[10,100)', 0, '[0,1)');
}

teardown
{
  DROP TABLE g, tr;
  DROP FUNCTION tr_half();
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1updg	{ UPDATE g FOR PORTION OF valid_at FROM 70 TO 80 SET n = n + 1; }
step s1updtr	{ UPDATE tr FOR PORTION OF valid_at FROM 70 TO 80 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1qg	{ SELECT * FROM g ORDER BY id, valid_at; }
step s1qtr	{ SELECT * FROM tr ORDER BY id, valid_at; }
step s1qtr_bug {
  -- NOT FIXED: serial order gives:
  -- id   |valid_at| n|half
  -- -----+--------+--+-----
  -- [1,2)|[10,60) |10|[0,1)
  -- [1,2)|[60,70) | 0|[1,2)
  -- [1,2)|[70,80) | 1|[1,2)
  -- [1,2)|[80,100)| 0|[1,2)
  SELECT * FROM tr ORDER BY id, valid_at;
}

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2updg	{ UPDATE g FOR PORTION OF valid_at FROM 10 TO 60 SET n = n + 10; }
step s2updtr	{ UPDATE tr FOR PORTION OF valid_at FROM 10 TO 60 SET n = n + 10; }
step s2c	{ COMMIT; }

# Serial order: s1 updates the middle of s2's leftover.
permutation s2rc s2updg s2c s1rc s1updg s1c s1qg

# FIXED: s1 can't trust the key to find the leftover, so it raises.
permutation s1rc s2rc s2updg s1updg s2c s1c s1qg

# Serial order with the trigger.
permutation s2rc s2updtr s2c s1rc s1updtr s1c s1qtr

# NOT FIXED: s1 misses the leftover and changes nothing.
permutation s1rc s2rc s2updtr s1updtr s2c s1c s1qtr_bug
