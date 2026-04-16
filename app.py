import os
import sqlite3
import time
import math
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from config import Config

app = Flask(__name__)
app.config.from_object(Config)
socketio = SocketIO(app, cors_allowed_origins="*")

# Ensure upload folder exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ---------- Database helpers ----------
def get_db():
    db = sqlite3.connect(app.config['DATABASE'])
    db.row_factory = sqlite3.Row
    return db

def init_db():
    """Create tables if not exist."""
    db = get_db()
    cursor = db.cursor()
    # Users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            mobile TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            avatar TEXT,
            rating REAL DEFAULT 0,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    # Posts table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('lost', 'found')),
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            image_path TEXT,
            location TEXT NOT NULL,
            lat REAL,
            lng REAL,
            date TEXT NOT NULL,
            status TEXT DEFAULT 'open' CHECK(status IN ('open', 'claimed', 'closed')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    # Notifications table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            link TEXT,
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    # Messages table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            post_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (sender_id) REFERENCES users(id),
            FOREIGN KEY (receiver_id) REFERENCES users(id),
            FOREIGN KEY (post_id) REFERENCES posts(id)
        )
    ''')
    db.commit()
    cursor.close()
    db.close()

with app.app_context():
    init_db()

# ---------- Helper for distance calculation ----------
def haversine(lat1, lon1, lat2, lon2):
    R = 6371  # km
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

# ---------- Routes for HTML pages ----------
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/login')
def login_page():
    return render_template('login.html')

@app.route('/register', methods=['POST'])
def register():
    name = request.form['name']
    email = request.form['email'].strip().lower()
    mobile = request.form['mobile']
    password = generate_password_hash(request.form['password'])

    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute(
            'INSERT INTO users (name, email, mobile, password) VALUES (?, ?, ?, ?)',
            (name, email, mobile, password)
        )
        db.commit()
        flash('Registration successful! Please login.', 'success')
    except sqlite3.IntegrityError:
        flash('Email or mobile already registered!', 'danger')
    finally:
        cursor.close()
        db.close()
    return redirect(url_for('login_page'))

@app.route('/login', methods=['POST'])
def login():
    username = request.form['username'].strip().lower()
    password = request.form['password']

    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT * FROM users WHERE email = ? OR mobile = ?', (username, username))
    user = cursor.fetchone()
    cursor.close()
    db.close()

    if user and check_password_hash(user['password'], password):
        session['user_id'] = user['id']
        session['user_name'] = user['name']
        session['user_email'] = user['email']
        flash(f'Welcome back, {user["name"]}!', 'success')
        return redirect(url_for('index'))
    else:
        flash('Invalid credentials!', 'danger')
        return redirect(url_for('login_page'))

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('index'))

@app.route('/profile')
def profile():
    if 'user_id' not in session:
        flash('Please login to view profile.', 'danger')
        return redirect(url_for('login_page'))
    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT name, email, mobile, avatar FROM users WHERE id = ?', (session['user_id'],))
    user = cursor.fetchone()
    cursor.close()
    db.close()
    return render_template('profile.html', user=user)

@app.route('/profile/update', methods=['POST'])
def update_profile():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.get_json()
    name = data.get('name')
    email = data.get('email')
    mobile = data.get('mobile')
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute('UPDATE users SET name=?, email=?, mobile=? WHERE id=?',
                       (name, email, mobile, session['user_id']))
        db.commit()
        session['user_name'] = name
        session['user_email'] = email
        return jsonify({'success': True, 'message': 'Profile updated'})
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'message': 'Email or mobile already taken'}), 400
    finally:
        cursor.close()
        db.close()

@app.route('/profile/upload_avatar', methods=['POST'])
def upload_avatar():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    if 'avatar' not in request.files:
        return jsonify({'error': 'No file'}), 400
    file = request.files['avatar']
    if file and allowed_file(file.filename):
        ext = file.filename.rsplit('.', 1)[1].lower()
        filename = secure_filename(f"avatar_{session['user_id']}_{int(time.time())}.{ext}")
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        avatar_path = f'/static/uploads/{filename}'
        db = get_db()
        cursor = db.cursor()
        cursor.execute('UPDATE users SET avatar = ? WHERE id = ?', (avatar_path, session['user_id']))
        db.commit()
        cursor.close()
        db.close()
        return jsonify({'success': True, 'avatar': avatar_path})
    return jsonify({'error': 'Invalid file'}), 400

@app.route('/report')
def report_page():
    if 'user_id' not in session:
        flash('Please login to report an item.', 'danger')
        return redirect(url_for('login_page'))
    return render_template('report.html')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        flash('Please login to view dashboard.', 'danger')
        return redirect(url_for('login_page'))
    return render_template('dashboard.html')

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/contact')
def contact():
    return render_template('contact.html')

@app.route('/contact', methods=['POST'])
def contact_submit():
    name = request.form.get('name')
    email = request.form.get('email')
    subject = request.form.get('subject')
    message = request.form.get('message')
    flash(f'Thank you {name}! Your message has been sent.', 'success')
    return redirect(url_for('contact'))

@app.route('/search')
def search():
    location = request.args.get('location', '')
    category = request.args.get('category', '')
    keywords = request.args.get('keywords', '')
    db = get_db()
    cursor = db.cursor()
    query = '''
        SELECT p.*, u.name as user_name
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.type = 'found' AND p.status = 'open'
    '''
    params = []
    if location:
        query += ' AND p.location LIKE ?'
        params.append(f'%{location}%')
    if category:
        query += ' AND p.category = ?'
        params.append(category)
    if keywords:
        query += ' AND (p.title LIKE ? OR p.description LIKE ?)'
        params.append(f'%{keywords}%')
        params.append(f'%{keywords}%')
    query += ' ORDER BY p.created_at DESC'
    cursor.execute(query, params)
    posts = [dict(row) for row in cursor.fetchall()]
    cursor.close()
    db.close()
    return render_template('search_results.html', posts=posts, location=location, category=category, keywords=keywords)

@app.route('/api/search')
def api_search():
    """JSON endpoint for pagination and filters"""
    page = int(request.args.get('page', 1))
    per_page = 10
    location = request.args.get('location', '')
    category = request.args.get('category', '')
    keywords = request.args.get('keywords', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    sort = request.args.get('sort', 'recent')
    lat = request.args.get('lat', type=float)
    lng = request.args.get('lng', type=float)
    distance = request.args.get('distance', type=float)

    offset = (page - 1) * per_page
    db = get_db()
    cursor = db.cursor()
    query = '''
        SELECT p.*, u.name as user_name, u.rating as user_rating
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.type = 'found' AND p.status = 'open'
    '''
    params = []
    if location:
        query += ' AND p.location LIKE ?'
        params.append(f'%{location}%')
    if category:
        query += ' AND p.category = ?'
        params.append(category)
    if keywords:
        query += ' AND (p.title LIKE ? OR p.description LIKE ?)'
        params.append(f'%{keywords}%')
        params.append(f'%{keywords}%')
    if date_from:
        query += ' AND p.date >= ?'
        params.append(date_from)
    if date_to:
        query += ' AND p.date <= ?'
        params.append(date_to)

    # Distance filtering (if lat/lng provided)
    if lat is not None and lng is not None and distance is not None:
        cursor.execute(query, params)
        all_posts = [dict(row) for row in cursor.fetchall()]
        filtered = []
        for post in all_posts:
            if post['lat'] is not None and post['lng'] is not None:
                d = haversine(lat, lng, post['lat'], post['lng'])
                if d <= distance:
                    post['distance'] = d
                    filtered.append(post)
        if sort == 'distance':
            filtered.sort(key=lambda x: x.get('distance', float('inf')))
        elif sort == 'rating':
            filtered.sort(key=lambda x: x.get('user_rating', 0), reverse=True)
        else:
            filtered.sort(key=lambda x: x['created_at'], reverse=True)
        total = len(filtered)
        posts = filtered[offset:offset+per_page]
    else:
        if sort == 'distance':
            query += ' ORDER BY p.created_at DESC'
        elif sort == 'rating':
            query += ' ORDER BY u.rating DESC'
        else:
            query += ' ORDER BY p.created_at DESC'
        query += ' LIMIT ? OFFSET ?'
        params.extend([per_page, offset])
        cursor.execute(query, params)
        posts = [dict(row) for row in cursor.fetchall()]
        count_query = query.replace('SELECT p.*, u.name as user_name, u.rating as user_rating', 'SELECT COUNT(*) as cnt')
        count_params = params[:-2] if not lat else params
        cursor.execute(count_query, count_params)
        total = cursor.fetchone()['cnt']

    for post in posts:
        post['image_url'] = post['image_path'] if post['image_path'] else None

    cursor.close()
    db.close()
    return jsonify({'posts': posts, 'total': total})

@app.route('/post/<int:post_id>')
def post_detail(post_id):
    return render_template('post_detail.html', post_id=post_id)

# ---------- API routes ----------
@app.route('/api/posts/found/recent')
def api_recent_found():
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        SELECT p.*, u.name as user_name
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.type = 'found' AND p.status = 'open'
        ORDER BY p.created_at DESC
        LIMIT 10
    ''')
    posts = [dict(row) for row in cursor.fetchall()]
    for post in posts:
        post['image_url'] = post['image_path'] if post['image_path'] else None
    cursor.close()
    db.close()
    return jsonify(posts)

