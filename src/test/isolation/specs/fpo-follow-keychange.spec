# FOR PORTION OF following: leftovers moved to a new key
#
# s2 splits entity 1's row [1,10) with FOR PORTION OF, then changes the
# entity's id from [1,2) to [2,3) in the same transaction, either directly
# or through an ON UPDATE CASCADE foreign key.  s1, waiting on the row to
# update or delete all of [1,10), follows the row it found to its new key,
# but the search for leftovers looked under the old key, found nothing, and
# skipped them.  The middle of the history changed and the leftovers did
# not, where serial order changes all three rows.
#
# Status: FIXED by a6de849b515 ("Follow only the history concurrent transactions wrote").
# The search now reads every version of the entity's rows in the lost history
# and follows the ones s2 inserted to their latest versions, wherever their
# key went, so s1 changes all three rows as in serial order.

setup
{
  CREATE TABLE t (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO t VALUES ('[1,2)', '[1,10)', 0);

  CREATE TABLE p (id int4range PRIMARY KEY);
  INSERT INTO p VALUES ('[1,2)');
  CREATE TABLE c (
	id int4range NOT NULL REFERENCES p ON UPDATE CASCADE,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO c VALUES ('[1,2)', '[1,10)', 0);
}

teardown
{
  DROP TABLE t, c, p;
}

session s1
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1upd	{ UPDATE t FOR PORTION OF valid_at FROM 1 TO 10 SET n = n + 1; }
step s1del	{ DELETE FROM t FOR PORTION OF valid_at FROM 1 TO 10; }
step s1updc	{ UPDATE c FOR PORTION OF valid_at FROM 1 TO 10 SET n = n + 1; }
step s1c	{ COMMIT; }
step s1q	{ SELECT * FROM t ORDER BY id, valid_at; }
step s1qc	{ SELECT * FROM c ORDER BY id, valid_at; }

session s2
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2split	{ UPDATE t FOR PORTION OF valid_at FROM 3 TO 5 SET n = n + 10; }
step s2rename	{ UPDATE t SET id = '[2,3)' WHERE id = '[1,2)'; }
step s2splitc	{ UPDATE c FOR PORTION OF valid_at FROM 3 TO 5 SET n = n + 10; }
step s2cascade	{ UPDATE p SET id = '[2,3)' WHERE id = '[1,2)'; }
step s2c	{ COMMIT; }

# Serial order: s1 updates all three rows under the new key.
permutation s2rc s2split s2rename s2c s1rc s1upd s1c s1q

# s2 changes the key directly.  s1 follows both leftovers to it.
permutation s1rc s2rc s2split s2rename s1upd s2c s1c s1q

# The same, deleting: s1 deletes all three rows, as in serial order.
permutation s1rc s2rc s2split s2rename s1del s2c s1c s1q

# Serial order with the cascading foreign key.
permutation s2rc s2splitc s2cascade s2c s1rc s1updc s1c s1qc

# The foreign key's cascade changes the key.  s1 follows both leftovers.
permutation s1rc s2rc s2splitc s2cascade s1updc s2c s1c s1qc
