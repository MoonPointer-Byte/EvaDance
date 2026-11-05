const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const panel=fs.readFileSync(path.join(__dirname,'..','panel.js'),'utf8');

test('durable server batches are submitted as one complete manifest',()=>{
  assert.match(panel,/submitServerOwnedBatch\(urls\)/);
  assert.match(panel,/client_key:clientKey,urls:complete,url_names:names/);
  assert.match(panel,/SERVER_BATCH_RECEIPT_KEY/);
  assert.match(panel,/crypto\.subtle\.digest\("SHA-256"/);
});
test('accepted durable jobs do not depend on Chrome background scheduling',()=>{
  const fn=panel.slice(panel.indexOf('async function submitServerOwnedBatch('),
     panel.indexOf('async function showServerBatchStatus()'));
  assert.doesNotMatch(fn,/waitForReviewSlot|startJobWithWait|pollJob|while\s*\(/);
  assert.match(fn,/await chrome\.storage\.local\.set\(\{\[key\]:stored\}\)/);
  assert.match(fn,/await clearSubmitQueue\(\)/);
});
test('legacy scheduling preserved until one central owner explicitly enables flag',()=>{
  assert.match(panel,/if \(serverOwnedQueueSupported\)/);
  assert.match(panel,/if \(materialRecords\(urls\)\.length \|\| catalogCandidates\(urls\)\.length\)/);
  assert.match(panel,/const CHUNK = 40;/);
});
