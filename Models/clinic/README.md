# Clinic station

One application that ties the project together for a doctor:

```
 doctor ──sign in──▶ Fabric CA (username + password → certificate with role=doctor)
   │
   ├─ Predict ──────▶ CTMC accelerator (AXI4-Lite registers; RTL simulation when no board)
   │                     └─ result stored with cycles, backend and model version
   │
   └─ Record visit ─▶ PostgreSQL (full clinical record)
                         └─ HMAC fingerprint ──▶ Fabric ledger, RecordVisit, signed by the doctor
                                                  └─ transition from the previous visit, with the
                                                     probability the model gave it beforehand
      Verify ───────▶ recompute the fingerprint from the database, compare with the ledger
```

* **What the ledger holds:** for each visit, the HMAC of the patient number,
  the visit month, the diagnosis and the HMAC of the full record. It also holds
  the model version and the doctor who signed it. The ledger records each
  transition between consecutive visits by itself, reading the earlier diagnosis
  from its own state. It holds no clinical values.
* **What stays in the database:** names, dates and scores. Visits cannot be
  edited through the station. Any edit made directly in the database is caught
  by Verify.
* **When the ledger is down:** the visit is still saved, as "pending". "Send to
  ledger" anchors the waiting visits later, in order.
* **When the accelerator is unavailable:** forecasts are computed in software,
  and the page says so.

The Markov Console at `/` stays public. The clinic pages under `/clinic` need a
doctor's sign-in.

## Development setup (mock data only)

You need:
* Docker
* WSL or Linux with the Fabric 2.5 and Fabric CA 1.5 binaries (`FABRIC_BIN`, by
  default `~/fabric-samples/bin`)
* Node 18+
* Python with `psycopg[binary]`
* Icarus Verilog, for the chip simulation

```powershell
# 1. Fabric test network with CAs + chaincode (in WSL / Linux)
wsl bash Models/blockchain/clinic-network.sh up

# 2. gateway client
cd Models/blockchain/gateway-client; npm install; cd ../..

# 3. database, ledger initialisation, mock doctors and mock patients (from Models/)
python -m clinic.setup_dev

# 4. web app (from Models/)
python web/app.py        # http://localhost:5000/clinic ; set PORT if 5000 is taken
```

`setup_dev` writes two files, both git-ignored:
* `clinic/.env`, with random development secrets;
* `clinic/dev-credentials.txt`, with the mock doctor accounts.

It creates synthetic patients (`MOCK-0001`, ...) with random scores. Their
progression is drawn from the model, and each visit goes through the normal
path: database, then fingerprint, then ledger. No ADNI or real patient data
is used.

Tests: `python -m pytest tests/test_clinic.py`. They use PostgreSQL in a
throw-away schema and an in-memory stand-in for the ledger.

## Deploying in a real clinic

This repository is a working template, not a certified medical device. The
clinic, with its IT and data-protection officer, must provide the following.

1. **PostgreSQL on the clinic's own server.**
   * Use encrypted disks and TLS (`sslmode=verify-full` in `DATABASE_URL`).
   * Give the application a database user restricted to the four tables.
   * Run regular, tested backups.
   * Never use the development `docker-compose.yml` for this.
2. **Its own Fabric network.**
   * Who runs it: a consortium of clinics or a health authority, with at least
     one peer per organisation and a Raft ordering service.
   * Each organisation runs its own CA, with an HSM for the CA keys. Do not use
     the `admin:adminpw` registrar of the test network.
   * Deploy `chaincode/transitionContract`, then call `InitLedger` once with
     the writing organisations and the `doctor` role.
   * Point the station at it with the variables listed in
     `blockchain/gateway-client/fabric.js`: `PEER_ENDPOINT`, `CA_URL`,
     the TLS certificates, `MSP_ID`, `CHANNEL`.
3. **Doctor accounts.**
   * For each doctor, run `node clinic.js register-doctor <username>`, give the
     one-time password through a separate channel, and keep a revocation
     procedure (`fabric-ca-client revoke`) for leavers.
   * Signing in enrols a fresh certificate each time. The certificate and key
     stay in the web server's memory for the session only.
   * A larger deployment can keep keys in a hardware token, using the Fabric
     PKCS#11 signer instead of the in-memory one.
4. **Secrets in a secret manager, not in `.env`:** `PATIENT_HASH_SALT`,
   `CLINIC_SECRET_KEY` and the database password.
   * `PATIENT_HASH_SALT` must be backed up: without it, existing fingerprints
     can no longer be verified. It must never leave the clinic: with it,
     ledger entries can be linked to patients.
5. **The web server.**
   * Run it behind a production WSGI server (gunicorn or waitress) and an HTTPS
     reverse proxy, with `SESSION_COOKIE_SECURE=1`.
   * Never run it with `FLASK_DEBUG=1`.
   * Keep it on the clinic's internal network only, and add rate limiting on
     sign-in at the proxy.
6. **The accelerator.** With a Zynq board, replace `SimulatedChip` in
   `alzmarkov/chip.py` with a backend that writes the same AXI4-Lite registers
   (PYNQ `MMIO` or `/dev/mem`). The station checks the chip's `MODEL_ID`
   against the deployed model and refuses a mismatch.
7. **Regulation.** A tool that informs diagnosis is a medical device in most
   jurisdictions (EU MDR, FDA SaMD), and patient data falls under GDPR or HIPAA
   and local law (Tunisia: loi organique 2004-63). The model was trained on
   ADNI, a research cohort, so it needs validation on the clinic's own
   population before clinical use.
