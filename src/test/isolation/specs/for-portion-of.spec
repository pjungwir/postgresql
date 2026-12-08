# UPDATE/DELETE FOR PORTION OF test
#
# Test inserting temporal leftovers from a FOR PORTION OF update/delete.
#
# The interesting case is READ COMMITTED.  When a statement finds a row that a
# concurrent transaction has already changed, it waits, then re-checks the
# latest version with EvalPlanQual.  That is enough for an ordinary update,
# but a FOR PORTION OF update or delete narrows the row's application time and
# re-inserts the rest of its history as new rows.  Those leftovers are not
# chained off the row we found and are not visible to our snapshot, so the
# portion of history we were asked to change may no longer be reachable from
# it.
#
# We follow that history instead: through the table's temporal primary key we
# find the rows the concurrent transaction wrote in its place, and update or
# delete them too, as though they were concurrent successors of the row we
# found (see ExecForPortionOfFollow()).  History some other transaction
# inserted is left alone, like any concurrent insert.  A table without such a
# key can't do that, so there we raise a serialization failure, and the client
# can retry.  A concurrently deleted row is treated the same way: if a FOR
# PORTION OF delete left some of our target in new rows, we follow it there,
# and if not, the row is simply gone.
#
# Either way, we act only when part of the range the row used to have, and no
# longer has, overlaps the portion we target.  A concurrent update that leaves
# the application time alone, or one whose target contains ours, needs
# nothing more.  Both cases are tested below.
#
# Locking the rows first with SELECT FOR UPDATE is not a dependable way to
# avoid all this, even though many of the permutations here do it, and the
# permutations near the end of this file show two ways it fails.  Locking
# the targeted portion can come away with a lock on a row that a concurrent
# transaction has already narrowed out of that portion.  Locking the whole key
# instead does not help either: after a DELETE FOR PORTION OF there is no
# surviving row for the waiting lock to follow, so it takes no lock at all.
#
# We run the same tests under REPEATABLE READ, where a concurrent
# update/delete failure is reported before we get that far.  In general they
# do what you'd want with no explicit locking required.  If there is a prior
# read by s1, concurrent update/delete failures are more common.
#
# To save on test time, we only run a couple SERIALIZABLE tests (for the more
# problematic permutations).
#
# We test updates where s2 updates history that is:
#
# - non-overlapping with s1,
# - contained entirely in s1,
# - partly contained in s1,
# - containing s1 entirely.
#
# We don't need to test where s2 entirely contains s1 in both orderings
# because of symmetry: we test both when s1 precedes s2 and when s2 precedes
# s1, so that scenario is covered.
#
# We test various orderings of the update/delete/commit from s1 and s2.
# Note that `s1lock s2lock s1change` is boring because it's the same as
# `s1lock s1change s2lock`. In other words it doesn't matter if something
# interposes between the lock and its change (as long as everyone is following
# the same policy).

