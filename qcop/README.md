# QCOP – Unified Framework for Calibration, Decoding, and Resource-Aware Processing
### Python + qsdkpy Implementation

**Paper:** *A Unified Framework for Calibration, Decoding, and Resource-Aware Processing
in Hybrid Quantum-Classical Machine Learning* — Tunjay Akbarli (April 2026)

---

## Overview

QCOP is a closed-loop control layer for hybrid quantum-classical machine learning
on NISQ devices.

```
┌─────────────────────────────────────────────────────────────────┐
│                     QCOP Execution Loop                         │
│                                                                 │
│  ┌──────────┐   drift?   ┌─────┐   ┌─────────────────────────┐  │
│  │ Backend  │──────────▶│ SCE │──▶│  Pulse-schedule correct.│  │
│  │  (sdk)   │            └─────┘   └─────────────────────────┘  │
│  └────┬─────┘                                                   │
│       │ circuit execution                                       │
│       ▼                                                         │
│  ┌──────────┐  syndrome   ┌─────┐  soft correction              │
│  │  Counts  │────────────▶│ HSD │──────────────────▶ corrected │
│  └──────────┘             └─────┘        counts                 │
│                                              │                  │
│                                              ▼                  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │  OCL: obs ∈ ℝᴹ  ──g_φ──▶  z ∈ ℝᴷ  (K ≪ M)               │  │
│  └────────────────────────────┬──────────────────────────────┘  │
│                               ▼                                 │
│    L_hyb = α L_Q + (1−α) L_C + μ Ω_obs   →   update θ, φ        │
└─────────────────────────────────────────────────────────────────┘
```

---

## Installation

```bash
pip install numpy scipy
```

Python ≥ 3.9 is required.

---

## Package Structure

```
qcop/
├── __init__.py          – Package exports
├── backend.py           – QCOPBackend  (qsdkpy CPUQVM wrapper)
├── sce.py               – SpectralCalibrationEngine
├── hsd.py               – HierarchicalSyndromeDecoder
├── ocl.py               – ObservableCompressionLayer
├── sca.py               – StaticCircuitAnalyser
├── hybrid_loss.py       – HybridLoss  (Eq. 2–4)
├── noise_models.py      – Device-calibrated NoiseModel builders
└── vqe_circuit.py       – VQCircuit ansätze + Hamiltonian library

main_qcop_demo.py        – Full benchmark runner (CLI)
README.md
```

---

## Modules

### `QCOPBackend`

Wraps `qsdkpy.core.CPUQVM` with:
- **Device-calibrated noise models** (`NoiseModel` with `depolarizing_error`,
  `decoherence_error`, `pauli_x_error`) for superconducting, trapped-ion, and
  photonic backends (Section 3.1).
- **Resonance-frequency drift simulation** — 1/f random-walk model (Burnett et al. [4]).
- **VQE energy + gradients** via `qsdkpy.vqcircuit.VQCircuit` adjoint differentiation.
- **Surface-code syndrome extraction** — per-stabiliser 3-qubit mini-circuits
  (X/Z weight-2 stabilisers), majority-voted over `shots` repetitions.

```python
from qcop import QCOPBackend, SUPERCONDUCTING
backend = QCOPBackend(n_qubits=10, backend_type=SUPERCONDUCTING)
energy, grads = backend.vqe_energy_and_gradients(vqc, params, hamiltonian)
sv = backend.syndrome_volume(d=5, T=5, shots=512)   # shape: (5,5,5)
```

### `SpectralCalibrationEngine` (SCE)

Implements Section 2.2:
- Monitors per-qubit resonance drift: Δ_rms(t) = √(n⁻¹ Σ |ω_i − ω_i⁰|²)
- Triggers correction when Δ_rms > δ_cal = 50 kHz
- Corrections computed via a residual MLP with drift-cancellation + learned refinement
- Exposes **Theorem 2** quantities: `convergence_factor(ε)`, `predicted_speedup(ε)`

```python
from qcop import SpectralCalibrationEngine
sce = SpectralCalibrationEngine(n_qubits=10, threshold_khz=50.0)
triggered = sce.calibrate(backend)   # check + correct in one call
```

### `HierarchicalSyndromeDecoder` (HSD)

Implements Section 2.3:
- **Spatial stage**: learnable 3×3 correlation filters across the d×d syndrome patch
- **Temporal aggregation**: GRU cell over T rounds — captures leakage and measurement
  hysteresis missed by per-round MWPM
