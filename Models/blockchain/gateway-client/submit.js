'use strict';

/*
 * Fabric Gateway client for TransitionContract (Fabric test-network, Org1 by default).
 *
 *   node submit.js init ['["Org1MSP"]']     set the organisations allowed to write
 *   node submit.js record < records.json    submit a JSON array of transitions (batches of 50)
 *   node submit.js history <patientHash>    print a patient's recorded transitions
 *
 * Configuration (environment variables, defaults match fabric-samples/test-network):
 *   TEST_NETWORK   path to fabric-samples/test-network
 *   CHANNEL        mychannel          CHAINCODE   transitioncc
 *   MSP_ID         Org1MSP            ORG_DOMAIN  org1.example.com
 *   PEER_ENDPOINT  localhost:7051     PEER_HOST   peer0.org1.example.com
 */

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const grpc = require('@grpc/grpc-js');
const { connect, hash, signers } = require('@hyperledger/fabric-gateway');

const env = (name, fallback) => process.env[name] || fallback;
const TEST_NETWORK = env('TEST_NETWORK', path.resolve(__dirname, '..', 'fabric-samples', 'test-network'));
const CHANNEL = env('CHANNEL', 'mychannel');
const CHAINCODE = env('CHAINCODE', 'transitioncc');
const MSP_ID = env('MSP_ID', 'Org1MSP');
const ORG_DOMAIN = env('ORG_DOMAIN', 'org1.example.com');
const PEER_ENDPOINT = env('PEER_ENDPOINT', 'localhost:7051');
const PEER_HOST = env('PEER_HOST', `peer0.${ORG_DOMAIN}`);
const BATCH_SIZE = 50;

const orgDir = path.join(TEST_NETWORK, 'organizations', 'peerOrganizations', ORG_DOMAIN);
const userMsp = path.join(orgDir, 'users', `User1@${ORG_DOMAIN}`, 'msp');

function firstFile(dir) {
    const files = fs.readdirSync(dir);
    if (files.length === 0) throw new Error(`No file in ${dir}`);
    return path.join(dir, files[0]);
}

async function withContract(fn) {
    const tlsCert = fs.readFileSync(path.join(orgDir, 'peers', PEER_HOST, 'tls', 'ca.crt'));
    const client = new grpc.Client(PEER_ENDPOINT, grpc.credentials.createSsl(tlsCert), {
        'grpc.ssl_target_name_override': PEER_HOST,
    });
    const gateway = connect({
        client,
        identity: { mspId: MSP_ID, credentials: fs.readFileSync(firstFile(path.join(userMsp, 'signcerts'))) },
        signer: signers.newPrivateKeySigner(crypto.createPrivateKey(fs.readFileSync(firstFile(path.join(userMsp, 'keystore'))))),
        hash: hash.sha256,
        evaluateOptions: () => ({ deadline: Date.now() + 5000 }),
        submitOptions: () => ({ deadline: Date.now() + 30000 }),
        commitStatusOptions: () => ({ deadline: Date.now() + 60000 }),
    });
    try {
        return await fn(gateway.getNetwork(CHANNEL).getContract(CHAINCODE));
    } finally {
        gateway.close();
        client.close();
    }
}

const decode = (bytes) => JSON.parse(Buffer.from(bytes).toString('utf8'));

async function readStdin() {
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

async function main() {
    const [command, arg] = process.argv.slice(2);

    if (command === 'init') {
        const result = await withContract(c => c.submitTransaction('InitLedger', arg || '["Org1MSP"]'));
        console.log('writers:', decode(result));
    } else if (command === 'record') {
        const records = await readStdin();
        let ok = 0, failed = 0;
        await withContract(async (contract) => {
            for (let i = 0; i < records.length; i += BATCH_SIZE) {
                const batch = records.slice(i, i + BATCH_SIZE);
                const results = decode(await contract.submitTransaction('RecordTransitionsBatch', JSON.stringify(batch)));
                for (const r of results) {
                    if (r.ok) ok += 1;
                    else { failed += 1; console.error(`rejected ${r.patientHash}: ${r.error}`); }
                }
            }
        });
        console.log(JSON.stringify({ submitted: records.length, recorded: ok, rejected: failed }));
        if (failed > 0) process.exitCode = 2;
    } else if (command === 'history' && arg) {
        console.log(JSON.stringify(decode(await withContract(c => c.evaluateTransaction('QueryPatientHistory', arg))), null, 2));
    } else {
        console.error('usage: node submit.js init [writersJSON] | record < records.json | history <patientHash>');
        process.exitCode = 1;
    }
}

main().catch((err) => {
    console.error(err.message || err);
    if (err.details) console.error(JSON.stringify(err.details));
    process.exitCode = 1;
});
