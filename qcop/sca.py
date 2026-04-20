"""
sca.py – Static Circuit Analyser (SCA).

Implements Section 2.5 of the QCOP paper.

Performs lightweight crosstalk-sensitivity analysis on the heavy-hex
connectivity graph.  Identifies qubit pairs whose simultaneously active
two-qubit gates fall within the separation threshold δ_sep = 2, flags them
as separation-constrained, and returns an optimal qubit-mapping that avoids
scheduling conflicting gate pairs in overlapping time slots.

Building on the established methods of Ding et al. [22] and Murali et al. [23].
"""

from __future__ import annotations

import numpy as np
from typing import Dict, List, Set, Tuple, Optional


# ── Heavy-hex topology builder ───────────────────────────────────────────────

def _build_heavy_hex(n_qubits: int) -> Dict[int, List[int]]:
    """
    Build an approximate heavy-hex connectivity graph for *n_qubits*.

    The heavy-hex lattice alternates between 2-connected and 3-connected
    nodes (degree-2 "flag" qubits bridge higher-degree "code" qubits).
    This is a simplified linear-chain approximation; for an exact mapping
    to a specific IBM backend topology, replace with the device's coupling map.
    """
    adj: Dict[int, List[int]] = {i: [] for i in range(n_qubits)}
    # Linear chain base
    for i in range(n_qubits - 1):
        adj[i].append(i + 1)
        adj[i + 1].append(i)
    # Add heavy-hex "bridges" every 4 qubits
    for i in range(0, n_qubits - 3, 4):
        if i + 3 < n_qubits and (i + 3) not in adj[i]:
            adj[i].append(i + 3)
            adj[i + 3].append(i)
    return adj


def _graph_distance(
    adj: Dict[int, List[int]],
    q0: int,
    q1: int,
) -> int:
    """BFS shortest-path length between q0 and q1 in the connectivity graph."""
    if q0 == q1:
        return 0
    visited = {q0}
    frontier = [q0]
    dist = 0
    while frontier:
        dist += 1
        nxt = []
        for q in frontier:
            for nb in adj[q]:
                if nb == q1:
                    return dist
                if nb not in visited:
                    visited.add(nb)
                    nxt.append(nb)
        frontier = nxt
    return int(1e9)   # disconnected


# ── Static Circuit Analyser ──────────────────────────────────────────────────

