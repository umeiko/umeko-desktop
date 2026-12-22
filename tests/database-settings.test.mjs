import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

test('Database settings search resolves tab and controls', () => {
  const source = readFileSync(new URL('../app/qml/SettingsRegistry.js', import.meta.url), 'utf8');
  const search = runInNewContext(source.replace('.pragma library', '') + '\nsearch');
  for (const en of [true, false]) {
    for (const query of ['Database', 'Excel']) {
      const hits = search(query, en).map(row => row.item);
      assert.equal(hits[0].tab, 15);
      assert.equal(hits[0].target, 'databaseSettings');
      assert.ok(hits.some(item => item.tab === 15 && item.target === 'databaseSourcesSection'));
    }
    assert.ok(search('Database', en).some(row => row.item.target === 'databaseDefaultSwitch'));
  }
});
