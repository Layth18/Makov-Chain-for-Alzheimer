'use strict';

/*
 * Connection settings shared by submit.js and clinic.js.
 *
 * Everything is configured through environment variables. The defaults match
 * fabric-samples/test-network started with certificate authorities
 * (./network.sh up createChannel -ca). A clinic deploying its own network sets
 * these to its own peer, CA and channel.
 *
 *   TEST_NETWORK    path to fabric-samples/test-network (only used for default paths)
 *   CHANNEL         mychannel              CHAINCODE    transitioncc
 *   MSP_ID          Org1MSP                ORG_DOMAIN   org1.example.com
 *   PEER_ENDPOINT   localhost:7051         PEER_HOST    peer0.org1.example.com
 *   PEER_TLS_CERT   the peer's TLS CA certificate
 *   CA_URL          https://localhost:7054 CA_NAME      ca-org1
 *   CA_TLS_CERT     the CA's TLS certificate
 *   ADMIN_MSP_DIR   msp folder of an organisation admin (for init-ledger)
 *   CA_ADMIN_USER / CA_ADMIN_PASSWORD     CA registrar (for register-doctor)
 */

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const grpc = require('@grpc/grpc-js');
const { connect, hash, signers } = require('@hyperledger/fabric-gateway');

const env = (name, fallback) => process.env[name] || fallback;

const TEST_NETWORK = env('TEST_NETWORK', path.resolve(__dirname, '..', 'fabric-samples', 'test-network'));
const ORG_DOMAIN = env('ORG_DOMAIN', 'org1.example.com');
const orgDir = path.join(TEST_NETWORK, 'organizations', 'peerOrganizations', ORG_DOMAIN);

const config = {
    channel: env('CHANNEL', 'mychannel'),
    chaincode: env('CHAINCODE', 'transitioncc'),
    mspId: env('MSP_ID', 'Org1MSP'),
    peerEndpoint: env('PEER_ENDPOINT', 'localhost:7051'),
    peerHost: env('PEER_HOST', `peer0.${ORG_DOMAIN}`),
    peerTlsCert: env('PEER_TLS_CERT', path.join(orgDir, 'peers', `peer0.${ORG_DOMAIN}`, 'tls', 'ca.crt')),
    caUrl: env('CA_URL', 'https://localhost:7054'),
    caName: env('CA_NAME', 'ca-org1'),
    caTlsCert: env('CA_TLS_CERT', path.join(TEST_NETWORK, 'organizations', 'fabric-ca', 'org1', 'ca-cert.pem')),
    adminMspDir: env('ADMIN_MSP_DIR', path.join(orgDir, 'users', `Admin@${ORG_DOMAIN}`, 'msp')),
    userMspDir: env('USER_MSP_DIR', path.join(orgDir, 'users', `User1@${ORG_DOMAIN}`, 'msp')),
    caAdminUser: env('CA_ADMIN_USER', 'admin'),
    caAdminPassword: env('CA_ADMIN_PASSWORD', 'adminpw'),
};

function firstFile(dir) {
    const files = fs.readdirSync(dir);
    if (files.length === 0) throw new Error(`No file in ${dir}`);
    return path.join(dir, files[0]);
}

// An identity read from an msp folder (signcerts + keystore).
function identityFromMsp(mspDir) {
    return {
        mspId: config.mspId,
        certificate: fs.readFileSync(firstFile(path.join(mspDir, 'signcerts')), 'utf8'),
        privateKey: fs.readFileSync(firstFile(path.join(mspDir, 'keystore')), 'utf8'),
    };
}

// Run fn(contract) with a gateway connection signed by `identity`
// ({ mspId, certificate, privateKey } as PEM strings).
async function withContract(identity, fn) {
    const client = new grpc.Client(config.peerEndpoint, grpc.credentials.createSsl(fs.readFileSync(config.peerTlsCert)), {
        'grpc.ssl_target_name_override': config.peerHost,
    });
    const gateway = connect({
        client,
        identity: { mspId: identity.mspId || config.mspId, credentials: Buffer.from(identity.certificate) },
        signer: signers.newPrivateKeySigner(crypto.createPrivateKey(identity.privateKey)),
        hash: hash.sha256,
        evaluateOptions: () => ({ deadline: Date.now() + 5000 }),
        submitOptions: () => ({ deadline: Date.now() + 30000 }),
        commitStatusOptions: () => ({ deadline: Date.now() + 60000 }),
    });
    try {
        return await fn(gateway.getNetwork(config.channel).getContract(config.chaincode));
    } finally {
        gateway.close();
        client.close();
    }
}

const decode = (bytes) => JSON.parse(Buffer.from(bytes).toString('utf8'));

async function readStdin() {
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    const text = Buffer.concat(chunks).toString('utf8').trim();
    return text ? JSON.parse(text) : {};
}

// Turn a gateway error into one readable line (the chaincode's own message when there is one).
function errorMessage(err) {
    const details = (err.details || []).map(d => d.message).filter(Boolean);
    return details.length ? details.join('; ') : (err.message || String(err));
}

module.exports = { config, identityFromMsp, withContract, decode, readStdin, errorMessage };