class StaticCircuitAnalyser:
    """
    Lightweight crosstalk-aware static analysis for fragment-to-qubit mapping.

    Parameters
    ----------
    sep_threshold : δ_sep – minimum graph distance between concurrently active
                    two-qubit gate pairs before they are flagged as
                    separation-constrained (paper: δ_sep = 2).
    n_backend_qubits : total physical qubits on the backend (for topology).
    """

    def __init__(
        self,
        sep_threshold:      int = 2,
        n_backend_qubits:   int = 27,
    ) -> None:
        self.sep_threshold      = sep_threshold
        self.n_backend_qubits   = n_backend_qubits
        self._adj               = _build_heavy_hex(n_backend_qubits)
        self._constrained_pairs: List[Tuple[int, int]] = []

    # ── analysis ──────────────────────────────────────────────────────────────

    def analyse_circuit(
        self,
        n_qubits:  int,
        depth:     int,
        gate_pairs: List[Tuple[int, int]],
    ) -> List[Tuple[int, int]]:
        """
        Identify separation-constrained gate pairs for a given circuit.

        Parameters
        ----------
        n_qubits   : number of logical qubits in the circuit
        depth      : circuit depth (used for reporting only)
        gate_pairs : list of (control, target) two-qubit gate indices
                     (logical indices, 0-based)

        Returns
        -------
        constrained_pairs : list of (i, j) pairs in gate_pairs whose physical
                            qubits would fall within the separation threshold.
        """
        constrained: List[Tuple[int, int]] = []
        n = len(gate_pairs)
        for i in range(n):
            for j in range(i + 1, n):
                q0a, q0b = gate_pairs[i]
                q1a, q1b = gate_pairs[j]
                physical_qubits = {q0a, q0b, q1a, q1b}
                # Check all cross-pair distances
                cross = [
                    (q0a, q1a), (q0a, q1b),
                    (q0b, q1a), (q0b, q1b),
                ]
                min_sep = min(
                    _graph_distance(self._adj, a, b) for a, b in cross
                )
                if min_sep < self.sep_threshold:
                    constrained.append((i, j))
        self._constrained_pairs = constrained
        return constrained

    def optimal_qubit_mapping(
        self,
        n_qubits:  int,
        gate_pairs: Optional[List[Tuple[int, int]]] = None,
    ) -> Dict[int, int]:
        """
        Return a logical→physical qubit mapping that respects separation
        constraints using a greedy bin-packing strategy.

        Parameters
        ----------
        n_qubits   : number of logical qubits
        gate_pairs : two-qubit gate list (optional, defaults to linear chain)

        Returns
        -------
        mapping : dict {logical_qubit: physical_qubit}
        """
        if gate_pairs is None:
            gate_pairs = [(i, i + 1) for i in range(n_qubits - 1)]

        constrained = self.analyse_circuit(n_qubits, 0, gate_pairs)
        constrained_set: Set[int] = set()
        for (i, j) in constrained:
            constrained_set.add(gate_pairs[i][0])
            constrained_set.add(gate_pairs[i][1])
            constrained_set.add(gate_pairs[j][0])
            constrained_set.add(gate_pairs[j][1])

        # Greedy assignment: spread constrained qubits across backend topology
        available = list(range(self.n_backend_qubits))
        mapping: Dict[int, int] = {}
        step = max(1, self.n_backend_qubits // n_qubits)

        for lq in range(n_qubits):
            if lq in constrained_set:
                # Place with extra separation
                pq = (lq * (step + self.sep_threshold)) % self.n_backend_qubits
            else:
                pq = (lq * step) % self.n_backend_qubits
            # Resolve collisions
            while pq in mapping.values() and len(mapping) < self.n_backend_qubits:
                pq = (pq + 1) % self.n_backend_qubits
            mapping[lq] = pq

        return mapping

    # ── Resource-Aware FCFS scheduling ───────────────────────────────────────

    def schedule_fragments(
        self,
        fragment_gate_pairs: List[List[Tuple[int, int]]],
    ) -> List[int]:
        """
        Resource-Aware First-Come, First-Served bin-packing for multi-circuit
        co-execution (Section 4.4 of the paper).

        Returns a time-slot assignment for each fragment such that no two
        fragments with conflicting separation-constrained gate pairs share the
        same time slot.

        Parameters
        ----------
        fragment_gate_pairs : list of gate-pair lists, one per fragment

        Returns
        -------
        slot_assignment : list of int, one slot index per fragment
        """
        n = len(fragment_gate_pairs)
        slots = [-1] * n
        # Build conflict graph between fragments
        conflicts: Dict[int, Set[int]] = {i: set() for i in range(n)}
        for i in range(n):
            for j in range(i + 1, n):
                combined = fragment_gate_pairs[i] + fragment_gate_pairs[j]
                constrained = self.analyse_circuit(
                    max(max(p) for p in combined) + 1 if combined else 1,
                    0, combined
                )
                if constrained:
                    conflicts[i].add(j)
                    conflicts[j].add(i)

        # Greedy colouring (FCFS)
        for i in range(n):
            used = {slots[j] for j in conflicts[i] if slots[j] >= 0}
            slot = 0
            while slot in used:
                slot += 1
            slots[i] = slot

        return slots

    @property
    def constrained_pairs(self) -> List[Tuple[int, int]]:
        """Gate-pair indices that were flagged as separation-constrained
        in the most recent analyse_circuit() call."""
        return list(self._constrained_pairs)