@app.route('/api/user/posts')
def api_user_posts():
    if 'user_id' not in session:
        return jsonify({'lost': [], 'found': [], 'notifications': 0})
    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT * FROM posts WHERE user_id = ? AND type = "lost" ORDER BY created_at DESC', (session['user_id'],))
    lost = [dict(row) for row in cursor.fetchall()]
    cursor.execute('SELECT * FROM posts WHERE user_id = ? AND type = "found" ORDER BY created_at DESC', (session['user_id'],))
    found = [dict(row) for row in cursor.fetchall()]
    cursor.execute('SELECT COUNT(*) as cnt FROM notifications WHERE user_id = ? AND is_read = 0', (session['user_id'],))
    notif_count = cursor.fetchone()['cnt']
    cursor.close()
    db.close()
    return jsonify({'lost': lost, 'found': found, 'notifications': notif_count})

@app.route('/api/post/<int:post_id>')
def api_post_detail(post_id):
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        SELECT p.*, u.name as user_name, u.mobile as user_mobile, u.rating as user_rating, u.avatar as user_avatar
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.id = ?
    ''', (post_id,))
    row = cursor.fetchone()
    cursor.close()
    db.close()
    if not row:
        return jsonify({'error': 'Post not found'}), 404
    post = dict(row)
    post['image_url'] = post['image_path'] if post['image_path'] else None
    if 'user_id' not in session or session['user_id'] != post['user_id']:
        post['user_mobile'] = None
    return jsonify(post)

@app.route('/api/notifications')
def api_notifications():
    if 'user_id' not in session:
        return jsonify({'notifications': [], 'unread_count': 0})
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        SELECT * FROM notifications WHERE user_id = ?
        ORDER BY created_at DESC LIMIT 20
    ''', (session['user_id'],))
    notifs = [dict(row) for row in cursor.fetchall()]
    cursor.execute('SELECT COUNT(*) as cnt FROM notifications WHERE user_id = ? AND is_read = 0', (session['user_id'],))
    unread = cursor.fetchone()['cnt']
    cursor.close()
    db.close()
    return jsonify({'notifications': notifs, 'unread_count': unread})

