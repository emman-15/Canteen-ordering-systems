import os
from datetime import datetime
from functools import wraps

import jinja2
from dotenv import load_dotenv
from flask import (
    Flask, flash, redirect, render_template,
    request, send_from_directory, session, url_for,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Support both flat repo (templates at root) and subfolder structure
app = Flask(
    __name__,
    template_folder='templates' if os.path.isdir(os.path.join(BASE_DIR, 'templates')) else '.',
    static_folder='static' if os.path.isdir(os.path.join(BASE_DIR, 'static')) else '.'
)

# Search templates in both /templates subfolder AND root directory
_loaders = []
_tmpl_path = os.path.join(BASE_DIR, 'templates')
if os.path.isdir(_tmpl_path):
    _loaders.append(jinja2.FileSystemLoader(_tmpl_path))
_loaders.append(jinja2.FileSystemLoader(BASE_DIR))
app.jinja_loader = jinja2.ChoiceLoader(_loaders)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'canteen-super-secret-key-2026')

# ---------------------------------------------------------------------------
# DATABASE CONFIGURATION
# ---------------------------------------------------------------------------
raw_db_url = os.environ.get('DATABASE_URL', '').strip()

if raw_db_url:
    if raw_db_url.startswith('postgres://'):
        raw_db_url = raw_db_url.replace('postgres://', 'postgresql://', 1)
    if raw_db_url.startswith('postgresql://') and 'sslmode=' not in raw_db_url:
        sep = '&' if '?' in raw_db_url else '?'
        raw_db_url = f"{raw_db_url}{sep}sslmode=require"
    app.config['SQLALCHEMY_DATABASE_URI'] = raw_db_url
    app.config['DB_TYPE'] = 'Neon PostgreSQL'
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{os.path.join(BASE_DIR, 'canteen.db')}"
    app.config['DB_TYPE'] = 'Local SQLite'

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 300}

db = SQLAlchemy(app)


# Serve style.css from root or static/ folder
@app.route('/style.css')
@app.route('/static/style.css')
def serve_css():
    if os.path.exists(os.path.join(BASE_DIR, 'static', 'style.css')):
        return send_from_directory(os.path.join(BASE_DIR, 'static'), 'style.css')
    return send_from_directory(BASE_DIR, 'style.css')


# ---------------------------------------------------------------------------
# MODELS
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


# ---------------------------------------------------------------------------
# DB INIT & SEED
# ---------------------------------------------------------------------------

