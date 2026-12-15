'use strict';

// Unit tests with an in-memory stub (no Fabric network needed):  npm test
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const TransitionContract = require('../lib/transitionContract');

const NS = '\u0000';
const MAX = '\u{10FFFF}';

function makeCtx(msp = 'Org1MSP', store = new Map()) {
    let tx = 0;
    const stub = {
        store,
        async getState(key) { return store.get(key) || Buffer.alloc(0); },
        async putState(key, value) { store.set(key, value); },
        createCompositeKey(type, attrs) { return NS + type + NS + attrs.map(a => a + NS).join(''); },
        getStateByPartialCompositeKey(type, attrs) {
            const prefix = this.createCompositeKey(type, attrs);
            const entries = [...store.entries()]
                .filter(([k]) => k >= prefix && k < prefix + MAX)
                .sort(([a], [b]) => (a < b ? -1 : 1));
            let i = 0;
            return Promise.resolve({
                async next() {
                    if (i >= entries.length) return { done: true };
                    const [key, value] = entries[i++];
                    return { done: false, value: { key, value } };
                },
                async close() {},
            });
        },
        getTxID() { tx += 1; return `tx${tx}`; },
        getDateTimestamp() { return new Date('2026-12-15T10:00:00Z'); },
    };
    return { stub, clientIdentity: { getMSPID: () => msp } };
}

const hex = (s) => crypto.createHash('sha256').update(s).digest('hex');

function transition(overrides = {}) {
    return {
        patientHash: hex('patient-1'),
        vMonth: 0,
        nextVMonth: 12,
        fromState: 'MCI',
        toState: 'AD',
        recordHash: hex('record'),
        modelVersion: hex('model'),
        predictedProbability: 0.21,
        ...overrides,
    };
}

async function initialised(msp) {
    const contract = new TransitionContract();
    const store = new Map();
    await contract.InitLedger(makeCtx('Org1MSP', store), '["Org1MSP"]');
    return { contract, ctx: makeCtx(msp, store), store };
}

test('records a confirmed transition with transaction metadata', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    const rec = JSON.parse(await contract.RecordTransition(ctx, JSON.stringify(transition())));
    assert.equal(rec.fromState, 'MCI');
    assert.equal(rec.recordedBy, 'Org1MSP');
    assert.equal(rec.timestamp, '2026-12-15T10:00:00.000Z');
    assert.equal(rec.deltaMonths, 12);
});

test('drops any field that is not whitelisted (no clinical values on chain)', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    const rec = JSON.parse(await contract.RecordTransition(ctx, JSON.stringify(transition({ mmse: 24, hippocampus: 6800 }))));
    assert.equal(rec.mmse, undefined);
    assert.equal(rec.hippocampus, undefined);
});

test('rejects writes from organisations that are not clinics', async () => {
    const { contract, ctx } = await initialised('Org2MSP');
    await assert.rejects(contract.RecordTransition(ctx, JSON.stringify(transition())), /not allowed/);
});

test('rejects writes before initialisation and double initialisation', async () => {
    const contract = new TransitionContract();
    const ctx = makeCtx();
    await assert.rejects(contract.RecordTransition(ctx, JSON.stringify(transition())), /not initialised/);
    await contract.InitLedger(ctx);
    await assert.rejects(contract.InitLedger(ctx), /already initialised/);
});

test('validates states, months, hashes and probabilities', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    const bad = [
        { toState: 'Dementia' },
        { nextVMonth: 0 },
        { patientHash: 'RID-0002' },
        { predictedProbability: 1.5 },
    ];
    for (const b of bad) {
        await assert.rejects(contract.RecordTransition(ctx, JSON.stringify(transition(b))), /Invalid transition/);
    }
});

test('refuses to overwrite an existing transition', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    await contract.RecordTransition(ctx, JSON.stringify(transition()));
    await assert.rejects(contract.RecordTransition(ctx, JSON.stringify(transition())), /already recorded/);
});

test('batch reports per-item results and history is sorted by month', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    const items = [
        transition({ vMonth: 12, nextVMonth: 24, fromState: 'AD', toState: 'AD' }),
        transition({ vMonth: 0, nextVMonth: 12 }),
        transition({ fromState: 'nope' }),
    ];
    const results = JSON.parse(await contract.RecordTransitionsBatch(ctx, JSON.stringify(items)));
    assert.deepEqual(results.map(r => r.ok), [true, true, false]);

    const history = JSON.parse(await contract.QueryPatientHistory(ctx, hex('patient-1')));
    assert.deepEqual(history.map(h => h.vMonth), [0, 12]);
    assert.equal(JSON.parse(await contract.QueryPatientHistory(ctx, hex('other'))).length, 0);
});

test('verifies an off-chain record against the stored hash', async () => {
    const { contract, ctx } = await initialised('Org1MSP');
    await contract.RecordTransition(ctx, JSON.stringify(transition()));
    const ok = JSON.parse(await contract.VerifyRecord(ctx, hex('patient-1'), 0, 12, hex('record')));
    const tampered = JSON.parse(await contract.VerifyRecord(ctx, hex('patient-1'), 0, 12, hex('edited')));
    assert.equal(ok.match, true);
    assert.equal(tampered.match, false);
});
