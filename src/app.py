import os
from flask import Flask, flash, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from werkzeug.security import check_password_hash, generate_password_hash
import pandas as pd

# Initialize Flask app and session secret key
app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-before-deploying")

# Read DB URL from environment; fall back to local SQLite
database_url = os.environ.get("DATABASE_URL", "sqlite:///users.db")

# Normalize driver prefixes for SQLAlchemy
if database_url.startswith("mssql://"):
    database_url = database_url.replace("mssql://", "mssql+pyodbc://", 1)
elif database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
db = SQLAlchemy(app)


# User model for authentication
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)


# Create tables on startup without crashing if DB is temporarily asleep/unreachable
def init_db():
    try:
        with app.app_context():
            db.create_all()
    except Exception as exc:
        app.logger.warning("Database initialization skipped/failed at startup: %s", exc)


init_db()


# Fetch joined, sorted retail rows for a given household number
def fetch_household_rows(hshd_num: int):
    query = text("""
        SELECT
            t.HSHD_NUM,
            t.BASKET_NUM,
            t.PURCHASE_ AS [DATE],
            t.PRODUCT_NUM,
            p.DEPARTMENT,
            p.COMMODITY,
            t.SPEND,
            t.UNITS,
            t.STORE_R,
            h.L,
            h.AGE_RANGE,
            h.MARITAL,
            h.INCOME_RANGE,
            h.HOMEOWNER,
            h.HSHD_COMPOSITION,
            h.HH_SIZE,
            h.CHILDREN
        FROM dbo.transactions AS t
        INNER JOIN dbo.households AS h
            ON CAST(t.HSHD_NUM AS NVARCHAR(50)) = CAST(h.HSHD_NUM AS NVARCHAR(50))
        INNER JOIN dbo.products AS p
            ON CAST(t.PRODUCT_NUM AS NVARCHAR(50)) = CAST(p.PRODUCT_NUM AS NVARCHAR(50))
        WHERE CAST(t.HSHD_NUM AS INT) = :hshd_num
        ORDER BY
            CAST(t.HSHD_NUM AS INT) ASC,
            CAST(t.BASKET_NUM AS BIGINT) ASC,
            t.PURCHASE_ ASC,
            CAST(t.PRODUCT_NUM AS INT) ASC,
            p.DEPARTMENT ASC,
            p.COMMODITY ASC
    """)

    with db.engine.connect() as conn:
        return conn.execute(query, {"hshd_num": hshd_num}).mappings().all()


# Home page: shows login/register forms or signed-in user view
@app.route("/")
def home():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    return render_template("index.html", user=user)


# Register a new user and log them into the session
@app.route("/register", methods=["POST"])
def register():
    username = request.form["username"].strip()
    email = request.form["email"].strip().lower()
    password = request.form["password"]

    # Basic input and duplicate checks
    if not username or not email or len(password) < 8:
        flash("Enter a username and email, and use a password with at least 8 characters.")
        return redirect(url_for("home"))
    if User.query.filter_by(username=username).first():
        flash("That username is already registered.")
        return redirect(url_for("home"))
    if User.query.filter_by(email=email).first():
        flash("That email is already registered.")
        return redirect(url_for("home"))

    # Hash password before storing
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


# Authenticate existing user credentials
@app.route("/login", methods=["POST"])
def login():
    user = User.query.filter_by(username=request.form["username"].strip()).first()
    if user and check_password_hash(user.password_hash, request.form["password"]):
        session["user_id"] = user.id
        flash("You are logged in.")
    else:
        flash("Username or password is incorrect.")
    return redirect(url_for("home"))


# Clear session to log out
@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


# Protected view: joined retail data for HSHD_NUM = 10 in required sort order
@app.route("/hshd10")
def hshd_10():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access this page.")
        return redirect(url_for("home"))

    rows = []
    try:
        rows = fetch_household_rows(10)
    except Exception as exc:
        app.logger.warning("Failed to query HSHD_NUM=10: %s", exc)
        flash("Unable to load household data right now. Please try again.")

    return render_template("hshd10.html", user=user, rows=rows)


# Protected view: search joined retail data by user-entered HSHD_NUM
@app.route("/search_hshd", methods=["GET", "POST"])
def search_household():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access this page.")
        return redirect(url_for("home"))

    rows = []
    hshd_num = None
    searched = False

    # Read input from POST form or GET query string (?hshd_num=...)
    if request.method == "POST":
        raw_value = request.form.get("hshd_num", "").strip()
    else:
        raw_value = request.args.get("hshd_num", "").strip()

    if raw_value:
        searched = True
        try:
            hshd_num = int(raw_value)
            rows = fetch_household_rows(hshd_num)
        except ValueError:
            flash("Please enter a valid numeric HSHD_NUM.")
        except Exception as exc:
            app.logger.warning("Failed to search HSHD_NUM=%s: %s", raw_value, exc)
            flash("Unable to search household data right now. Please try again.")

    return render_template(
        "search_hshd.html",
        user=user,
        rows=rows,
        hshd_num=hshd_num,
        raw_value=raw_value,
        searched=searched,
    )


# Protected view: Upload all 3 CSV files and load them into the database (matching upload_data.py)
@app.route("/upload", methods=["GET", "POST"])
def upload_data_web():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access this page.")
        return redirect(url_for("home"))

    if request.method == "POST":
        try:
            # Check if all 3 files are provided in the request
            if (
                "households" not in request.files
                or "transactions" not in request.files
                or "products" not in request.files
            ):
                flash("Please upload all three required CSV files.")
                return redirect(request.url)

            h_file = request.files["households"]
            t_file = request.files["transactions"]
            p_file = request.files["products"]

            if h_file.filename == "" or t_file.filename == "" or p_file.filename == "":
                flash("One or more selected files are empty.")
                return redirect(request.url)

            # Read uploaded files directly using pandas (just like upload_data.py)
            households_df = pd.read_csv(h_file)
            transactions_df = pd.read_csv(t_file)
            products_df = pd.read_csv(p_file)

            # Clean column names and replace null values
            for df in (households_df, transactions_df, products_df):
                df.columns = df.columns.str.strip()
                df.replace({"null": None, "NULL": None, "": None}, inplace=True)

            # Write/replace tables in the database using the SQLAlchemy engine
            engine = db.engine
            households_df.to_sql("households", con=engine, schema="dbo", if_exists="replace", index=False)
            transactions_df.to_sql("transactions", con=engine, schema="dbo", if_exists="replace", index=False)
            products_df.to_sql("products", con=engine, schema="dbo", if_exists="replace", index=False)

            flash("Successfully uploaded and loaded data into the database!")
            return redirect(url_for("search_household"))

        except Exception as exc:
            app.logger.error("Data upload failed: %s", exc)
            flash(f"Error loading data: {exc}")
            return redirect(request.url)

    return render_template("upload_r5.html", user=user)


if __name__ == "__main__":
    app.run()