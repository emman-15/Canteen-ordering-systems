import os
import re
from datetime import datetime
from functools import wraps
import jinja2
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash
load_dotenv()
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
# ---------------------------------------------------------------------------
# FLASK CONFIGURATION & DUAL TEMPLATE / STATIC RESOLUTION
# Supports both:
# 1. Normal subfolder structure: templates/ and static/
# 2. Flat GitHub root structure where HTML and CSS are at root level
# ---------------------------------------------------------------------------
app = Flask(
    __name__,
    template_folder='templates' if os.path.isdir(os.path.join(BASE_DIR, 'templates')) else '.',
    static_folder='static' if os.path.isdir(os.path.join(BASE_DIR, 'static')) else '.'
)
# Robust template loader: checks both templates/ folder AND root directory
loaders = []
templates_path = os.path.join(BASE_DIR, 'templates')
if os.path.isdir(templates_path):
    loaders.append(jinja2.FileSystemLoader(templates_path))
loaders.append(jinja2.FileSystemLoader(BASE_DIR))
app.jinja_loader = jinja2.ChoiceLoader(loaders)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'canteen-super-secret-key-prod-2026')
# ---------------------------------------------------------------------------
# DATABASE CONFIGURATION: NEON POSTGRESQL + LOCAL SQLITE FALLBACK
# ---------------------------------------------------------------------------
raw_db_url = os.environ.get('DATABASE_URL', '').strip()
if raw_db_url:
    # Render and Heroku provide postgres:// which SQLAlchemy requires as postgresql://
    if raw_db_url.startswith('postgres://'):
        raw_db_url = raw_db_url.replace('postgres://', 'postgresql://', 1)
    # For Neon and hosted PostgreSQL, ensure SSL mode is required
    if raw_db_url.startswith('postgresql://') and 'sslmode=' not in raw_db_url:
        separator = '&' if '?' in raw_db_url else '?'
        raw_db_url = f"{raw_db_url}{separator}sslmode=require"
    app.config['SQLALCHEMY_DATABASE_URI'] = raw_db_url
    app.config['DB_TYPE'] = 'Neon PostgreSQL'
else:
    db_path = os.path.join(BASE_DIR, 'canteen.db')
    app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{db_path}"
    app.config['DB_TYPE'] = 'Local SQLite'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}
db = SQLAlchemy(app)
# ---------------------------------------------------------------------------
# FALLBACK STATIC FILE SERVING FOR FLAT GITHUB REPOSITORY
# ---------------------------------------------------------------------------
@app.route('/style.css')
@app.route('/static/style.css')
def serve_css():
    static_css = os.path.join(BASE_DIR, 'static', 'style.css')
    if os.path.exists(static_css):
        return send_from_directory(os.path.join(BASE_DIR, 'static'), 'style.css')
    return send_from_directory(BASE_DIR, 'style.css')
# ---------------------------------------------------------------------------
# DATABASE MODELS
# ---------------------------------------------------------------------------
class User(db.Model):
    __tablename__ = 'user'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='user')
    wallet_balance = db.Column(db.Float, nullable=False, default=0.0)
    phone = db.Column(db.String(50), nullable=True, default='')
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())
    orders = db.relationship('Order', backref='user', lazy=True, cascade='all, delete-orphan')
    reservations = db.relationship('Reservation', backref='user', lazy=True, cascade='all, delete-orphan')
class MenuItem(db.Model):
    __tablename__ = 'menu_item'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default='')
    price = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(50), default='General')
    available = db.Column(db.Boolean, default=True)
    image_url = db.Column(db.String(255), default='')
    prep_time = db.Column(db.String(30), default='15 mins')
class Reservation(db.Model):
    __tablename__ = 'reservation'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    customer_name = db.Column(db.String(120), nullable=False)
    customer_phone = db.Column(db.String(50), nullable=False)
    customer_email = db.Column(db.String(120), nullable=False)
    reservation_date = db.Column(db.String(30), nullable=False)
    reservation_time = db.Column(db.String(30), nullable=False)
    party_size = db.Column(db.Integer, nullable=False, default=2)
    table_preference = db.Column(db.String(60), default='Main Dining Hall')
    special_notes = db.Column(db.Text, default='')
    status = db.Column(db.String(30), default='pending')
    created_at = db.Column(db.String(50), default=lambda: datetime.utcnow().isoformat())
    orders = db.relationship('Order', backref='reservation', lazy=True)
class Order(db.Model):
    __tablename__ = 'order'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reservation_id = db.Column(db.Integer, db.ForeignKey('reservation.id'), nullable=True)
    order_type = db.Column(db.String(30), default='pickup')
    total = db.Column(db.Float, nullable=False, default=0.0)
    payment_method = db.Column(db.String(30), default='wallet')
    payment_status = db.Column(db.String(30), default='paid')
    status = db.Column(db.String(30), default='pending')
    pickup_time = db.Column(db.String(60), default='ASAP')
    special_instructions = db.Column(db.Text, default='')
    created_at = db.Column(db.String(50), default=lambda: datetime.utcnow().isoformat())
    items = db.relationship('OrderItem', backref='order', lazy=True, cascade='all, delete-orphan')
class OrderItem(db.Model):
    __tablename__ = 'order_item'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_item.id'), nullable=True)
    item_name = db.Column(db.String(120), nullable=False)
    price = db.Column(db.Float, nullable=False)
    qty = db.Column(db.Integer, nullable=False, default=1)
