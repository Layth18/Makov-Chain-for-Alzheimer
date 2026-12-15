'use strict';

/*
 * Fabric Gateway client for TransitionContract (Fabric test-network, Org1 by default).
 *
 *   node submit.js init ['["Org1MSP"]']     set the organisations allowed to write
 *   node submit.js record < records.json    submit a JSON array of transitions (batches of 50)
 *   node submit.js history <patientHash>    print a patient's recorded transitions
 *
 * Configuration: see fabric.js. With a ledger initialised for doctors only
 * (InitLedger default), writes from this script are refused: use clinic.js, or
 * initialise with writerRoles '[]' for a bulk historical import.
 */

const { config, identityFromMsp, withContract: withIdentity, decode, readStdin, errorMessage } = require('./fabric');

const BATCH_SIZE = 50;

// submit.js acts as the organisation's User1 (historical import); doctors use clinic.js.
const withContract = (fn) => withIdentity(identityFromMsp(config.userMspDir), fn);

async function main() {
    const [command, arg] = process.argv.slice(2);

    if (command === 'init') {
        const result = await withContract(c => c.submitTransaction('InitLedger', arg || '["Org1MSP"]', '[]'));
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
    console.error(errorMessage(err));
    process.exitCode = 1;
});
