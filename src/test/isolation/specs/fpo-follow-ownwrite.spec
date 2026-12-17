# FOR PORTION OF following: history our own trigger already changed
#
# s1 updates [10,90) of entities 1 and 2.  A BEFORE UPDATE trigger on
# entity 2 sets n = 1000 on entity 1's row for [60,100).  s1 reaches
# entity 2 first, and waits there on s3's lock.  Meanwhile s2 splits
# entity 1's row [0,100) at [40,60) and commits, so the trigger, firing
# once s3 lets go, changes s2's leftover [60,100).  s1 then reaches the row
# s2 narrowed and follows the leftovers.  The search took every row s1's
# transaction had written for its own, without looking at command IDs, so
# it skipped the leftover the trigger had changed and s1 committed.  Serial
# order raises "tuple to be updated was already modified by an operation
# triggered by the current command", as any UPDATE does on reaching a row
# its own trigger changed.
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# s1 now locks each followed leftover in its latest version, finds the one
# its trigger wrote, and raises the same error as in serial order.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[2,3)', '[0,100)', 0), ('[1,2)', '[0,100)', 0);
  CREATE FUNCTION t_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF OLD.id = '[2,3)' THEN
	  UPDATE t SET n = 1000 WHERE id = '[1,2)' AND valid_at = '[60,100)';
	END IF;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER t_trig BEFORE UPDATE ON t
	FOR EACH ROW EXECUTE FUNCTION t_trig();
}

teardown
{
  DROP TABLE t;
  DROP FUNCTION t_trig();
}

# A sequential scan reaches entity 2 first, as it was inserted first.
session s1
setup		{ SET enable_indexscan = off; SET enable_bitmapscan = off; }
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE t FOR PORTION OF valid_at FROM 10 TO 90 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2upd	{ UPDATE t FOR PORTION OF valid_at FROM 40 TO 60 SET n = n + 10 WHERE id = '[1,2)'; }
step s2c	{ COMMIT; }

session s3
step s3rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s3lock	{ SELECT id, valid_at FROM t WHERE id = '[2,3)' FOR UPDATE; }
step s3c	{ COMMIT; }

# Serial order: s1's trigger changes [60,100), then s1 reaches that row and
# raises.
permutation s2rc s2upd s2c s1rc s1upd s1c s1q

# s1 follows s2's leftover to the version its trigger wrote, and raises.
permutation s3rc s3lock s1rc s1upd s2rc s2upd s2c s3c s1c s1q
