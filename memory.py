import sqlite3
import datetime
import json
import os
import google.generativeai as genai
import numpy as np
from dotenv import load_dotenv

load_dotenv()
load_dotenv(".env.local")

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "igris_memory.db")

# Configure Gemini
api_key = os.getenv("GOOGLE_API_KEY")
if api_key:
    genai.configure(api_key=api_key)

def get_embedding(text: str) -> list[float]:    
    if not api_key:
        return [0.0] * 768
    
    try:
        result = genai.embed_content(
            model="models/text-embedding-004",
            content=text,
            task_type="retrieval_document"
        )
        return result['embedding']
    except Exception as e:
        print(f"[Memory] Embedding error: {e}")
        return [0.0] * 768

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS memory_v2 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            timestamp TEXT,
            content TEXT,
            vector TEXT
        )
    ''')
    
    cursor.execute('SELECT COUNT(*) FROM memory_v2')
    if cursor.fetchone()[0] == 0:
        try:
            cursor.execute('SELECT user_id, timestamp, content FROM memory')
            old_rows = cursor.fetchall()
            for row in old_rows:
                vec = get_embedding(row[2])
                cursor.execute(
                    'INSERT INTO memory_v2 (user_id, timestamp, content, vector) VALUES (?, ?, ?, ?)',
                    (row[0], row[1], row[2], json.dumps(vec))
                )
            print(f"[Memory] Migrated {len(old_rows)} memories to v2.")
        except sqlite3.OperationalError:
            pass
            
    conn.commit()
    conn.close()

def save_memory(user_id: str, content: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    now = datetime.datetime.now().isoformat()
    
    vector = get_embedding(content)
    
    cursor.execute(
        'INSERT INTO memory_v2 (user_id, timestamp, content, vector) VALUES (?, ?, ?, ?)', 
        (user_id, now, content, json.dumps(vector))
    )
    conn.commit()
    conn.close()

def get_memories(user_id: str, limit: int = 5) -> str:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('SELECT content FROM memory_v2 WHERE user_id = ? ORDER BY id DESC LIMIT ?', (user_id, limit))
    rows = cursor.fetchall()
    conn.close()
    
    if not rows:
        return ""
    
    memories = [row[0] for row in rows]
    memories.reverse()
    return "\n".join(memories)

def list_memories(user_id: str = "default_user", limit: int = 50) -> list[dict]:
    """Return stored memories for a user, newest first."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        'SELECT id, user_id, timestamp, content FROM memory_v2 WHERE user_id = ? ORDER BY id DESC LIMIT ?',
        (user_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    return [
        {"id": row[0], "user_id": row[1], "timestamp": row[2], "content": row[3]}
        for row in rows
    ]


def delete_memory(memory_id: int) -> bool:
    """Delete a single memory entry by its ID."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('DELETE FROM memory_v2 WHERE id = ?', (memory_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def clear_memories(user_id: str = "default_user") -> int:
    """Delete all memories for a user and return the number of removed rows."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('DELETE FROM memory_v2 WHERE user_id = ?', (user_id,))
    count = cursor.rowcount
    conn.commit()
    conn.close()
    return count


def search_similar_memories_list(
    user_id: str, query: str, limit: int = 10, min_similarity: float = 0.25
) -> list[dict]:
    """Search memories using cosine similarity and return structured matches."""
    query_vec = np.array(get_embedding(query))
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    if not np.any(query_vec):
        # Fallback to case-insensitive substring match when embeddings are unavailable
        cursor.execute(
            'SELECT id, user_id, timestamp, content FROM memory_v2 WHERE user_id = ? AND LOWER(content) LIKE ? ORDER BY id DESC LIMIT ?',
            (user_id, f"%{query.lower()}%", limit)
        )
        rows = cursor.fetchall()
        conn.close()
        return [
            {"id": r[0], "user_id": r[1], "timestamp": r[2], "content": r[3], "similarity": 1.0}
            for r in rows
        ]

    cursor.execute('SELECT id, user_id, timestamp, content, vector FROM memory_v2 WHERE user_id = ?', (user_id,))
    rows = cursor.fetchall()
    conn.close()

    results = []
    norm_q = np.linalg.norm(query_vec)
    for row in rows:
        try:
            vec = np.array(json.loads(row[4]))
            norm_v = np.linalg.norm(vec)
            if norm_q == 0 or norm_v == 0:
                continue
            similarity = float(np.dot(query_vec, vec) / (norm_q * norm_v))
            if similarity >= min_similarity:
                results.append({
                    "id": row[0],
                    "user_id": row[1],
                    "timestamp": row[2],
                    "content": row[3],
                    "similarity": round(similarity, 4),
                })
        except Exception:
            continue

    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results[:limit]


def search_similar_memories(user_id: str, query: str, limit: int = 3) -> str:
    """Search memory using cosine similarity on embeddings."""
    matches = search_similar_memories_list(user_id, query, limit=limit, min_similarity=0.25)
    if not matches:
        return "No memories found."
    return "\n".join(m["content"] for m in matches)

init_db()
