'use strict';

/*
 * TransitionContract: an audit trail of clinical visits and confirmed disease-state transitions.
 *
 * What goes on the ledger, and what does not:
 *   - patientHash: HMAC-SHA256 of the patient id under a key that never leaves the clinic
 *   - visits: the confirmed diagnosis at a visit month, and recordHash, the HMAC of the
 *     full off-chain visit record (scores, MRI ...). The record itself stays in the
 *     clinic's database; the hash proves later that it was not altered. No clinical
 *     values are written on chain, so the ledger, which every peer replicates and
 *     nobody can erase, holds no health data.
 *   - transitions: fromState -> toState between two consecutive visits. When recorded
 *     through RecordVisit, fromState is read from the previous visit already on the
 *     ledger, not taken from the client.
 *   - modelVersion + predictedProbability: what the deployed model said beforehand,
 *     so the model's track record can be audited.
 *
 * Who may write: identities of the organisations listed at initialisation (the
 * clinics) whose certificate carries one of the allowed roles (attribute "role",
 * e.g. "doctor", issued by the clinic's CA). Each record keeps the writer's
 * enrollment id, so every entry is attributable to one doctor. Any channel member
 * may read. Timestamps come from the transaction, not from the client.
 */

const { Contract } = require('fabric-contract-api');

const STATES = ['CN', 'MCI', 'AD'];
const HEX64 = /^[0-9a-f]{64}$/;
const CONFIG_KEY = 'config~writers';

class TransitionContract extends Contract {

    constructor() {
        super('TransitionContract');
    }

    // writerMSPs: JSON array of MSP ids allowed to write, e.g. '["Org1MSP"]'
    // writerRoles: JSON array of certificate "role" attributes allowed to write;
    //              '[]' means any identity of those organisations.
    async InitLedger(ctx, writerMSPs = '["Org1MSP"]', writerRoles = '["doctor"]') {
        const existing = await ctx.stub.getState(CONFIG_KEY);
        if (existing && existing.length > 0) {
            throw new Error('Ledger already initialised');
        }
        const msps = JSON.parse(writerMSPs);
        const roles = JSON.parse(writerRoles);
        const isStringArray = (a) => Array.isArray(a) && a.every(w => typeof w === 'string' && w.length > 0);
        if (!isStringArray(msps) || msps.length === 0) {
            throw new Error('writerMSPs must be a non-empty JSON array of MSP ids');
        }
        if (!isStringArray(roles)) {
            throw new Error('writerRoles must be a JSON array of role names');
        }
        const config = { msps, roles };
        await ctx.stub.putState(CONFIG_KEY, Buffer.from(JSON.stringify(config)));
        return JSON.stringify(config);
    }

    // ---- visits -----------------------------------------------------------------

    // payload: { patientHash, vMonth, diagnosis, recordHash, modelVersion,
    //            previousVMonth (omit for a patient's first visit),
    //            predictedProbability (model's probability of this diagnosis, optional) }
    async RecordVisit(ctx, payloadJSON) {
        const writer = await this._requireWriter(ctx);
        const visit = this._validateVisit(JSON.parse(payloadJSON));

        const key = this._visitKey(ctx, visit.patientHash, visit.vMonth);
        if (await this._exists(ctx, key)) {
            throw new Error(`Visit already recorded for this patient at month ${visit.vMonth}`);
        }

        const visits = await this._patientVisits(ctx, visit.patientHash);
        const latest = visits.length ? visits[visits.length - 1] : null;
        let transition = null;

        if (visit.previousVMonth === null) {
            if (latest) {
                throw new Error(`Patient already has visits (latest at month ${latest.vMonth}): give previousVMonth`);
            }
        } else {
            if (!latest || latest.vMonth !== visit.previousVMonth) {
                throw new Error('previousVMonth must be the latest visit recorded for this patient');
            }
            if (visit.vMonth <= latest.vMonth) {
                throw new Error('a visit must come after the previous one');
            }
            transition = await this._putTransition(ctx, writer, {
                patientHash: visit.patientHash,
                vMonth: latest.vMonth,
                nextVMonth: visit.vMonth,
                fromState: latest.diagnosis,          // from the ledger, not from the client
                toState: visit.diagnosis,
                recordHash: latest.recordHash,         // the record the forecast was made from
                modelVersion: visit.modelVersion,
                predictedProbability: visit.predictedProbability,
            });
        }

        const record = { docType: 'visit', ...visit, ...this._stamp(ctx, writer) };
        await ctx.stub.putState(key, Buffer.from(JSON.stringify(record)));
        return JSON.stringify({ visit: record, transition });
    }

