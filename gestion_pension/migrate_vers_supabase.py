# -*- coding: utf-8 -*-
"""
migrate_vers_supabase.py
Copie toutes les données de pension.db vers Supabase.
À lancer UNE SEULE FOIS depuis le dossier du projet.
"""
import sqlite3
import psycopg2
import os
from dotenv import load_dotenv

load_dotenv()

DB_LOCAL = 'pension.db'

if not os.path.exists(DB_LOCAL):
    print(f"❌ {DB_LOCAL} introuvable. Lance ce script depuis le dossier du projet.")
    exit(1)

print("🔗 Connexion à Supabase...")
try:
    pg = psycopg2.connect(
        host=os.environ['DB_HOST'],
        port=int(os.environ.get('DB_PORT', 5432)),
        dbname=os.environ.get('DB_NAME', 'postgres'),
        user=os.environ.get('DB_USER', 'postgres'),
        password=os.environ['DB_PASSWORD'],
        sslmode='require'
    )
    print("✅ Connecté à Supabase")
except Exception as e:
    print(f"❌ Connexion Supabase impossible : {e}")
    exit(1)

sqlite_conn = sqlite3.connect(DB_LOCAL)
sqlite_conn.row_factory = sqlite3.Row
sc = sqlite_conn.cursor()
pc = pg.cursor()

# Ordre d'import respectant les clés étrangères
TABLES = [
    'utilisateurs',
    'config_ecole',
    'classes',
    'frais',
    'eleves',
    'paiements',
    'historique',
    'sauvegardes',
    'permissions',
]

total_ok = 0
total_err = 0

for table in TABLES:
    # Vérifier si la table existe dans SQLite
    sc.execute(f"SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
    if not sc.fetchone():
        print(f"  ⏭️  {table} : absent dans SQLite, ignoré")
        continue

    sc.execute(f"SELECT * FROM {table}")
    rows = sc.fetchall()

    if not rows:
        print(f"  ⏭️  {table} : vide")
        continue

    cols = [d[0] for d in sc.description]
    placeholders = ','.join(['%s'] * len(cols))
    col_str = ','.join(cols)
    sql = f"INSERT INTO {table} ({col_str}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

    ok, err = 0, 0
    for row in rows:
        try:
            pc.execute(sql, tuple(row))
            ok += 1
        except Exception as e:
            pg.rollback()
            err += 1

    pg.commit()

    # Resynchroniser les séquences SERIAL (id auto-increment)
    if 'id' in cols:
        try:
            pc.execute(f"SELECT setval(pg_get_serial_sequence('{table}','id'), COALESCE(MAX(id),1)) FROM {table}")
            pg.commit()
        except:
            pg.rollback()

    total_ok += ok; total_err += err
    status = "✅" if err == 0 else "⚠️ "
    print(f"  {status} {table} : {ok} lignes importées, {err} ignorées")

sqlite_conn.close()
pg.close()

print(f"\n{'='*40}")
print(f"✅ Migration terminée !")
print(f"   Total importé : {total_ok} lignes")
print(f"   Total ignoré  : {total_err} lignes")
print(f"\n👉 Tu peux maintenant lancer : python app.py")
print(f"   Identifiants : admin / admin123")
