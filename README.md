# Markov-chain monitoring of Alzheimer's disease progression

Summer internship project (ENIS, GI2). It models the CN → MCI → AD continuum on
ADNI data, accelerates the forecast on an FPGA, and keeps an auditable record of
confirmed transitions on Hyperledger Fabric.

```
Dataset/run_pipeline.R      ADNIMERGE2 tables -> one row per (patient, visit)      [R]
Models/alzmarkov/           models, evaluation, training, fixed-point reference   [Python]
Models/artifacts/           trained parameters (model.json) and evaluation reports
Models/web/                 Markov Console (Flask)
Models/hardware/rtl/        CTMC accelerator: ctmc_core.v + AXI4-Lite wrapper     [Verilog]
Models/hardware/tb/         testbench + golden vectors from the Python reference
Models/hardware/vivado/     non-project Vivado build script (xc7z020, 100 MHz)
Models/blockchain/          TransitionContract chaincode + Fabric Gateway client  [Node.js]
Models/tests/               pytest suite
```

## The model

Each patient's diagnosis is a state in {CN, MCI, AD}. Visits are 6 to 120 months
apart, so the model is a **continuous-time Markov chain**: the probability of
going from state r to state c in `dt` years is `P(dt) = exp(Q dt)[r, c]`. Each
transition intensity depends on the patient through
`q_rs = exp(a_rs + b_rs · x)`, where x holds age, sex, education, APOE ε4 copies,
MMSE, CDR-SB, FAQ and hippocampal volume (z-score against cognitively normal
participants, per FreeSurfer release). Parameters are fitted by maximum
likelihood on consecutive-visit pairs.

### Evaluation (5-fold cross-validation, grouped by patient)

91.6% of visit pairs keep the same diagnosis, so accuracy cannot separate models
("predict no change" already scores 91.6%). What matters is ranking the patients
who progress and the quality of the probabilities:

| Model | Log-loss ↓ | Brier ↓ | MCI→AD AUC | CN→impaired AUC |
|---|---|---|---|---|
| Next = current | 0.453 | 0.165 | 0.50 | 0.50 |
| Empirical transition matrix | 0.313 | 0.153 | 0.50 | 0.50 |
| Markov CTMC, no covariates | 0.309 | 0.152 | 0.58 | 0.60 |
| Logistic regression, hippocampus + MMSE | 0.287 | 0.147 | 0.78 | 0.64 |
| **Markov CTMC + 8 covariates** (deployed) | **0.265** | **0.138** | **0.86** | **0.69** |
| Logistic regression + 8 covariates | 0.260 | 0.137 | 0.86 | 0.70 |

10,657 transitions from 2,598 patients. Full figures, with standard deviations:
`Models/artifacts/evaluation.json`. The CTMC is deployed rather than the logistic
regression because it is consistent across horizons (P(0) = I, and
P(s + t) = P(s) P(t)), which a classifier of "next state" is not.

## The accelerator

`ctmc_core.v` computes the full 3×3 matrix `exp(Q(x) dt)` for one patient:

1. standardise the 8 covariates and form the 5 log-intensities (one multiplier);
2. `exp` via `2^(η log₂e)`: a 65-entry table of `2^f` with linear interpolation;
3. scaling and squaring: `B = Q dt / 2^s` with `‖B‖ ≤ 0.5`, a degree-10 Taylor
   series in Horner form, then `s` squarings, on a 9-multiplier 3×3 matrix unit.

Formats: inputs Q16.16, intensities Q8.24, matrices Q2.30. The RTL reproduces
`alzmarkov.hardware.ctmc_fixed` **bit for bit** on 207 test profiles; that
fixed-point model is within 1.1e-4 (probability) of the floating-point model.
One forecast takes about 234 cycles (≈2.3 µs at 100 MHz). The AXI4-Lite wrapper
exposes inputs, outputs, a cycle counter and the model's version id
(register map in `ctmc_axi_lite.v`).

## The ledger

Only **confirmed** transitions are recorded, and no clinical values go on chain:
a record holds an HMAC of the patient id, the transition, an HMAC of the
off-chain clinical record (to prove later that it was not edited), the model
version and the probability the model gave that transition. Only the
organisations named at `InitLedger` (the clinics) can write.

## Running it

Python 3.12+, R 4.x (dplyr), Node 18+, Icarus Verilog; Vivado for synthesis.
The ADNI data (ADNIMERGE2, under the ADNI Data Use Agreement) is not in the
repository and must never be committed.

```powershell
# 1. data (from the project root)
& "C:\Program Files\R\R-4.6.1\bin\Rscript.exe" Dataset/run_pipeline.R

# 2. models (from Models/)
python -m alzmarkov.evaluate     # cross-validated comparison -> artifacts/evaluation.json
python -m alzmarkov.train        # final fit -> artifacts/model.json
python web/app.py                # Markov Console on http://localhost:5000

# 3. hardware (from Models/)
python -m alzmarkov.simulate     # regenerate constants + vectors, run the RTL testbench
# in Vivado (Tcl console or batch), from Models/hardware/vivado/:  source build.tcl

# 4. ledger (Fabric test-network running, chaincode deployed as "transitioncc")
cd blockchain/gateway-client; npm install; node submit.js init '["Org1MSP"]'; cd ../..
$env:PATIENT_HASH_SALT = "<secret kept by the clinic>"
python -m alzmarkov.ledger --limit 100 --submit

# tests
python -m pytest tests
cd blockchain/chaincode/transitionContract; npm test
```

Retraining changes the model version: rerun `python -m alzmarkov.simulate` to
regenerate `ctmc_params.vh` before rebuilding the hardware.