class TopUpRequest(db.Model):
    """Pending wallet top-up requests that require admin approval."""
    __tablename__ = 'top_up_request'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    provider = db.Column(db.String(50), nullable=False, default='GCash')
    reference_number = db.Column(db.String(120), nullable=False, default='')
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending / approved / rejected
    admin_note = db.Column(db.Text, default='')
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())
    processed_at = db.Column(db.String(50), nullable=True)
    user = db.relationship('User', backref=db.backref('top_up_requests', lazy=True))
# ---------------------------------------------------------------------------
# INITIALIZATION & SEEDING
# ---------------------------------------------------------------------------
def inject_globals():
    cart = get_cart()
    cart_count = sum(cart.values()) if cart else 0
    # Count pending top-up requests for admin badge (safe fallback)
    pending_topups_count = 0
    try:
        if session.get('role') == 'admin':
            pending_topups_count = TopUpRequest.query.filter_by(status='pending').count()
    except Exception:
        pending_topups_count = 0
    return dict(
        current_user=current_user(),
        cart_count=cart_count,
        pending_topups_count=pending_topups_count,
        db_type=app.config.get('DB_TYPE', 'Database'),
        now_year=datetime.utcnow().year,
    )
            amount = 0.0
        payment_provider = request.form.get('provider', 'GCash')
        reference_number = request.form.get('reference_number', '').strip()
        if amount <= 0:
            flash('Please enter a valid top-up amount greater than ₱0.', 'danger')
        else:
            user.wallet_balance += amount
            db.session.commit()
            flash(f'✅ Successfully loaded ₱{amount:.2f} into your wallet via {payment_provider}!', 'success')
            return redirect(url_for('wallet'))
        if not reference_number:
            flash('Please enter your payment reference number.', 'danger')
            return redirect(url_for('wallet'))
        # Create a PENDING top-up request — admin must approve before balance is credited
        top_up = TopUpRequest(
            user_id=user.id,
            amount=amount,
            provider=payment_provider,
            reference_number=reference_number,
            status='pending',
            created_at=datetime.utcnow().isoformat()
        )
        db.session.add(top_up)
        db.session.commit()
        flash(
            f'📋 Top-up request of ₱{amount:.2f} via {payment_provider} submitted! '
            f'Reference: {reference_number}. '
            f'Please wait for admin verification — your balance will be credited once approved.',
            'info'
        )
        return redirect(url_for('wallet'))
    return render_template('wallet.html')
    # Fetch user's top-up request history
    topup_history = TopUpRequest.query.filter_by(user_id=user.id)\
        .order_by(TopUpRequest.created_at.desc()).limit(10).all()
    return render_template('wallet.html', topup_history=topup_history)
# ---------------------------------------------------------------------------
# ADMIN ROUTES: DASHBOARD, ORDERS, RESERVATIONS, MENU, USERS
# ---------------------------------------------------------------------------
@admin_required
def admin_users():
    users = User.query.filter_by(role='user').order_by(User.name).all()
    return render_template('admin_users.html', users=users)
    pending_topups = TopUpRequest.query.filter_by(status='pending')\
        .order_by(TopUpRequest.created_at.asc()).all()
    return render_template('admin_users.html', users=users, pending_topups=pending_topups)
@app.route('/admin/users/topup/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_user_topup(user_id):
    """Manual balance adjustment by admin (direct credit, no request needed)."""
    user = User.query.get(user_id)
    try:
        amount = float(request.form.get('amount', 0))
    return redirect(url_for('admin_users'))
@app.route('/admin/topup/approve/<int:request_id>', methods=['POST'])
@login_required
@admin_required
def admin_topup_approve(request_id):
    """Admin approves a pending top-up request and credits the user's wallet."""
    topup = TopUpRequest.query.get(request_id)
    if not topup or topup.status != 'pending':
        flash('Top-up request not found or already processed.', 'warning')
        return redirect(url_for('admin_users'))
    topup.user.wallet_balance += topup.amount
    topup.status = 'approved'
    topup.processed_at = datetime.utcnow().isoformat()
    db.session.commit()
    flash(
        f'✅ Approved ₱{topup.amount:.2f} top-up for {topup.user.name} '
        f'(Ref: {topup.reference_number}). Balance credited.',
        'success'
    )
    return redirect(url_for('admin_users'))
@app.route('/admin/topup/reject/<int:request_id>', methods=['POST'])
@login_required
@admin_required
def admin_topup_reject(request_id):
    """Admin rejects a pending top-up request."""
    topup = TopUpRequest.query.get(request_id)
    if not topup or topup.status != 'pending':
        flash('Top-up request not found or already processed.', 'warning')
        return redirect(url_for('admin_users'))
    admin_note = request.form.get('admin_note', '').strip()
    topup.status = 'rejected'
    topup.admin_note = admin_note or 'Invalid or unverified payment reference.'
    topup.processed_at = datetime.utcnow().isoformat()
    db.session.commit()
    flash(
        f'❌ Rejected top-up request of ₱{topup.amount:.2f} for {topup.user.name}. '
        f'No balance was added.',
        'info'
    )
    return redirect(url_for('admin_users'))
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(debug=False, host='0.0.0.0', port=port)
