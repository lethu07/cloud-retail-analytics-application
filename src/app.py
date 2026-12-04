import os
from flask import Flask, flash, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-before-deploying")

database_url = os.environ.get("DATABASE_URL", "sqlite:///users.db")

# Normalize database connection strings for SQLAlchemy
if database_url.startswith("mssql://"):
    database_url = database_url.replace("mssql://", "mssql+pyodbc://", 1)
elif database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
db = SQLAlchemy(app)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)


def init_db():
    try:
        with app.app_context():
            db.create_all()
    except Exception as exc:
        app.logger.warning("Database initialization skipped/failed at startup: %s", exc)


init_db()


@app.route("/")
def home():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    return render_template("index.html", user=user)


@app.route("/register", methods=["POST"])
def register():
    username = request.form["username"].strip()
    email = request.form["email"].strip().lower()
    password = request.form["password"]

    if not username or not email or len(password) < 8:
        flash("Enter a username and email, and use a password with at least 8 characters.")
        return redirect(url_for("home"))
    if User.query.filter_by(username=username).first():
        flash("That username is already registered.")
        return redirect(url_for("home"))
    if User.query.filter_by(email=email).first():
        flash("That email is already registered.")
        return redirect(url_for("home"))

    user = User(
        username=username,
        email=email,
        password_hash=generate_password_hash(password),
    )
    db.session.add(user)
    db.session.commit()
    session["user_id"] = user.id
    flash("Account created.")
    return redirect(url_for("home"))


@app.route("/login", methods=["POST"])
def login():
    user = User.query.filter_by(username=request.form["username"].strip()).first()
    if user and check_password_hash(user.password_hash, request.form["password"]):
        session["user_id"] = user.id
        flash("You are logged in.")
    else:
        flash("Username or password is incorrect.")
    return redirect(url_for("home"))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run()