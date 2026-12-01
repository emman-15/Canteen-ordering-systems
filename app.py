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
    reference_number = request.form.get('reference_number', '').strip()
    if not user or amount <= 0 or amount > 10000:
        flash('Invalid user or amount.', 'danger')
    elif not reference_number or len(reference_number) < 4:
        flash('Please enter a valid reference number (at least 4 characters).', 'danger')
    elif WalletTransaction.query.filter(
        db.func.lower(WalletTransaction.reference_number) == reference_number.lower()
    ).first():
        flash('This reference number has already been used.', 'danger')
    else:
        user.wallet_balance += amount
        db.session.add(WalletTransaction(
            user_id=user.id,
            amount=amount,
            provider='Admin Counter',
            reference_number=reference_number,
            created_at=datetime.utcnow().isoformat()
        ))
        db.session.commit()
        flash(f'Added P{amount:.2f} to {user.name}\'s wallet (Ref: {reference_number}).', 'success')
    return redirect(url_for('admin_users'))


if __name__ == '__main__':
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
