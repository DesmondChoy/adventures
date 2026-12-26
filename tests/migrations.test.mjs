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

test('an empty Supabase schema can run every migration in order', async t => {
  const db = new PGlite();
  t.after(() => db.close());
  // These objects are provisioned by Supabase before application migrations.
  await db.exec(`
    CREATE ROLE service_role;
    CREATE SCHEMA auth;
    CREATE TABLE auth.users (id uuid PRIMARY KEY);
    CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql AS 'SELECT NULL::uuid';
  `);
  for (const file of files) await apply(db, file);
  const { rows } = await db.query('SELECT event_duration_seconds FROM telemetry_events');
  assert.deepEqual(rows, []);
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