@app.route('/api/notifications/read/<int:notif_id>', methods=['POST'])
def mark_notification_read(notif_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    db = get_db()
    cursor = db.cursor()
    cursor.execute('UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?',
                   (notif_id, session['user_id']))
    db.commit()
    cursor.close()
    db.close()
    return jsonify({'success': True})

# ---------- Messages API (Chat) ----------
@app.route('/api/messages/<int:post_id>')
def get_messages(post_id):
    if 'user_id' not in session:
        return jsonify([])
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        SELECT m.*, u.name as sender_name
        FROM messages m
        JOIN users u ON m.sender_id = u.id
        WHERE m.post_id = ? AND (m.sender_id = ? OR m.receiver_id = ?)
        ORDER BY m.created_at ASC
    ''', (post_id, session['user_id'], session['user_id']))
    messages = [dict(row) for row in cursor.fetchall()]
    cursor.close()
    db.close()
    return jsonify(messages)

# Socket.IO events
@socketio.on('join')
def handle_join(data):
    room = data['room']
    join_room(room)

@socketio.on('leave')
def handle_leave(data):
    room = data['room']
    leave_room(room)

@socketio.on('send_message')
def handle_send_message(data):
    if 'user_id' not in session:
        return
    room = data['room']
    receiver_id = data['receiver_id']
    post_id = data['post_id']
    message = data['message']
    sender_id = session['user_id']
    sender_name = session['user_name']

    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        INSERT INTO messages (sender_id, receiver_id, post_id, message)
        VALUES (?, ?, ?, ?)
    ''', (sender_id, receiver_id, post_id, message))
    db.commit()
    cursor.close()
    db.close()

    emit('new_message', {
        'sender_id': sender_id,
        'sender_name': sender_name,
        'message': message,
        'timestamp': time.time()
    }, room=room)

