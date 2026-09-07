'use strict';

const { Contract } = require('fabric-contract-api');

class TransitionContract extends Contract {

    async InitLedger(ctx) {
        return;
    }

    // record a single patient state transition
    // payload fields match patient_transitions_pairs.csv exactly
    async RecordTransition(ctx, payloadJSON) {
        const t = JSON.parse(payloadJSON);

        const required = [
            'patientHash', 'vMonth', 'nextVMonth', 'deltaMonths',
            'fromState', 'toState', 'modelVersionHash', 'timestamp'
        ];
        for (const f of required) {
            if (t[f] === undefined || t[f] === null) {
                throw new Error(`Missing required field: ${f}`);
            }
        }

        const key = ctx.stub.createCompositeKey('transition', [
            t.patientHash, String(t.vMonth), String(t.nextVMonth)
        ]);

        const exists = await this._exists(ctx, key);
        if (exists) {
            throw new Error(`Transition already recorded for key ${key}`);
        }

        const record = {
            docType: 'transition',
            patientHash: t.patientHash,
            vMonth: t.vMonth,
            nextVMonth: t.nextVMonth,
            deltaMonths: t.deltaMonths,
            fromState: t.fromState,
            toState: t.toState,
            mmse: t.mmse ?? null,
            hippocampus: t.hippocampus ?? null,
            modelVersionHash: t.modelVersionHash,
            modelAccuracy: t.modelAccuracy ?? null,
            predictionSource: t.predictionSource || 'software',
            timestamp: t.timestamp
        };

        await ctx.stub.putState(key, Buffer.from(JSON.stringify(record)));
        return JSON.stringify(record);
    }

    // batch submit — avoids one transaction per row for large exports
    async RecordTransitionsBatch(ctx, payloadArrayJSON) {
        const items = JSON.parse(payloadArrayJSON);
        const results = [];
        for (const item of items) {
            try {
                const r = await this.RecordTransition(ctx, JSON.stringify(item));
                results.push({ ok: true, record: JSON.parse(r) });
            } catch (err) {
                results.push({ ok: false, error: err.message, item });
            }
        }
        return JSON.stringify(results);
    }

    async QueryPatientHistory(ctx, patientHash) {
        const iterator = await ctx.stub.getStateByPartialCompositeKey(
            'transition', [patientHash]
        );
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
        const key = ctx.stub.createCompositeKey('transition', [
            patientHash, String(vMonth), String(nextVMonth)
        ]);
        const data = await ctx.stub.getState(key);
        if (!data || data.length === 0) {
            throw new Error(`No transition found for ${patientHash} at ${vMonth}->${nextVMonth}`);
        }
        return data.toString('utf8');
    }

    async _exists(ctx, key) {
        const data = await ctx.stub.getState(key);
        return data && data.length > 0;
    }
}

module.exports = TransitionContract;