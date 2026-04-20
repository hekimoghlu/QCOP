"""
backend.py – qsdkpy-based quantum backend for QCOP.

Wraps CPUQVM together with the device-calibrated noise model, exposes
an interface consistent with the QCOP execution loop (Listing 1 of the
paper):
  • run(vqc, params, shots)  → measurement counts dict
  • run_noisy(...)           → counts with the full noise model
  • resonance_map()          → simulated per-qubit resonance frequencies
  • syndrome_volume(...)     → surface-code syndrome tensor d×d×T
  • apply_pulse_corrections  → adjust effective noise level
"""

from __future__ import annotations

import math
import numpy as np
from typing import Dict, List, Optional, Tuple

from qsdkpy.core import (
    QCircuit, QProg, H, CNOT, CZ, RX, RY, RZ, X, Z,
    measure, CPUQVM, NoiseModel,
)
from qsdkpy.vqcircuit import VQCircuit, DiffMethod
from qsdkpy.hamiltonian import Hamiltonian

from .noise_models import build_noise_model, get_params, SUPERCONDUCTING


class QCOPBackend:
    """
    Thin wrapper around qsdkpy's CPUQVM that adds:
      - device-calibrated noise model management
      - resonance-frequency drift simulation (for SCE)
      - surface-code syndrome-volume extraction (for HSD)
      - VQE energy / gradient evaluation via VQCircuit

    Parameters
    ----------
    n_qubits : int
        Number of data qubits.
    backend_type : str
        Hardware profile ('superconducting', 'trapped_ion', 'photonic').
    p_phys : float or None
        Override two-qubit gate error; None → use profile default.
    rng_seed : int
        RNG seed for reproducible drift simulation.
    """

    def __init__(
        self,
        n_qubits: int = 10,
        backend_type: str = SUPERCONDUCTING,
        p_phys: float | None = None,
        rng_seed: int = 42,
    ) -> None:
        self.n_qubits     = n_qubits
        self.backend_type = backend_type
        self.rng           = np.random.default_rng(rng_seed)
        self._hw_params    = get_params(backend_type)
        if p_phys is not None:
            self._hw_params["p2q"] = p_phys

        # Build the baseline noise model
        self.noise_model: NoiseModel = build_noise_model(backend_type, p_phys)

        # Simulate per-qubit resonance frequencies (GHz)
        # Typical transmon frequencies 4–5 GHz with small spread
        self._ref_freqs: np.ndarray = (
            4.5 + 0.1 * self.rng.standard_normal(n_qubits)
        )
        self._cur_freqs: np.ndarray = self._ref_freqs.copy()

        # Drift rate (kHz/step, from Burnett et al. 1/f noise model)
        self._drift_rate_khz: float = 20.0   # 20 kHz per optimisation step

        # Effective miscalibration fraction ε ∈ [0, 1)
        self._epsilon: float = 0.0

        # Stored syndrome volume from last circuit execution
        self._last_syndrome: Optional[np.ndarray] = None

    # ── resonance / drift ─────────────────────────────────────────────────

    def resonance_map(self) -> np.ndarray:
        """Return current per-qubit resonance frequencies (GHz)."""
        return self._cur_freqs.copy()

    def step_drift(self, n_steps: int = 1) -> None:
        """Advance the simulated 1/f drift random walk by *n_steps*."""
        sigma_hz = self._drift_rate_khz * 1e3 * math.sqrt(n_steps)
        sigma_ghz = sigma_hz * 1e-9
        self._cur_freqs += self.rng.normal(0.0, sigma_ghz, self.n_qubits)

    def apply_pulse_corrections(self, corrections: np.ndarray) -> None:
        """
        Apply SCE pulse corrections.  Each entry is the signed frequency
        correction in GHz.  After correction residual drift is scaled by ε.
        """
        self._cur_freqs += corrections
        delta = np.abs(self._cur_freqs - self._ref_freqs)
        rms   = float(np.sqrt(np.mean(delta ** 2)))
        # ε proportional to residual RMS drift normalised by 50 kHz threshold
        self._epsilon = min(rms / (50e-6), 0.99)   # threshold = 50 kHz = 50e-6 GHz

    def drift_rms_khz(self) -> float:
        """RMS resonance drift from reference in kHz."""
        delta = np.abs(self._cur_freqs - self._ref_freqs)
        return float(np.sqrt(np.mean(delta ** 2))) * 1e6   # GHz → kHz

    # ── VQE evaluation ────────────────────────────────────────────────────

    def vqe_energy_and_gradients(
        self,
        vqc: VQCircuit,
        params: List[float],
        hamiltonian: Hamiltonian,
    ) -> Tuple[float, List[float]]:
        """
        Evaluate the VQE energy and parameter-shift gradients for *vqc*.

        Uses qsdkpy adjoint-differentiation for exact gradients.
        Miscalibration noise ε shifts the energy by additive Gaussian
        noise consistent with Assumption (A3) in the paper.

        Returns
        -------
        energy : float   ⟨H⟩_θ (miscalibration-noisy)
        grads  : list[float]  dE/dθ_k
        """
        result = vqc.get_gradients_and_expectation(
            params       = params,
            observable   = hamiltonian,
            diff_method  = DiffMethod.ADJOINT_DIFF,
        )
        energy_clean = float(result.expectation_val())
        grads_clean  = list(result.gradients())

        # Additive noise from residual miscalibration (A3): σ²_ε ∝ ε
        if self._epsilon > 0:
            sigma_e  = math.sqrt(self._epsilon) * abs(energy_clean) * 0.1
            energy   = energy_clean + float(self.rng.normal(0, sigma_e))
            grads    = [
                g + float(self.rng.normal(0, sigma_e * 0.5))
                for g in grads_clean
            ]
        else:
            energy = energy_clean
            grads  = grads_clean

        return energy, grads

    def run_circuit(
        self,
        prog: QProg,
        shots: int = 8192,
        noisy: bool = True,
    ) -> Dict[str, int]:
        """
        Execute *prog* on the CPUQVM and return measurement counts.

        Parameters
        ----------
        prog   : qsdkpy QProg
        shots  : number of shots
        noisy  : if True, apply the device-calibrated noise model

        Returns
        -------
        dict[str, int] – measurement outcome counts
        """
        qvm = CPUQVM()
        if noisy:
            qvm.run(prog, shots, self.noise_model)
        else:
            qvm.run(prog, shots)
        return qvm.result().get_counts()

    # ── surface code syndrome extraction ─────────────────────────────────

    def _measure_one_stabiliser(
        self,
        stab_type: str,   # 'X' or 'Z'
        shots: int,
    ) -> int:
        """
        Measure a single weight-2 stabiliser on a 3-qubit mini-circuit
        (1 ancilla + 2 data qubits).  Returns 0 or 1 (majority vote).

        3-qubit layout: q0=ancilla, q1=data0, q2=data1
        X-stabiliser:  H(anc)–CNOT(anc,d0)–CNOT(anc,d1)–H(anc)–Measure(anc)
        Z-stabiliser:  CNOT(d0,anc)–CNOT(d1,anc)–Measure(anc)
        """
        cir  = QCircuit(3)
        prog = QProg()
        if stab_type == 'X':
            cir << H(0) << CNOT(0, 1) << CNOT(0, 2) << H(0)
        else:                        # Z-type
            cir << CNOT(1, 0) << CNOT(2, 0)
        prog << cir
        prog << measure(0, 0)        # measure ancilla into classical bit 0

        counts = self.run_circuit(prog, shots=shots, noisy=True)
        ones   = sum(cnt for bs, cnt in counts.items() if bs.endswith('1'))
        return int(ones > shots // 2)

    def syndrome_volume(
        self,
        d: int = 5,
        T: int = 5,
        shots: int = 512,
    ) -> np.ndarray:
        """
        Produce a binary syndrome tensor S ∈ {0,1}^{d×d×T}.

        Each position (r, c) in the d×d grid corresponds to one stabiliser
        (alternating X/Z by parity of r+c).  Each stabiliser is measured
        via an independent 3-qubit mini-circuit so that the full-amplitude
        CPUQVM never exceeds 3 qubits.

        Syndrome-flip detection: S[r,c,t] = 1 if the stabiliser at (r,c)
        flipped between rounds t-1 and t (or just fired at t=0).

        Parameters
        ----------
        d     : surface-code distance
        T     : number of measurement rounds
        shots : shots per individual stabiliser measurement

        Returns
        -------
        np.ndarray of shape (d, d, T), dtype uint8
        """
        syndromes = np.zeros((T, d, d), dtype=np.uint8)

        for t in range(T):
            for r in range(d):
                for c in range(d):
                    stype = 'X' if (r + c) % 2 == 0 else 'Z'
                    syndromes[t, r, c] = self._measure_one_stabiliser(
                        stype, shots
                    )

        # Convert to flip-detection volume (XOR between rounds)
        volume = np.zeros((d, d, T), dtype=np.uint8)
        volume[:, :, 0] = syndromes[0]
        for t in range(1, T):
            volume[:, :, t] = syndromes[t] ^ syndromes[t - 1]

        self._last_syndrome = volume
        return volume