# ---------- Map API ----------
@app.route('/map')
def map_page():
    return render_template('map.html')

@app.route('/api/map/items')
def api_map_items():
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        SELECT id, title, location, lat, lng, date, category
        FROM posts
        WHERE type = 'found' AND status = 'open' AND lat IS NOT NULL AND lng IS NOT NULL
    ''')
    items = [dict(row) for row in cursor.fetchall()]
    cursor.close()
    db.close()
    return jsonify(items)

# ---------- Post lost/found with lat/lng ----------
@app.route('/post/lost', methods=['POST'])
def post_lost():
    if 'user_id' not in session:
        flash('Please login first.', 'danger')
        return redirect(url_for('login_page'))

    category = request.form['category']
    title = request.form['title']
    description = request.form.get('description', '')
    location = request.form['location']
    date = request.form['date']
    lat = request.form.get('lat', type=float)
    lng = request.form.get('lng', type=float)

    image_path = None
    if 'images' in request.files:
        file = request.files['images']
        if file and allowed_file(file.filename):
            filename = secure_filename(f"{int(time.time())}_{file.filename}")
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            image_path = f'/static/uploads/{filename}'

    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        INSERT INTO posts (user_id, type, category, title, description, image_path, location, lat, lng, date)
        VALUES (?, 'lost', ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (session['user_id'], category, title, description, image_path, location, lat, lng, date))
    db.commit()
    cursor.close()
    db.close()
    flash('Lost item reported successfully!', 'success')
    return redirect(url_for('index'))

@app.route('/post/found', methods=['POST'])
def post_found():
    if 'user_id' not in session:
        flash('Please login first.', 'danger')
        return redirect(url_for('login_page'))

    category = request.form['category']
    title = request.form['title']
    description = request.form.get('description', '')
    location = request.form['location']
    date = request.form['date']
    lat = request.form.get('lat', type=float)
    lng = request.form.get('lng', type=float)

    image_path = None
    if 'images' in request.files:
        file = request.files['images']
        if file and allowed_file(file.filename):
            filename = secure_filename(f"{int(time.time())}_{file.filename}")
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            image_path = f'/static/uploads/{filename}'

    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        INSERT INTO posts (user_id, type, category, title, description, image_path, location, lat, lng, date)
        VALUES (?, 'found', ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (session['user_id'], category, title, description, image_path, location, lat, lng, date))
    post_id = cursor.lastrowid
    db.commit()

    # Auto-match with lost items (simple category match)
    cursor.execute('''
        SELECT * FROM posts WHERE type = 'lost' AND category = ? AND status = 'open'
    ''', (category,))
    matches = cursor.fetchall()
    for match in matches:
        cursor.execute(
            '''INSERT INTO notifications (user_id, message, link) VALUES (?, ?, ?)''',
            (match['user_id'], f'A found item matching your lost "{match["title"]}" has been posted!', f'/post/{post_id}')
        )
    db.commit()
    cursor.close()
    db.close()
    flash('Found item reported successfully!', 'success')
    return redirect(url_for('index'))

@app.route('/claim/<int:post_id>', methods=['POST'])
def claim_item(post_id):
    if 'user_id' not in session:
        flash('Please login to claim item.', 'danger')
        return redirect(url_for('login_page'))
    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT * FROM posts WHERE id = ?', (post_id,))
    post = cursor.fetchone()
    if not post or post['type'] != 'found':
        flash('Invalid post.', 'danger')
        return redirect(url_for('index'))
    cursor.execute(
        '''INSERT INTO notifications (user_id, message, link) VALUES (?, ?, ?)''',
        (post['user_id'], f'{session["user_name"]} claims that the item "{post["title"]}" belongs to them.', f'/post/{post_id}')
    )
    cursor.execute('UPDATE posts SET status = "claimed" WHERE id = ?', (post_id,))
    db.commit()
    cursor.close()
    db.close()
    flash('Claim request sent to the finder!', 'success')
    return redirect(url_for('index'))

if __name__ == '__main__':
    socketio.run(app, debug=True) 