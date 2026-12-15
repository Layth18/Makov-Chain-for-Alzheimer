'use strict';

/*
 * Clinic-side Fabric operations, called by the clinic web app (Models/clinic).
 * Secrets (passwords, private keys) travel through stdin, never through arguments
 * or environment variables, so they do not appear in process listings.
 *
 * Doctor operations (stdin JSON, stdout JSON):
 *   enroll           {username, password}                      -> {mspId, certificate, privateKey, enrollmentId, role}
 *   record-visit     {identity, visit}                         -> {visit, transition}
 *   verify-visit     {identity, patientHash, vMonth, recordHash} -> {match, stored, ...}
 *   patient-visits   {identity, patientHash}                   -> [visits]
 *
 * Clinic IT operations:
 *   init-ledger [mspsJSON] [rolesJSON]    as the organisation admin; default '["Org1MSP"]' '["doctor"]'
 *   register-doctor <username>            registers a doctor at the CA with role=doctor,
 *                                         prints the one-time password to give to the doctor
 *
 * On failure: exit code 1 and {"error": "..."} on stdout.
 */

const fs = require('node:fs');
const crypto = require('node:crypto');
const FabricCAServices = require('fabric-ca-client');
const { User } = require('fabric-common');
const { config, identityFromMsp, withContract, decode, readStdin, errorMessage } = require('./fabric');

function caClient() {
    const tls = { trustedRoots: [fs.readFileSync(config.caTlsCert, 'utf8')], verify: true };
    return new FabricCAServices(config.caUrl, tls, config.caName);
}

// The attribute values are carried in the certificate as JSON (fabric-ca extension).
function certificateAttributes(certificatePem) {
    const cert = new crypto.X509Certificate(certificatePem);
    const raw = cert.raw.toString('latin1');
    const start = raw.indexOf('{"attrs":');
    if (start < 0) return {};
    let depth = 0;
    for (let i = start; i < raw.length; i++) {
        if (raw[i] === '{') depth++;
        if (raw[i] === '}' && --depth === 0) return JSON.parse(raw.slice(start, i + 1)).attrs;
    }
    return {};
}

function requireIdentity(input) {
    const id = input.identity;
    if (!id || !id.certificate || !id.privateKey) throw new Error('missing identity');
    return id;
}

const commands = {
    async enroll(input) {
        if (!input.username || !input.password) throw new Error('username and password are required');
        const enrollment = await caClient().enroll({ enrollmentID: input.username, enrollmentSecret: input.password });
        const attrs = certificateAttributes(enrollment.certificate);
        return {
            mspId: config.mspId,
            certificate: enrollment.certificate,
            privateKey: enrollment.key.toBytes(),
            enrollmentId: attrs['hf.EnrollmentID'] || input.username,
            role: attrs.role || null,
        };
    },

    async 'record-visit'(input) {
        const identity = requireIdentity(input);
        return decode(await withContract(identity, c => c.submitTransaction('RecordVisit', JSON.stringify(input.visit))));
    },

    async 'verify-visit'(input) {
        const identity = requireIdentity(input);
        return decode(await withContract(identity, c => c.evaluateTransaction(
            'VerifyVisit', input.patientHash, String(input.vMonth), input.recordHash)));
    },

    async 'patient-visits'(input) {
        const identity = requireIdentity(input);
        return decode(await withContract(identity, c => c.evaluateTransaction('QueryPatientVisits', input.patientHash)));
    },

    async 'init-ledger'(_input, args) {
        const msps = args[0] || `["${config.mspId}"]`;
        const roles = args[1] || '["doctor"]';
        return decode(await withContract(identityFromMsp(config.adminMspDir), c => c.submitTransaction('InitLedger', msps, roles)));
    },

    async 'register-doctor'(_input, args) {
        const username = args[0];
        if (!username || !/^[a-z0-9._-]{3,40}$/.test(username)) {
            throw new Error('give a username of 3-40 lowercase letters, digits, dots, dashes or underscores');
        }
        const ca = caClient();
        const admin = await ca.enroll({ enrollmentID: config.caAdminUser, enrollmentSecret: config.caAdminPassword });
        const registrar = User.createUser(config.caAdminUser, '', config.mspId, admin.certificate, admin.key.toBytes());
        const secret = crypto.randomBytes(12).toString('base64url');
        await ca.register({
            enrollmentID: username,
            enrollmentSecret: secret,
            role: 'client',
            affiliation: process.env.DOCTOR_AFFILIATION || 'org1.department1',
            maxEnrollments: -1,
            attrs: [{ name: 'role', value: 'doctor', ecert: true }],
        }, registrar);
        return { username, password: secret };
    },
};

async function main() {
    const [command, ...args] = process.argv.slice(2);
    if (!commands[command]) {
        throw new Error(`unknown command "${command}": ${Object.keys(commands).join(', ')}`);
    }
    const needsInput = !['init-ledger', 'register-doctor'].includes(command);
    const input = needsInput ? await readStdin() : {};
    process.stdout.write(JSON.stringify(await commands[command](input, args)) + '\n');
}

main().catch((err) => {
    process.stdout.write(JSON.stringify({ error: errorMessage(err) }) + '\n');
    process.exitCode = 1;
});
