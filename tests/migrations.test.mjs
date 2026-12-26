import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import test from 'node:test';
import { PGlite } from '@electric-sql/pglite';

const migrations = new URL('../supabase/migrations/', import.meta.url);
const files = (await readdir(migrations)).filter(file => file.endsWith('.sql')).sort();

async function apply(db, file) {
  const sql = await readFile(new URL(file, migrations), 'utf8');
  try {
    await db.exec(sql);
  } catch (error) {
    throw new Error(`${file}: ${error.message}`, { cause: error });
  }
}

async function migratedDatabase(t) {
  const db = new PGlite();
  t.after(() => db.close());
  // These objects are provisioned by Supabase before application migrations.
  await db.exec(`
    CREATE ROLE service_role;
    CREATE ROLE anon;
    CREATE ROLE authenticated;
    CREATE SCHEMA auth;
    CREATE TABLE auth.users (id uuid PRIMARY KEY);
    CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql AS 'SELECT NULL::uuid';
  `);
  for (const file of files) await apply(db, file);
  return db;
}

test('an empty Supabase schema can run every migration in order', async t => {
  const db = await migratedDatabase(t);
  const { rows } = await db.query('SELECT event_duration_seconds FROM telemetry_events');
  assert.deepEqual(rows, []);
});

test('a replacement and retirement commit together and retries preserve progress', async t => {
  const db = await migratedDatabase(t);
  const owner = '00000000-0000-0000-0000-000000000001';
  const other = '00000000-0000-0000-0000-000000000002';
  const prior = '00000000-0000-0000-0000-000000000003';
  const next = '00000000-0000-0000-0000-000000000004';
  const foreignSave = '00000000-0000-0000-0000-000000000005';
  const guestSave = '00000000-0000-0000-0000-000000000006';
  const replacement = {
    id: next, user_id: owner, is_complete: false, completed_chapter_count: 0,
    state_data: { chapters: [] }, client_uuid: 'client', environment: 'test',
    story_category: 'jade_mountain', lesson_topic: 'Astronomy',
  };
  const start = (overrides = {}) => db.query(
    'SELECT * FROM public.start_adventure(adventure => $1::jsonb)',
    [JSON.stringify({ ...replacement, ...overrides })],
  );
  const active = async () => (await db.query(
    'SELECT id FROM adventures WHERE NOT is_complete ORDER BY id',
  )).rows.map(row => row.id);
  await db.exec(`
    INSERT INTO auth.users VALUES ('${owner}'), ('${other}');
    INSERT INTO adventures (id, user_id, state_data) VALUES
      ('${prior}', '${owner}', '{"chapters":[1,2]}'),
      ('${foreignSave}', '${other}', '{}'),
      ('${guestSave}', NULL, '{}');
    SET ROLE authenticated;
  `);
  await assert.rejects(start(), /permission denied/);
  // A failed check or retirement of prior saves rolls back the new insert.
  for (const privilege of ['SELECT', 'UPDATE']) {
    await db.exec(`RESET ROLE; REVOKE ${privilege} ON adventures FROM service_role; SET ROLE service_role;`);
    await assert.rejects(start(), /permission denied/);
    await db.exec(`RESET ROLE; GRANT ${privilege} ON adventures TO service_role; SET ROLE service_role;`);
    assert.deepEqual(await active(), [prior, foreignSave, guestSave]);
  }
  await assert.rejects(start({ state_data: undefined }), /not-null constraint/);
  assert.deepEqual(await active(), [prior, foreignSave, guestSave]);
  assert.deepEqual((await start()).rows, [{ id: next }]);
  assert.deepEqual((await start()).rows, [{ id: next }]);
  assert.deepEqual(await active(), [next, foreignSave, guestSave]);
  const { rows } = await db.query(`
    SELECT id, user_id, is_complete, completed_chapter_count, state_data, client_uuid,
           environment, story_category, lesson_topic FROM adventures WHERE id = $1
  `, [next]);
  assert.deepEqual(rows, [replacement]);
  await assert.rejects(start({ user_id: other }), /conflict/);
  await assert.rejects(start({ user_id: null }), /conflict/);
  await db.query('UPDATE adventures SET state_data = $1 WHERE id = $2', ['{"chapters":[1]}', next]);
  await assert.rejects(start(), /conflict/);
  assert.deepEqual((await db.query('SELECT state_data FROM adventures WHERE id = $1', [next])).rows,
    [{ state_data: { chapters: [1] } }]);
  const later = (await start({ id: undefined })).rows[0].id;
  await assert.rejects(start({ state_data: { chapters: [1] } }), /conflict/);
  assert.deepEqual(await active(), [foreignSave, guestSave, later].sort());
});

test('guest creation retries cannot overwrite progress or retire another save', async t => {
  const db = await migratedDatabase(t);
  const guestId = '00000000-0000-0000-0000-000000000001';
  const owner = '00000000-0000-0000-0000-000000000002';
  await db.exec(`INSERT INTO auth.users VALUES ('${owner}'); SET ROLE service_role;`);
  const guest = {
    id: guestId, user_id: null, is_complete: false, state_data: { chapters: [] },
    client_uuid: 'guest-client', completed_chapter_count: 0,
  };
  const start = (overrides = {}) => db.query(
    'SELECT * FROM public.start_adventure(adventure => $1::jsonb)',
    [JSON.stringify({ ...guest, ...overrides })],
  );
  assert.deepEqual((await start()).rows, [{ id: guestId }]);
  const other = (await start({ id: undefined })).rows[0].id;
  assert.deepEqual((await start()).rows, [{ id: guestId }]);
  await assert.rejects(start({ client_uuid: 'other-client' }), /conflict/);
  await assert.rejects(start({ user_id: owner }), /conflict/);
  await db.query('UPDATE adventures SET state_data = $1 WHERE id = $2', ['{"chapters":[1]}', guestId]);
  await assert.rejects(start(), /conflict/);
  const { rows } = await db.query('SELECT id, user_id, state_data FROM adventures WHERE NOT is_complete ORDER BY id');
  assert.deepEqual(rows, [
    { id: guestId, user_id: null, state_data: { chapters: [1] } },
    { id: other, user_id: null, state_data: { chapters: [] } },
  ]);
});

test('replaying the backfill preserves measurements and uses the previous choice', async t => {
  const db = new PGlite();
  t.after(() => db.close());
  await db.exec(`
    CREATE TABLE telemetry_events (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, adventure_id uuid,
      event_name text, "timestamp" timestamptz, event_duration_seconds integer
    );
    INSERT INTO telemetry_events (adventure_id, event_name, "timestamp", event_duration_seconds)
    SELECT '00000000-0000-0000-0000-000000000001'::uuid, 'choice_made',
           '2025-01-01 00:00:00Z'::timestamptz + elapsed * interval '1 second', duration
      FROM (VALUES (0, NULL), (10, 7), (30, NULL), (4000, NULL)) AS choices(elapsed, duration);
  `);
  const backfill = files.findLast(file => file.endsWith('_backfill_event_durations.sql'));
  await apply(db, backfill);
  await apply(db, backfill);
  const { rows } = await db.query('SELECT event_duration_seconds FROM telemetry_events ORDER BY id');
  assert.deepEqual(rows.map(row => row.event_duration_seconds), [null, 7, 20, null]);
});
