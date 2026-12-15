-- Clinic station database (PostgreSQL 14+).
-- The full clinical record lives here, on the clinic's own server. The Fabric
-- ledger only receives fingerprints (record_hash) and diagnoses, never these values.

CREATE TABLE IF NOT EXISTS doctors (
    username        TEXT PRIMARY KEY,           -- Fabric CA enrollment id
    certificate     TEXT,                       -- last enrolment certificate (public)
    first_login     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS patients (
    id              SERIAL PRIMARY KEY,
    code            TEXT NOT NULL UNIQUE,       -- the clinic's patient number
    full_name       TEXT NOT NULL,
    birth_date      DATE NOT NULL,
    female          BOOLEAN NOT NULL,
    education_years SMALLINT NOT NULL CHECK (education_years BETWEEN 0 AND 30),
    apoe4           SMALLINT CHECK (apoe4 BETWEEN 0 AND 2),      -- NULL: not genotyped
    enrolled_on     DATE NOT NULL,              -- month 0 of the follow-up
    created_by      TEXT NOT NULL REFERENCES doctors(username),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS visits (
    id              SERIAL PRIMARY KEY,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    visit_date      DATE NOT NULL,
    v_month         NUMERIC(7, 2) NOT NULL CHECK (v_month >= 0),   -- months since enrolment
    diagnosis       TEXT NOT NULL CHECK (diagnosis IN ('CN', 'MCI', 'AD')),
    age             NUMERIC(5, 1) NOT NULL,
    mmse            SMALLINT CHECK (mmse BETWEEN 0 AND 30),
    cdrsb           NUMERIC(3, 1) CHECK (cdrsb BETWEEN 0 AND 18),
    faq             SMALLINT CHECK (faq BETWEEN 0 AND 30),
    hippo_z         NUMERIC(4, 2) CHECK (hippo_z BETWEEN -6 AND 6),
    notes           TEXT NOT NULL DEFAULT '',
    doctor          TEXT NOT NULL REFERENCES doctors(username),
    -- what the model, given the previous visit, gave this diagnosis beforehand
    predicted_probability DOUBLE PRECISION,
    model_version   CHAR(64) NOT NULL,
    record_hash     CHAR(64) NOT NULL,          -- HMAC of the canonical record (see clinic/records.py)
    ledger_status   TEXT NOT NULL DEFAULT 'pending' CHECK (ledger_status IN ('pending', 'recorded', 'failed')),
    ledger_tx_id    TEXT,
    ledger_error    TEXT,
    ledger_at       TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (patient_id, v_month)
);
CREATE INDEX IF NOT EXISTS visits_patient ON visits (patient_id, v_month);

CREATE TABLE IF NOT EXISTS forecasts (
    id              SERIAL PRIMARY KEY,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    visit_id        INTEGER NOT NULL REFERENCES visits(id),   -- the visit the forecast starts from
    horizon_months  NUMERIC(6, 2) NOT NULL,
    from_state      TEXT NOT NULL,
    probabilities   JSONB NOT NULL,             -- {"CN": p, "MCI": p, "AD": p}
    backend         TEXT NOT NULL,              -- fpga-simulation, fpga-board, software
    cycles          INTEGER,
    model_version   CHAR(64) NOT NULL,
    doctor          TEXT NOT NULL REFERENCES doctors(username),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
