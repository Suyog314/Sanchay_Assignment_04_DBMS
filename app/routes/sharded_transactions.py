# =============================================================================
# app/routes/sharded_transactions.py  –  Shard-aware Transaction endpoints
# Assignment 4: Database Sharding – Campus Trading Application
#
# TransactionHistory shard key = buyer_id (the initiating member)
# shard_id = buyer_id % NUM_SHARDS
#
# A transaction where buyer_id lands on shard_1 is stored in
# shard_1_TransactionHistory regardless of which shard the seller is on.
# Cross-shard aggregations (total spent + total earned) use scatter-gather.
# =============================================================================

from flask import Blueprint, request, session, jsonify
from sqlalchemy import text
from ..shard_router import (
    get_shard_id,
    get_shard_connection,
    scatter_gather,
    get_all_shard_ids,
)

sharded_txns_bp = Blueprint("sharded_transactions", __name__, url_prefix="/shard")


# ─────────────────────────────────────────────────────────────────────────────
# INSERT transaction  →  goes to shard that owns buyer_id
# POST /shard/transactions
# ─────────────────────────────────────────────────────────────────────────────

@sharded_txns_bp.route("/transactions", methods=["POST"])
def shard_insert_txn():
    """Insert a new transaction into the shard determined by buyer_id."""
    data = request.get_json(force=True)
    buyer_id = data.get("buyer_id") or session.get("member_id")
    if not buyer_id:
        return jsonify({"error": "buyer_id required"}), 400

    shard_id = get_shard_id(int(buyer_id))
    tbl = f"shard_{shard_id}_TransactionHistory"

    try:
        with get_shard_connection(shard_id) as conn:
            result = conn.execute(text(f"""
                INSERT INTO `{tbl}`
                    (txn_id, product_id, buyer_id, seller_id, amount, status, created_at)
                VALUES
                    (:txn_id, :product_id, :buyer_id, :seller_id, :amount, :status, NOW())
            """), {
                "txn_id":     data.get("txn_id"),
                "product_id": data.get("product_id"),
                "buyer_id":   buyer_id,
                "seller_id":  data.get("seller_id"),
                "amount":     float(data.get("amount", 0)),
                "status":     data.get("status", "pending"),
            })
            conn.commit()
            new_id = result.lastrowid
    except Exception as e:
        return jsonify({"error": str(e), "shard_id": shard_id}), 500

    return jsonify({
        "status":      "inserted",
        "txn_id":      new_id,
        "shard_id":    shard_id,
        "shard_table": tbl,
    }), 201


# ─────────────────────────────────────────────────────────────────────────────
# LOOKUP single transaction by txn_id + buyer_id  →  single-shard
# GET /shard/transactions/<txn_id>?buyer_id=<buyer_id>
# ─────────────────────────────────────────────────────────────────────────────

@sharded_txns_bp.route("/transactions/<int:txn_id>", methods=["GET"])
def shard_get_txn(txn_id: int):
    """Single-shard lookup when buyer_id is known."""
    buyer_id = request.args.get("buyer_id", type=int) or session.get("member_id")
    if not buyer_id:
        return jsonify({"error": "buyer_id required"}), 400

    shard_id = get_shard_id(buyer_id)
    tbl = f"shard_{shard_id}_TransactionHistory"

    try:
        with get_shard_connection(shard_id) as conn:
            row = conn.execute(text(f"""
                SELECT * FROM `{tbl}` WHERE txn_id = :tid
            """), {"tid": txn_id}).fetchone()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    if row is None:
        return jsonify({"error": "transaction not found"}), 404

    return jsonify({"transaction": dict(row._mapping), "shard_id": shard_id})


# ─────────────────────────────────────────────────────────────────────────────
# MY TRANSACTIONS  –  All txns for a member (buyer or seller)
# GET /shard/my-transactions?member_id=<id>&role=buyer|seller
#
# buyer role  → single shard  (we know buyer_id)
# seller role → scatter-gather (transactions from other buyers land on other shards)
# ─────────────────────────────────────────────────────────────────────────────

