"""Pure vectorised embedding index for duplicate checks (no Frappe import)."""

from __future__ import annotations

import base64
import math
import struct

import numpy as np

EMBEDDING_DIMENSIONS = 256
MINIMUM_NORM = 0.99
MAXIMUM_NORM = 1.01


def decode_row(encoded):
    """Decode one base64 float32 embedding, or return None if malformed."""
    try:
        raw = base64.b64decode(str(encoded), validate=True)
        if len(raw) != EMBEDDING_DIMENSIONS * 4:
            return None
        values = struct.unpack(f"<{EMBEDDING_DIMENSIONS}f", raw)
    except (TypeError, ValueError, struct.error):
        return None
    if not all(math.isfinite(value) for value in values):
        return None
    norm = math.sqrt(sum(value * value for value in values))
    if not MINIMUM_NORM <= norm <= MAXIMUM_NORM:
        return None
    return np.asarray(values, dtype=np.float32)


def classify_similarity(score, threshold, review_floor):
    if score >= threshold:
        return "block"
    if score >= review_floor:
        return "review"
    return "clear"


class EmbeddingIndex:
    def __init__(self, ids, matrix):
        self.ids = list(ids)
        self.matrix = np.asarray(matrix, dtype=np.float32)
        if self.matrix.size == 0:
            self.matrix = np.zeros((0, EMBEDDING_DIMENSIONS), dtype=np.float32)
        if self.matrix.ndim != 2 or self.matrix.shape[1] != EMBEDDING_DIMENSIONS:
            raise ValueError("matrix must be (N, 256)")
        if self.matrix.shape[0] != len(self.ids):
            raise ValueError("ids and matrix row count differ")

    @property
    def size(self):
        return len(self.ids)

    @classmethod
    def build(cls, rows):
        """Build from rows with id/employee and embedding; invalid rows are skipped."""
        ids = []
        vectors = []
        skipped = 0
        for row in rows:
            identifier = row.get("id", row.get("employee"))
            vector = decode_row(row.get("embedding"))
            if not identifier or vector is None:
                skipped += 1
                continue
            ids.append(str(identifier))
            vectors.append(vector)
        matrix = np.vstack(vectors) if vectors else np.zeros((0, EMBEDDING_DIMENSIONS), dtype=np.float32)
        index = cls(ids, matrix)
        index.skipped = skipped
        return index

    def top_k(self, probe, k=3):
        probe_values = np.asarray(probe, dtype=np.float32)
        if probe_values.ndim != 1 or probe_values.shape[0] != EMBEDDING_DIMENSIONS:
            raise ValueError("probe must have 256 dimensions")
        if not np.all(np.isfinite(probe_values)):
            raise ValueError("probe must be finite")
        if self.size == 0 or k <= 0:
            return []
        count = min(int(k), self.size)
        scores = self.matrix @ probe_values
        if count < self.size:
            candidates = np.argpartition(-scores, count - 1)[:count]
        else:
            candidates = np.arange(self.size)
        ranked = sorted(
            ((int(index), float(scores[index])) for index in candidates),
            key=lambda item: (-item[1], item[0]),
        )
        return [(self.ids[index], score) for index, score in ranked[:count]]