    async GetVisit(ctx, patientHash, vMonth) {
        const data = await ctx.stub.getState(this._visitKey(ctx, patientHash, Number(vMonth)));
        if (!data || data.length === 0) {
            throw new Error(`No visit found for ${patientHash} at month ${vMonth}`);
        }
        return data.toString('utf8');
    }

    async QueryPatientVisits(ctx, patientHash) {
        return JSON.stringify(await this._patientVisits(ctx, patientHash));
    }

    // Check an off-chain visit record against the hash stored on chain.
    async VerifyVisit(ctx, patientHash, vMonth, recordHash) {
        const stored = JSON.parse(await this.GetVisit(ctx, patientHash, vMonth));
        return JSON.stringify({
            match: stored.recordHash === recordHash,
            stored: stored.recordHash,
            recordedByUser: stored.recordedByUser,
            txId: stored.txId,
            timestamp: stored.timestamp,
        });
    }

    // ---- transitions recorded directly (e.g. import of historical follow-up) -----

    async RecordTransition(ctx, payloadJSON) {
        const writer = await this._requireWriter(ctx);
        const record = await this._putTransition(ctx, writer, this._validateTransition(JSON.parse(payloadJSON)));
        return JSON.stringify(record);
    }

    // Batch submission: each item succeeds or fails on its own; one transaction overall.
    async RecordTransitionsBatch(ctx, payloadArrayJSON) {
        const writer = await this._requireWriter(ctx);
        const items = JSON.parse(payloadArrayJSON);
        if (!Array.isArray(items)) {
            throw new Error('Expected a JSON array of transitions');
        }
        const results = [];
        for (const item of items) {
            try {
                const r = await this._putTransition(ctx, writer, this._validateTransition(item));
                results.push({ ok: true, record: r });
            } catch (err) {
                results.push({ ok: false, error: err.message, patientHash: item && item.patientHash });
            }
        }
        return JSON.stringify(results);
    }

    async QueryPatientHistory(ctx, patientHash) {
        const results = await this._range(ctx, 'transition', [patientHash]);
        results.sort((a, b) => a.vMonth - b.vMonth);
        return JSON.stringify(results);
    }

    async GetTransition(ctx, patientHash, vMonth, nextVMonth) {
        const key = ctx.stub.createCompositeKey('transition', [patientHash, String(Number(vMonth)), String(Number(nextVMonth))]);
        const data = await ctx.stub.getState(key);
        if (!data || data.length === 0) {
            throw new Error(`No transition found for ${patientHash} at ${vMonth}->${nextVMonth}`);
        }
        return data.toString('utf8');
    }

    // Check an off-chain clinical record against the hash stored with a transition.
    async VerifyRecord(ctx, patientHash, vMonth, nextVMonth, recordHash) {
        const stored = JSON.parse(await this.GetTransition(ctx, patientHash, vMonth, nextVMonth));
        return JSON.stringify({ match: stored.recordHash === recordHash, stored: stored.recordHash });
    }

    // ---- helpers ---------------------------------------------------------------

    async _requireWriter(ctx) {
        const data = await ctx.stub.getState(CONFIG_KEY);
        if (!data || data.length === 0) {
            throw new Error('Ledger not initialised: call InitLedger first');
        }
        let config = JSON.parse(data.toString('utf8'));
        if (Array.isArray(config)) config = { msps: config, roles: [] };   // ledgers initialised by v2

        const msp = ctx.clientIdentity.getMSPID();
        if (!config.msps.includes(msp)) {
            throw new Error(`Organisation ${msp} is not allowed to record transitions`);
        }
        const role = ctx.clientIdentity.getAttributeValue('role');
        if (config.roles.length > 0 && !config.roles.includes(role)) {
            throw new Error(`Identity role "${role || 'none'}" is not allowed to record: need ${config.roles.join(' or ')}`);
        }
        return { msp, user: ctx.clientIdentity.getAttributeValue('hf.EnrollmentID') || null, role: role || null };
    }