def init_db():
    db.create_all()

    if not User.query.filter_by(email='admin@canteen.com').first():
        db.session.add(User(
            name='Canteen Admin', email='admin@canteen.com',
            password_hash=generate_password_hash('admin123'),
            role='admin', wallet_balance=0.0, phone='0917-111-2222',
            created_at=datetime.utcnow().isoformat()
        ))

    if not User.query.filter_by(email='student@canteen.com').first():
        db.session.add(User(
            name='Demo Student', email='student@canteen.com',
            password_hash=generate_password_hash('student123'),
            role='user', wallet_balance=500.0, phone='0928-333-4444',
            created_at=datetime.utcnow().isoformat()
        ))

    if MenuItem.query.count() == 0:
        for name, desc, price, cat, icon, prep in [
            ('Chicken Adobo Rice Bowl', 'Savory tender chicken braised in garlic, soy sauce, vinegar, with hot steamed rice.', 65.0, 'Meals', '🍗', '15 mins'),
            ('Sizzling Pork Sisig with Rice', 'Crispy, seasoned minced pork with onions, calamansi, egg, and steamed rice.', 75.0, 'Meals', '🍳', '15 mins'),
            ('Beef Caldereta Rice Bowl', 'Hearty beef stew in rich tomato gravy with bell peppers and potatoes.', 85.0, 'Meals', '🍲', '20 mins'),
            ('Crispy Lechon Kawali', 'Golden deep-fried pork belly with signature spiced liver dipping sauce and rice.', 90.0, 'Meals', '🥓', '15 mins'),
            ('Sinigang na Baboy Soup', 'Pork ribs in sour tamarind broth with kangkong, radish, and tomato.', 80.0, 'Meals', '🥣', '20 mins'),
            ('Crispy Veggie Lumpia (5pcs)', 'Golden-fried vegetable spring rolls served with homemade sweet chili dip.', 40.0, 'Snacks', '🥟', '10 mins'),
            ('Filipino Sweet Spaghetti', 'Classic sweet tomato sauce with savory hotdog slices and grated melted cheese.', 45.0, 'Snacks', '🍝', '10 mins'),
            ('Cheesy Burger with Fries', 'Juicy beef patty with melted cheddar, lettuce, and crispy golden potato fries.', 60.0, 'Snacks', '🍔', '12 mins'),
            ('Clubhouse Sandwich', 'Triple-decker sandwich with ham, egg, cheese, and crunchy vegetable slaw.', 50.0, 'Snacks', '🥪', '10 mins'),
            ('Signature House Iced Tea (16oz)', 'Refreshing freshly brewed black tea with calamansi and honey.', 20.0, 'Drinks', '🍹', '5 mins'),
            ('Fresh Calamansi Juice (16oz)', 'Natural vitamin C packed citrus cooler served chilled.', 25.0, 'Drinks', '🍋', '5 mins'),
            ('Iced Caramel Macchiato', 'Cold espresso layered with fresh milk and sweet caramel drizzle.', 45.0, 'Drinks', '☕', '5 mins'),
            ('Bottled Spring Water (500ml)', 'Purified and chilled drinking water.', 15.0, 'Drinks', '💧', '2 mins'),
            ('Special Halo-Halo Supreme', 'Shaved ice with ube halaya, leche flan, nata de coco, pinipig, and milk.', 55.0, 'Desserts', '🍨', '8 mins'),
            ('Creamy Leche Flan Slice', 'Silky smooth baked caramel custard dessert slice.', 35.0, 'Desserts', '🍮', '5 mins'),
            ('Crispy Banana Turon (3pcs)', 'Sweet banana and jackfruit wrapped and glazed in melted brown sugar.', 25.0, 'Desserts', '🍌', '5 mins'),
        ]:
            db.session.add(MenuItem(name=name, description=desc, price=price,
                                    category=cat, available=True, image_url=icon, prep_time=prep))
    db.session.commit()


with app.app_context():
    try:
        init_db()
    except Exception as e:
        print(f"DB init: {e}")


@app.errorhandler(500)
def handle_500(e):
    import traceback
    return f"<pre style='padding:20px;'>{traceback.format_exc()}</pre>", 500


# ---------------------------------------------------------------------------
# DECORATORS
# ---------------------------------------------------------------------------

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Administrator access required.', 'danger')
            return redirect(url_for('menu'))
        return f(*args, **kwargs)
    return wrapper


def current_user():
    uid = session.get('user_id')
    return User.query.get(uid) if uid else None


def get_cart():
    return session.get('cart', {})


def save_cart(cart):
    session['cart'] = cart
    session.modified = True


@app.context_processor
def inject_globals():
    cart = get_cart()
    return dict(
        current_user=current_user(),
        cart_count=sum(cart.values()) if cart else 0,
        db_type=app.config.get('DB_TYPE', 'Database'),
        now_year=datetime.utcnow().year,
    )


