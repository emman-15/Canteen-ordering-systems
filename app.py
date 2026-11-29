import os
import json
import urllib.request
import ssl
import socket
import smtplib
import threading
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, date, time
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, abort
from jinja2 import ChoiceLoader, FileSystemLoader
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, template_folder='.')
app.secret_key = os.environ.get('SECRET_KEY', 'cmdi_canteen_super_secret_key_2026')

app.jinja_loader = ChoiceLoader([
    FileSystemLoader('.'),
    FileSystemLoader('templates')
])

# Database Connection (Neon PostgreSQL with SQLite Fallback)
db_url = os.environ.get('DATABASE_URL', 'sqlite:///canteen.db')
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
elif db_url.startswith("postgresql://") and not db_url.startswith("postgresql+"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)

app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
}

db = SQLAlchemy(app)

# Email Notifications Configuration
ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', 'emmanuelbarbadillo05@gmail.com')
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '').strip()
MAIL_USERNAME = os.environ.get('MAIL_USERNAME', 'emmanuelbarbadillo05@gmail.com')
MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD', '').strip()

def send_admin_email_async(subject, html_content):
    """Sends asynchronous order notification email to the admin"""
    def _send():
        if RESEND_API_KEY:
            try:
                url = "https://api.resend.com/emails"
                headers = {
                    "Authorization": f"Bearer {RESEND_API_KEY}",
                    "Content-Type": "application/json",
                    "User-Agent": "CMDI-Canteen-System"
                }
                payload = {
                    "from": "CMDI Canteen <onboarding@resend.dev>",
                    "to": [ADMIN_EMAIL],
                    "subject": subject,
                    "html": html_content
                }
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode('utf-8'),
                    headers=headers,
                    method='POST'
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    print(f"[EMAIL SUCCESS] Sent to {ADMIN_EMAIL} via Resend!")
                    return
            except Exception as e_resend:
                print(f"[EMAIL RESEND ERROR]: {e_resend}")

        if MAIL_USERNAME and MAIL_PASSWORD:
            try:
                msg = MIMEMultipart('alternative')
                msg['Subject'] = subject
                msg['From'] = f"CMDI Canteen <{MAIL_USERNAME}>"
                msg['To'] = ADMIN_EMAIL
                msg.attach(MIMEText(html_content, 'html'))
                with smtplib.SMTP('smtp.gmail.com', 587, timeout=10) as server:
                    server.starttls()
                    server.login(MAIL_USERNAME, MAIL_PASSWORD.replace(' ', ''))
                    server.send_message(msg)
                print(f"[EMAIL SUCCESS] Sent via SMTP!")
            except Exception as e_smtp:
                print(f"[EMAIL SMTP ERROR]: {e_smtp}")

    threading.Thread(target=_send, daemon=True).start()

# --- DATABASE MODELS ---
class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default='student')
    name = db.Column(db.String(120), nullable=True)
    student_id = db.Column(db.String(50), nullable=True)
    wallet_balance = db.Column(db.Float, default=0.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class MenuItem(db.Model):
    __tablename__ = 'menu_items'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    price = db.Column(db.Float, nullable=False)
    description = db.Column(db.String(255))
    is_available = db.Column(db.Boolean, default=True)
    image_url = db.Column(db.String(500))

class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    order_type = db.Column(db.String(20), nullable=False, default='takeout')
    total_amount = db.Column(db.Float, nullable=False)
    payment_method = db.Column(db.String(20), default='wallet')
    payment_status = db.Column(db.String(20), default='paid')
    status = db.Column(db.String(20), default='pending')
    
    delivery_address = db.Column(db.String(255), nullable=True)
    contact_number = db.Column(db.String(50), nullable=True)
    delivery_notes = db.Column(db.String(255), nullable=True)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref=db.backref('orders', lazy=True))
    items = db.relationship('OrderItem', backref='order', cascade="all, delete-orphan", lazy=True)

class OrderItem(db.Model):
    __tablename__ = 'order_items'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_items.id'), nullable=True)
    quantity = db.Column(db.Integer, default=1)
    price = db.Column(db.Float, nullable=False)
    menu_item = db.relationship('MenuItem')

class WalletTransaction(db.Model):
    __tablename__ = 'wallet_transactions'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    transaction_type = db.Column(db.String(30), nullable=False)
    description = db.Column(db.String(255), nullable=True)
    reference_no = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref=db.backref('wallet_transactions', lazy=True, order_by="desc(WalletTransaction.created_at)"))