@sharded_txns_bp.route("/my-transactions", methods=["GET"])
def shard_my_transactions():
    """
    Return transactions for a member.

    As buyer   → single shard (buyer is the shard key)
    As seller  → scatter-gather across all shards, filter by seller_id
    No role    → scatter-gather, filter buyer_id OR seller_id
    """
    member_id = request.args.get("member_id", type=int) or session.get("member_id")
    role      = request.args.get("role", "")

    if not member_id:
        return jsonify({"error": "member_id required"}), 400

    # ── Fast path: member is querying as BUYER ─────────────────────────────
    if role == "buyer":
        shard_id = get_shard_id(member_id)
        tbl = f"shard_{shard_id}_TransactionHistory"
        try:
            with get_shard_connection(shard_id) as conn:
                rows = conn.execute(text(f"""
                    SELECT * FROM `{tbl}`
                    WHERE buyer_id = :mid
                    ORDER BY created_at DESC
                """), {"mid": member_id}).fetchall()
        except Exception as e:
            return jsonify({"error": str(e)}), 500

        txns = [dict(r._mapping) | {"_shard_id": shard_id} for r in rows]
        return jsonify({
            "member_id": member_id,
            "role":      "buyer",
            "shard_id":  shard_id,
            "total":     len(txns),
            "transactions": txns,
        })

    # ── Scatter-gather path: as seller or combined ─────────────────────────
    def txn_query(shard_id, conn):
        tbl = f"shard_{shard_id}_TransactionHistory"
        if role == "seller":
            rows = conn.execute(text(f"""
                SELECT * FROM `{tbl}`
                WHERE seller_id = :mid ORDER BY created_at DESC
            """), {"mid": member_id}).fetchall()
        else:
            rows = conn.execute(text(f"""
                SELECT * FROM `{tbl}`
                WHERE buyer_id = :mid OR seller_id = :mid
                ORDER BY created_at DESC
            """), {"mid": member_id}).fetchall()
        return [dict(r._mapping) | {"_shard_id": shard_id} for r in rows]

    txns = scatter_gather(txn_query)
    txns.sort(key=lambda t: t.get("created_at") or "", reverse=True)

    total_spent  = sum(float(t["amount"]) for t in txns if t["buyer_id"] == member_id and t["status"] == "completed")
    total_earned = sum(float(t["amount"]) for t in txns if t["seller_id"] == member_id and t["status"] == "completed")

    return jsonify({
        "member_id":     member_id,
        "role":          role or "all",
        "shards_queried": get_all_shard_ids(),
        "total":         len(txns),
        "total_spent":   total_spent,
        "total_earned":  total_earned,
        "transactions":  txns,
    })


# ─────────────────────────────────────────────────────────────────────────────
# UPDATE transaction status  →  single shard (buyer_id known)
# PUT /shard/transactions/<txn_id>
# Body: { buyer_id, status }
# ─────────────────────────────────────────────────────────────────────────────

@sharded_txns_bp.route("/transactions/<int:txn_id>", methods=["PUT"])
def shard_update_txn(txn_id: int):
    data = request.get_json(force=True)
    buyer_id = data.get("buyer_id") or session.get("member_id")
    if not buyer_id:
        return jsonify({"error": "buyer_id required"}), 400

    shard_id = get_shard_id(int(buyer_id))
    tbl = f"shard_{shard_id}_TransactionHistory"

    try:
        with get_shard_connection(shard_id) as conn:
            conn.execute(text(f"""
                UPDATE `{tbl}` SET status = :status WHERE txn_id = :tid
            """), {"status": data.get("status", "pending"), "tid": txn_id})
            conn.commit()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({"status": "updated", "txn_id": txn_id, "shard_id": shard_id})
