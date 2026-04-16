import sqlite3

conn = sqlite3.connect('khojo_hub.db')
c = conn.cursor()

# Add lat/lng columns to posts (if not exist)
try:
    c.execute("ALTER TABLE posts ADD COLUMN lat REAL")
    print("Added column lat")
except sqlite3.OperationalError:
    print("Column lat already exists")

try:
    c.execute("ALTER TABLE posts ADD COLUMN lng REAL")
    print("Added column lng")
except sqlite3.OperationalError:
    print("Column lng already exists")

# Create messages table
c.execute('''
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
print("Messages table created")

# Add last_seen column to users (if not exist)
try:
    c.execute("ALTER TABLE users ADD COLUMN last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP")
    print("Added column last_seen")
except sqlite3.OperationalError:
    print("Column last_seen already exists")

conn.commit()
conn.close()
print("Database update complete.")