- **Soft-decision output**: correction mask ĉ ∈ [0,1]^{d×d} + scalar confidence
- **Theorem 1** bounds: `ler_bound(p_mwpm, γ, d)`, `latency_bound(τ_mwpm, β, d)`

```python
from qcop import HierarchicalSyndromeDecoder
hsd = HierarchicalSyndromeDecoder()
mask, conf = hsd.decode(syndrome_volume, return_confidence=True)
counts = hsd.apply_soft_correction(counts, mask)
```

**Theorem 1 (Decoding Efficiency Bound):**

```
p_L(HSD) ≤ p_L(MWPM) / (1 + γ d²)     γ ≈ 0.011
τ(HSD)   ≤ τ(MWPM)   / (1 + β d)       β ≈ 0.10
```

### `ObservableCompressionLayer` (OCL)

Implements Section 2.4 — maps o ∈ ℝᴹ → z ∈ ℝᴷ (K ≪ M):
- Trainable linear projection g_φ, updated jointly with circuit parameters
- Input L2-normalised for numerical stability across large energy scales
- **Theorem 3** variance bound and **Corollary 4** shot-complexity ratio

```python
from qcop import ObservableCompressionLayer
ocl = ObservableCompressionLayer(input_dim=M, output_dim=K)
z   = ocl(observable_vector)
ocl.update(dL_dz)                   # SGD step on φ with gradient clipping

# Corollary 4
ratio = ObservableCompressionLayer.sample_complexity_ratio(
    p_mwpm_L, p_hsd_L, sigma2_eps, sigma2_eps_prime, obs_norm2, delta2
)
```

### `StaticCircuitAnalyser` (SCA)

Implements Section 2.5:
- Crosstalk-sensitivity analysis on the heavy-hex connectivity graph
- Identifies gate pairs within the separation threshold δ_sep = 2
- Returns optimal logical→physical qubit mapping (greedy bin-packing)
- Resource-Aware FCFS scheduling for multi-circuit co-execution (Section 4.4)

```python
from qcop import StaticCircuitAnalyser
sca     = StaticCircuitAnalyser(sep_threshold=2, n_backend_qubits=27)
mapping = sca.optimal_qubit_mapping(n_qubits=10)
slots   = sca.schedule_fragments([fragment_gates_A, fragment_gates_B])
```

### `HybridLoss`

Implements Equations (2)–(4):

```
L_hyb(θ, φ) = α L_Q(θ) + (1−α) L_C(φ) + μ Ω_obs(θ, φ)
Ω_obs        = (1/M) Σ (⟨O_i⟩ − g_φ(x_i))²  +  ν R_shot(θ)
R_shot(θ)    = Σ_k (∂⟨O⟩/∂θ_k)² σ²_shot(θ_k)
```

Default: α = 0.6, μ = 0.1, ν = 0.05 (all paper experiments).

```python
from qcop import HybridLoss
loss_fn = HybridLoss(alpha=0.6, mu=0.1, nu=0.05)
comp    = loss_fn(energy=energy, z=z, grads_theta=grads, ocl=ocl)
print(comp)   # L_hyb=... [LQ=... LC=... Ωobs=... Rshot=...]
```

---

## Hamiltonians and Circuits

```python
from qcop.vqe_circuit import (
    hardware_efficient_ansatz,   # RY + CNOT brick-layer VQCircuit
    initial_params,              # random initial θ ∈ [−π, π]
    h2o_hamiltonian,             # H₂O, 4–12 qubits
    n2_hamiltonian,              # N₂,  up to 14 qubits
    fragment_hamiltonian,        # Challenge fragments A/B/C (Table 4)
)
from qsdkpy.hamiltonian import Hamiltonian

ham = h2o_hamiltonian(n_qubits=10)
vqc = hardware_efficient_ansatz(n_qubits=10, n_layers=2)
```

---

## Running Benchmarks

```bash
# Theorem summary (analytical)
python main_qcop_demo.py --task theorems

# Decoding benchmark: d=5, 10 trials
python main_qcop_demo.py --task decode --d 5 --seeds 10 --shots 512

# VQE benchmark: 10-qubit H₂O, 50 iterations
python main_qcop_demo.py --task vqe --n_qubits 10 --iters 50 --seeds 5

# Challenge fragments (trapped-ion)
python main_qcop_demo.py --task challenge --iters 50 --seeds 5

# All benchmarks
python main_qcop_demo.py --task all --n_qubits 6 --iters 30 --seeds 3
```

