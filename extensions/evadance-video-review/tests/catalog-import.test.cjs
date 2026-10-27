const assert = require('node:assert/strict');
const { test } = require('node:test');
const { createStore, parseItems, KEY } = require('../catalog-import.js');

const header = 'Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接';
function csv(...rows) {
  return '\ufeff' + [header, ...rows.map(row => row.map(String).map(s =>
    /[,"\r\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s).join(','))].join('\r\n');
}
const row = (lid, name, url = 'https://cdn.mobvista.com/video/' + lid + '.mp4') =>
  [lid, name, '切片', '112233', '方某', '', '2026-10-24', url];
const memory = () => {
  const map = new Map();
  return {
    get: async defaults => Object.fromEntries(
      Object.entries(defaults).map(([k, v]) => [k, map.has(k) ? map.get(k) : v])),
    set: async values => { for (const [k, v] of Object.entries(values)) map.set(k, v); },
    map,
  };
};

test('Parses EVA CSV, BOM, escaped quotations and preserves row identity', () => {
  const parsed = parseItems(csv(row('42338056', 'AI剧,"切片",第一集.mp4')));
  assert.equal(parsed.items.length, 1);
  assert.equal(parsed.items[0].local_id, '42338056');
  assert.equal(parsed.items[0].name, 'AI剧,"切片",第一集.mp4');
  assert.equal(parsed.items[0].identity_verified, false);
});

test('Repeat imports are idempotent, persisted even after closing panel', async () => {
  const storage = memory();
  const one = createStore(storage);
  const raw = csv(row('42338056', '第一集.mp4'), row('42338057', '第二集.mp4'));
  assert.equal((await one.importCsv(raw)).added, 2);
  const two = createStore(storage);
  assert.equal((await two.importCsv(raw)).added, 0);
  assert.equal((await two.snapshot()).items.length, 2);
  assert.equal(storage.map.get(KEY).items[0].name, '第一集.mp4');
});

test('CSV download parser skips missing or unsafe links and does not infer identities', () => {
  const parsed = parseItems(csv(
    row('42338056', '第一集.mp4'),
    row('42338057', '第二集.mp4', ''),
    row('42338058', '第三集.mp4', 'javascript:alert(1)'),
    row('42338059', '第四集.mp4', 'http://example.com/a.mp4'),
  ));
  assert.equal(parsed.items.length, 1);
  assert.equal(parsed.invalid, 3);
  assert.equal(parsed.items[0].source, 'central_catalog');
});

test('Conflicting same Local ID with different URL cannot overwrite original', async () => {
  const storage = memory();
  const store = createStore(storage);
  await store.importCsv(csv(row('42338056', '第一集.mp4')));
  const other = await store.importCsv(csv(row('42338056', '覆盖.mp4',
    'https://cdn.mobvista.com/video/other.mp4')));
  assert.equal(other.invalid, 1);
  assert.equal(other.added, 0);
  assert.equal((await store.snapshot()).items[0].name, '第一集.mp4');
});

test('Concurrent queued writes are serialized, no rows overwritten', async () => {
  const storage = memory();
  const store = createStore(storage);
  const results = await Promise.all([
    store.importCsv(csv(row('123', 'A.mp4'))),
    store.importCsv(csv(row('124', 'B.mp4'))),
  ]);
  assert.deepEqual(results.map(x => x.added), [1, 1]);
  assert.equal((await store.snapshot()).items.length, 2);
});

test('Clear inbox does not modify audit history or other extension storage', async () => {
  const storage = memory();
  await storage.set({ evr_review_cache_v1: { historical: 'do-not-touch' } });
  const store = createStore(storage);
  await store.importCsv(csv(row('123', 'A.mp4')));
  await store.clear();
  assert.equal((await store.snapshot()).items.length, 0);
  assert.deepEqual(storage.map.get('evr_review_cache_v1'), { historical: 'do-not-touch' });
});

test('Rejects malformed CSV structure, empty output, excessive data', () => {
  assert.throws(() => parseItems('name,video_url\nx,y'), /仅接受 EVA/);
  assert.equal(parseItems(csv(row('123', 'A.mp4', ''))).items.length, 0); // store rejects zero usable records
  assert.throws(() => parseItems('x'.repeat(3 * 1024 * 1024 + 1)), /3MB/);
});
