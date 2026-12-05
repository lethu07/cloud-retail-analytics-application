import os
import secrets
import re
import click
from functools import lru_cache
from flask import Flask, Response, abort, flash, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
try:
    from .login_throttling import install_login_throttling
    from .configuration import settings
    from .retail_store import ensure_schema
    from .demand_forecasting import build_forecasting
    from .churn_analysis import build_churn_analysis
    from .basket_analysis import build_basket_analysis
    from .analytics import FilterError, build_dashboard
    from .retail_data import ValidationError, identifier, validate_datasets
    from .retail_store import RetailSchemaError, fetch_household, normalize_database_url, replace_datasets
except ImportError:
    from login_throttling import install_login_throttling
    from configuration import settings
    from retail_store import ensure_schema
    from demand_forecasting import build_forecasting
    from churn_analysis import build_churn_analysis
    from basket_analysis import build_basket_analysis
    from analytics import FilterError, build_dashboard
    from retail_data import ValidationError, identifier, validate_datasets
    from retail_store import RetailSchemaError, fetch_household, normalize_database_url, replace_datasets

# Initialize Flask app and session secret key
app = Flask(__name__)
app.config.update(settings(os.environ))
if not app.config["SECRET_KEY"]:
    app.config["SECRET_KEY"] = secrets.token_hex(32)  # Local single-process fallback only.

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
        app.logger.warning("Database initialization failed (%s)", type(exc).__name__)


if not app.config["PRODUCTION"]:
    init_db()


# Fetch joined, sorted retail rows for a given household number
def fetch_household_rows(hshd_num: int):
    return fetch_household(db.engine, hshd_num)


def can_replace_retail(user):
    return bool(user and user.username in app.config["RETAIL_ADMIN_USERS"])


@app.context_processor
def retail_permissions():
    return {"can_replace_retail": can_replace_retail}


@app.errorhandler(413)
def upload_too_large(_):
    return "Upload exceeds the 200 MiB request limit. No retail data was replaced.", 413


# Home page: shows login/register forms or signed-in user view
@app.route("/")
def home():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    return render_template("index.html", user=user)


def valid_account(username, email, password):
    return (0 < len(username) <= 80 and not any(ord(c) < 32 for c in username)
            and len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            and 8 <= len(password) <= 256)


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def require_csrf():
    expected = session.get("csrf_token", "")
    supplied = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
    if not expected or not secrets.compare_digest(expected.encode(), supplied.encode()):
        abort(400, description="Invalid form token. Reload the page and try again.")


@app.before_request
def protect_forms():
    # Upload performs authorization first, then the same CSRF check below.
    if request.method == "POST" and request.endpoint != "upload_data_web":
        require_csrf()


@app.context_processor
def form_security():
    return {"csrf_token": csrf_token}


