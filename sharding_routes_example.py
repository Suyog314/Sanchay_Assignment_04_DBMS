#!/usr/bin/env python3
# =============================================================================
# Example Flask routes with shard integration
# Add these to your app/routes/products.py or app/routes/__init__.py
#
# These are EXAMPLE implementations. Adapt to your actual Flask code.
# =============================================================================

from flask import Blueprint, request, jsonify
from sqlalchemy import text
from shard_router_sqlite import (
    get_shard_id, get_shard_table, get_shard_connection,
    get_all_shard_ids, check_shard_health
)

# Create a blueprint (or use your existing routes)
sharding = Blueprint('sharding', __name__, url_prefix='/shard')


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 1: INSERT Product (routes to correct shard by seller_id)
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/products', methods=['POST'])
def insert_product():
    """
    Insert a product into the correct shard based on seller_id.
    
    Request body:
    {
        "seller_id": 5,
        "title": "Old Laptop",
        "description": "...",
        "price": 50.0,
        "category": "Electronics",
        "condition": "Good"
    }
    """
    data = request.json
    seller_id = data.get('seller_id')
    
    if not seller_id:
        return jsonify({"error": "seller_id required"}), 400
    
    # Route by seller_id
    shard_id = get_shard_id(seller_id)
    table = get_shard_table(shard_id, 'Products')
    
    try:
        with get_shard_connection() as conn:
            result = conn.execute(text(f"""
                INSERT INTO `{table}`
                    (seller_id, title, description, price, category, `condition`, is_available, created_at)
                VALUES
                    (:seller_id, :title, :description, :price, :category, :cond, 1, CURRENT_TIMESTAMP)
            """), {
                "seller_id": seller_id,
                "title": data.get('title'),
                "description": data.get('description', ''),
                "price": float(data.get('price', 0)),
                "category": data.get('category'),
                "cond": data.get('condition', 'Good'),
            })
            conn.commit()
            
            # Get the inserted product_id (SQLite: use last_insert_rowid)
            product_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        
        return jsonify({
            "success": True,
            "product_id": product_id,
            "shard_id": shard_id,
            "table": table
        }), 201
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 2: LOOKUP Product (single shard lookup by seller_id hint)
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/products/<int:product_id>', methods=['GET'])
def lookup_product(product_id):
    """
    Lookup a product by ID. Requires seller_id as query param to route correctly.
    
    GET /shard/products/42?seller_id=5
    """
    seller_id = request.args.get('seller_id', type=int)
    
    if not seller_id:
        return jsonify({"error": "seller_id query param required"}), 400
    
    # Route by seller_id
    shard_id = get_shard_id(seller_id)
    table = get_shard_table(shard_id, 'Products')
    
    try:
        with get_shard_connection() as conn:
            result = conn.execute(text(f"""
                SELECT * FROM `{table}` WHERE product_id = :pid
            """), {"pid": product_id}).fetchone()
        
        if not result:
            return jsonify({"error": "Product not found"}), 404
        
        # Convert row to dict
        product = dict(result._mapping)
        product['shard_id'] = shard_id
        product['table'] = table
        
        return jsonify(product), 200
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 3: RANGE Query (scatter-gather across all shards)
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/products/range', methods=['GET'])
def range_query():
    """
    Query products by price range across ALL shards (scatter-gather).
    
    GET /shard/products/range?min_price=10&max_price=100
    """
    min_price = request.args.get('min_price', 0, type=float)
    max_price = request.args.get('max_price', 999999, type=float)
    
    all_products = []
    shards_queried = []
    
    try:
        with get_shard_connection() as conn:
            # Query each shard and merge results
            for shard_id in get_all_shard_ids():
                table = get_shard_table(shard_id, 'Products')
                try:
                    results = conn.execute(text(f"""
                        SELECT *, '{shard_id}' as shard_id FROM `{table}`
                        WHERE price BETWEEN :min_p AND :max_p
                        ORDER BY price
                    """), {
                        "min_p": min_price,
                        "max_p": max_price
                    }).fetchall()
                    
                    if results:
                        shards_queried.append(shard_id)
                        for row in results:
                            all_products.append(dict(row._mapping))
                except Exception as e:
                    print(f"Error querying shard_{shard_id}: {e}")
        
        return jsonify({
            "total": len(all_products),
            "shards_queried": shards_queried,
            "products": all_products
        }), 200
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 4: INSERT Transaction (routes by buyer_id)
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/transactions', methods=['POST'])
def insert_transaction():
    """
    Insert a transaction record into correct shard by buyer_id.
    
    Request body:
    {
        "buyer_id": 5,
        "seller_id": 3,
        "product_id": 42,
        "amount": 99.99,
        "status": "completed"
    }
    """
    data = request.json
    buyer_id = data.get('buyer_id')
    
    if not buyer_id:
        return jsonify({"error": "buyer_id required"}), 400
    
    # Route by buyer_id
    shard_id = get_shard_id(buyer_id)
    table = get_shard_table(shard_id, 'TransactionHistory')
    
    try:
        with get_shard_connection() as conn:
            result = conn.execute(text(f"""
                INSERT INTO `{table}`
                    (buyer_id, seller_id, product_id, amount, status, created_at)
                VALUES
                    (:buyer_id, :seller_id, :product_id, :amount, :status, CURRENT_TIMESTAMP)
            """), {
                "buyer_id": buyer_id,
                "seller_id": data.get('seller_id'),
                "product_id": data.get('product_id'),
                "amount": float(data.get('amount', 0)),
                "status": data.get('status', 'pending'),
            })
            conn.commit()
            txn_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        
        return jsonify({
            "success": True,
            "txn_id": txn_id,
            "shard_id": shard_id
        }), 201
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 5: My Listings (single shard lookup by seller_id)
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/my-listings', methods=['GET'])
def my_listings():
    """
    Get all products listed by a seller (single shard lookup).
    
    GET /shard/my-listings?seller_id=5
    """
    seller_id = request.args.get('seller_id', type=int)
    
    if not seller_id:
        return jsonify({"error": "seller_id query param required"}), 400
    
    shard_id = get_shard_id(seller_id)
    table = get_shard_table(shard_id, 'Products')
    
    try:
        with get_shard_connection() as conn:
            results = conn.execute(text(f"""
                SELECT * FROM `{table}` WHERE seller_id = :sid
            """), {"sid": seller_id}).fetchall()
        
        products = [dict(row._mapping) for row in results]
        
        return jsonify({
            "total": len(products),
            "shard_id": shard_id,
            "products": products
        }), 200
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 6: Admin – Shard Health Check
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/admin/health', methods=['GET'])
def admin_health():
    """
    Check shard health and status.
    
    GET /shard/admin/health
    """
    status = check_shard_health()
    all_up = all(v == "up" for v in status.values())
    
    return jsonify({
        "status": "healthy" if all_up else "degraded",
        "shards": {f"shard_{k}": v for k, v in status.items()}
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# EXAMPLE 7: Admin – Data Distribution
# ─────────────────────────────────────────────────────────────────────────────

@sharding.route('/admin/distribution', methods=['GET'])
def admin_distribution():
    """
    Show data distribution across shards.
    
    GET /shard/admin/distribution
    """
    tables = ['Members', 'Products', 'TransactionHistory', 'Demands', 'Bargaining_Proposals']
    distribution = {}
    
    try:
        with get_shard_connection() as conn:
            for table in tables:
                distribution[table] = {"total": 0}
                for shard_id in get_all_shard_ids():
                    shard_tbl = get_shard_table(shard_id, table)
                    try:
                        count = conn.execute(text(f"SELECT COUNT(*) FROM `{shard_tbl}`")).scalar()
                        distribution[table][f"shard_{shard_id}"] = count
                        distribution[table]["total"] += count
                    except:
                        distribution[table][f"shard_{shard_id}"] = 0
        
        return jsonify({"distribution": distribution}), 200
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# Register the blueprint in your main app
# ─────────────────────────────────────────────────────────────────────────────
# In app.py or __init__.py:
#   from routes.sharding import sharding
#   app.register_blueprint(sharding)
