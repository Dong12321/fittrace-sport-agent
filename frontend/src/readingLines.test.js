import test from 'node:test';
import assert from 'node:assert/strict';
import {readingLines} from './readingLines.js';

test('label meal rows without hiding adjacent paragraphs', () => {
  assert.deepEqual(readingLines('三餐\n|餐次|选择|\n|:---|---:|\n|午餐|豆腐|\n保留'), ['三餐','### 餐次 · 午餐','选择　豆腐','保留']);
  assert.deepEqual(readingLines('|并非|表格|\n|---|---|'),['|并非|表格|','|---|---|']);
});
