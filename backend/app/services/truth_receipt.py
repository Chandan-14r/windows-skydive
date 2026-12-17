"""Cryptographic SHA-256 Merkle tree & inclusion verifier for Skydive Flight Receipts."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _normalize_for_canonical_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _normalize_for_canonical_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_for_canonical_json(v) for v in obj]
    if isinstance(obj, float):
        rounded = round(obj, 6)
        return int(rounded) if rounded.is_integer() else rounded
    return obj


def _canonical_json_bytes(obj: Any) -> bytes:
    normalized = _normalize_for_canonical_json(obj)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _hash_leaf(payload: dict[str, Any]) -> str:
    return hashlib.sha256(b"veritas:leaf:" + _canonical_json_bytes(payload)).hexdigest()


def _hash_node(left_hex: str, right_hex: str) -> str:
    return hashlib.sha256(b"veritas:node:" + left_hex.encode("ascii") + right_hex.encode("ascii")).hexdigest()


def build_merkle_tree(leaf_hashes: list[str]) -> tuple[str, dict[str, list[dict[str, str]]]]:
    if not leaf_hashes:
        empty_root = hashlib.sha256(b"veritas:empty").hexdigest()
        return empty_root, {}

    levels: list[list[str]] = [list(leaf_hashes)]
    cur = list(leaf_hashes)
    while len(cur) > 1:
        if len(cur) % 2 == 1:
            cur.append(cur[-1])
        nxt = [_hash_node(cur[i], cur[i + 1]) for i in range(0, len(cur), 2)]
        levels.append(nxt)
        cur = nxt

    root = levels[-1][0]
    proofs: dict[str, list[dict[str, str]]] = {}
    for leaf_idx in range(len(leaf_hashes)):
        idx = leaf_idx
        steps: list[dict[str, str]] = []
        for level in levels[:-1]:
            padded = list(level)
            if len(padded) % 2 == 1:
                padded.append(padded[-1])
            if idx % 2 == 0:
                sib_idx = idx + 1
                pos = "right"
            else:
                sib_idx = idx - 1
                pos = "left"
            steps.append({"hash": padded[sib_idx], "position": pos})
            idx //= 2
        proofs[str(leaf_idx)] = steps

    return root, proofs


def verify_merkle_inclusion(leaf_hash: str, proof: list[dict[str, str]], expected_root: str) -> bool:
    cur = leaf_hash
    for step in proof:
        sib = str(step.get("hash", ""))
        pos = step.get("position")
        if pos == "left":
            cur = _hash_node(sib, cur)
        elif pos == "right":
            cur = _hash_node(cur, sib)
        else:
            return False
    return cur == expected_root