def current_user():
    if 'user_id' in session:
        try:
            return db.session.get(User, session['user_id'])
        except Exception:
            db.session.rollback()
            session.pop('user_id', None)
            return None
    return None

@app.context_processor
def inject_global_vars():
    try:
        cart_count = sum(session.get('cart', {}).values())
    except Exception:
        cart_count = 0
    return dict(current_user=current_user(), cart_count=cart_count, now=datetime.utcnow())

# --- ROUTES ---
@app.route('/')
@app.route('/index')
def index():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    if user.role == 'admin':
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('menu'))

@app.route('/home')
def home():
    return index()

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        
        try:
            user = User.query.filter_by(username=username).first()
            if user and check_password_hash(user.password, password):
                session['user_id'] = user.id
                session['role'] = user.role
                flash(f"Welcome back, {user.name or user.username}!", "success")
                if user.role == 'admin':
                    return redirect(url_for('admin_dashboard'))
                return redirect(url_for('menu'))
            else:
                flash("Invalid username or password. Please try again.", "danger")
        except Exception:
            db.session.rollback()
            flash("Database connecting, please try again in a moment.", "warning")

    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        name = request.form.get('name', '').strip()
        student_id = request.form.get('student_id', '').strip()
        
        if not username or not password or not name:
            flash("Please fill in all required fields.", "danger")
            return redirect(url_for('register'))
            
        try:
            if User.query.filter_by(username=username).first():
                flash("Username already taken. Please choose another one.", "warning")
                return redirect(url_for('register'))
                
            new_user = User(
                username=username,
                password=generate_password_hash(password),
                role='student',
                name=name,
                student_id=student_id or 'CMDI-MEMBER',
                wallet_balance=0.0
            )
            db.session.add(new_user)
            db.session.commit()
            
            flash("Registration successful! You may now sign in to your canteen portal.", "success")
            return redirect(url_for('login'))
        except Exception as e:
            db.session.rollback()
            flash(f"Registration error: {e}", "danger")
            return redirect(url_for('register'))
        
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.clear()
    flash("You have been signed out successfully.", "info")
    return redirect(url_for('login'))

@app.route('/menu')
def menu():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    category = request.args.get('category')
    query = MenuItem.query
    if category and category != 'All':
        query = query.filter_by(category=category)
    items = query.all()
    categories = ['All', 'Meals', 'Snacks', 'Drinks', 'Desserts']
    return render_template('menu.html', items=items, categories=categories, selected_category=category or 'All')

@app.route('/cart')
def cart():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    cart_data = session.get('cart', {})
    cart_items = []
    total = 0.0
    for item_id, qty in cart_data.items():
        item = db.session.get(MenuItem, int(item_id))
        if item and item.is_available:
            subtotal = item.price * qty
            total += subtotal
            cart_items.append({'item': item, 'quantity': qty, 'subtotal': subtotal})
    return render_template('cart.html', cart_items=cart_items, total=total)

@app.route('/cart/add/<int:item_id>', methods=['POST'])
def add_to_cart(item_id):
    item = db.session.get(MenuItem, item_id)
    if not item or not item.is_available:
        flash("Sorry, this item is currently out of stock.", "warning")
        return redirect(url_for('menu'))

    cart_data = session.get('cart', {})
    str_id = str(item_id)
    try:
        qty = int(request.form.get('quantity', 1))
        if qty < 1:
            qty = 1
    except ValueError:
        qty = 1

    cart_data[str_id] = cart_data.get(str_id, 0) + qty
    session['cart'] = cart_data
    session.modified = True
    flash(f"Added {qty} item(s) to your cart!", "success")
    return redirect(request.referrer or url_for('menu'))

@app.route('/cart/update/<int:item_id>/<string:action>', methods=['POST'])
def update_cart_quantity(item_id, action):
    cart_data = session.get('cart', {})
    str_id = str(item_id)
    if str_id in cart_data:
        if action == 'increase':
            cart_data[str_id] += 1
        elif action == 'decrease':
            cart_data[str_id] -= 1
            if cart_data[str_id] <= 0:
                del cart_data[str_id]
        session['cart'] = cart_data
        session.modified = True
    return redirect(url_for('cart'))

@app.route('/cart/remove/<int:item_id>', methods=['POST'])
def remove_from_cart(item_id):
    cart_data = session.get('cart', {})
    str_id = str(item_id)
    if str_id in cart_data:
        del cart_data[str_id]
        session['cart'] = cart_data
        session.modified = True
        flash("Item removed from your order tray.", "info")
    return redirect(url_for('cart'))

