'use strict';

/*
 * TransitionContract: an audit trail of clinically confirmed disease-state transitions.
 *
 * What goes on the ledger, and what does not:
 *   - patientHash: salted SHA-256 of the patient id (the salt never leaves the clinic)
 *   - the confirmed transition: fromState -> toState between two visit months
 *   - recordHash: SHA-256 of the full off-chain clinical record (scores, MRI ...).
 *     The record itself stays in the clinic's database; the hash proves later
 *     that it was not altered. No clinical values are written on chain, so the
 *     ledger, which every peer replicates and nobody can erase, holds no health data.
 *   - modelVersion + predictedProbability: what the deployed model said about this
 *     transition beforehand, so the model's track record can be audited.
 *
 * Only organisations listed at initialisation (the clinics) may write; any channel
 * member may read. Timestamps come from the transaction, not from the client.
 */

const { Contract } = require('fabric-contract-api');

const STATES = ['CN', 'MCI', 'AD'];
const HEX64 = /^[0-9a-f]{64}$/;
const WRITERS_KEY = 'config~writers';

class TransitionContract extends Contract {

    constructor() {
        super('TransitionContract');
    }

    // writerMSPs: JSON array of MSP ids allowed to record transitions, e.g. '["Org1MSP"]'
    async InitLedger(ctx, writerMSPs = '["Org1MSP"]') {
        const existing = await ctx.stub.getState(WRITERS_KEY);
        if (existing && existing.length > 0) {
            throw new Error('Ledger already initialised');
        }
        const writers = JSON.parse(writerMSPs);
        if (!Array.isArray(writers) || writers.length === 0 || !writers.every(w => typeof w === 'string')) {
            throw new Error('writerMSPs must be a non-empty JSON array of MSP ids');
        }
        await ctx.stub.putState(WRITERS_KEY, Buffer.from(JSON.stringify(writers)));
        return JSON.stringify(writers);
    }

    async RecordTransition(ctx, payloadJSON) {
        await this._requireWriter(ctx);
        const record = this._validate(JSON.parse(payloadJSON));

        const key = ctx.stub.createCompositeKey('transition', [
            record.patientHash, String(record.vMonth), String(record.nextVMonth),
        ]);
        if (await this._exists(ctx, key)) {
            throw new Error(`Transition already recorded for key ${key}`);
        }

        record.docType = 'transition';
        record.recordedBy = ctx.clientIdentity.getMSPID();
        record.txId = ctx.stub.getTxID();
        // the proposal's timestamp: identical on every endorsing peer, unlike Date.now()
        record.timestamp = ctx.stub.getDateTimestamp().toISOString();

        await ctx.stub.putState(key, Buffer.from(JSON.stringify(record)));
        return JSON.stringify(record);
    }

    // Batch submission: each item succeeds or fails on its own; one transaction overall.
    async RecordTransitionsBatch(ctx, payloadArrayJSON) {
        await this._requireWriter(ctx);
        const items = JSON.parse(payloadArrayJSON);
        if (!Array.isArray(items)) {
            throw new Error('Expected a JSON array of transitions');
        }
        const results = [];
        for (const item of items) {
            try {
                const r = await this.RecordTransition(ctx, JSON.stringify(item));
                results.push({ ok: true, record: JSON.parse(r) });
            } catch (err) {
                results.push({ ok: false, error: err.message, patientHash: item && item.patientHash });
            }
        }
        return JSON.stringify(results);
    }

    async QueryPatientHistory(ctx, patientHash) {
        const iterator = await ctx.stub.getStateByPartialCompositeKey('transition', [patientHash]);
        const results = [];
        let res = await iterator.next();
        while (!res.done) {
            if (res.value && res.value.value.toString()) {
                results.push(JSON.parse(res.value.value.toString('utf8')));
            }
            res = await iterator.next();
        }
        await iterator.close();
        results.sort((a, b) => a.vMonth - b.vMonth);
        return JSON.stringify(results);
    }

    async GetTransition(ctx, patientHash, vMonth, nextVMonth) {
        const key = ctx.stub.createCompositeKey('transition', [patientHash, String(vMonth), String(nextVMonth)]);
        const data = await ctx.stub.getState(key);
        if (!data || data.length === 0) {
            throw new Error(`No transition found for ${patientHash} at ${vMonth}->${nextVMonth}`);
        }
        return data.toString('utf8');
    }

    // Check an off-chain clinical record against the hash stored on chain.
    async VerifyRecord(ctx, patientHash, vMonth, nextVMonth, recordHash) {
        const stored = JSON.parse(await this.GetTransition(ctx, patientHash, vMonth, nextVMonth));
        return JSON.stringify({ match: stored.recordHash === recordHash, stored: stored.recordHash });
    }

    // ---- helpers ---------------------------------------------------------------

    async _requireWriter(ctx) {
        const data = await ctx.stub.getState(WRITERS_KEY);
        if (!data || data.length === 0) {
            throw new Error('Ledger not initialised: call InitLedger first');
        }
        const msp = ctx.clientIdentity.getMSPID();
        if (!JSON.parse(data.toString('utf8')).includes(msp)) {
            throw new Error(`Organisation ${msp} is not allowed to record transitions`);
        }
    }

    _validate(t) {
        const fail = (msg) => { throw new Error(`Invalid transition: ${msg}`); };
        if (typeof t !== 'object' || t === null) fail('payload must be an object');
        for (const f of ['patientHash', 'recordHash', 'modelVersion']) {
            if (typeof t[f] !== 'string' || !HEX64.test(t[f])) fail(`${f} must be 64 lowercase hex characters`);
        }
        if (!STATES.includes(t.fromState) || !STATES.includes(t.toState)) fail('states must be CN, MCI or AD');
        const vMonth = Number(t.vMonth);
        const nextVMonth = Number(t.nextVMonth);
        if (!Number.isFinite(vMonth) || !Number.isFinite(nextVMonth) || vMonth < 0 || nextVMonth <= vMonth) {
            fail('need 0 <= vMonth < nextVMonth');
        }
        let predicted = null;
        if (t.predictedProbability !== undefined && t.predictedProbability !== null) {
            predicted = Number(t.predictedProbability);
            if (!(predicted >= 0 && predicted <= 1)) fail('predictedProbability must be in [0, 1]');
        }
        // Only whitelisted fields are kept: anything else in the payload is dropped.
        return {
            patientHash: t.patientHash,
            vMonth,
            nextVMonth,
            deltaMonths: Math.round((nextVMonth - vMonth) * 100) / 100,
            fromState: t.fromState,
            toState: t.toState,
            recordHash: t.recordHash,
            modelVersion: t.modelVersion,
            predictedProbability: predicted,
        };
    }

    async _exists(ctx, key) {
        const data = await ctx.stub.getState(key);
        return data && data.length > 0;
    }
}

module.exports = TransitionContract;
