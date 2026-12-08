# Deadlock behavior of FOR PORTION OF when sessions lock rows first, with 3
# sessions.
#
# Locking the portion of history you intend to change with SELECT ... FOR
# UPDATE before running FOR PORTION OF used to be the documented way around
# the READ COMMITTED leftover-visibility anomaly.  It is no longer recommended
# -- it isn't a dependable protection, see for-portion-of.spec, and FOR
# PORTION OF now follows the history into the leftovers itself -- but clients
# may still lock rows first, and doing so should carry no deadlock risk beyond
# the usual one: as long as everyone takes the locks in the same order, three
# or more sessions are no different from two.
#
# This spec exercises that with three sessions:
#  - If the sessions lock history portions in an inconsistent (cyclic) order,
#    they deadlock; PostgreSQL detects it, rolls one session back, and the other
#    two complete their FOR PORTION OF updates normally.
#  - If every session locks the same portion first (a consistent policy), they
#    serialize with no deadlock.
#
# The table holds three disjoint validity periods for one id, so there are three
# separate rows to lock.
#
# Following history into leftovers means a statement locks rows its own scan
# never found, after the ones it did, so it can join a lock cycle the client
# can't see.  The last permutation, on its own table and sessions, shows the
# deadlock detector breaking such a cycle.  deadlock_timeout is tiny in s3 and huge in s1/s2, so
# s3 is always the session that runs the deadlock detector and is rolled back.
# datestyle and deadlock_timeout are set at session level (not inside a
# transaction) so they survive s3's rollback.

setup
{
  CREATE TABLE products (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO products VALUES
	('[1,2)', '[2020-01-01,2021-01-01)', 5.00),
	('[1,2)', '[2021-01-01,2022-01-01)', 5.00),
	('[1,2)', '[2022-01-01,2023-01-01)', 5.00);

  CREATE TABLE fpo_follow (
	id int4range NOT NULL,
	valid_at daterange NOT NULL,
	price decimal NOT NULL,
	PRIMARY KEY (id, valid_at WITHOUT OVERLAPS));
  INSERT INTO fpo_follow VALUES ('[1,2)', '[2020-01-01,2030-01-01)', 5.00);

  -- Lets a session pause in the middle of a statement: if fpo.wait is on, the
  -- trigger waits for advisory lock 42, which session f3 holds.
  CREATE FUNCTION fpo_wait_trig() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN
	IF current_setting('fpo.wait', true) = 'on' THEN
	  PERFORM pg_advisory_xact_lock(42);
	END IF;
	RETURN NEW;
  END;
  $$;
  CREATE TRIGGER fpo_follow_wait BEFORE UPDATE ON fpo_follow
  FOR EACH ROW EXECUTE FUNCTION fpo_wait_trig();
}

teardown
{
  DROP TABLE products, fpo_follow;
  DROP FUNCTION fpo_wait_trig();
}

session s1
setup	{ SET datestyle TO ISO, YMD; SET deadlock_timeout = '100s'; }
step s1b	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s1lock2020	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2020-01-01,2021-01-01)' FOR UPDATE; }
step s1lock2021	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2021-01-01,2022-01-01)' FOR UPDATE; }
step s1upd2021	{ UPDATE products FOR PORTION OF valid_at FROM '2021-03-01' TO '2021-04-01' SET price = 8.00 WHERE id = '[1,2)'; }
step s1c	{ COMMIT; }
step s1q	{ SELECT id, valid_at, price FROM products ORDER BY valid_at; }

session s2
setup	{ SET datestyle TO ISO, YMD; SET deadlock_timeout = '100s'; }
step s2b	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s2lock2020	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2020-01-01,2021-01-01)' FOR UPDATE; }
step s2lock2021	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2021-01-01,2022-01-01)' FOR UPDATE; }
step s2lock2022	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2022-01-01,2023-01-01)' FOR UPDATE; }
step s2upd2022	{ UPDATE products FOR PORTION OF valid_at FROM '2022-03-01' TO '2022-04-01' SET price = 8.00 WHERE id = '[1,2)'; }
step s2c	{ COMMIT; }