setup
{
  CREATE TABLE products (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO products VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00);

  CREATE TABLE fpo_lockall_delete_gap (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	price integer NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_lockall_delete_gap VALUES ('[1,2)', '[0,10)', 0);

  CREATE TABLE products_nopk (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL);
  INSERT INTO products_nopk VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00);

  CREATE TABLE fpo_rates (id int4range PRIMARY KEY, factor decimal NOT NULL);
  INSERT INTO fpo_rates VALUES ('[1,2)', 2);

  -- The partition holding id [1,2) has its columns in another order.
  CREATE TABLE fpo_parts (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS)) PARTITION BY LIST (id);
  CREATE TABLE fpo_parts_1 (
	price decimal NOT NULL,
	dropme int,
	valid_at daterange NOT NULL,
	id int4range NOT NULL);
  ALTER TABLE fpo_parts_1 DROP COLUMN dropme;
  ALTER TABLE fpo_parts ATTACH PARTITION fpo_parts_1 FOR VALUES IN ('[1,2)');
  CREATE TABLE fpo_parts_2 PARTITION OF fpo_parts FOR VALUES IN ('[2,3)');
  INSERT INTO fpo_parts VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00),
	('[2,3)', '[2020-01-01,2030-01-01)', 5.00);

  CREATE TABLE fpo_inh (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  CREATE TABLE fpo_inh_child (
	note text,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS)) INHERITS (fpo_inh);
  INSERT INTO fpo_inh_child VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00, 'child');

  CREATE TABLE fpo_multi (
	id int4range NOT NULL,
	valid_at datemultirange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_multi VALUES
	('[1,2)', datemultirange(daterange('2020-01-01', '2025-06-01')), 5.00);

  CREATE TABLE fpo_deferrable (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS) DEFERRABLE);
  INSERT INTO fpo_deferrable VALUES
	('[1,2)', '[2020-01-01,2030-01-01)', 5.00);

  -- Tables for following history whose key, partition or version changed.
  CREATE TABLE fpo_k (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	tag text NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_k VALUES ('[1,2)', '[1,10)', 0, 'a');

  CREATE TABLE fpo_gen (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	half int4range GENERATED ALWAYS AS
	  (int4range(lower(valid_at) / 50, lower(valid_at) / 50 + 1)) STORED,
	PRIMARY KEY (id, half, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_gen (id, valid_at, n) VALUES ('[1,2)', '[10,100)', 0);

  -- Partitioned on the range column, so only the partitions have keys.
  CREATE TABLE fpo_rp (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL) PARTITION BY RANGE (valid_at);
  CREATE TABLE fpo_rp_lo PARTITION OF fpo_rp
	(PRIMARY KEY (id, valid_at WITHOUT OVERLAPS))
	FOR VALUES FROM (MINVALUE) TO ('[5,6)');
  CREATE TABLE fpo_rp_hi PARTITION OF fpo_rp
	(PRIMARY KEY (id, valid_at WITHOUT OVERLAPS))
	FOR VALUES FROM ('[5,6)') TO (MAXVALUE);
  INSERT INTO fpo_rp VALUES ('[1,2)', '[1,10)', 0);

  -- Updating entity 2 changes entity 1's history from a trigger.
  CREATE TABLE fpo_own (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_own VALUES ('[2,3)', '[0,100)', 0), ('[1,2)', '[0,100)', 0);
  CREATE FUNCTION fpo_own_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF OLD.id = '[2,3)' THEN
	  UPDATE fpo_own SET n = 1000 WHERE id = '[1,2)' AND valid_at = '[60,100)';
	END IF;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_own_trig BEFORE UPDATE ON fpo_own
	FOR EACH ROW EXECUTE FUNCTION fpo_own_trig();

  -- Every row inserted gets key [2,3), leftovers included.
  CREATE TABLE fpo_tk (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_tk VALUES ('[1,2)', '[0,10)', 0);
  CREATE FUNCTION fpo_tk_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	NEW.id := '[2,3)';
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_tk_trig BEFORE INSERT ON fpo_tk
	FOR EACH ROW EXECUTE FUNCTION fpo_tk_trig();

  CREATE TABLE fpo_j (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_j VALUES ('[1,2)', '[0,100)', 0);
  CREATE TABLE fpo_adj (r int4range NOT NULL, x int NOT NULL);
  INSERT INTO fpo_adj VALUES ('[0,40)', 1), ('[60,100)', 1000);

  CREATE TABLE fpo_stale (
	id int4range NOT NULL,
	valid_at int4range NOT NULL,
	n int NOT NULL,
	m int NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_stale VALUES ('[1,2)', '[0,10)', 0, 0);

  -- Lets a session pause in the middle of a statement: if fpo.wait is on, the
  -- trigger waits for advisory lock 42, which session s4 holds.
  CREATE FUNCTION fpo_wait_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF current_setting('fpo.wait', true) = 'on' THEN
	  PERFORM pg_advisory_xact_lock(42);
	END IF;
	IF TG_OP = 'DELETE' THEN
	  RETURN OLD;
	END IF;
	RETURN NEW;
  END;
  $$;

  CREATE FUNCTION fpo_noop_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF TG_OP = 'DELETE' THEN
	  RETURN OLD;
	END IF;
	RETURN NEW;
  END;
  $$;

  CREATE TRIGGER fpo_stale_wait BEFORE UPDATE ON fpo_stale
	FOR EACH ROW EXECUTE FUNCTION fpo_wait_trig();
}

teardown
{
  DROP TABLE products, fpo_lockall_delete_gap, products_nopk, fpo_rates,
	fpo_parts, fpo_inh, fpo_inh_child, fpo_multi, fpo_deferrable,
	fpo_k, fpo_gen, fpo_rp, fpo_own, fpo_tk, fpo_j, fpo_adj, fpo_stale;
  DROP FUNCTION fpo_noop_trig(), fpo_wait_trig(), fpo_own_trig(),
	fpo_tk_trig();
}

session s1
setup		{ SET datestyle TO ISO, YMD; }
step s1rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1rr	{ BEGIN ISOLATION LEVEL REPEATABLE READ; }
step s1ser	{ BEGIN ISOLATION LEVEL SERIALIZABLE; }
step s1lock2025 {
  SELECT * FROM products
  WHERE id = '[1,2)' AND valid_at && '[2025-01-01,2026-01-01)'
  ORDER BY valid_at FOR UPDATE;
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
step s1upd2025ret {
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)'
  RETURNING valid_at, price;
}
step s1upd2025count {
  DO $$
  DECLARE n int;
  BEGIN
	UPDATE products
	FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
	SET price = 8.00
	WHERE id = '[1,2)';
	GET DIAGNOSTICS n = ROW_COUNT;
	RAISE NOTICE 'updated % rows', n;
  END
  $$;
}
step s1upd2025nopk {
  UPDATE products_nopk
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1updjoin {
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = products.price * r.factor
  FROM fpo_rates r
  WHERE products.id = r.id AND products.id = '[1,2)';
}
step s1updparts {
  UPDATE fpo_parts
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1updinh {
  UPDATE fpo_inh
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1updmulti {
  UPDATE fpo_multi
  FOR PORTION OF valid_at (datemultirange(daterange('2025-01-01', '2026-01-01')))
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1upddefer {
  UPDATE fpo_deferrable
  FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01'
  SET price = 8.00
  WHERE id = '[1,2)';
}
step s1q	{ SELECT * FROM products ORDER BY id, valid_at; }
step s1qparts	{ SELECT tableoid::regclass, * FROM fpo_parts ORDER BY id, valid_at; }
step s1qinh	{ SELECT tableoid::regclass, * FROM fpo_inh ORDER BY id, valid_at; }
step s1qmulti	{ SELECT * FROM fpo_multi ORDER BY id, valid_at; }
step s1qdefer	{ SELECT * FROM fpo_deferrable ORDER BY id, valid_at; }
step s1qnopk	{ SELECT * FROM products_nopk ORDER BY id, valid_at; }
step s1c	{ COMMIT; }
step s1debug	{ SET LOCAL client_min_messages = debug1; }
step s1lockgap {
  SELECT * FROM fpo_lockall_delete_gap WHERE id = '[1,2)' FOR UPDATE;
}
step s1delgap {
  DELETE FROM fpo_lockall_delete_gap
  FOR PORTION OF valid_at FROM 0 TO 1
  WHERE id = '[1,2)'
  RETURNING *;
}
step s1qgap	{ SELECT * FROM fpo_lockall_delete_gap ORDER BY id, valid_at; }
step s1trig {
  CREATE TRIGGER products_noop BEFORE UPDATE OR DELETE ON products
  FOR EACH ROW EXECUTE FUNCTION fpo_noop_trig();
}
step s1trigoff	{ ALTER TABLE products DISABLE TRIGGER products_noop; }
step s1trigwait {
  CREATE TRIGGER products_wait BEFORE UPDATE OR DELETE ON products
  FOR EACH ROW EXECUTE FUNCTION fpo_wait_trig();
}
step s1wait	{ SET LOCAL fpo.wait = on; }

step s1updk {
  UPDATE fpo_k FOR PORTION OF valid_at FROM 1 TO 10
  SET n = n + 1 WHERE tag = 'a';
}
step s1delk {
  DELETE FROM fpo_k FOR PORTION OF valid_at FROM 1 TO 10 WHERE tag = 'a';
}
step s1qk	{ SELECT * FROM fpo_k ORDER BY id, valid_at; }
step s1updgen {
  UPDATE fpo_gen FOR PORTION OF valid_at FROM 70 TO 80 SET n = n + 1;
}
step s1qgen	{ SELECT * FROM fpo_gen ORDER BY id, valid_at; }
step s1updrp {
  UPDATE fpo_rp FOR PORTION OF valid_at FROM 0 TO 10 SET n = n + 1;
}
step s1qrp	{ SELECT tableoid::regclass, * FROM fpo_rp ORDER BY id, valid_at; }
step s1updown {
  UPDATE fpo_own FOR PORTION OF valid_at FROM 10 TO 90 SET n = n + 1;
}
step s1qown	{ SELECT * FROM fpo_own ORDER BY id, valid_at; }
step s1updtk {
  UPDATE fpo_tk FOR PORTION OF valid_at FROM 0 TO 10 SET n = n + 1;
}
step s1qtk	{ SELECT * FROM fpo_tk ORDER BY id, valid_at; }
step s1updj {
  UPDATE fpo_j FOR PORTION OF valid_at FROM 0 TO 100
  SET n = n + a.x FROM fpo_adj a WHERE fpo_j.valid_at && a.r
  RETURNING fpo_j.valid_at, fpo_j.n;
}
step s1qj	{ SELECT * FROM fpo_j ORDER BY id, valid_at; }
step s1updstale {
  UPDATE fpo_stale FOR PORTION OF valid_at FROM 2 TO 8
  SET n = n + 1 WHERE m = 0;
}
step s1qstale	{ SELECT * FROM fpo_stale ORDER BY id, valid_at; }

session s2
setup		{ SET datestyle TO ISO, YMD; }
step s2rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2rr	{ BEGIN ISOLATION LEVEL REPEATABLE READ; }
step s2ser	{ BEGIN ISOLATION LEVEL SERIALIZABLE; }
step s2lock202503 {
  SELECT * FROM products
  WHERE id = '[1,2)' AND valid_at && '[2025-03-01,2025-04-01)'
  ORDER BY valid_at FOR UPDATE;
}
step s2lock20252026 {
  SELECT * FROM products
  WHERE id = '[1,2)' AND valid_at && '[2025-06-01,2026-06-01)'
  ORDER BY valid_at FOR UPDATE;
}
step s2lock2027 {
  SELECT * FROM products
  WHERE id = '[1,2)' AND valid_at && '[2027-01-01,2028-01-01)'
  ORDER BY valid_at FOR UPDATE;
}
step s2lock2021 {
  SELECT * FROM products
  WHERE id = '[1,2)' AND valid_at && '[2021-01-01,2022-01-01)'
  ORDER BY valid_at FOR UPDATE;
}
step s2upd2021 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2021-01-01' TO '2022-01-01'
  SET price = 20.00
  WHERE id = '[1,2)';
}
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
step s2del20252026 {
  DELETE FROM products
  FOR PORTION OF valid_at FROM '2025-06-01' TO '2026-06-01'
  WHERE id = '[1,2)';
}
step s2del2027 {
  DELETE FROM products
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  WHERE id = '[1,2)';
}
step s2upd20242027 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2024-01-01' TO '2027-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd2027nopk {
  UPDATE products_nopk
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd2027parts {
  UPDATE fpo_parts
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd2027inh {
  UPDATE fpo_inh
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2upd202503multi {
  UPDATE fpo_multi
  FOR PORTION OF valid_at (datemultirange(daterange('2025-03-01', '2025-04-01')))
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2replacemulti {
  DELETE FROM fpo_multi WHERE id = '[1,2)';
  INSERT INTO fpo_multi VALUES
	('[1,2)', datemultirange(daterange('2021-01-01', '2022-01-01'),
							daterange('2025-09-01', '2026-01-01')), 7.00);
}
step s2upd2027defer {
  UPDATE fpo_deferrable
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2del2027nopk {
  DELETE FROM products_nopk
  FOR PORTION OF valid_at FROM '2027-01-01' TO '2028-01-01'
  WHERE id = '[1,2)';
}
step s2delall {
  DELETE FROM products
  WHERE id = '[1,2)';
}
step s2del20242027 {
  DELETE FROM products
  FOR PORTION OF valid_at FROM '2024-01-01' TO '2027-01-01'
  WHERE id = '[1,2)';
}
step s2updprice {
  UPDATE products
  SET price = 10.00
  WHERE id = '[1,2)';
}
step s2updshrink {
  UPDATE products
  SET valid_at = '[2020-01-01,2025-06-01)'
  WHERE id = '[1,2)';
}
step s2c	{ COMMIT; }
step s2rc2	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2c2	{ COMMIT; }
step s2lockgap {
  SELECT * FROM fpo_lockall_delete_gap WHERE id = '[1,2)' FOR UPDATE;
}
step s2updgap {
  UPDATE fpo_lockall_delete_gap
  FOR PORTION OF valid_at FROM 4 TO 5
  SET price = 2
  WHERE id = '[1,2)'
  RETURNING *;
}

step s2splitk {
  UPDATE fpo_k FOR PORTION OF valid_at FROM 3 TO 5 SET n = n + 10;
}
step s2renamek	{ UPDATE fpo_k SET id = '[2,3)' WHERE id = '[1,2)'; }
step s2updgen {
  UPDATE fpo_gen FOR PORTION OF valid_at FROM 10 TO 60 SET n = n + 10;
}
step s2updrp {
  UPDATE fpo_rp FOR PORTION OF valid_at FROM 1 TO 6 SET n = n + 10;
}
step s2updown {
  UPDATE fpo_own FOR PORTION OF valid_at FROM 40 TO 60 SET n = n + 10
  WHERE id = '[1,2)';
}
step s2updtk {
  UPDATE fpo_tk FOR PORTION OF valid_at FROM 0 TO 5 SET n = n + 10;
}
step s2updj {
  UPDATE fpo_j FOR PORTION OF valid_at FROM 30 TO 60 SET n = n + 10;
}
step s2updstale {
  UPDATE fpo_stale FOR PORTION OF valid_at FROM 0 TO 5 SET n = 7;
  UPDATE fpo_stale SET m = 9 WHERE valid_at = '[5,10)';
}

session s3
setup		{ SET datestyle TO ISO, YMD; }
step s3rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s3lockgap {
  SELECT * FROM fpo_lockall_delete_gap WHERE id = '[1,2)' FOR UPDATE;
}
step s3updgap {
  UPDATE fpo_lockall_delete_gap
  FOR PORTION OF valid_at FROM 2 TO 3
  SET price = 3
  WHERE id = '[1,2)'
  RETURNING *;
}
step s3c	{ COMMIT; }
step s3upd202502 {
  UPDATE products
  FOR PORTION OF valid_at FROM '2025-02-01' TO '2025-03-01'
  SET price = 30.00
  WHERE id = '[1,2)';
}
step s3delleft {
  DELETE FROM products
  WHERE id = '[1,2)' AND valid_at = '[2020-01-01,2025-03-01)';
}

step s3lockown	{ SELECT * FROM fpo_own WHERE id = '[2,3)' FOR UPDATE; }
step s3fixstale	{ UPDATE fpo_stale SET m = 0 WHERE valid_at = '[5,10)'; }

session s4
setup		{ SET datestyle TO ISO, YMD; }
step s4lock	{ SELECT pg_advisory_lock(42); }
step s4unlock	{ SELECT pg_advisory_unlock(42); }
step s4rc	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s4insN {
  INSERT INTO products VALUES ('[1,2)', '[2024-01-01,2025-03-01)', 40.00);
}
step s4updL2 {
  UPDATE products
  SET price = 50.00
  WHERE id = '[1,2)' AND valid_at = '[2025-04-01,2030-01-01)';
}
step s4c	{ COMMIT; }

# ########################################
# READ COMMITTED tests, UPDATE+UPDATE:
# ########################################

# s1 sees the leftovers
permutation s1rc s2rc s2lock2027 s2upd2027 s2c s1lock2025 s1upd2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rc s2rc s2lock202503 s2upd202503 s2c s1lock2025 s1upd2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rc s2rc s2lock20252026 s2upd20252026 s2c s1lock2025 s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock2027 s2upd2027 s2c s1q

# s2 loads the updated row
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock202503 s2upd202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock20252026 s2upd20252026 s2c s1q

# s1 (without locking) finds the row s2 narrowed, which EvalPlanQual no longer
# matches, and follows its history into s2's leftover.
permutation s1rc s2rc s2upd2027 s1upd2025 s2c s1c s1q

# s1 updates the leftovers from s2
# s1's lock lets its UPDATE take a snapshot that sees them.
permutation s1rc s2rc s2lock2027 s2upd2027 s1lock2025 s2c s1upd2025 s1c s1q

# s1 (without locking) updates the row s2 narrowed, which EvalPlanQual still
# matches, and follows the rest of its history into both of s2's leftovers.
permutation s1rc s2rc s2upd202503 s1upd2025 s2c s1c s1q

# s1 overwrites the row from s2 and sees its leftovers
permutation s1rc s2rc s2lock202503 s2upd202503 s1lock2025 s2c s1upd2025 s1c s1q

# s1 (without locking) updates the row s2 narrowed, which EvalPlanQual still
# matches, and follows the rest of its history into s2's earlier leftover.
permutation s1rc s2rc s2upd20252026 s1upd2025 s2c s1c s1q

# s1 overwrites the row from s2 and sees its leftovers
# s1's lock lets its UPDATE take a snapshot that sees them.
permutation s1rc s2rc s2lock20252026 s2upd20252026 s1lock2025 s2c s1upd2025 s1c s1q

# Not a problem:
# s2's update leaves the application time alone, so nothing s1 targets was
# moved out of the row and s1 can go ahead.
permutation s1rc s2rc s2updprice s1upd2025 s2c s1c s1q

# Not a problem:
# s2's target contains s1's, so the portion s1 wants is still in the row s1
# finds, even though s2 did leave leftovers behind.
permutation s1rc s2rc s2upd20242027 s1upd2025 s2c s1c s1q

# ########################################
# READ COMMITTED tests, UPDATE+DELETE:
# ########################################

# s1 sees the leftovers
permutation s1rc s2rc s2lock2027 s2del2027 s2c s1lock2025 s1upd2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s2lock202503 s2del202503 s2c s1lock2025 s1upd2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s2lock20252026 s2del20252026 s2c s1lock2025 s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock2027 s2del2027 s2c s1q

# s2 loads the updated row
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock202503 s2del202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rc s2rc s1lock2025 s1upd2025 s1c s2lock20252026 s2del20252026 s2c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into s2's leftover.
permutation s1rc s2rc s2del2027 s1upd2025 s2c s1c s1q

# s1 updates the leftovers from s2
# s1's lock lets its UPDATE take a snapshot that sees them.
permutation s1rc s2rc s2lock2027 s2del2027 s1lock2025 s2c s1upd2025 s1c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into both of s2's leftovers.
permutation s1rc s2rc s2del202503 s1upd2025 s2c s1c s1q

# s1 sees the leftovers from s2
# s1's lock lets its UPDATE take a snapshot that sees them.
permutation s1rc s2rc s2lock202503 s2del202503 s1lock2025 s2c s1upd2025 s1c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into s2's earlier leftover.
permutation s1rc s2rc s2del20252026 s1upd2025 s2c s1c s1q

# s1 sees the leftovers from s2
# s1's lock lets its UPDATE take a snapshot that sees them.
permutation s1rc s2rc s2lock20252026 s2del20252026 s1lock2025 s2c s1upd2025 s1c s1q

# ########################################
# READ COMMITTED tests, DELETE+UPDATE:
# ########################################

# s1 sees the leftovers
permutation s1rc s2rc s2lock2027 s2upd2027 s2c s1lock2025 s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rc s2rc s2lock202503 s2upd202503 s2c s1lock2025 s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rc s2rc s2lock20252026 s2upd20252026 s2c s1lock2025 s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock2027 s2upd2027 s2c s1q

# s2 ignores the deleted row
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock202503 s2upd202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock20252026 s2upd20252026 s2c s1q

# s1 (without locking) finds the row s2 narrowed, which EvalPlanQual no longer
# matches, and follows its history into s2's leftover.
permutation s1rc s2rc s2upd2027 s1del2025 s2c s1c s1q

# s1 deletes the leftovers from s2
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock2027 s2upd2027 s1lock2025 s2c s1del2025 s1c s1q

# s1 (without locking) deletes the row s2 narrowed, which EvalPlanQual still
# matches, and follows the rest of its history into both of s2's leftovers.
permutation s1rc s2rc s2upd202503 s1del2025 s2c s1c s1q

# s1 deletes the new row from s2 and its leftovers
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock202503 s2upd202503 s1lock2025 s2c s1del2025 s1c s1q

# s1 (without locking) deletes part of the row s2 narrowed, which EvalPlanQual
# still matches, leaving a leftover of it, and follows the rest of its history
# into s2's earlier leftover.
permutation s1rc s2rc s2upd20252026 s1del2025 s2c s1c s1q

# s1 deletes the new row from s2 and its leftovers
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock20252026 s2upd20252026 s1lock2025 s2c s1del2025 s1c s1q

# ########################################
# READ COMMITTED tests, DELETE+DELETE:
# ########################################

# s1 sees the leftovers
permutation s1rc s2rc s2lock2027 s2del2027 s2c s1lock2025 s1del2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s2lock202503 s2del202503 s2c s1lock2025 s1del2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s2lock20252026 s2del20252026 s2c s1lock2025 s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock2027 s2del2027 s2c s1q

# s2 ignores the deleted row
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock202503 s2del202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rc s2rc s1lock2025 s1del2025 s1c s2lock20252026 s2del20252026 s2c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into s2's leftover.
permutation s1rc s2rc s2del2027 s1del2025 s2c s1c s1q

# s1 deletes the leftovers from s2
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock2027 s2del2027 s1lock2025 s2c s1del2025 s1c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into both of s2's leftovers.
permutation s1rc s2rc s2del202503 s1del2025 s2c s1c s1q

# s1 deletes the leftovers from s2
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock202503 s2del202503 s1lock2025 s2c s1del2025 s1c s1q

# s1 (without locking) finds the row s2 deleted, and follows the history it
# wanted into s2's earlier leftover.
permutation s1rc s2rc s2del20252026 s1del2025 s2c s1c s1q

# s1 deletes the leftovers from s2
# s1's lock lets its DELETE take a snapshot that sees them.
permutation s1rc s2rc s2lock20252026 s2del20252026 s1lock2025 s2c s1del2025 s1c s1q

# ########################################
# REPEATABLE READ tests, UPDATE+UPDATE:
# ########################################

# s1 sees the leftovers
permutation s1rr s2rr s2upd2027 s2c s1upd2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2upd202503 s2c s1upd2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2upd20252026 s2c s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1upd2025 s1c s2upd2027 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rr s2rr s1upd2025 s1c s2upd202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rr s2rr s1upd2025 s1c s2upd20252026 s2c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd2027 s1upd2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd202503 s1upd2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd20252026 s1upd2025 s2c s1c s1q

## with prior read by s1:

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd2027 s2c s1upd2025 s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd202503 s2c s1upd2025 s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd20252026 s2c s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1q s1upd2025 s1c s2upd2027 s2c s1q

# s2 loads the updated row
permutation s1rr s2rr s1q s1upd2025 s1c s2upd202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rr s2rr s1q s1upd2025 s1c s2upd20252026 s2c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd2027 s1upd2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd202503 s1upd2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd20252026 s1upd2025 s2c s1c s1q

# ########################################
# REPEATABLE READ tests, UPDATE+DELETE:
# ########################################

# s1 sees the leftovers
permutation s1rr s2rr s2del2027 s2c s1upd2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s2del202503 s2c s1upd2025 s1c s1q

# s1 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s2del20252026 s2c s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1upd2025 s1c s2del2027 s2c s1q

# s2 loads the updated row
permutation s1rr s2rr s1upd2025 s1c s2del202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rr s2rr s1upd2025 s1c s2del20252026 s2c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del2027 s1upd2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del202503 s1upd2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del20252026 s1upd2025 s2c s1c s1q

## with prior read by s1:

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del2027 s2c s1upd2025 s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del202503 s2c s1upd2025 s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del20252026 s2c s1upd2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1q s1upd2025 s1c s2del2027 s2c s1q

# s2 loads the updated row
permutation s1rr s2rr s1q s1upd2025 s1c s2del202503 s2c s1q

# s2 loads the updated row and sees its leftovers
permutation s1rr s2rr s1q s1upd2025 s1c s2del20252026 s2c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del2027 s1upd2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del202503 s1upd2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del20252026 s1upd2025 s2c s1c s1q

# ########################################
# REPEATABLE READ tests, DELETE+UPDATE:
# ########################################

# s1 sees the leftovers
permutation s1rr s2rr s2upd2027 s2c s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2upd202503 s2c s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2upd20252026 s2c s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1del2025 s1c s2upd2027 s2c s1q

# s2 ignores the deleted row
permutation s1rr s2rr s1del2025 s1c s2upd202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s1del2025 s1c s2upd20252026 s2c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd2027 s1del2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd202503 s1del2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s2upd20252026 s1del2025 s2c s1c s1q

## with prior read by s1:

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd2027 s2c s1del2025 s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd202503 s2c s1del2025 s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd20252026 s2c s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1q s1del2025 s1c s2upd2027 s2c s1q

# s2 ignores the deleted row
permutation s1rr s2rr s1q s1del2025 s1c s2upd202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s1q s1del2025 s1c s2upd20252026 s2c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd2027 s1del2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd202503 s1del2025 s2c s1c s1q

# s1 fails from concurrent update
permutation s1rr s2rr s1q s2upd20252026 s1del2025 s2c s1c s1q

# ########################################
# REPEATABLE READ tests, DELETE+DELETE:
# ########################################

# s1 sees the leftovers
permutation s1rr s2rr s2del2027 s2c s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2del202503 s2c s1del2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1rr s2rr s2del20252026 s2c s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1del2025 s1c s2del2027 s2c s1q

# s2 ignores the deleted row
permutation s1rr s2rr s1del2025 s1c s2del202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s1del2025 s1c s2del20252026 s2c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del2027 s1del2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del202503 s1del2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s2del20252026 s1del2025 s2c s1c s1q

## with prior read by s1:

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del2027 s2c s1del2025 s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del202503 s2c s1del2025 s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del20252026 s2c s1del2025 s1c s1q

# s2 sees the leftovers
permutation s1rr s2rr s1q s1del2025 s1c s2del2027 s2c s1q

# s2 ignores the deleted row
permutation s1rr s2rr s1q s1del2025 s1c s2del202503 s2c s1q

# s2 ignores the deleted row and sees its leftovers
permutation s1rr s2rr s1q s1del2025 s1c s2del20252026 s2c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del2027 s1del2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del202503 s1del2025 s2c s1c s1q

# s1 fails from concurrent delete
permutation s1rr s2rr s1q s2del20252026 s1del2025 s2c s1c s1q

# ########################################
# SERIALIZABLE tests, UPDATE+UPDATE:
# ########################################

# s1 sees the leftovers
permutation s1ser s2ser s2upd2027 s2c s1upd2025 s1c s1q

# s1 reloads the updated row and sees its leftovers
permutation s1ser s2ser s2upd20252026 s2c s1upd2025 s1c s1q

# ########################################
# Locking the targeted portion first does not help either:
# ########################################

# Every writer here locks the portion it is about to change, in the same
# transaction as the change, so the protocol is being followed by everyone.
# It still doesn't serialize them.  s1's lock waits for s2, and by the time
# EvalPlanQual re-checks, s2 has narrowed the row out of the portion s1 asked
# for: the lock lands on that narrowed row and s1 gets nothing back.  The
# history s1 wants has moved into a leftover, which s1 never locked and no
# ctid chain leads to.  So s2's next transaction locks that leftover without
# conflicting with s1, and the two run concurrently after all.  Reported by
# Andres Freund.  s1's UPDATE follows s2's second change into its leftover, so
# nothing is lost.
permutation s1rc s2rc s2lock2027 s2upd2027 s1lock2025 s2c s2rc2 s2lock20252026 s2upd20252026 s1upd2025 s2c2 s1c s1q

# Andres Freund's original form of the same failure: s2's second transaction
# changes a disjoint portion (2021), so s1's lock and EvalPlanQual find the row
# s2 narrowed and nothing else.  Unless s1 follows the history into s2's
# leftover, its update of 2025 is silently lost.
permutation s1rc s2rc s2lock2027 s2upd2027 s1lock2025 s2c s2rc2 s2lock2021 s2upd2021 s1upd2025 s2c2 s1c s1q

# The same with s2's second transaction committing before s1 updates: then s1's
# UPDATE takes a new snapshot that sees everything, and nothing is lost or
# reported.  This shows the failure above is a concurrency artifact.
permutation s1rc s2rc s2lock2027 s2upd2027 s1lock2025 s2c s2rc2 s2lock2021 s2upd2021 s2c2 s1upd2025 s1c s1q

# ########################################
# Locking the whole key does not serialize across DELETE FOR PORTION OF:
# ########################################

# All three writers lock every row of the key in the same transaction as their
# DML, which is as careful as a client can be.  It still isn't enough.
#
# s1 deletes the original tuple and inserts [1,10) as an independent leftover.
# s2's locking scan waits for s1, then skips the deleted tuple.  Its snapshot
# cannot see the leftover, so it finishes without locking any live row.  s3 can
# therefore lock the whole key and update [2,3).  s2's subsequent UPDATE sees
# [1,10), but waits for s3 and follows its update chain only to [2,3).  That
# tuple fails s2's overlap qual, and s3's [3,10) leftover is invisible to s2's
# UPDATE snapshot, so unless s2 follows the history into that leftover it
# changes no rows and leaves [4,5) at price 0.  Reported by Andres Freund.
permutation s1rc s2rc s3rc s1lockgap s1delgap s2lockgap s1c s3lockgap s3updgap s2updgap s3c s2c s1qgap
permutation s1rc s2rc s3rc s1lockgap s1delgap s2lockgap s3lockgap s1c s3updgap s2updgap s3c s2c s1qgap

# ########################################
# READ COMMITTED with a BEFORE row trigger:
# ########################################

# A BEFORE row trigger makes the executor lock the row and run EvalPlanQual
# before calling the trigger, rather than when the update or delete finds the
# row changed.  s1 has to follow the history from there too, or its change is
# lost.  Each of these should end the same as its twin without the trigger.
permutation s1trig s1rc s2rc s2upd2027 s1upd2025 s2c s1c s1q
permutation s1trig s1rc s2rc s2del2027 s1upd2025 s2c s1c s1q
permutation s1trig s1rc s2rc s2upd2027 s1del2025 s2c s1c s1q
permutation s1trig s1rc s2rc s2del2027 s1del2025 s2c s1c s1q

# A concurrent update that doesn't move s1's target out of the row is still
# followed without complaint.
permutation s1trig s1rc s2rc s2updprice s1upd2025 s2c s1c s1q

# A disabled trigger still takes that path.
permutation s1trig s1trigoff s1rc s2rc s2upd2027 s1upd2025 s2c s1c s1q

# ########################################
# Finding the rows that hold the lost history:
# ########################################

# s2 splits the row s1 is about to update, moving 2025 into the leftover
# [2020,2027).  s1 finds that leftover through the temporal primary key, and
# reports it at DEBUG1 before updating it.
permutation s1rc s1debug s2rc s2upd2027 s1upd2025 s2c s1c s1q

# ########################################
# Following the history: what the statement reports
# ########################################

# The rows s1 follows into are ordinary target rows: RETURNING gives one row
# for each, after the row s1 found, and they count towards the row count.
permutation s1rc s2rc s2upd202503 s1upd2025ret s2c s1c s1q
permutation s1rc s2rc s2upd202503 s1upd2025count s2c s1c s1q

# Without a temporal primary key on the FOR PORTION OF column there is no
# dependable way to find the leftovers, so s1 still raises.
permutation s1rc s2rc s2upd2027nopk s1upd2025nopk s2c s1c s1qnopk

# ########################################
# Concurrent deletes
# ########################################

# A plain DELETE leaves nothing behind, so s1 skips the row without an error.
permutation s1rc s2rc s2delall s1upd2025 s2c s1c s1q
permutation s1rc s2rc s2delall s1del2025 s2c s1c s1q

# s2's FOR PORTION OF delete contains s1's target, so its leftovers lie on
# either side of it and hold none of it.  s1 finds nothing to follow.
permutation s1rc s2rc s2del20242027 s1upd2025 s2c s1c s1q
permutation s1rc s2rc s2del20242027 s1del2025 s2c s1c s1q

# Without a temporal primary key, s1 can't tell s2's FOR PORTION OF delete
# from a plain one, so it still raises.
permutation s1rc s2rc s2del2027nopk s1upd2025nopk s2c s1c s1qnopk

# ########################################
# Chains, waits, and history added while we work
# ########################################

# In each of these, s2 splits the row s1 is updating into [2020,2025-03),
# [2025-03,2025-04) and [2025-04,2030).  When s2 commits, s1 finds the two
# leftovers, then fires its BEFORE trigger on the narrowed row and waits there
# for s4's advisory lock.  That gives other sessions a chance to change the
# leftovers before s1 follows them.

# s3 splits the first leftover again.  s1 finds it changed when it gets there,
# and follows its history into s3's new leftover in turn.
permutation s4lock s1trigwait s1rc s1wait s2rc s2upd202503 s1upd2025 s2c s3upd202502 s4unlock s1c s1q

# s3 deletes the first leftover outright.  Nothing holds that history now, so
# s1 skips it.
permutation s4lock s1trigwait s1rc s1wait s2rc s2upd202503 s1upd2025 s2c s3delleft s4unlock s1c s1q

# s3 deletes the first leftover, and s4 inserts new history in its place and
# commits before s1 looks.  Neither s2 nor s3 wrote that row, so s1 leaves it
# alone, as any READ COMMITTED UPDATE leaves alone a concurrent delete
# followed by an insert.
permutation s4lock s1trigwait s1rc s1wait s2rc s2upd202503 s1upd2025 s2c s3delleft s4insN s4unlock s1c s1q

# The same, but s4 is still in progress when s1 looks.  s1 doesn't wait for it.
permutation s4lock s1trigwait s1rc s1wait s2rc s2upd202503 s1upd2025 s2c s3delleft s4rc s4insN s4unlock s4c s1c s1q

# The mixed case.  s1 finds nothing where the first leftover was, then waits
# for s4's update of the second leftover.  s4 also inserts new history where
# the first leftover was.  s1 follows s4's update but not its insert, as any
# READ COMMITTED UPDATE that follows a concurrent update misses that
# transaction's inserts.
permutation s4lock s1trigwait s1rc s1wait s2rc s2upd202503 s1upd2025 s2c s3delleft s4rc s4updL2 s4unlock s4insN s4c s1c s1q

# An ordinary UPDATE that only shrinks the range moves no history into another
# row.  s1 updates what is left, finds nothing for the rest, and raises
# nothing.
permutation s1rc s2rc s2updshrink s1upd2025 s2c s1c s1q

# ########################################
# Joins, partitions, inheritance, multiranges
# ########################################

# EvalPlanQual recomputes the new price for each row s1 follows from that
# row's own price, with the fpo_rates row s1 joined to originally.  s2 left
# [2025-03,2025-04) at 10 and the rest at 5, so s1 gets 20 and 10.
permutation s1rc s2rc s2upd202503 s1updjoin s2c s1c s1q

# The leftovers of a partition stay in it, since rows with the same key are
# always in the same partition, and s1 finds them through that partition's
# own primary key.  This partition's columns are in another order than its
# parent's.
permutation s1rc s2rc s2upd2027parts s1updparts s2c s1c s1qparts

# With inheritance, the leftovers stay in the child, and s1 finds them through
# the child's primary key.
permutation s1rc s2rc s2upd2027inh s1updinh s2c s1c s1qinh

# A multirange row has at most one leftover, which may have a gap in it.
permutation s1rc s2rc s2upd202503multi s1updmulti s2c s1c s1qmulti

# s2 deletes the row and inserts new history for the key that overlaps both
# the old row (in 2021) and s1's target (from 2025-09), but not the part of
# s1's target the old row had.  That history was never in a row s1 chose,
# so s1 leaves it alone.
permutation s1rc s2rc s2replacemulti s1updmulti s2c s1c s1qmulti

# A deferrable primary key can let rows overlap until commit, so s1 can't
# rely on it to find the leftovers and still raises.
permutation s1rc s2rc s2upd2027defer s1upddefer s2c s1c s1qdefer

# ########################################
# What the concurrent transaction wrote
# ########################################

# s2 splits the row, then gives all of the entity's rows a new key.  s1
# follows the leftovers to their new key, as it follows the row it found.
permutation s1rc s2rc s2splitk s2renamek s1updk s2c s1c s1qk
permutation s1rc s2rc s2splitk s2renamek s1delk s2c s1c s1qk

# A generated key column could give a leftover a different key from the row
# it came from, so the key can't be used to find leftovers, and s1 raises.
permutation s1rc s2rc s2updgen s1updgen s2c s1c s1qgen

# Partitioned on the range column, s2's leftover goes to the other partition,
# where the first partition's own key can't find it.  Only a key on the
# partitioned table keeps an entity in one partition, so s1 raises.
permutation s1rc s2rc s2updrp s1updrp s2c s1c s1qrp

# s1 waits on entity 2 while s2 splits entity 1.  When s1 updates entity 2,
# its trigger changes one of entity 1's new leftovers.  When s1 then follows
# that leftover, it reaches the version its own trigger wrote, and raises as
# an UPDATE does on reaching a row its trigger changed.
permutation s1rc s3rc s3lockown s1updown s2rc s2updown s2c s3c s1c s1qown

# s2's leftover gets a new key from a trigger, so s1 doesn't find it, and
# leaves it alone.  Run after s2, s1 would update it.
permutation s1rc s2rc s2updtk s1updtk s2c s1c s1qtk

# Each of s1's join partners re-checks the rows s2's split moved history into.
# The first one to match changes a row, as when an UPDATE follows a single
# concurrent update.
permutation s1rc s2rc s2updj s1updj s2c s1c s1qj

# s2 sets its leftover's m to 9, which s1's WHERE clause rejects, and s3 sets
# it back to 0 while s1 waits in its trigger on the narrowed row.  s1 follows
# the leftover's latest version, not the one it found, and updates it.
permutation s4lock s1rc s1wait s2rc s2updstale s1updstale s2c s3fixstale s4unlock s1c s1qstale