    _stamp(ctx, writer) {
        return {
            recordedBy: writer.msp,
            recordedByUser: writer.user,
            txId: ctx.stub.getTxID(),
            // the proposal's timestamp: identical on every endorsing peer, unlike Date.now()
            timestamp: ctx.stub.getDateTimestamp().toISOString(),
        };
    }

    async _putTransition(ctx, writer, t) {
        const key = ctx.stub.createCompositeKey('transition', [t.patientHash, String(t.vMonth), String(t.nextVMonth)]);
        if (await this._exists(ctx, key)) {
            throw new Error(`Transition already recorded for key ${key}`);
        }
        const record = {
            docType: 'transition', ...t,
            deltaMonths: Math.round((t.nextVMonth - t.vMonth) * 100) / 100,
            ...this._stamp(ctx, writer),
        };
        await ctx.stub.putState(key, Buffer.from(JSON.stringify(record)));
        return record;
    }

    _visitKey(ctx, patientHash, vMonth) {
        return ctx.stub.createCompositeKey('visit', [patientHash, String(vMonth)]);
    }

    async _patientVisits(ctx, patientHash) {
        const visits = await this._range(ctx, 'visit', [patientHash]);
        return visits.sort((a, b) => a.vMonth - b.vMonth);
    }

    async _range(ctx, type, attrs) {
        const iterator = await ctx.stub.getStateByPartialCompositeKey(type, attrs);
        const results = [];
        let res = await iterator.next();
        while (!res.done) {
            if (res.value && res.value.value.toString()) {
                results.push(JSON.parse(res.value.value.toString('utf8')));
            }
            res = await iterator.next();
        }
        await iterator.close();
        return results;
    }

    _checkCommon(t, fail) {
        if (typeof t !== 'object' || t === null) fail('payload must be an object');
        for (const f of ['patientHash', 'recordHash', 'modelVersion']) {
            if (typeof t[f] !== 'string' || !HEX64.test(t[f])) fail(`${f} must be 64 lowercase hex characters`);
        }
        let predicted = null;
        if (t.predictedProbability !== undefined && t.predictedProbability !== null) {
            predicted = Number(t.predictedProbability);
            if (!(predicted >= 0 && predicted <= 1)) fail('predictedProbability must be in [0, 1]');
        }
        return predicted;
    }

    _month(value, name, fail) {
        const m = Number(value);
        if (!Number.isFinite(m) || m < 0 || m > 1200) fail(`${name} must be a number of months between 0 and 1200`);
        return Math.round(m * 100) / 100;
    }

    _validateVisit(t) {
        const fail = (msg) => { throw new Error(`Invalid visit: ${msg}`); };
        const predicted = this._checkCommon(t, fail);
        if (!STATES.includes(t.diagnosis)) fail('diagnosis must be CN, MCI or AD');
        const vMonth = this._month(t.vMonth, 'vMonth', fail);
        const previous = (t.previousVMonth === undefined || t.previousVMonth === null)
            ? null : this._month(t.previousVMonth, 'previousVMonth', fail);
        // Only whitelisted fields are kept: anything else in the payload is dropped.
        return {
            patientHash: t.patientHash,
            vMonth,
            previousVMonth: previous,
            diagnosis: t.diagnosis,
            recordHash: t.recordHash,
            modelVersion: t.modelVersion,
            predictedProbability: predicted,
        };
    }

    _validateTransition(t) {
        const fail = (msg) => { throw new Error(`Invalid transition: ${msg}`); };
        const predicted = this._checkCommon(t, fail);
        if (!STATES.includes(t.fromState) || !STATES.includes(t.toState)) fail('states must be CN, MCI or AD');
        const vMonth = Number(t.vMonth);
        const nextVMonth = Number(t.nextVMonth);
        if (!Number.isFinite(vMonth) || !Number.isFinite(nextVMonth) || vMonth < 0 || nextVMonth <= vMonth) {
            fail('need 0 <= vMonth < nextVMonth');
        }
        // Only whitelisted fields are kept: anything else in the payload is dropped.
        return {
            patientHash: t.patientHash,
            vMonth,
            nextVMonth,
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
