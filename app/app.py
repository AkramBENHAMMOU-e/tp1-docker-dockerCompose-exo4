import os
import json
from flask import Flask, request, jsonify, abort
from models import db, User
import redis
from sqlalchemy.exc import IntegrityError

def create_app():
    app = Flask(__name__)

    # Config from env
    DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@db:5432/appdb")
    REDIS_URL = os.environ.get("REDIS_URL", "redis://cache:6379/0")
    app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    db.init_app(app)

    # init redis client
    r = redis.from_url(REDIS_URL, decode_responses=True)

    @app.before_first_request
    def create_tables():
        with app.app_context():
            db.create_all()

    # Health endpoint checks db and redis
    @app.route("/health", methods=["GET"])
    def health():
        status = {"app": "ok"}
        # DB check
        try:
            # simple query
            db.session.execute("SELECT 1")
            status["db"] = "ok"
        except Exception as e:
            status["db"] = f"error: {str(e)}"
        # Redis check
        try:
            pong = r.ping()
            status["redis"] = "ok" if pong else "error"
        except Exception as e:
            status["redis"] = f"error: {str(e)}"
        overall = all(v == "ok" for k, v in status.items() if k in ("db","redis"))
        return (jsonify(status), 200) if overall else (jsonify(status), 500)

    # Create user
    @app.route("/users", methods=["POST"])
    def create_user():
        data = request.get_json() or {}
        name = data.get("name")
        email = data.get("email")
        if not name or not email:
            return jsonify({"error":"name and email required"}), 400
        user = User(name=name, email=email)
        try:
            db.session.add(user)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return jsonify({"error":"email already exists"}), 409
        # cache the user
        r.hset("users", user.id, json.dumps({"id": user.id, "name": user.name, "email": user.email}))
        return jsonify({"id": user.id, "name": user.name, "email": user.email}), 201

    # List users
    @app.route("/users", methods=["GET"])
    def list_users():
        users = []
        # try read from cache (simple: fetch all user hashes)
        try:
            cached = r.hgetall("users")
            if cached:
                for v in cached.values():
                    users.append(json.loads(v))
                return jsonify(users), 200
        except Exception:
            pass
        # fallback to DB
        rows = User.query.all()
        for u in rows:
            users.append({"id": u.id, "name": u.name, "email": u.email})
        return jsonify(users), 200

    # Get user by id
    @app.route("/users/<int:user_id>", methods=["GET"])
    def get_user(user_id):
        # try cache first
        try:
            cached = r.hget("users", user_id)
            if cached:
                return jsonify(json.loads(cached)), 200
        except Exception:
            pass
        u = User.query.get(user_id)
        if not u:
            return jsonify({"error":"not found"}), 404
        obj = {"id": u.id, "name": u.name, "email": u.email}
        # update cache
        try:
            r.hset("users", user_id, json.dumps(obj))
        except Exception:
            pass
        return jsonify(obj), 200

    # Update user
    @app.route("/users/<int:user_id>", methods=["PUT"])
    def update_user(user_id):
        data = request.get_json() or {}
        u = User.query.get(user_id)
        if not u:
            return jsonify({"error":"not found"}), 404
        name = data.get("name")
        email = data.get("email")
        if name: u.name = name
        if email: u.email = email
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return jsonify({"error":"email conflict"}), 409
        obj = {"id": u.id, "name": u.name, "email": u.email}
        try:
            r.hset("users", user_id, json.dumps(obj))
        except Exception:
            pass
        return jsonify(obj), 200

    # Delete user
    @app.route("/users/<int:user_id>", methods=["DELETE"])
    def delete_user(user_id):
        u = User.query.get(user_id)
        if not u:
            return jsonify({"error":"not found"}), 404
        db.session.delete(u)
        db.session.commit()
        try:
            r.hdel("users", user_id)
        except Exception:
            pass
        return jsonify({"result":"deleted"}), 200

    return app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
