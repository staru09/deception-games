// node frontend/play/poker.check.mjs: the bet slider's stops.
import assert from 'node:assert/strict';
import { sliderStops } from './controls/poker.js';

assert.deepStrictEqual(sliderStops({ raise: [4, 200] }, 10), [4, 5, 10, 200]);   // clamped up to low, unique
assert.deepStrictEqual(sliderStops({ raise: [4, 200] }, 100), [4, 50, 100, 200]);
assert.deepStrictEqual(sliderStops({ raise: [4, 30] }, 100), [4, 30]);           // clamped down to high
assert.deepStrictEqual(sliderStops({ raise: [20, 20] }, 100), [20]);
assert.deepStrictEqual(sliderStops({ raise: null }, 10), []);
console.log('poker.check ok');
