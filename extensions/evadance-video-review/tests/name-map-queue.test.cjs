const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Queue = require('../name-map-queue.js');

const direct = i => `https://xmp-material-cns.mobvista.com/video/synthetic-${i}.mp4`;
const rejectPage = u => /\.jpg(?:\?|$)|youtube\.com\/watch|\.html(?:\?|$)/i.test(u);

test('the imported 3,786 name-to-video links become 3,786 queue candidates', () => {
  const rows = Array.from({length:3786}, (_,i)=>direct(i));
  const result = Queue.prepare(rows, {isPageUrl:rejectPage, canonical:x=>x});
  assert.equal(result.urls.length,3786);
  assert.equal(result.invalid,0);
  assert.equal(result.duplicates,0);
  assert.equal(result.urls[0],direct(0));
  assert.equal(result.urls.at(-1),direct(3785));
});

test('invalid, cover, page links filtered and repeated videos de-duplicated', () => {
  const result = Queue.prepare([
    direct(5),direct(5),'https://example.org/image.jpg',
    'https://www.youtube.com/watch?v=abc',
    'not a URL','ftp://host.net/video.mp4',direct(6),
  ], {isPageUrl:rejectPage,canonical:x=>x});
  assert.deepEqual(result.urls,[direct(5),direct(6)]);
  assert.equal(result.invalid,4);
  assert.equal(result.duplicates,1);
});

test('never mix the 994 imported XMP candidates with the name map', () => {
  assert.match(Queue.queueBlockReason({catalogRows:994,pendingUrls:994}), /请先核对并清空/);
  assert.match(Queue.queueBlockReason({resumedUrls:2}), /续跑队列/);
  assert.match(Queue.queueBlockReason({localFiles:1}), /待审核素材/);
  assert.match(Queue.queueBlockReason({busy:true}), /正在进行/);
  assert.equal(Queue.queueBlockReason({}), '');
});

test('unreasonable file sizes explicitly fail instead of freezing panel', () => {
  assert.throws(()=>Queue.prepare(Array(10001).fill(direct(1))),/超过 10000/);
  assert.throws(()=>Queue.prepare('unexpected text'),/链接列表/);
});

test('plugin explicitly separates mapping-only and queue import and never auto-starts model', () => {
  const source = fs.readFileSync(path.join(__dirname,'..','panel.js'),'utf8');
  const html = fs.readFileSync(path.join(__dirname,'..','panel.html'),'utf8');
  assert.match(html,/id="btnCsvNames"[^>]*>导入名称表（仅映射）<\/button>/);
  assert.match(html,/id="btnCsvQueue"[^>]*>从名称表加入待审核<\/button>/);
  assert.match(html,/src="name-map-queue\.js"/);
  assert.match(source,/csvImportMode === "queue"/);
  assert.match(source,/queueFromMap \? await enqueueNameMapUrls\(r\.urls, f\.name\)/);
  const fn = source.substring(source.indexOf('async function enqueueNameMapUrls('),source.indexOf('el.btnCsvNames?.addEventListener(',source.indexOf('async function enqueueNameMapUrls(')));
  assert.doesNotMatch(fn,/(?:\bapi\s*\(|\/start|startViaAuthStream|startFromUrls|reviewMessage\s*\()/);
  assert.match(fn,/window\.confirm/);
});