session s3
setup	{ SET datestyle TO ISO, YMD; SET deadlock_timeout = '10ms'; }
step s3b	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step s3lock2020	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2020-01-01,2021-01-01)' FOR UPDATE; }
step s3lock2022	{ SELECT price FROM products WHERE id = '[1,2)' AND valid_at && '[2022-01-01,2023-01-01)' FOR UPDATE; }
step s3c	{ COMMIT; }

session f1
setup	{ SET datestyle TO ISO, YMD; SET deadlock_timeout = '100s'; }
step f1b	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step f1wait	{ SET LOCAL fpo.wait = on; }
step f1upd2025	{ UPDATE fpo_follow FOR PORTION OF valid_at FROM '2025-01-01' TO '2026-01-01' SET price = 8.00 WHERE id = '[1,2)'; }
step f1c	{ COMMIT; }
step f1q	{ SELECT id, valid_at, price FROM fpo_follow ORDER BY valid_at; }

session f2
setup	{ SET datestyle TO ISO, YMD; SET deadlock_timeout = '10ms'; }
step f2b	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step f2split	{ UPDATE fpo_follow FOR PORTION OF valid_at FROM '2025-03-01' TO '2025-04-01' SET price = 10.00 WHERE id = '[1,2)'; }
step f2c	{ COMMIT; }
step f2b2	{ BEGIN ISOLATION LEVEL READ COMMITTED; }
step f2updleft	{ UPDATE fpo_follow FOR PORTION OF valid_at FROM '2021-01-01' TO '2022-01-01' SET price = 20.00 WHERE id = '[1,2)'; }
step f2updmid	{ UPDATE fpo_follow SET price = 30.00 WHERE id = '[1,2)' AND valid_at = '[2025-03-01,2025-04-01)'; }
step f2c2	{ COMMIT; }

session f3
step f3lock	{ SELECT pg_advisory_lock(42); }
step f3unlock	{ SELECT pg_advisory_unlock(42); }

# Cyclic lock order: s1 holds 2020 wants 2021; s2 holds 2021 wants 2022;
# s3 holds 2022 wants 2020.  s3 (tiny deadlock_timeout) detects the deadlock and
# is rolled back; s2 then s1 finish their FOR PORTION OF updates and commit.
# The blocking marks force s3's deadlock error to be reported before s2lock2022
# unblocks (the same timing fix used in deadlock-hard.spec).
permutation s1b s2b s3b s1lock2020 s2lock2021 s3lock2022 s1lock2021 s2lock2022(s3lock2020) s3lock2020(*) s2upd2022 s2c s1upd2021 s1c s3c s1q

# Consistent lock order: all three lock the 2020 row first, so they serialize
# with no deadlock.
permutation s1b s2b s3b s1lock2020 s2lock2020 s3lock2020 s1c s2c s3c

# A cycle through a followed leftover.  f2 splits the row f1 is updating into
# [2020,2025-03), [2025-03,2025-04) and [2025-04,2030).  When f2 commits, f1
# locks the narrowed row, finds the leftovers, and pauses in its trigger.  In
# a new transaction f2 changes the first leftover.  When f1 resumes, it
# updates the narrowed row and waits for f2 on the leftover.  Then f2 tries to
# update the narrowed row and waits for f1.  f2 (tiny deadlock_timeout) detects
# the deadlock and is rolled back, and f1 finishes, following both leftovers.
# f2 starts waiting only once the cycle is complete, so its one deadlock check
# always finds it.  The marker on f1upd2025 reports f2's error first, and the
# one on f2updmid reports f2 as waiting even when its deadlock check beats
# the tester's.
permutation f3lock f1b f1wait f2b f2split f1upd2025(f2updmid) f2c f2b2 f2updleft f3unlock f2updmid(*) f2c2 f1c f1q