@app.route('/checkout', methods=['POST'])
def checkout():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    cart_data = session.get('cart', {})
    if not cart_data:
        flash("Your cart is empty.", "warning")
        return redirect(url_for('menu'))

    order_type = request.form.get('order_type', 'takeout')
    payment_method = request.form.get('payment_method', 'wallet')
    
    delivery_address = request.form.get('delivery_address', '').strip()
    contact_number = request.form.get('contact_number', '').strip()
    delivery_notes = request.form.get('delivery_notes', '').strip()

    if order_type == 'delivery' and not delivery_address:
        flash("Please specify your campus delivery room or office location.", "danger")
        return redirect(url_for('cart'))

    total_amount = 0.0
    order_items_to_create = []
    for item_id, qty in cart_data.items():
        menu_item = db.session.get(MenuItem, int(item_id))
        if menu_item and menu_item.is_available:
            subtotal = menu_item.price * qty
            total_amount += subtotal
            order_items_to_create.append((menu_item, qty, menu_item.price))

    if payment_method == 'wallet':
        if user.wallet_balance < total_amount:
            flash(f"Insufficient wallet balance (₱{user.wallet_balance:.2f}). Please top up first or choose Cash on Pickup.", "danger")
            return redirect(url_for('cart'))
        user.wallet_balance -= total_amount
        pay_status = 'paid'
    else:
        pay_status = 'pending_cash'

    new_order = Order(
        user_id=user.id,
        order_type=order_type,
        total_amount=total_amount,
        payment_method=payment_method,
        payment_status=pay_status,
        status='pending',
        delivery_address=delivery_address if order_type == 'delivery' else None,
        contact_number=contact_number if order_type == 'delivery' else None,
        delivery_notes=delivery_notes if order_type == 'delivery' else None
    )
    db.session.add(new_order)
    db.session.flush()

    if payment_method == 'wallet':
        tx = WalletTransaction(
            user_id=user.id,
            amount=-total_amount,
            transaction_type='order_payment',
            description=f"Payment for Canteen Order #{new_order.id}"
        )
        db.session.add(tx)

    for item, qty, price in order_items_to_create:
        oi = OrderItem(order_id=new_order.id, menu_item_id=item.id, quantity=qty, price=price)
        db.session.add(oi)

    db.session.commit()
    session.pop('cart', None)

    items_rows = "".join([
        f"<tr>"
        f"<td style='padding:10px;border-bottom:1px solid #eee;'>{item.name}</td>"
        f"<td style='padding:10px;border-bottom:1px solid #eee;text-align:center;'>{qty}</td>"
        f"<td style='padding:10px;border-bottom:1px solid #eee;text-align:right;'>₱{price * qty:.2f}</td>"
        f"</tr>"
        for item, qty, price in order_items_to_create
    ])

    delivery_box = ""
    if order_type == 'delivery':
        delivery_box = f"""
        <div style="background-color: #fff3cd; border-left: 4px solid #ff7200; padding: 12px 16px; margin: 15px 0;">
            <p style="margin: 3px 0; color: #856404; font-weight: bold;">🛵 CAMPUS DELIVERY DETAILS:</p>
            <p style="margin: 3px 0;"><strong>Drop-off Location:</strong> {delivery_address}</p>
            <p style="margin: 3px 0;"><strong>Contact Phone:</strong> {contact_number or 'Not provided'}</p>
            <p style="margin: 3px 0;"><strong>Special Notes:</strong> {delivery_notes or 'None'}</p>
        </div>
        """

    email_html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; border: 1px solid #e0e0e0; border-radius: 8px; overflow: hidden;">
        <div style="background-color: #0d3b66; color: white; padding: 20px; text-align: center;">
            <h2 style="margin: 0; color: #ff7200;">CARD-MRI Development Institute, Inc.</h2>
            <h3 style="margin: 6px 0 0 0; font-weight: normal; font-size: 16px;">New Canteen Order Received!</h3>
        </div>
        <div style="padding: 24px; background-color: #ffffff;">
            <p style="font-size: 15px; color: #333;">Hello Admin,</p>
            <p style="font-size: 14px; color: #555;">A new online canteen order has been placed:</p>
            
            <div style="background-color: #f8f9fa; border-left: 4px solid #0d3b66; padding: 12px 16px; margin: 15px 0;">
                <p style="margin: 4px 0;"><strong>Order ID:</strong> #{new_order.id}</p>
                <p style="margin: 4px 0;"><strong>Customer:</strong> {user.name or user.username} (ID: {user.student_id or 'CMDI Member'})</p>
                <p style="margin: 4px 0;"><strong>Service Type:</strong> <span style="color:#ff7200;font-weight:bold;">{order_type.upper()}</span></p>
                <p style="margin: 4px 0;"><strong>Payment:</strong> {payment_method.replace('_', ' ').title()} ({pay_status.upper()})</p>
                <p style="margin: 4px 0;"><strong>Time:</strong> {new_order.created_at.strftime('%b %d, %Y - %I:%M %p')}</p>
            </div>

            {delivery_box}

            <h4 style="color: #0d3b66; margin-top: 20px; border-bottom: 2px solid #0d3b66; padding-bottom: 6px;">Ordered Items:</h4>
            <table style="width: 100%; border-collapse: collapse;">
                <thead>
                    <tr style="background-color: #f1f5f9; color: #0d3b66; font-size: 13px;">
                        <th style="padding: 8px 10px; text-align: left;">Item</th>
                        <th style="padding: 8px 10px; text-align: center;">Qty</th>
                        <th style="padding: 8px 10px; text-align: right;">Price</th>
                    </tr>
                </thead>
                <tbody>
                    {items_rows}
                </tbody>
                <tfoot>
                    <tr style="background-color: #fff8f0;">
                        <td colspan="2" style="padding: 12px 10px; text-align: right; font-weight: bold; font-size: 15px;">Total Amount:</td>
                        <td style="padding: 12px 10px; text-align: right; font-weight: bold; font-size: 17px; color: #ff7200;">₱{total_amount:.2f}</td>
                    </tr>
                </tfoot>
            </table>
        </div>
        <div style="background-color: #0d3b66; color: #ffffff; padding: 12px; text-align: center; font-size: 12px;">
            CMDI Online Canteen Hub — Brgy. Tranca, Bay, Laguna
        </div>
    </div>
    """

    send_admin_email_async(
        f"[CMDI Canteen] New {'DELIVERY' if order_type == 'delivery' else 'Order'} #{new_order.id} (₱{total_amount:.2f})",
        email_html
    )

    flash(f"Order #{new_order.id} placed successfully!", "success")
    return redirect(url_for('orders'))

@app.route('/orders')
def orders():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    user_orders = Order.query.filter_by(user_id=user.id).order_by(Order.created_at.desc()).all()
    return render_template('orders.html', orders=user_orders)

@app.route('/orders/cancel/<int:order_id>', methods=['POST'])
def cancel_order(order_id):
    user = current_user()
    if not user:
        return redirect(url_for('login'))
    order = db.session.get(Order, order_id)
    if order and order.user_id == user.id and order.status == 'pending':
        order.status = 'cancelled'
        if order.payment_method == 'wallet' and order.payment_status == 'paid':
            user.wallet_balance += order.total_amount
            order.payment_status = 'refunded'
            tx = WalletTransaction(
                user_id=user.id,
                amount=order.total_amount,
                transaction_type='order_refund',
                description=f"Automatic refund for cancelled Order #{order.id}"
            )
            db.session.add(tx)
        db.session.commit()
        flash(f"Order #{order.id} has been cancelled and refunded to your wallet.", "info")
    return redirect(url_for('orders'))

@app.route('/my_orders')
def my_orders():
    return orders()

@app.route('/wallet', methods=['GET', 'POST'])
def wallet():
    user = current_user()
    if not user:
        return redirect(url_for('login'))
        
    if request.method == 'POST':
        amount = float(request.form.get('amount', 0))
        ref_no = request.form.get('reference_no', '').strip()
        if amount > 0:
            user.wallet_balance += amount
            tx = WalletTransaction(
                user_id=user.id,
                amount=amount,
                transaction_type='reload',
                description="Account Top-Up via Cashier / Cashless Transfer",
                reference_no=ref_no or None
            )
            db.session.add(tx)
            db.session.commit()
            flash(f"Successfully credited ₱{amount:.2f} to your canteen wallet!", "success")
        else:
            flash("Please enter a valid reload amount.", "warning")
        return redirect(url_for('wallet'))

    transactions = WalletTransaction.query.filter_by(user_id=user.id).order_by(WalletTransaction.created_at.desc()).all()
    return render_template('wallet.html', user=user, transactions=transactions)

# --- ADMIN ROUTES (CRASH-PROOF) ---
@app.route('/admin')
@app.route('/admin/dashboard')
def admin_dashboard():
    user = current_user()
    if not user or user.role != 'admin':
        flash("Admin credentials required to view this page.", "danger")
        return redirect(url_for('login'))

    try:
        total_orders = Order.query.count()
    except Exception:
        total_orders = 0

    try:
        pending_orders = Order.query.filter_by(status='pending').count()
    except Exception:
        pending_orders = 0

    # SAFE TOTAL SALES QUERY: Gamit ang .filter() sa halip na .filter_by()
    try:
        sales_val = db.session.query(db.func.sum(Order.total_amount)).filter(Order.payment_status == 'paid').scalar()
        total_sales = float(sales_val) if sales_val else 0.0
    except Exception:
        total_sales = 0.0

    try:
        total_users = User.query.count()
    except Exception:
        total_users = 0

    try:
        recent_orders = Order.query.order_by(Order.created_at.desc()).limit(8).all()
    except Exception:
        recent_orders = []

    return render_template('admin_dashboard.html',
                           total_orders=total_orders,
                           pending_orders=pending_orders,
                           total_sales=total_sales,
                           total_users=total_users,
                           recent_orders=recent_orders)

@app.route('/admin/orders')
def admin_orders():
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    try:
        orders = Order.query.order_by(Order.created_at.desc()).all()
    except Exception:
        orders = []
    return render_template('admin_orders.html', orders=orders)

@app.route('/admin/order/<int:order_id>/status', methods=['POST'])
def update_order_status(order_id):
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    order = db.session.get(Order, order_id)
    if order:
        new_status = request.form.get('status')
        order.status = new_status
        if new_status == 'completed' and order.payment_method in ['cash_on_pickup', 'cash_on_delivery']:
            order.payment_status = 'paid'
        db.session.commit()
        flash(f"Order #{order.id} status updated to '{new_status.replace('_', ' ').title()}'.", "success")
    return redirect(url_for('admin_orders'))

@app.route('/admin/menu', methods=['GET', 'POST'])
def admin_menu():
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
        
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        category = request.form.get('category', 'Meals')
        price = float(request.form.get('price', 0))
        description = request.form.get('description', '').strip()
        image_url = request.form.get('image_url', '').strip()
        is_avail_str = request.form.get('is_available', '1')
        is_available = True if is_avail_str == '1' else False

        if not image_url:
            image_url = "https://images.unsplash.com/photo-1546069901-ba9599a7e63c?auto=format&fit=crop&w=600&q=80"

        if name and price > 0:
            item = MenuItem(name=name, category=category, price=price, description=description, image_url=image_url, is_available=is_available)
            db.session.add(item)
            db.session.commit()
            flash(f"Successfully added '{name}' to the canteen menu!", "success")
        else:
            flash("Please provide a valid dish name and price.", "warning")
            
        return redirect(url_for('admin_menu'))

    try:
        items = MenuItem.query.order_by(MenuItem.id.desc()).all()
    except Exception:
        items = []
    return render_template('admin_menu.html', items=items)

@app.route('/admin/menu/delete/<int:item_id>', methods=['POST'])
def admin_delete_menu(item_id):
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    item = db.session.get(MenuItem, item_id)
    if item:
        dish_name = item.name
        try:
            OrderItem.query.filter_by(menu_item_id=item_id).update({'menu_item_id': None})
            db.session.delete(item)
            db.session.commit()
            flash(f"'{dish_name}' has been deleted from the menu.", "success")
        except Exception:
            db.session.rollback()
            item.is_available = False
            db.session.commit()
            flash(f"'{dish_name}' has been marked inactive.", "info")
    return redirect(url_for('admin_menu'))

@app.route('/admin/menu/toggle/<int:item_id>', methods=['POST'])
def admin_toggle_menu(item_id):
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    item = db.session.get(MenuItem, item_id)
    if item:
        item.is_available = not item.is_available
        db.session.commit()
        status_text = "AVAILABLE" if item.is_available else "NOT AVAILABLE (Sold Out)"
        flash(f"Status of '{item.name}' changed to {status_text}!", "info")
    return redirect(url_for('admin_menu'))

@app.route('/admin/users')
def admin_users():
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    try:
        users = User.query.all()
    except Exception:
        users = []
    return render_template('admin_users.html', users=users)

@app.route('/admin/user/<int:user_id>/balance', methods=['POST'])
def admin_update_balance(user_id):
    user = current_user()
    if not user or user.role != 'admin':
        return redirect(url_for('login'))
    target_user = db.session.get(User, user_id)
    if target_user:
        new_balance = float(request.form.get('balance', target_user.wallet_balance))
        diff = new_balance - target_user.wallet_balance
        target_user.wallet_balance = new_balance
        
        tx = WalletTransaction(
            user_id=target_user.id,
            amount=diff,
            transaction_type='reload' if diff >= 0 else 'order_payment',
            description="Official Balance Adjustment by Canteen Admin"
        )
        db.session.add(tx)
        db.session.commit()
        flash(f"Wallet balance of {target_user.name or target_user.username} updated to ₱{new_balance:.2f}!", "success")
    return redirect(url_for('admin_users'))

# --- SEEDING & AUTOMATIC SAFE MIGRATIONS ---
with app.app_context():
    try:
        db.create_all()
    except Exception:
        pass

    realistic_food_images = {
        "Chicken Adobo with Rice": "https://images.unsplash.com/photo-1598515214211-89d3c73ae83b?auto=format&fit=crop&w=600&q=80",
        "Pork Sinigang with Rice": "https://images.unsplash.com/photo-1547928576-a4a33237cbc3?auto=format&fit=crop&w=600&q=80",
        "Beef Caldereta with Rice": "https://images.unsplash.com/photo-1534939561126-855b8675edd7?auto=format&fit=crop&w=600&q=80",
        "Crispy Lumpiang Shanghai (4pcs)": "https://images.unsplash.com/photo-1541592106381-b31e9677c0e5?auto=format&fit=crop&w=600&q=80",
        "Pancit Canton Guisado": "https://images.unsplash.com/photo-1612927601601-6638404737ce?auto=format&fit=crop&w=600&q=80",
        "Iced Calamansi Juice": "https://images.unsplash.com/photo-1513558161293-cdaf765ed2fd?auto=format&fit=crop&w=600&q=80",
        "Bottled Mineral Water (500ml)": "https://images.unsplash.com/photo-1548839140-29a749e1bc4e?auto=format&fit=crop&w=600&q=80",
        "Special Halo-Halo": "https://images.unsplash.com/photo-1563805042-7684c019e1cb?auto=format&fit=crop&w=600&q=80"
    }

    try:
        if not User.query.filter_by(username='admin').first():
            admin = User(
                username='admin',
                password=generate_password_hash('admin123'),
                role='admin',
                name='Canteen Administrator',
                student_id='STAFF-001'
            )
            db.session.add(admin)
            db.session.commit()
    except Exception:
        db.session.rollback()

    try:
        if MenuItem.query.count() == 0:
            sample_menu = [
                MenuItem(name="Chicken Adobo with Rice", category="Meals", price=65.0, description="Classic Filipino savory adobo served with hot steamed rice", image_url=realistic_food_images["Chicken Adobo with Rice"]),
                MenuItem(name="Pork Sinigang with Rice", category="Meals", price=75.0, description="Sour tamarind broth with tender pork and fresh vegetables", image_url=realistic_food_images["Pork Sinigang with Rice"]),
                MenuItem(name="Beef Caldereta with Rice", category="Meals", price=85.0, description="Hearty beef tomato stew with bell peppers and potatoes", image_url=realistic_food_images["Beef Caldereta with Rice"]),
                MenuItem(name="Crispy Lumpiang Shanghai (4pcs)", category="Snacks", price=35.0, description="Deep-fried golden spring rolls served with sweet chili dip", image_url=realistic_food_images["Crispy Lumpiang Shanghai (4pcs)"]),
                MenuItem(name="Pancit Canton Guisado", category="Snacks", price=40.0, description="Stir-fried egg noodles tossed with fresh veggies and sliced meats", image_url=realistic_food_images["Pancit Canton Guisado"]),
                MenuItem(name="Iced Calamansi Juice", category="Drinks", price=20.0, description="Freshly squeezed Philippine citrus served ice-cold", image_url=realistic_food_images["Iced Calamansi Juice"]),
                MenuItem(name="Bottled Mineral Water (500ml)", category="Drinks", price=15.0, description="Purified drinking water bottle", image_url=realistic_food_images["Bottled Mineral Water (500ml)"]),
                MenuItem(name="Special Halo-Halo", category="Desserts", price=50.0, description="Shaved ice dessert layered with sweet beans, ube, and leche flan", image_url=realistic_food_images["Special Halo-Halo"])
            ]
            db.session.bulk_save_objects(sample_menu)
            db.session.commit()
    except Exception:
        db.session.rollback()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