# ---------------------------------------------------------------------------
# AUTH ROUTES
# ---------------------------------------------------------------------------

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('admin_dashboard') if session.get('role') == 'admin' else url_for('menu'))
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        phone = request.form.get('phone', '').strip()
        if not name or not email or not password:
            flash('Name, email, and password are required.', 'danger')
            return redirect(url_for('register'))
        if User.query.filter_by(email=email).first():
            flash('An account with that email already exists.', 'danger')
            return redirect(url_for('register'))
        db.session.add(User(
            name=name, email=email,
            password_hash=generate_password_hash(password),
            role='user', wallet_balance=100.0, phone=phone,
            created_at=datetime.utcnow().isoformat()
        ))
        db.session.commit()
        flash('Account created with P100 welcome balance! Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password_hash, password):
            session['user_id'] = user.id
            session['role'] = user.role
            session['name'] = user.name
            flash(f'Welcome back, {user.name}!', 'success')
            return redirect(url_for('admin_dashboard') if user.role == 'admin' else url_for('menu'))
        flash('Invalid email or password.', 'danger')
        return redirect(url_for('login'))
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


# ---------------------------------------------------------------------------
# MENU & CART
# ---------------------------------------------------------------------------

@app.route('/menu')
@login_required
def menu():
    category_filter = request.args.get('category', '').strip()
    search_query = request.args.get('q', '').strip()
    query = MenuItem.query.filter_by(available=True)
    if category_filter and category_filter != 'All':
        query = query.filter_by(category=category_filter)
    if search_query:
        query = query.filter(MenuItem.name.ilike(f'%{search_query}%'))
    items = query.order_by(MenuItem.category, MenuItem.name).all()
    all_categories = [c[0] for c in db.session.query(MenuItem.category).distinct().order_by(MenuItem.category).all()]
    return render_template('menu.html', items=items, categories=all_categories,
                           active_category=category_filter or 'All', search_query=search_query)


@app.route('/cart/add/<int:item_id>', methods=['POST'])
@login_required
def add_to_cart(item_id):
    item = MenuItem.query.get(item_id)
    if not item or not item.available:
        flash('That item is currently unavailable.', 'warning')
        return redirect(url_for('menu'))
    qty = int(request.form.get('qty', 1))
    cart = get_cart()
    key = str(item_id)
    cart[key] = cart.get(key, 0) + max(1, qty)
    save_cart(cart)
    flash(f'Added {qty}x "{item.name}" to your cart.', 'success')
    return redirect(request.referrer or url_for('menu'))


@app.route('/cart')
@login_required
def cart():
    user = current_user()
    cart_data = get_cart()
    line_items = []
    total = 0.0
    for item_id_str, qty in list(cart_data.items()):
        item = MenuItem.query.get(int(item_id_str))
        if not item or not item.available:
            continue
        subtotal = item.price * qty
        total += subtotal
        line_items.append({'item': item, 'qty': qty, 'subtotal': subtotal})
    active_reservations = Reservation.query.filter(
        Reservation.user_id == user.id,
        Reservation.status.in_(['pending', 'confirmed'])
    ).order_by(Reservation.reservation_date.desc()).all()
    return render_template('cart.html', line_items=line_items, total=total,
                           active_reservations=active_reservations)


@app.route('/cart/update/<int:item_id>', methods=['POST'])
@login_required
def update_cart(item_id):
    try:
        qty = int(request.form.get('qty', 1))
    except ValueError:
        qty = 1
    cart = get_cart()
    key = str(item_id)
    if qty <= 0:
        cart.pop(key, None)
    else:
        cart[key] = qty
    save_cart(cart)
    return redirect(url_for('cart'))


@app.route('/cart/remove/<int:item_id>', methods=['POST'])
@login_required
def remove_from_cart(item_id):
    get_cart().pop(str(item_id), None)
    save_cart(get_cart())
    flash('Item removed from cart.', 'info')
    return redirect(url_for('cart'))


@app.route('/checkout', methods=['POST'])
@login_required
def checkout():
    user = current_user()
    cart_data = get_cart()
    if not cart_data:
        flash('Your cart is empty.', 'warning')
        return redirect(url_for('menu'))
    order_type = request.form.get('order_type', 'pickup')
    pickup_time = request.form.get('pickup_time', 'ASAP').strip() or 'ASAP'
    payment_method = request.form.get('payment_method', 'wallet')
    special_instructions = request.form.get('special_instructions', '').strip()
    reservation_id_raw = request.form.get('reservation_id')
    reservation_id = int(reservation_id_raw) if reservation_id_raw and reservation_id_raw.isdigit() else None
    total = 0.0
    order_items_to_create = []
    for item_id_str, qty in cart_data.items():
        item = MenuItem.query.get(int(item_id_str))
        if not item or not item.available:
            continue
        total += item.price * qty
        order_items_to_create.append((item.id, item.name, item.price, qty))
    if not order_items_to_create:
        flash('Selected items are no longer available.', 'danger')
        save_cart({})
        return redirect(url_for('menu'))
    payment_status = 'paid'
    if payment_method == 'wallet':
        if user.wallet_balance < total:
            flash(f'Insufficient balance! Need P{total - user.wallet_balance:.2f} more.', 'danger')
            return redirect(url_for('wallet'))
        user.wallet_balance -= total
    elif payment_method == 'cash':
        payment_status = 'pending'
    new_order = Order(
        user_id=user.id, reservation_id=reservation_id, order_type=order_type,
        total=total, payment_method=payment_method, payment_status=payment_status,
        status='pending', pickup_time=pickup_time, special_instructions=special_instructions,
        created_at=datetime.utcnow().isoformat()
    )
    db.session.add(new_order)
    db.session.flush()
    for m_id, name, price, qty in order_items_to_create:
        db.session.add(OrderItem(order_id=new_order.id, menu_item_id=m_id,
                                  item_name=name, price=price, qty=qty))
    db.session.commit()
    save_cart({})
    flash(f'Order #{new_order.id} placed successfully!', 'success')
    return redirect(url_for('orders'))


@app.route('/orders')
@login_required
def orders():
    user = current_user()
    return render_template('orders.html',
                           orders=Order.query.filter_by(user_id=user.id).order_by(Order.created_at.desc()).all())


@app.route('/orders/cancel/<int:order_id>', methods=['POST'])
@login_required
def cancel_order(order_id):
    user = current_user()
    order = Order.query.filter_by(id=order_id, user_id=user.id).first()
    if not order:
        flash('Order not found.', 'danger')
        return redirect(url_for('orders'))
    if order.status != 'pending':
        flash('Only pending orders can be cancelled.', 'warning')
        return redirect(url_for('orders'))
    if order.payment_method == 'wallet' and order.payment_status == 'paid':
        user.wallet_balance += order.total
        order.payment_status = 'refunded'
        flash(f'Order #{order.id} cancelled. P{order.total:.2f} refunded.', 'success')
    else:
        flash(f'Order #{order.id} cancelled.', 'info')
    order.status = 'cancelled'
    db.session.commit()
    return redirect(url_for('orders'))


# ---------------------------------------------------------------------------
# RESERVATIONS
# ---------------------------------------------------------------------------

@app.route('/reservations', methods=['GET', 'POST'])
@login_required
def reservations():
    user = current_user()
    if request.method == 'POST':
        reservation_date = request.form.get('reservation_date', '').strip()
        reservation_time = request.form.get('reservation_time', '').strip()
        if not reservation_date or not reservation_time:
            flash('Please select both a date and time.', 'danger')
            return redirect(url_for('reservations'))
        new_res = Reservation(
            user_id=user.id,
            customer_name=request.form.get('customer_name', '').strip() or user.name,
            customer_phone=request.form.get('customer_phone', '').strip() or user.phone or 'N/A',
            customer_email=request.form.get('customer_email', '').strip() or user.email,
            reservation_date=reservation_date, reservation_time=reservation_time,
            party_size=int(request.form.get('party_size', 2)),
            table_preference=request.form.get('table_preference', 'Main Dining Hall'),
            special_notes=request.form.get('special_notes', '').strip(),
            status='pending', created_at=datetime.utcnow().isoformat()
        )
        db.session.add(new_res)
        db.session.commit()
        flash(f'Reservation #{new_res.id} placed for {reservation_date} at {reservation_time}.', 'success')
        return redirect(url_for('reservations'))
    user_reservations = Reservation.query.filter_by(user_id=user.id).order_by(Reservation.created_at.desc()).all()
    return render_template('reservations.html', reservations=user_reservations,
                           today_str=datetime.utcnow().strftime('%Y-%m-%d'))


@app.route('/reservations/cancel/<int:reservation_id>', methods=['POST'])
@login_required
def cancel_reservation(reservation_id):
    user = current_user()
    res = Reservation.query.filter_by(id=reservation_id, user_id=user.id).first()
    if not res:
        flash('Reservation not found.', 'danger')
        return redirect(url_for('reservations'))
    if res.status in ('completed', 'cancelled'):
        flash('This reservation cannot be cancelled.', 'warning')
        return redirect(url_for('reservations'))
    res.status = 'cancelled'
    db.session.commit()
    flash(f'Reservation #{res.id} cancelled.', 'info')
    return redirect(url_for('reservations'))


# ---------------------------------------------------------------------------
# WALLET
# ---------------------------------------------------------------------------

@app.route('/wallet', methods=['GET', 'POST'])
@login_required
def wallet():
    user = current_user()
    if request.method == 'POST':
        try:
            amount = float(request.form.get('amount', 0))
        except ValueError:
            amount = 0.0
        provider = request.form.get('provider', 'GCash')
        if amount <= 0:
            flash('Please enter a valid amount.', 'danger')
        else:
            user.wallet_balance += amount
            db.session.commit()
            flash(f'Successfully loaded P{amount:.2f} via {provider}!', 'success')
        return redirect(url_for('wallet'))
    return render_template('wallet.html')


# ---------------------------------------------------------------------------
# ADMIN ROUTES
# ---------------------------------------------------------------------------

@app.route('/admin')
@login_required
@admin_required
def admin_dashboard():
    total_users = User.query.filter_by(role='user').count()
    total_items = MenuItem.query.count()
    total_orders = Order.query.count()
    pending_orders = Order.query.filter(Order.status.in_(['pending', 'preparing'])).count()
    total_reservations = Reservation.query.count()
    pending_reservations = Reservation.query.filter(Reservation.status.in_(['pending', 'confirmed'])).count()
    revenue = float(db.session.query(db.func.coalesce(db.func.sum(Order.total), 0.0)).filter(Order.status != 'cancelled').scalar() or 0.0)
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(8).all()
    upcoming_reservations = Reservation.query.order_by(Reservation.reservation_date.desc(), Reservation.reservation_time.desc()).limit(6).all()
    return render_template('admin_dashboard.html',
                           total_users=total_users, total_items=total_items,
                           total_orders=total_orders, pending_orders=pending_orders,
                           total_reservations=total_reservations, pending_reservations=pending_reservations,
                           revenue=revenue, recent_orders=recent_orders,
                           upcoming_reservations=upcoming_reservations)


@app.route('/admin/orders')
@login_required
@admin_required
def admin_orders():
    status_filter = request.args.get('status', 'all')
    type_filter = request.args.get('type', 'all')
    query = Order.query
    if status_filter != 'all':
        query = query.filter_by(status=status_filter)
    if type_filter != 'all':
        query = query.filter_by(order_type=type_filter)
    return render_template('admin_orders.html', orders=query.order_by(Order.created_at.desc()).all(),
                           active_status=status_filter, active_type=type_filter)


@app.route('/admin/orders/status/<int:order_id>', methods=['POST'])
@login_required
@admin_required
def admin_order_status(order_id):
    order = Order.query.get(order_id)
    new_status = request.form.get('status')
    if order and new_status in ('pending', 'preparing', 'ready', 'completed', 'cancelled'):
        if new_status == 'cancelled' and order.status != 'cancelled':
            if order.payment_method == 'wallet' and order.payment_status == 'paid':
                order.user.wallet_balance += order.total
                order.payment_status = 'refunded'
                flash(f'Order #{order.id} cancelled. P{order.total:.2f} refunded to {order.user.name}.', 'info')
        order.status = new_status
        db.session.commit()
        flash(f'Order #{order_id} marked as {new_status.upper()}.', 'success')
    return redirect(request.referrer or url_for('admin_orders'))


@app.route('/admin/reservations')
@login_required
@admin_required
def admin_reservations():
    status_filter = request.args.get('status', 'all')
    date_filter = request.args.get('date', '').strip()
    query = Reservation.query
    if status_filter != 'all':
        query = query.filter_by(status=status_filter)
    if date_filter:
        query = query.filter_by(reservation_date=date_filter)
    return render_template('admin_reservations.html',
                           reservations=query.order_by(Reservation.reservation_date.desc(), Reservation.reservation_time.desc()).all(),
                           active_status=status_filter, active_date=date_filter)


@app.route('/admin/reservations/status/<int:reservation_id>', methods=['POST'])
@login_required
@admin_required
def admin_reservation_status(reservation_id):
    res = Reservation.query.get(reservation_id)
    new_status = request.form.get('status')
    if res and new_status in ('pending', 'confirmed', 'seated', 'completed', 'cancelled'):
        res.status = new_status
        db.session.commit()
        flash(f'Reservation #{res.id} marked as {new_status.upper()}.', 'success')
    return redirect(request.referrer or url_for('admin_reservations'))


@app.route('/admin/menu')
@login_required
@admin_required
def admin_menu():
    items = MenuItem.query.order_by(MenuItem.category, MenuItem.name).all()
    categories = [c[0] for c in db.session.query(MenuItem.category).distinct().all()]
    return render_template('admin_menu.html', items=items, categories=categories)


@app.route('/admin/menu/add', methods=['POST'])
@login_required
@admin_required
def admin_menu_add():
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()
    category = request.form.get('category', 'General').strip() or 'General'
    image_url = request.form.get('image_url', '').strip()
    prep_time = request.form.get('prep_time', '15 mins').strip() or '15 mins'
    try:
        price = float(request.form.get('price', 0))
    except ValueError:
        price = 0.0
    if not name or price <= 0:
        flash('Name and valid price are required.', 'danger')
        return redirect(url_for('admin_menu'))
    db.session.add(MenuItem(name=name, description=description, price=price,
                             category=category, available=True,
                             image_url=image_url or '🍽️', prep_time=prep_time))
    db.session.commit()
    flash(f'Added "{name}" to the menu.', 'success')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/toggle/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_toggle(item_id):
    item = MenuItem.query.get(item_id)
    if item:
        item.available = not item.available
        db.session.commit()
        flash(f'"{item.name}" is now {"Available" if item.available else "Hidden"}.', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/delete/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_delete(item_id):
    item = MenuItem.query.get(item_id)
    if item:
        db.session.delete(item)
        db.session.commit()
        flash(f'Deleted "{item.name}".', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    users = User.query.filter_by(role='user').order_by(User.name).all()
    return render_template('admin_users.html', users=users)


@app.route('/admin/users/topup/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_user_topup(user_id):
    user = User.query.get(user_id)
    try:
        amount = float(request.form.get('amount', 0))
    except ValueError:
        amount = 0.0
    if user and amount > 0:
        user.wallet_balance += amount
        db.session.commit()
        flash(f'Added P{amount:.2f} to {user.name}\'s wallet.', 'success')
    else:
        flash('Invalid amount.', 'danger')
    return redirect(url_for('admin_users'))


if __name__ == '__main__':
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
