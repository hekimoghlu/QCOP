"""
noise_models.py – Device-calibrated noise models for qsdkpy.

Three backend profiles from the paper (Section 3.1):
  SUPERCONDUCTING  – Krinner et al. [24]: p2q=3.5e-3, T1=120µs, T2=80µs
  TRAPPED_ION      – Postler et al. [26]: p2q=5e-4,  T1>1s
  PHOTONIC         – Maring et al.  [27]: effective photon-loss model

All times in nanoseconds so decoherence_error() receives consistent units.
"""

from qsdkpy.core import (
    NoiseModel,
    depolarizing_error,
    decoherence_error,
    pauli_x_error,
    GateType,
)

# ── backend profile constants ───────────────────────────────────────────────

SUPERCONDUCTING = "superconducting"
TRAPPED_ION     = "trapped_ion"
PHOTONIC        = "photonic"

# ── hardware characterisation parameters ────────────────────────────────────

_PARAMS = {
    SUPERCONDUCTING: dict(
        p2q      = 3.5e-3,     # two-qubit gate error rate
        p1q      = 1e-4,       # single-qubit gate error rate
        T1_ns    = 120_000,    # T1 relaxation time (ns)
        T2_ns    = 80_000,     # T2 dephasing time  (ns)
        t2q_ns   = 50,         # two-qubit gate duration (ns)
        t1q_ns   = 20,         # single-qubit gate duration (ns)
        p_readout= 1.8e-2,     # readout assignment error
    ),
    TRAPPED_ION: dict(
        p2q      = 5e-4,
        p1q      = 1e-5,
        T1_ns    = 1_000_000_000,  # T1 > 1 s (effectively infinite)
        T2_ns    = 100_000_000,    # T2 ~ 100 ms
        t2q_ns   = 300,
        t1q_ns   = 10,
        p_readout= 1e-3,
    ),
    PHOTONIC: dict(
        p2q      = 3e-3,       # effective from photon loss
        p1q      = 1e-4,
        T1_ns    = 10_000_000,
        T2_ns    = 5_000_000,
        t2q_ns   = 100,
        t1q_ns   = 10,
        p_readout= 5e-3,
    ),
}


def get_params(backend: str) -> dict:
    """Return hardware characterisation parameters for *backend*."""
    if backend not in _PARAMS:
        raise ValueError(f"Unknown backend '{backend}'. "
                         f"Choose from {list(_PARAMS.keys())}")
    return dict(_PARAMS[backend])


def build_noise_model(
    backend: str = SUPERCONDUCTING,
    p_phys: float | None = None,
) -> NoiseModel:
    """
    Build a qsdkpy NoiseModel for *backend*.

    Parameters
    ----------
    backend : str
        One of SUPERCONDUCTING, TRAPPED_ION, PHOTONIC.
    p_phys : float or None
        Override two-qubit gate error rate (used in noise-strength sweeps).

    Returns
    -------
    qsdkpy.core.NoiseModel
    """
    p = get_params(backend)
    if p_phys is not None:
        p["p2q"] = p_phys

    model = NoiseModel()

    # ── two-qubit gate noise ────────────────────────────────────────────────
    # Depolarising channel models incoherent gate errors
    dep2q = depolarizing_error(p["p2q"])
    model.add_all_qubit_quantum_error(dep2q, GateType.CNOT)
    model.add_all_qubit_quantum_error(dep2q, GateType.CZ)

    # T1/T2 decoherence applied after each two-qubit gate
    deco2q = decoherence_error(p["T1_ns"], p["T2_ns"], p["t2q_ns"])
    model.add_all_qubit_quantum_error(deco2q, GateType.CNOT)
    model.add_all_qubit_quantum_error(deco2q, GateType.CZ)

    # ── single-qubit gate noise ─────────────────────────────────────────────
    dep1q = depolarizing_error(p["p1q"])
    model.add_all_qubit_quantum_error(dep1q, GateType.RX)
    model.add_all_qubit_quantum_error(dep1q, GateType.RY)
    model.add_all_qubit_quantum_error(dep1q, GateType.H)

    deco1q = decoherence_error(p["T1_ns"], p["T2_ns"], p["t1q_ns"])
    model.add_all_qubit_quantum_error(deco1q, GateType.RX)
    model.add_all_qubit_quantum_error(deco1q, GateType.RY)
    model.add_all_qubit_quantum_error(deco1q, GateType.H)

    # ── readout / measurement noise ─────────────────────────────────────────
    # Modelled as a bit-flip channel on measurement qubits
    ro_err = pauli_x_error(p["p_readout"])
    model.add_all_qubit_quantum_error(ro_err, GateType.RX)   # proxy for measure

    return model