---

## QCOP Execution Loop (Listing 1 replica)

```python
import sys; sys.path.insert(0, '.')
import qcop
from qcop import (QCOPBackend, SpectralCalibrationEngine,
                  HierarchicalSyndromeDecoder, ObservableCompressionLayer,
                  StaticCircuitAnalyser, HybridLoss, SUPERCONDUCTING)
from qcop.vqe_circuit import hardware_efficient_ansatz, initial_params, h2o_hamiltonian
import numpy as np

# Setup
n_qubits   = 8
hamiltonian = h2o_hamiltonian(n_qubits)
backend    = QCOPBackend(n_qubits=n_qubits, backend_type=SUPERCONDUCTING)
sce        = SpectralCalibrationEngine(n_qubits, threshold_khz=50.0)
hsd        = HierarchicalSyndromeDecoder()
ocl        = ObservableCompressionLayer(input_dim=n_qubits, output_dim=3)
sca        = StaticCircuitAnalyser(sep_threshold=2)
loss_fn    = HybridLoss(alpha=0.6, mu=0.1, nu=0.05)
vqc        = hardware_efficient_ansatz(n_qubits, n_layers=2)
params     = initial_params(n_qubits, n_layers=2)
mapping    = sca.optimal_qubit_mapping(n_qubits)

for t in range(100):
    # Stage 1: Conditional spectral recalibration (Section 2.2)
    backend.step_drift(1)
    if sce.drift_detected(backend, threshold_khz=50.0):
        corrections = sce.compute_corrections(backend.resonance_map())
        backend.apply_pulse_corrections(corrections)

    # Stage 2: Circuit execution via qsdkpy VQCircuit
    energy, grads = backend.vqe_energy_and_gradients(vqc, params, hamiltonian)

    # Stage 3: Syndrome decoding (Section 2.3)
    syn_vol    = backend.syndrome_volume(d=3, T=3, shots=128)
    correction = hsd.decode(syn_vol)

    # Stage 4: Observable compression (Section 2.4)
    obs = np.array(grads[:n_qubits], dtype=float)
    z   = ocl(obs)

    # Stage 5: Hybrid loss + parameter update (Section 2.6)
    comp   = loss_fn(energy=energy, z=z, grads_theta=np.array(grads), ocl=ocl)
    params = [p - 0.02 * g for p, g in zip(params, grads)]
    dL_dz  = np.clip(z / (np.linalg.norm(z) + 1e-8), -1.0, 1.0)
    ocl.update(dL_dz)

    if comp.total < -80 or t % 10 == 0:
        print(f"iter {t:3d}  E={energy:.4f}  {comp}")
        if abs(energy) > 76.5:
            break
```

---

## Noise Models

Three device-calibrated profiles from the paper (Section 3.1):

| Backend         | p₂q    | T₁      | T₂     | Source         |
|-----------------|--------|---------|--------|----------------|
| Superconducting | 3.5e-3 | 120 µs  | 80 µs  | Krinner [24]   |
| Trapped-ion     | 5e-4   | > 1 s   | 100 ms | Postler [26]   |
| Photonic        | 3e-3   | 10 ms   | 5 ms   | Maring [27]    |

```python
from qcop import build_noise_model, SUPERCONDUCTING, TRAPPED_ION, PHOTONIC
nm = build_noise_model(SUPERCONDUCTING)          # default params
nm = build_noise_model(SUPERCONDUCTING, p_phys=7e-3)  # noise-strength sweep
```

---

## Theorem Reference

| Theorem | Equation | Parameters |
|---------|----------|-----------|
| 1 – Decoding Efficiency | p_L(HSD) ≤ p_L(MWPM)/(1+γd²), τ(HSD) ≤ τ(MWPM)/(1+βd) | γ≈0.011, β≈0.10 |
| 2 – Convergence Acceleration | ‖∇f̃‖² ≤ ξ(ε)‖∇f‖², ξ(ε)=1−κ(1−ε)² | κ≈0.030 |
| 3 – Observable Variance | Var[⟨O⟩] ≤ ‖O‖²/N·(1+p^dec/(1−2p^dec)) + σ²_ε'‖⟨O⟩‖² | — |
| Corollary 4 | N_baseline/N_QCOP ≥ (num)/(den) | see ocl.py |

---

## Author

Tunjay Akbarli — Independent Researcher, Baku, Azerbaijan
`tuncayakberli@gmail.com`
