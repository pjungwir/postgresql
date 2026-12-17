# UPDATE/DELETE FOR PORTION OF: the races Db2 gets wrong
#
# Db2 11.5.9 lost part of a FOR PORTION OF change, with no error, in each
# permutation below.  In every one s1's FOR PORTION OF statement waits on
# s2's uncommitted FOR PORTION OF split, and s2's leftovers are the rows s1
# would have to change.  Db2 skips those uncommitted inserts, so s1 changes
# only what is left in the original row, or nothing.
#
# Db2 ran at Cursor Stability (READ COMMITTED here) with currently committed
# on, and at Read Stability (REPEATABLE READ here).  Postgres should raise a
# serialization failure in each, rather than commit a table that matches no
# serial order.

setup
{
  CREATE TABLE products (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO products VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00);

  CREATE FUNCTION fpo_noop_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF TG_OP = 'DELETE' THEN
	  RETURN OLD;
	END IF;
	RETURN NEW;
  END;
  $$;
}

teardown
{
  DROP TABLE products;
  DROP FUNCTION fpo_noop_trig();
}

session s1
setup		{ SET datestyle TO ISO, YMD; }
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1rr	{ BEGIN ISOLATION LEVEL REPEATABLE READ; }
step s1trig {
  CREATE TRIGGER products_noop BEFORE UPDATE OR DELETE ON products
  FOR EACH ROW EXECUTE FUNCTION fpo_noop_trig();
}
# Db2 placed s2's leftovers in slots freed below the original row, so that
# its UPDATE fetched them before the row it waits on.  Postgres does not
# reuse the space without a vacuum, so this only mirrors the Db2 setup.
step s1holes {
  DELETE FROM products;
  INSERT INTO products VALUES ('[9,10)', '[2020-01-01,2021-01-01)', 0);
  INSERT INTO products VALUES ('[9,10)', '[2021-01-01,2022-01-01)', 0);
  INSERT INTO products VALUES ('[1,2)', '[2020-01-01,2030-01-01)', 5.00);
  DELETE FROM products WHERE id = '[9,10)';
}
step s1upd2025	{
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1del2025 {
  DELETE FROM products
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  WHERE id = '[1,2)';
}
step s1ctid	{ SELECT ctid, * FROM products ORDER BY ctid; }
step s1q	{ SELECT * FROM products ORDER BY id, valid_at; }
step s1c	{ COMMIT; }

session s2
setup		{ SET datestyle TO ISO, YMD; }
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2rr	{ BEGIN ISOLATION LEVEL REPEATABLE READ; }
step s2upd202503 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-03-01' TO '2025-04-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd20252026 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-06-01' TO '2026-06-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd2027 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2del202503 {
  DELETE FROM products
  FOR PORTION OF valid_at FROM '2025-03-01' TO '2025-04-01'
  WHERE id = '[1,2)';
}
step s2c	{ COMMIT; }

# DELETE FOR PORTION OF waits on UPDATE FOR PORTION OF, READ COMMITTED.
# These are permutations 33, 35 and 37 of for-portion-of.spec.

# Db2: 0 rows deleted; all of 2025 survives.
permutation s1rc s2rc s2upd2027 s1del2025 s2c s1c s1q
# Db2: [2025-01-01,2025-03-01) survives.
permutation s1rc s2rc s2upd202503 s1del2025 s2c s1c s1q
# Db2: [2025-01-01,2025-06-01) survives.
permutation s1rc s2rc s2upd20252026 s1del2025 s2c s1c s1q

# The same with a BEFORE row trigger, permutation 132 of for-portion-of.spec.

# Db2: 0 rows deleted; all of 2025 survives.
permutation s1trig s1rc s2rc s2upd2027 s1del2025 s2c s1c s1q

# The same under REPEATABLE READ (Db2 RS), permutations 93, 94 and 95 of
# for-portion-of.spec.

# Db2: 0 rows deleted; all of 2025 survives.
permutation s1rr s2rr s2upd2027 s1del2025 s2c s1c s1q
# Db2: [2025-01-01,2025-03-01) survives.
permutation s1rr s2rr s2upd202503 s1del2025 s2c s1c s1q
# Db2: [2025-01-01,2025-06-01) survives.
permutation s1rr s2rr s2upd20252026 s1del2025 s2c s1c s1q

# UPDATE FOR PORTION OF waits on a split, READ COMMITTED, with the original
# row stored after free slots.  s1ctid stands in for Db2's RID().

# Db2: 0 rows updated; 2025 keeps price 5.
permutation s1holes s1rc s2rc s2upd2027 s1ctid s1upd2025 s2c s1c s1ctid s1q
# Db2: only [2025-03-01,2025-04-01) gets price 8.
permutation s1holes s1rc s2rc s2upd202503 s1ctid s1upd2025 s2c s1c s1ctid s1q
# Db2: [2025-01-01,2025-06-01) keeps price 5.
permutation s1holes s1rc s2rc s2upd20252026 s1ctid s1upd2025 s2c s1c s1ctid s1q
# Db2: 0 rows updated; 2025 outside March keeps price 5.
permutation s1holes s1rc s2rc s2del202503 s1ctid s1upd2025 s2c s1c s1ctid s1q