@app.after_request
def response_security(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "private, no-store"
    if app.config["PRODUCTION"]:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.errorhandler(SQLAlchemyError)
def database_unavailable(exc):
    db.session.rollback()
    app.logger.warning("Database request failed (%s)", type(exc).__name__)
    return "The database is temporarily unavailable. Please retry or contact the administrator.", 503


@app.route("/register", methods=["POST"])
def register():
    username = request.form.get("username", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not valid_account(username, email, password):
        flash("Enter a username (up to 80 characters), valid email, and a password of 8–256 characters.")
        return redirect(url_for("home"))
    if app.config["PRODUCTION"] and username.casefold() in {u.casefold() for u in app.config["RETAIL_ADMIN_USERS"]}:
        flash("This username is reserved. Contact the administrator.")
        return redirect(url_for("home"))
    if User.query.filter(func.lower(User.username) == username.lower()).first() or User.query.filter_by(email=email).first():
        flash("That username or email is already registered.")
        return redirect(url_for("home"))
    user = User(username=username,email=email,password_hash=generate_password_hash(password))
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("That username or email is already registered.")
        return redirect(url_for("home"))
    session.clear()
    session["user_id"] = user.id
    session.permanent = True
    flash("Account created.")
    return redirect(url_for("home"))


@app.route("/login", methods=["POST"])
def login():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    user = User.query.filter(func.lower(User.username) == username.lower()).first() if 0 < len(username) <= 80 else None
    if user and len(password) <= 256 and check_password_hash(user.password_hash, password):
        session.clear()
        session["user_id"] = user.id
        session.permanent = True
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
    query_error = False
    try:
        rows = fetch_household_rows(10)
    except Exception as exc:
        query_error = True
        app.logger.warning("Household query failed (%s)", type(exc).__name__)
        flash("Unable to load household data right now. Please try again.")

    return render_template("hshd10.html", user=user, rows=rows, query_error=query_error), 503 if query_error else 200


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
    query_error = False

    # Read input from POST form or GET query string (?hshd_num=...)
    if request.method == "POST":
        raw_value = request.form.get("hshd_num", "").strip()
    else:
        raw_value = request.args.get("hshd_num", "").strip()

    if raw_value:
        searched = True
        try:
            hshd_num = int(identifier(raw_value, "HSHD_NUM"))
            rows = fetch_household_rows(hshd_num)
        except ValueError:
            flash("Please enter a valid numeric HSHD_NUM.")
        except Exception as exc:
            query_error = True
            app.logger.warning("Household search failed (%s)", type(exc).__name__)
            flash("Unable to search household data right now. Please try again.")

    return render_template(
        "search_hshd.html",
        user=user,
        rows=rows,
        hshd_num=hshd_num,
        raw_value=raw_value,
        searched=searched,
        query_error=query_error,
    ), 503 if query_error else 200


# A complete, validated replacement is restricted to explicitly authorized users.
@app.route("/upload", methods=["GET", "POST"])
def upload_data_web():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access this page.")
        return redirect(url_for("home"))
    if not can_replace_retail(user):
        return "Retail replacement requires an authorized administrator.", 403
    if "upload_csrf" not in session:
        session["upload_csrf"] = csrf_token()
    if request.method == "POST":
        require_csrf()
        if not secrets.compare_digest(session["upload_csrf"].encode(), request.form.get("csrf_token", "").encode()):
            abort(400, description="Invalid upload form token. Reload the upload page and try again.")
        files = [request.files.get(name) for name in ("households", "transactions", "products")]
        if any(f is None or not f.filename or not f.filename.lower().endswith(".csv") for f in files):
            flash("Provide all three CSV files. No retail data was replaced.")
            return render_template("upload_r5.html", user=user), 400
        try:
            data = validate_datasets(*(f.stream for f in files))
        except ValidationError as exc:
            return render_template("upload_r5.html", user=user, counts=exc.counts,
                                   validation_errors=exc.errors), 400
        try:
            replace_datasets(db.engine, data)
        except RetailSchemaError as exc:
            # This exception contains only our fixed operator guidance.
            return render_template("upload_r5.html", user=user, counts=data.counts,
                                   validation_errors=[str(exc)]), 409
        except Exception as exc:
            app.logger.error("Retail replacement failed (%s)", type(exc).__name__)
            return render_template("upload_r5.html", user=user, counts=data.counts,
                                   validation_errors=["Database replacement failed. No retail changes were committed. Please contact the administrator."]), 503
        flash("Retail datasets successfully replaced. " + data.counts.summary())
        return redirect(url_for("search_household"))
    return render_template("upload_r5.html", user=user)


@app.route("/dashboard")
def analytics_dashboard():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access the analytics dashboard.")
        return redirect(url_for("home"))
    status = 200
    model = None
    error = None
    try:
        model = build_dashboard(db.engine, request.args)
    except FilterError as exc:
        status, error = 400, str(exc)
    except Exception as exc:
        app.logger.warning("Dashboard query failed (%s)", type(exc).__name__)
        status, error = 503, "Analytics could not be loaded from the database. Please try again or contact the administrator."
    response = app.make_response((render_template("dashboard.html", user=user, dashboard=model, dashboard_error=error), status))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/basket-analysis")
def basket_analysis():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access Basket Analysis.")
        return redirect(url_for("home"))
    model, error, status = None, None, 200
    try:
        model = build_basket_analysis(db.engine, request.args)
    except FilterError as exc:
        error, status = str(exc), 400
    except Exception as exc:
        app.logger.warning("Basket analysis failed (%s)", type(exc).__name__)
        error, status = "Basket analysis could not be loaded. Please retry or contact the administrator.", 503
    response = app.make_response((render_template("basket_analysis.html", user=user, basket=model, analysis_error=error), status))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/customer-churn")
def customer_churn():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access Customer Churn Analysis.")
        return redirect(url_for("home"))
    model, error, status = None, None, 200
    try:
        model = build_churn_analysis(db.engine, request.args)
    except FilterError as exc:
        error, status = str(exc), 400
    except Exception as exc:
        app.logger.warning("Customer risk analysis failed (%s)", type(exc).__name__)
        error, status = "Customer analysis could not be loaded. Please retry or contact the administrator.", 503
    response = app.make_response((render_template("customer_churn.html", user=user, churn=model, analysis_error=error), status))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/demand-forecasting")
def demand_forecasting():
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Please log in to access External Data and Demand Forecasting.")
        return redirect(url_for("home"))
    model, error, status = None, None, 200
    try:
        model = build_forecasting(db.engine, request.args)
    except FilterError as exc:
        error, status = str(exc), 400
    except Exception as exc:
        app.logger.warning("Demand analysis failed (%s)", type(exc).__name__)
        error, status = "Demand analysis could not be loaded. Please retry or contact the administrator.", 503
    response = app.make_response((render_template("demand_forecasting.html", user=user, forecast=model, analysis_error=error), status))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@lru_cache(maxsize=1)
def plotly_javascript():
    from plotly.offline import get_plotlyjs
    return get_plotlyjs()


@app.route("/dashboard/plotly.js")
def dashboard_plotly():
    user_id = session.get("user_id")
    if not user_id or not db.session.get(User, user_id):
        abort(401)
    # Serve the installed Plotly bundle locally; no third-party CDN is needed.
    response = Response(plotly_javascript(), mimetype="application/javascript")
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


@app.cli.command("init-schema")
def initialize_schema():
    """Explicit, non-destructive initialization; legacy retail tables are refused."""
    try:
        ensure_schema(db.engine)
        db.create_all()
    except Exception as exc:
        raise click.ClickException(f"Schema initialization refused/failed ({type(exc).__name__}). Back up and review the schema; no automatic legacy migration is performed.") from None
    click.echo("Typed retail schema and authentication table are present. Existing rows preserved.")


@app.cli.command("create-admin")
@click.option("--username", prompt=True)
@click.option("--email", prompt=True)
@click.password_option()
def create_admin(username, email, password):
    """Bootstrap an allowlisted administrator using hidden password entry."""
    username, email = username.strip(), email.strip().lower()
    if username not in app.config["RETAIL_ADMIN_USERS"] or not valid_account(username,email,password):
        raise click.ClickException("Use an exact RETAIL_ADMIN_USERS username, a valid email, and an 8–256 character password.")
    if User.query.filter(func.lower(User.username) == username.lower()).first() or User.query.filter_by(email=email).first():
        raise click.ClickException("An account already exists. Verify its owner before granting administrator access.")
    db.session.add(User(username=username,email=email,password_hash=generate_password_hash(password)))
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise click.ClickException("Administrator creation failed. Verify the schema and configuration.") from None
    click.echo("Administrator account created. Password was hashed; no password was printed.")


login_limiter = install_login_throttling(app)


if __name__ == "__main__":
    app.run()
