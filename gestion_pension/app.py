# app.py
# -*- coding: utf-8 -*-

import os, sys, shutil, hashlib, csv, json, logging
from io import StringIO
from datetime import datetime, timedelta
from functools import wraps

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, session, g, make_response)
from werkzeug.utils import secure_filename

load_dotenv()

# ============================================================
# CHEMINS (compatibilité exe PyInstaller)
# ============================================================
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
BACKUP_FOLDER = os.path.join(BASE_DIR, 'sauvegardes')
ALLOWED_LOGO  = {'png', 'jpg', 'jpeg', 'webp'}

# ============================================================
# LOGGING
# ============================================================
logging.basicConfig(
    level=logging.WARNING,
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(BASE_DIR, 'app.log'), encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ============================================================
# FLASK
# ============================================================
app = Flask(__name__,
    template_folder=os.path.join(BASE_DIR, 'templates'),
    static_folder=os.path.join(BASE_DIR, 'static'))

app.secret_key = os.environ.get('SECRET_KEY',
    hashlib.sha256(b'gestion_pension_2026_EMERIDE_secure').hexdigest())
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=45)
app.config['SESSION_REFRESH_EACH_REQUEST'] = True
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # 5 Mo

_login_attempts = {}
MAX_ATTEMPTS    = 5
LOCKOUT_MIN     = 15
ITEMS_PER_PAGE  = 20

# ============================================================
# CONNEXION SUPABASE (PostgreSQL)
# ============================================================
def get_db():
    db = getattr(g, '_db', None)
    if db is None or db.closed:
        db = g._db = psycopg2.connect(
            host=os.environ.get('DB_HOST'),
            port=int(os.environ.get('DB_PORT', 5432)),
            dbname=os.environ.get('DB_NAME', 'postgres'),
            user=os.environ.get('DB_USER', 'postgres'),
            password=os.environ.get('DB_PASSWORD'),
            sslmode='require',
            connect_timeout=10
        )
    return db

@app.teardown_appcontext
def close_db(exc):
    db = getattr(g, '_db', None)
    if db and not db.closed:
        db.close()

def query_db(sql, args=(), one=False):
    # PostgreSQL utilise %s au lieu de ?
    sql = sql.replace('?', '%s')
    # SQLite specifics → PostgreSQL
    sql = sql.replace('strftime(', 'to_char(').replace("'%Y-%m'", "'YYYY-MM'")
    try:
        cur = get_db().cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql, args)
        rv = cur.fetchall()
        cur.close()
        return (rv[0] if rv else None) if one else rv
    except Exception as e:
        logger.error(f"query_db: {e} | SQL: {sql[:100]}")
        try:
            get_db().rollback()
        except:
            pass
        return None if one else []

def execute_db(sql, args=()):
    sql = sql.replace('?', '%s')
    # PostgreSQL: récupérer l'id avec RETURNING id
    if 'INSERT INTO' in sql.upper() and 'RETURNING' not in sql.upper():
        sql += ' RETURNING id'
    try:
        db = get_db()
        cur = db.cursor()
        cur.execute(sql, args)
        db.commit()
        if 'RETURNING' in sql.upper():
            row = cur.fetchone()
            return row[0] if row else None
        return None
    except Exception as e:
        logger.error(f"execute_db: {e} | SQL: {sql[:100]}")
        try:
            get_db().rollback()
        except:
            pass
        return None

def execute_many(sql, args_list):
    """Exécuter plusieurs requêtes d'un coup (import CSV)."""
    sql = sql.replace('?', '%s')
    if 'INSERT INTO' in sql.upper() and 'RETURNING' not in sql.upper():
        sql += ' RETURNING id'
    try:
        db = get_db()
        cur = db.cursor()
        ok, err = 0, 0
        for args in args_list:
            try:
                cur.execute(sql, args)
                ok += 1
            except Exception as e:
                db.rollback()
                err += 1
        db.commit()
        return ok, err
    except Exception as e:
        logger.error(f"execute_many: {e}")
        return 0, len(args_list)

def table_exists(t):
    cur = get_db().cursor()
    cur.execute("SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name=%s)", (t,))
    return cur.fetchone()[0]

def column_exists(t, c):
    cur = get_db().cursor()
    cur.execute(
        "SELECT EXISTS (SELECT FROM information_schema.columns WHERE table_name=%s AND column_name=%s)",
        (t, c)
    )
    return cur.fetchone()[0]

# ============================================================
# INITIALISATION DE LA BASE SUPABASE
# ============================================================
def init_supabase():
    """Crée les tables si elles n'existent pas encore."""
    db = get_db()
    cur = db.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS utilisateurs (
        id SERIAL PRIMARY KEY,
        nom_utilisateur TEXT UNIQUE NOT NULL,
        mot_de_passe TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('Admin','Secrétaire','Comptable')),
        nom_complet TEXT NOT NULL,
        email TEXT,
        date_creation TEXT NOT NULL
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS config_ecole (
        id SERIAL PRIMARY KEY,
        nom_ecole TEXT DEFAULT 'Établissement Scolaire',
        adresse TEXT, telephone TEXT, email TEXT,
        directeur TEXT, logo_path TEXT
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS classes (
        id SERIAL PRIMARY KEY,
        nom_classe TEXT NOT NULL,
        niveau TEXT,
        annee_scolaire TEXT NOT NULL
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS frais (
        id SERIAL PRIMARY KEY,
        classe_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
        type_frais TEXT NOT NULL,
        montant REAL NOT NULL,
        description TEXT
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS eleves (
        id SERIAL PRIMARY KEY,
        nom TEXT NOT NULL, prenom TEXT NOT NULL,
        date_naissance TEXT, classe_id INTEGER NOT NULL REFERENCES classes(id),
        matricule TEXT UNIQUE,
        nom_parent TEXT NOT NULL, telephone_parent TEXT NOT NULL,
        adresse TEXT, date_inscription TEXT NOT NULL,
        genre TEXT DEFAULT '',
        lieu_naissance TEXT DEFAULT '',
        statut TEXT DEFAULT 'Actif',
        photo_path TEXT DEFAULT ''
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS paiements (
        id SERIAL PRIMARY KEY,
        eleve_id INTEGER NOT NULL REFERENCES eleves(id) ON DELETE CASCADE,
        type_frais TEXT NOT NULL, montant_paye REAL NOT NULL,
        date_paiement TEXT NOT NULL, trimestre INTEGER,
        annee_scolaire TEXT NOT NULL, recu_numero TEXT UNIQUE,
        mode_paiement TEXT DEFAULT 'Espèces',
        commentaire TEXT,
        utilisateur_id INTEGER REFERENCES utilisateurs(id)
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS historique (
        id SERIAL PRIMARY KEY,
        date_heure TEXT NOT NULL,
        utilisateur_id INTEGER REFERENCES utilisateurs(id),
        action TEXT NOT NULL, details TEXT
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS sauvegardes (
        id SERIAL PRIMARY KEY,
        date_sauvegarde TEXT NOT NULL,
        nom_fichier TEXT NOT NULL,
        taille TEXT, commentaire TEXT
    )""")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS permissions (
        utilisateur_id INTEGER PRIMARY KEY REFERENCES utilisateurs(id) ON DELETE CASCADE,
        dashboard INTEGER DEFAULT 1,
        classes INTEGER DEFAULT 0, eleves INTEGER DEFAULT 0,
        paiements INTEGER DEFAULT 0, utilisateurs INTEGER DEFAULT 0,
        rapports INTEGER DEFAULT 0, parametres INTEGER DEFAULT 0,
        classes_manage INTEGER DEFAULT 0, classes_delete INTEGER DEFAULT 0,
        eleves_manage INTEGER DEFAULT 0, eleves_delete INTEGER DEFAULT 0,
        paiements_manage INTEGER DEFAULT 0, paiements_delete INTEGER DEFAULT 0,
        utilisateurs_manage INTEGER DEFAULT 0, parametres_manage INTEGER DEFAULT 0,
        rapports_export INTEGER DEFAULT 0
    )""")

    db.commit()

    # Admin par défaut si aucun utilisateur
    cur.execute("SELECT COUNT(*) FROM utilisateurs")
    if cur.fetchone()[0] == 0:
        mdp = hashlib.sha256(b'admin123').hexdigest()
        cur.execute("""
            INSERT INTO utilisateurs(nom_utilisateur,mot_de_passe,role,nom_complet,email,date_creation)
            VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
            ('admin', mdp, 'Admin', 'Administrateur', 'admin@ecole.com',
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        admin_id = cur.fetchone()[0]
        cur.execute("""
            INSERT INTO permissions(utilisateur_id,dashboard,classes,eleves,paiements,
            utilisateurs,rapports,parametres,classes_manage,classes_delete,eleves_manage,
            eleves_delete,paiements_manage,paiements_delete,utilisateurs_manage,
            parametres_manage,rapports_export)
            VALUES(%s,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1)""", (admin_id,))
        cur.execute("""
            INSERT INTO config_ecole(nom_ecole,adresse,telephone,email,directeur)
            VALUES(%s,%s,%s,%s,%s)""",
            ('Établissement Scolaire','','','',''))
        db.commit()
        logger.info("Admin créé : admin / admin123")

    cur.close()
    logger.info("Supabase initialisé")

# ============================================================
# PERMISSIONS
# ============================================================
PERM_DEFAULTS = {
    "dashboard":1, "classes":0, "eleves":0, "paiements":0,
    "utilisateurs":0, "rapports":0, "parametres":0,
    "classes_manage":0, "classes_delete":0,
    "eleves_manage":0, "eleves_delete":0,
    "paiements_manage":0, "paiements_delete":0,
    "utilisateurs_manage":0, "parametres_manage":0, "rapports_export":0,
}

def ensure_permissions_schema():
    for u in query_db("SELECT id, role FROM utilisateurs") or []:
        if not query_db("SELECT utilisateur_id FROM permissions WHERE utilisateur_id=%s",
                        (u['id'],), one=True):
            p = default_perms(u['role'])
            cols = ["utilisateur_id"] + list(p.keys())
            vals = [u['id']] + list(p.values())
            ph   = ','.join(['%s'] * len(vals))
            execute_db(f"INSERT INTO permissions ({','.join(cols)}) VALUES ({ph})", tuple(vals))

def default_perms(role):
    p = dict(PERM_DEFAULTS)
    if role == "Secrétaire":
        p.update({"dashboard":1,"classes":1,"classes_manage":1,"eleves":1,"eleves_manage":1,
                  "paiements":1,"paiements_manage":1,"rapports":1,"rapports_export":1})
    elif role == "Comptable":
        p.update({"dashboard":1,"paiements":1,"paiements_manage":1,
                  "rapports":1,"rapports_export":1,"classes":1,"eleves":1})
    elif role == "Admin":
        p = {k: 1 for k in PERM_DEFAULTS}
    return p

@app.before_request
def before_request():
    if request.endpoint and request.endpoint.startswith('static'):
        return
    if 'user_id' in session:
        last = session.get('last_active')
        if last:
            if datetime.now() - datetime.fromisoformat(last) > app.config['PERMANENT_SESSION_LIFETIME']:
                session.clear()
                flash("Session expirée. Reconnectez-vous.", "warning")
                return redirect(url_for('login'))
        session['last_active'] = datetime.now().isoformat()
        session.permanent = True

# ============================================================
# AUTH HELPERS
# ============================================================
def hash_password(p): return hashlib.sha256(p.encode()).hexdigest()
def check_password(p, h): return h == p or hash_password(p) == h
def get_ip(): return request.headers.get('X-Forwarded-For', request.remote_addr or '127.0.0.1')

def is_locked(ip):
    info = _login_attempts.get(ip)
    if not info: return False
    if info['count'] >= MAX_ATTEMPTS:
        if datetime.now() - info['last'] < timedelta(minutes=LOCKOUT_MIN): return True
        _login_attempts.pop(ip, None)
    return False

def fail_login(ip):
    info = _login_attempts.get(ip, {'count': 0, 'last': datetime.now()})
    info['count'] += 1; info['last'] = datetime.now()
    _login_attempts[ip] = info

def ok_login(ip): _login_attempts.pop(ip, None)
def get_now(): return datetime.now()

def get_total_paye(eid):
    r = query_db('SELECT COALESCE(SUM(montant_paye),0) as t FROM paiements WHERE eleve_id=%s',
                 (eid,), one=True)
    return float(r['t']) if r and r['t'] else 0

def get_config():
    return query_db('SELECT * FROM config_ecole WHERE id=1', one=True)

def log_action(action, details=''):
    if 'user_id' in session:
        execute_db(
            'INSERT INTO historique(date_heure,utilisateur_id,action,details) VALUES(%s,%s,%s,%s)',
            (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), session['user_id'], action, details)
        )

def _load_perms():
    if session.get("role") == "Admin": return {k: 1 for k in PERM_DEFAULTS}
    if 'user_id' not in session: return {}
    if getattr(g, '_perms', None) is None:
        row = query_db("SELECT * FROM permissions WHERE utilisateur_id=%s",
                       (session['user_id'],), one=True)
        g._perms = {k: int(row[k]) for k in PERM_DEFAULTS if k in row} if row else {}
    return g._perms

def has_perm(code):
    if session.get("role") == "Admin": return True
    return bool(_load_perms().get(code, 0))

def paginate(lst, page, per_page=ITEMS_PER_PAGE):
    total = len(lst); pages = max(1, (total + per_page - 1) // per_page)
    page  = max(1, min(page, pages))
    return lst[(page-1)*per_page:page*per_page], {
        'page': page, 'pages': pages, 'total': total, 'per_page': per_page
    }

@app.context_processor
def ctx():
    return dict(now=get_now, session=session,
                get_total_paye_eleve=get_total_paye,
                get_config=get_config, has_perm=has_perm)

def login_required(f):
    @wraps(f)
    def dec(*a, **kw):
        if 'user_id' not in session:
            flash('Veuillez vous connecter', 'warning')
            return redirect(url_for('login'))
        return f(*a, **kw)
    return dec

def perm_required(code):
    def deco(f):
        @wraps(f)
        def dec(*a, **kw):
            if 'user_id' not in session:
                flash('Veuillez vous connecter', 'warning')
                return redirect(url_for('login'))
            if not has_perm(code):
                flash("Accès refusé.", "danger")
                return redirect(url_for('index'))
            return f(*a, **kw)
        return dec
    return deco

def admin_only(f):
    @wraps(f)
    def dec(*a, **kw):
        if 'user_id' not in session:
            flash('Veuillez vous connecter', 'warning')
            return redirect(url_for('login'))
        if session.get('role') != 'Admin':
            flash("Accès réservé à l'administrateur.", "danger")
            return redirect(url_for('index'))
        return f(*a, **kw)
    return dec

# ============================================================
# AUTH
# ============================================================
@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session: return redirect(url_for('index'))
    if request.method == 'POST':
        ip = get_ip()
        user_input = request.form.get('username', '').strip()
        mdp = request.form.get('password', '')
        if is_locked(ip):
            flash(f"Trop de tentatives. Réessayez dans {LOCKOUT_MIN} min.", "danger")
            return render_template('login.html')
        user = query_db('SELECT * FROM utilisateurs WHERE nom_utilisateur=%s', (user_input,), one=True)
        if user and check_password(mdp, user['mot_de_passe']):
            ok_login(ip)
            session.permanent = True
            session.update({'user_id': user['id'], 'username': user['nom_utilisateur'],
                            'role': user['role'], 'nom_complet': user['nom_complet'],
                            'last_active': datetime.now().isoformat()})
            log_action('CONNEXION', f"{user_input} depuis {ip}")
            flash(f'Bienvenue, {user["nom_complet"]} !', 'success')
            return redirect(url_for('index'))
        fail_login(ip)
        rem = MAX_ATTEMPTS - _login_attempts.get(ip, {}).get('count', 0)
        flash(f"Identifiants incorrects. {max(0,rem)} tentative(s) restante(s).", 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    if 'user_id' in session: log_action('DECONNEXION')
    session.clear()
    flash('Déconnecté', 'info')
    return redirect(url_for('login'))

# ============================================================
# DASHBOARD
# ============================================================
@app.route('/')
@login_required
@perm_required("dashboard")
def index():
    nb_el  = query_db('SELECT COUNT(*) as t FROM eleves', one=True)['t']
    nb_cl  = query_db('SELECT COUNT(*) as t FROM classes', one=True)['t']
    nb_pay = query_db('SELECT COUNT(*) as t FROM paiements', one=True)['t']
    total  = float(query_db('SELECT COALESCE(SUM(montant_paye),0) as t FROM paiements', one=True)['t'] or 0)
    total_du = float(query_db('SELECT COALESCE(SUM(montant),0) as t FROM frais', one=True)['t'] or 0)
    taux   = round(total / total_du * 100, 1) if total_du > 0 else 0

    recents = query_db('''SELECT p.*,e.nom,e.prenom,c.nom_classe
        FROM paiements p JOIN eleves e ON p.eleve_id=e.id JOIN classes c ON e.classe_id=c.id
        ORDER BY p.date_paiement DESC LIMIT 8''')

    sans_paiement = query_db('''SELECT e.*,c.nom_classe FROM eleves e JOIN classes c ON e.classe_id=c.id
        WHERE e.id NOT IN(SELECT DISTINCT eleve_id FROM paiements) LIMIT 8''')

    # Graphiques — collectes par mois (12 derniers mois)
    coll_mois = query_db("""
        SELECT to_char(date_paiement::date,'YYYY-MM') as mois,
               COALESCE(SUM(montant_paye),0) as total
        FROM paiements
        WHERE date_paiement::date >= (CURRENT_DATE - INTERVAL '11 months')
        GROUP BY mois ORDER BY mois""")

    rep_frais = query_db("""
        SELECT type_frais, COALESCE(SUM(montant_paye),0) as total
        FROM paiements GROUP BY type_frais ORDER BY total DESC LIMIT 7""")

    coll_classe = query_db("""
        SELECT c.nom_classe, COALESCE(SUM(p.montant_paye),0) as total
        FROM classes c LEFT JOIN eleves e ON e.classe_id=c.id
        LEFT JOIN paiements p ON p.eleve_id=e.id
        GROUP BY c.id, c.nom_classe ORDER BY total DESC""")

    impaye_cl = query_db("""
        SELECT c.nom_classe, COUNT(DISTINCT e.id) as nb
        FROM classes c JOIN eleves e ON e.classe_id=c.id
        WHERE e.id NOT IN(SELECT DISTINCT eleve_id FROM paiements)
        GROUP BY c.id, c.nom_classe ORDER BY nb DESC LIMIT 5""")

    stats = {'nb_eleves': nb_el, 'nb_classes': nb_cl, 'nb_paiements': nb_pay,
             'total_collecte': total, 'taux_recouvrement': taux}

    return render_template('dashboard.html', stats=stats,
        paiements_recents=recents, eleves_sans_paiement=sans_paiement,
        impaye_classe=impaye_cl, config=get_config(),
        collectes_mois=json.dumps([{'mois': r['mois'], 'total': float(r['total'])} for r in (coll_mois or [])]),
        repartition_frais=json.dumps([{'label': r['type_frais'], 'value': float(r['total'])} for r in (rep_frais or [])]),
        collectes_classe=json.dumps([{'label': r['nom_classe'], 'value': float(r['total'])} for r in (coll_classe or [])]))

# ============================================================
# SYNTHÈSE / RAPPORTS
# ============================================================
@app.route('/synthese')
@login_required
@perm_required("rapports")
def synthese():
    t = request.args.get('trimestre', 1, type=int)
    stats_classes = query_db("""
        SELECT c.nom_classe, c.id, COUNT(DISTINCT e.id) as nb_eleves,
               COALESCE(SUM(p.montant_paye),0) as total_paye,
               COALESCE((SELECT SUM(f.montant) FROM frais f WHERE f.classe_id=c.id),0) as total_frais_classe
        FROM classes c LEFT JOIN eleves e ON e.classe_id=c.id
        LEFT JOIN paiements p ON p.eleve_id=e.id AND p.trimestre=%s
        GROUP BY c.id, c.nom_classe ORDER BY c.nom_classe""", (t,))
    return render_template('synthese.html',
        nb_classes=query_db('SELECT COUNT(*) as c FROM classes', one=True)['c'],
        nb_eleves=query_db('SELECT COUNT(*) as c FROM eleves', one=True)['c'],
        total_collecte=float(query_db('SELECT COALESCE(SUM(montant_paye),0) as t FROM paiements WHERE trimestre=%s', (t,), one=True)['t'] or 0),
        stats_classes=stats_classes, trimestre=t)

@app.route('/rapports/paiements')
@login_required
@perm_required("rapports")
def rapport_paiements():
    dd=request.args.get('date_debut',''); df=request.args.get('date_fin','')
    cid=request.args.get('classe_id',''); tf=request.args.get('type_frais','')
    mp=request.args.get('mode_paiement','')
    q = """SELECT p.*,e.nom,e.prenom,e.matricule,c.nom_classe
           FROM paiements p JOIN eleves e ON p.eleve_id=e.id
           JOIN classes c ON e.classe_id=c.id WHERE 1=1"""
    args = []
    if dd: q += " AND p.date_paiement>=%s"; args.append(dd)
    if df: q += " AND p.date_paiement<=%s"; args.append(df)
    if cid and cid.isdigit(): q += " AND c.id=%s"; args.append(int(cid))
    if tf: q += " AND p.type_frais=%s"; args.append(tf)
    if mp: q += " AND p.mode_paiement=%s"; args.append(mp)
    q += " ORDER BY p.date_paiement DESC"
    paiements = query_db(q, args)
    total = sum(float(p['montant_paye']) for p in paiements) if paiements else 0
    return render_template("rapports_paiements.html",
        paiements=paiements, total=total, date_debut=dd, date_fin=df,
        classe_id=cid, type_frais=tf, mode_paiement=mp,
        classes=query_db('SELECT * FROM classes ORDER BY nom_classe'),
        types_frais=query_db('SELECT DISTINCT type_frais FROM paiements ORDER BY type_frais'),
        config=get_config())

@app.route('/rapports/paiements/export')
@login_required
@perm_required("rapports_export")
def export_rapport_csv():
    dd=request.args.get('date_debut',''); df=request.args.get('date_fin','')
    cid=request.args.get('classe_id',''); tf=request.args.get('type_frais','')
    mp=request.args.get('mode_paiement','')
    q = """SELECT p.date_paiement,c.nom_classe,e.matricule,e.nom,e.prenom,
               p.type_frais,p.montant_paye,p.trimestre,p.mode_paiement,p.recu_numero
           FROM paiements p JOIN eleves e ON p.eleve_id=e.id
           JOIN classes c ON e.classe_id=c.id WHERE 1=1"""
    args = []
    if dd: q += " AND p.date_paiement>=%s"; args.append(dd)
    if df: q += " AND p.date_paiement<=%s"; args.append(df)
    if cid and cid.isdigit(): q += " AND c.id=%s"; args.append(int(cid))
    if tf: q += " AND p.type_frais=%s"; args.append(tf)
    if mp: q += " AND p.mode_paiement=%s"; args.append(mp)
    rows = query_db(q, args)
    out = StringIO(); w = csv.writer(out, delimiter=';')
    w.writerow(['Date','Classe','Matricule','Nom','Prénom','Type','Montant','Trim.','Mode','Reçu'])
    for r in rows:
        w.writerow([r['date_paiement'],r['nom_classe'],r['matricule'] or '',
                    r['nom'],r['prenom'],r['type_frais'],r['montant_paye'],
                    r['trimestre'] or '',r['mode_paiement'],r['recu_numero'] or ''])
    resp = make_response(out.getvalue())
    resp.headers['Content-Disposition'] = f'attachment; filename=rapport_{datetime.now().strftime("%Y%m%d")}.csv'
    resp.headers['Content-type'] = 'text/csv; charset=utf-8-sig'
    log_action('EXPORT_RAPPORT', 'CSV paiements')
    return resp

# ============================================================
# CLASSES
# ============================================================
@app.route('/classes')
@login_required
@perm_required("classes")
def liste_classes():
    classes = query_db("""SELECT c.*,COUNT(e.id) as nb_eleves FROM classes c
        LEFT JOIN eleves e ON e.classe_id=c.id
        GROUP BY c.id ORDER BY c.annee_scolaire DESC,c.nom_classe""")
    return render_template('classes.html', classes=classes)

@app.route('/classe/ajouter', methods=['GET', 'POST'])
@login_required
@perm_required("classes_manage")
def ajouter_classe():
    if request.method == 'POST':
        nom=request.form.get('nom_classe','').strip()
        niveau=request.form.get('niveau','').strip()
        annee=request.form.get('annee_scolaire','').strip()
        if not nom or not annee:
            flash("Nom et année obligatoires", 'danger')
            return render_template('ajouter_classe.html')
        execute_db('INSERT INTO classes(nom_classe,niveau,annee_scolaire) VALUES(%s,%s,%s)',
                   (nom, niveau, annee))
        log_action('AJOUT_CLASSE', f"{nom} {annee}")
        flash(f'Classe "{nom}" ajoutée', 'success')
        return redirect(url_for('liste_classes'))
    return render_template('ajouter_classe.html')

@app.route('/classe/<int:classe_id>/modifier', methods=['GET', 'POST'])
@login_required
@perm_required("classes_manage")
def modifier_classe(classe_id):
    classe = query_db('SELECT * FROM classes WHERE id=%s', (classe_id,), one=True)
    if not classe: flash('Introuvable', 'danger'); return redirect(url_for('liste_classes'))
    if request.method == 'POST':
        execute_db('UPDATE classes SET nom_classe=%s,niveau=%s,annee_scolaire=%s WHERE id=%s',
                   (request.form.get('nom_classe','').strip(),
                    request.form.get('niveau','').strip(),
                    request.form.get('annee_scolaire','').strip(), classe_id))
        log_action('MODIF_CLASSE', classe['nom_classe'])
        flash('Classe modifiée', 'success')
        return redirect(url_for('liste_classes'))
    return render_template('modifier_classe.html', classe=classe)

@app.route('/classe/<int:classe_id>/supprimer', methods=['POST'])
@login_required
@perm_required("classes_delete")
def supprimer_classe(classe_id):
    classe = query_db('SELECT * FROM classes WHERE id=%s', (classe_id,), one=True)
    nb = query_db('SELECT COUNT(*) as c FROM eleves WHERE classe_id=%s', (classe_id,), one=True)['c']
    if nb > 0:
        flash(f'Impossible : {nb} élève(s)', 'danger')
        return redirect(url_for('liste_classes'))
    execute_db('DELETE FROM classes WHERE id=%s', (classe_id,))
    log_action('SUPPR_CLASSE', classe['nom_classe'] if classe else str(classe_id))
    flash('Classe supprimée', 'success')
    return redirect(url_for('liste_classes'))

@app.route('/classe/<int:classe_id>/dupliquer', methods=['POST'])
@login_required
@perm_required("classes_manage")
def dupliquer_classe(classe_id):
    classe = query_db('SELECT * FROM classes WHERE id=%s', (classe_id,), one=True)
    if not classe: flash('Introuvable', 'danger'); return redirect(url_for('liste_classes'))
    nouvelle = request.form.get('nouvelle_annee', '').strip()
    if not nouvelle: flash("Indiquez la nouvelle année scolaire", 'danger'); return redirect(url_for('liste_classes'))
    new_id = execute_db('INSERT INTO classes(nom_classe,niveau,annee_scolaire) VALUES(%s,%s,%s)',
                        (classe['nom_classe'], classe['niveau'], nouvelle))
    for f in query_db('SELECT * FROM frais WHERE classe_id=%s', (classe_id,)):
        execute_db('INSERT INTO frais(classe_id,type_frais,montant,description) VALUES(%s,%s,%s,%s)',
                   (new_id, f['type_frais'], f['montant'], f['description']))
    log_action('DUPLIQUER_CLASSE', f"{classe['nom_classe']} → {nouvelle}")
    flash(f'Classe dupliquée pour {nouvelle}', 'success')
    return redirect(url_for('liste_classes'))

@app.route('/classe/<int:classe_id>/frais')
@login_required
@perm_required("classes")
def frais_classe(classe_id):
    classe = query_db('SELECT * FROM classes WHERE id=%s', (classe_id,), one=True)
    if not classe: flash('Introuvable', 'danger'); return redirect(url_for('liste_classes'))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s ORDER BY type_frais', (classe_id,))
    return render_template('frais_classe.html', classe=classe, frais=frais)

@app.route('/frais/trimestres/<int:classe_id>', methods=['POST'])
@login_required
def ajouter_frais_trimestres(classe_id):
    if session.get('role') not in ['Admin', 'Comptable']:
        flash('Accès non autorisé', 'danger'); return redirect(url_for('frais_classe', classe_id=classe_id))
    tf=request.form.get('type_frais','').strip(); desc=request.form.get('description','').strip()
    try:
        m = float(request.form.get('montant', 0))
        if m <= 0: raise ValueError()
    except:
        flash('Montant invalide', 'danger'); return redirect(url_for('frais_classe', classe_id=classe_id))
    if not tf: flash('Type obligatoire', 'danger'); return redirect(url_for('frais_classe', classe_id=classe_id))
    execute_db('INSERT INTO frais(classe_id,type_frais,montant,description) VALUES(%s,%s,%s,%s)',
               (classe_id, tf, m, desc))
    log_action('AJOUT_FRAIS', f"{tf} {m}F"); flash('Frais ajouté', 'success')
    return redirect(url_for('frais_classe', classe_id=classe_id))

@app.route('/frais/supprimer/<int:frais_id>', methods=['POST'])
@login_required
def supprimer_frais(frais_id):
    if session.get('role') != 'Admin': flash('Admin requis', 'danger'); return redirect(url_for('liste_classes'))
    f = query_db('SELECT * FROM frais WHERE id=%s', (frais_id,), one=True)
    if f:
        execute_db('DELETE FROM frais WHERE id=%s', (frais_id,))
        log_action('SUPPR_FRAIS', f['type_frais']); flash('Frais supprimé', 'success')
        return redirect(url_for('frais_classe', classe_id=f['classe_id']))
    flash('Introuvable', 'danger'); return redirect(url_for('liste_classes'))

# ============================================================
# ÉLÈVES
# ============================================================
@app.route('/eleves')
@login_required
@perm_required("eleves")
def liste_eleves():
    rech=request.args.get('recherche','').strip(); cid=request.args.get('classe','')
    statut=request.args.get('statut',''); page=request.args.get('page',1,type=int)
    q = "SELECT e.*,c.nom_classe FROM eleves e JOIN classes c ON e.classe_id=c.id WHERE 1=1"
    args = []
    if rech:
        q += " AND (e.nom ILIKE %s OR e.prenom ILIKE %s OR e.matricule ILIKE %s OR e.nom_parent ILIKE %s)"
        args += [f'%{rech}%'] * 4
    if cid and cid.isdigit(): q += " AND e.classe_id=%s"; args.append(int(cid))
    if statut: q += " AND e.statut=%s"; args.append(statut)
    q += " ORDER BY e.nom, e.prenom"
    all_el = query_db(q, args); eleves, pag = paginate(all_el, page)
    return render_template('eleves.html', eleves=eleves,
        classes=query_db('SELECT * FROM classes ORDER BY nom_classe'),
        recherche=rech, classe_id=cid, statut=statut, pagination=pag)

@app.route('/eleve/<int:eleve_id>')
@login_required
@perm_required("eleves")
def voir_eleve(eleve_id):
    eleve = query_db("""SELECT e.*,c.nom_classe,c.annee_scolaire
        FROM eleves e JOIN classes c ON e.classe_id=c.id WHERE e.id=%s""", (eleve_id,), one=True)
    if not eleve: flash('Introuvable', 'danger'); return redirect(url_for('liste_eleves'))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s ORDER BY type_frais', (eleve['classe_id'],))
    paiements = query_db("""SELECT p.*,u.nom_complet as utilisateur FROM paiements p
        LEFT JOIN utilisateurs u ON p.utilisateur_id=u.id
        WHERE p.eleve_id=%s ORDER BY p.date_paiement DESC""", (eleve_id,))
    tp = sum(float(p['montant_paye']) for p in paiements) if paiements else 0
    td = sum(float(f['montant']) for f in frais) if frais else 0
    return render_template('voir_eleve.html', eleve=eleve, frais=frais, paiements=paiements,
        total_du=td, total_paye=tp, reste=td-tp,
        pourcentage=min(round(tp/td*100,1) if td > 0 else 0, 100))

def _save_photo(file_field):
    f = request.files.get(file_field)
    if f and f.filename:
        ext = f.filename.rsplit('.', 1)[-1].lower()
        if ext in {'png','jpg','jpeg','webp'}:
            os.makedirs(UPLOAD_FOLDER, exist_ok=True)
            fname = secure_filename(f"eleve_{datetime.now().strftime('%Y%m%d%H%M%S%f')}.{ext}")
            f.save(os.path.join(UPLOAD_FOLDER, fname))
            return f"uploads/{fname}"
    return None

@app.route('/eleve/ajouter', methods=['GET', 'POST'])
@login_required
@perm_required("eleves_manage")
def ajouter_eleve():
    classes = query_db('SELECT * FROM classes ORDER BY nom_classe')
    if request.method == 'POST':
        nom=request.form.get('nom','').strip().upper()
        prenom=request.form.get('prenom','').strip()
        cid=request.form.get('classe_id','')
        mat=request.form.get('matricule','').strip() or None
        np_=request.form.get('nom_parent','').strip()
        tp=request.form.get('telephone_parent','').strip()
        if not nom or not prenom or not cid or not np_ or not tp:
            flash('Champs obligatoires manquants', 'danger')
            return render_template('ajouter_eleve.html', classes=classes)
        if mat and query_db('SELECT id FROM eleves WHERE matricule=%s', (mat,), one=True):
            flash(f'Matricule {mat} déjà utilisé', 'danger')
            return render_template('ajouter_eleve.html', classes=classes)
        photo = _save_photo('photo')
        execute_db("""INSERT INTO eleves(nom,prenom,date_naissance,classe_id,matricule,nom_parent,
            telephone_parent,adresse,date_inscription,genre,lieu_naissance,statut,photo_path)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (nom,prenom,request.form.get('date_naissance',''),cid,mat,np_,tp,
             request.form.get('adresse','').strip(),
             datetime.now().strftime('%Y-%m-%d'),
             request.form.get('genre',''),
             request.form.get('lieu_naissance','').strip(),
             request.form.get('statut','Actif'), photo))
        log_action('AJOUT_ELEVE', f"{nom} {prenom}")
        flash(f'{nom} {prenom} ajouté', 'success')
        return redirect(url_for('liste_eleves'))
    return render_template('ajouter_eleve.html', classes=classes)

@app.route('/eleve/<int:eleve_id>/modifier', methods=['GET', 'POST'])
@login_required
@perm_required("eleves_manage")
def modifier_eleve(eleve_id):
    eleve = query_db('SELECT * FROM eleves WHERE id=%s', (eleve_id,), one=True)
    if not eleve: flash('Introuvable', 'danger'); return redirect(url_for('liste_eleves'))
    classes = query_db('SELECT * FROM classes ORDER BY nom_classe')
    if request.method == 'POST':
        nom=request.form.get('nom','').strip().upper()
        prenom=request.form.get('prenom','').strip()
        mat=request.form.get('matricule','').strip() or None
        if mat and mat != eleve['matricule'] and query_db('SELECT id FROM eleves WHERE matricule=%s AND id!=%s', (mat, eleve_id), one=True):
            flash(f'Matricule {mat} déjà utilisé', 'danger')
            return render_template('modifier_eleve.html', eleve=eleve, classes=classes)
        photo = _save_photo('photo') or eleve.get('photo_path')
        execute_db("""UPDATE eleves SET nom=%s,prenom=%s,date_naissance=%s,classe_id=%s,matricule=%s,
            nom_parent=%s,telephone_parent=%s,adresse=%s,genre=%s,lieu_naissance=%s,statut=%s,photo_path=%s
            WHERE id=%s""",
            (nom,prenom,request.form.get('date_naissance',''),
             request.form.get('classe_id',''),mat,
             request.form.get('nom_parent','').strip(),
             request.form.get('telephone_parent','').strip(),
             request.form.get('adresse','').strip(),
             request.form.get('genre',''),
             request.form.get('lieu_naissance','').strip(),
             request.form.get('statut','Actif'), photo, eleve_id))
        log_action('MODIF_ELEVE', f"{nom} {prenom}")
        flash('Élève modifié', 'success')
        return redirect(url_for('voir_eleve', eleve_id=eleve_id))
    return render_template('modifier_eleve.html', eleve=eleve, classes=classes)

@app.route('/eleve/<int:eleve_id>/supprimer', methods=['POST'])
@login_required
@perm_required("eleves_delete")
def supprimer_eleve(eleve_id):
    e = query_db('SELECT * FROM eleves WHERE id=%s', (eleve_id,), one=True)
    if e:
        execute_db('DELETE FROM paiements WHERE eleve_id=%s', (eleve_id,))
        execute_db('DELETE FROM eleves WHERE id=%s', (eleve_id,))
        log_action('SUPPR_ELEVE', f"{e['nom']} {e['prenom']}")
        flash('Élève supprimé', 'success')
    return redirect(url_for('liste_eleves'))

@app.route('/eleve/<int:eleve_id>/bulletin')
@login_required
@perm_required("eleves")
def bulletin_eleve(eleve_id):
    eleve = query_db("""SELECT e.*,c.nom_classe,c.annee_scolaire
        FROM eleves e JOIN classes c ON e.classe_id=c.id WHERE e.id=%s""", (eleve_id,), one=True)
    if not eleve: flash('Introuvable', 'danger'); return redirect(url_for('liste_eleves'))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s', (eleve['classe_id'],))
    paiements = query_db('SELECT * FROM paiements WHERE eleve_id=%s ORDER BY trimestre,date_paiement', (eleve_id,))
    tp = sum(float(p['montant_paye']) for p in paiements) if paiements else 0
    td = sum(float(f['montant']) for f in frais) if frais else 0
    return render_template('bulletin.html', eleve=eleve, frais=frais, paiements=paiements,
        total_paye=tp, total_du=td, reste=td-tp, config=get_config())

@app.route('/eleves/import', methods=['GET', 'POST'])
@login_required
@perm_required("eleves_manage")
def import_eleves_csv():
    classes = query_db('SELECT * FROM classes ORDER BY nom_classe')
    if request.method == 'POST':
        fichier=request.files.get('fichier_csv'); cid=request.form.get('classe_id','')
        if not fichier or not cid:
            flash('Fichier et classe obligatoires', 'danger')
            return render_template('import_eleves.html', classes=classes)
        try:
            content = fichier.read().decode('utf-8-sig')
            reader = csv.DictReader(StringIO(content), delimiter=';')
            ok, err = 0, 0
            for row in reader:
                nom=(row.get('Nom','') or row.get('nom','')).strip().upper()
                prenom=(row.get('Prénom','') or row.get('prenom','')).strip()
                if not nom or not prenom: err += 1; continue
                mat=(row.get('Matricule','') or row.get('matricule','')).strip() or None
                np_=(row.get('Parent','') or row.get('nom_parent','')).strip() or 'Non renseigné'
                tp=(row.get('Téléphone','') or row.get('telephone','')).strip() or '00000000'
                ddn=row.get('Date naissance','') or ''
                try:
                    execute_db("""INSERT INTO eleves(nom,prenom,date_naissance,classe_id,matricule,
                        nom_parent,telephone_parent,adresse,date_inscription,statut)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (nom,prenom,ddn,cid,mat,np_,tp,'',datetime.now().strftime('%Y-%m-%d'),'Actif'))
                    ok += 1
                except: err += 1
            log_action('IMPORT_ELEVES', f"{ok} importés {err} erreurs")
            flash(f'{ok} élève(s) importé(s), {err} ignoré(s)', 'success' if ok > 0 else 'warning')
        except Exception as e:
            flash(f'Erreur CSV : {e}', 'danger')
        return redirect(url_for('liste_eleves'))
    return render_template('import_eleves.html', classes=classes)

# ============================================================
# PAIEMENTS
# ============================================================
@app.route('/paiements')
@login_required
@perm_required("paiements")
def liste_paiements():
    rech=request.args.get('recherche','').strip(); tf=request.args.get('type_frais','')
    mp=request.args.get('mode_paiement',''); page=request.args.get('page',1,type=int)
    q = """SELECT p.*,e.nom,e.prenom,e.matricule,c.nom_classe FROM paiements p
           JOIN eleves e ON p.eleve_id=e.id JOIN classes c ON e.classe_id=c.id WHERE 1=1"""
    args = []
    if rech:
        q += " AND (e.nom ILIKE %s OR e.prenom ILIKE %s OR e.matricule ILIKE %s OR COALESCE(p.recu_numero,'') ILIKE %s)"
        args += [f'%{rech}%'] * 4
    if tf: q += " AND p.type_frais=%s"; args.append(tf)
    if mp: q += " AND p.mode_paiement=%s"; args.append(mp)
    q += " ORDER BY p.date_paiement DESC"
    all_p = query_db(q, args)
    total = sum(float(p['montant_paye']) for p in all_p) if all_p else 0
    paiements, pag = paginate(all_p, page)
    return render_template('paiements.html', paiements=paiements, recherche=rech,
        type_frais=tf, mode_paiement=mp, total=total, pagination=pag,
        types_frais=query_db('SELECT DISTINCT type_frais FROM paiements ORDER BY type_frais'))

@app.route('/paiement/ajouter/<int:eleve_id>', methods=['GET', 'POST'])
@login_required
@perm_required("paiements_manage")
def ajouter_paiement(eleve_id):
    eleve = query_db("""SELECT e.*,c.nom_classe,c.annee_scolaire
        FROM eleves e JOIN classes c ON e.classe_id=c.id WHERE e.id=%s""", (eleve_id,), one=True)
    if not eleve: flash('Introuvable', 'danger'); return redirect(url_for('liste_eleves'))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s ORDER BY type_frais', (eleve['classe_id'],))
    dernier = query_db('SELECT montant_paye FROM paiements WHERE eleve_id=%s ORDER BY date_paiement DESC LIMIT 1',
                       (eleve_id,), one=True)
    mp = float(dernier['montant_paye']) if dernier else 0
    if request.method == 'POST':
        tf=request.form.get('type_frais','').strip()
        mode=request.form.get('mode_paiement','Espèces')
        recu=request.form.get('recu_numero','').strip() or None
        trim=request.form.get('trimestre') or None
        dp=request.form.get('date_paiement', datetime.now().strftime('%Y-%m-%d'))
        comm=request.form.get('commentaire','').strip()
        try:
            montant = float(request.form.get('montant','0').replace(',','.').replace(' ',''))
            if montant <= 0: raise ValueError()
        except:
            flash('Montant invalide', 'danger')
            return render_template('ajouter_paiement.html', eleve=eleve, frais=frais,
                                   today=datetime.now().strftime('%Y-%m-%d'), montant_precedent=mp)
        if recu and query_db('SELECT id FROM paiements WHERE recu_numero=%s', (recu,), one=True):
            flash(f'N° reçu {recu} déjà utilisé', 'danger')
            return render_template('ajouter_paiement.html', eleve=eleve, frais=frais,
                                   today=datetime.now().strftime('%Y-%m-%d'), montant_precedent=mp)
        execute_db("""INSERT INTO paiements(eleve_id,type_frais,montant_paye,date_paiement,trimestre,
            annee_scolaire,recu_numero,mode_paiement,commentaire,utilisateur_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (eleve_id,tf,montant,dp,trim,eleve['annee_scolaire'],recu,mode,comm,session['user_id']))
        log_action('AJOUT_PAIEMENT', f"{eleve['nom']} {eleve['prenom']} {montant}F")
        flash('Paiement enregistré', 'success')
        return redirect(url_for('voir_eleve', eleve_id=eleve_id))
    return render_template('ajouter_paiement.html', eleve=eleve, frais=frais,
                           today=datetime.now().strftime('%Y-%m-%d'), montant_precedent=mp)

@app.route('/paiement/<int:paiement_id>/modifier', methods=['GET', 'POST'])
@login_required
@perm_required("paiements_manage")
def modifier_paiement(paiement_id):
    paiement = query_db("""SELECT p.*,e.nom,e.prenom,e.matricule,c.nom_classe,c.id as cid
        FROM paiements p JOIN eleves e ON p.eleve_id=e.id
        JOIN classes c ON e.classe_id=c.id WHERE p.id=%s""", (paiement_id,), one=True)
    if not paiement: flash('Introuvable', 'danger'); return redirect(url_for('liste_paiements'))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s ORDER BY type_frais', (paiement['cid'],))
    if request.method == 'POST':
        tf=request.form.get('type_frais','').strip()
        mode=request.form.get('mode_paiement','Espèces')
        recu=request.form.get('recu_numero','').strip() or None
        trim=request.form.get('trimestre') or None
        dp=request.form.get('date_paiement','')
        comm=request.form.get('commentaire','').strip()
        try:
            m = float(request.form.get('montant','0').replace(',','.'))
            if m <= 0: raise ValueError()
        except:
            flash('Montant invalide', 'danger')
            return render_template('modifier_paiement.html', paiement=paiement, frais=frais)
        if recu and recu != paiement['recu_numero'] and \
           query_db('SELECT id FROM paiements WHERE recu_numero=%s AND id!=%s', (recu, paiement_id), one=True):
            flash(f'N° reçu {recu} déjà utilisé', 'danger')
            return render_template('modifier_paiement.html', paiement=paiement, frais=frais)
        execute_db("""UPDATE paiements SET type_frais=%s,montant_paye=%s,date_paiement=%s,
            trimestre=%s,mode_paiement=%s,recu_numero=%s,commentaire=%s WHERE id=%s""",
            (tf,m,dp,trim,mode,recu,comm,paiement_id))
        log_action('MODIF_PAIEMENT', f"Paiement {paiement_id}")
        flash('Paiement modifié', 'success')
        return redirect(url_for('voir_eleve', eleve_id=paiement['eleve_id']))
    return render_template('modifier_paiement.html', paiement=paiement, frais=frais)

@app.route('/paiement/<int:paiement_id>/supprimer', methods=['POST'])
@login_required
@perm_required("paiements_delete")
def supprimer_paiement(paiement_id):
    p = query_db('SELECT * FROM paiements WHERE id=%s', (paiement_id,), one=True)
    if p:
        eleve_id = p['eleve_id']
        execute_db('DELETE FROM paiements WHERE id=%s', (paiement_id,))
        log_action('SUPPR_PAIEMENT', str(p['recu_numero'] or paiement_id))
        flash('Paiement supprimé', 'success')
        return redirect(url_for('voir_eleve', eleve_id=eleve_id))
    flash('Introuvable', 'danger')
    return redirect(url_for('liste_paiements'))

@app.route('/paiement/<int:paiement_id>/recu')
@login_required
@perm_required("paiements")
def generer_recu(paiement_id):
    p = query_db("""SELECT p.*,e.nom,e.prenom,e.matricule,c.nom_classe,u.nom_complet as utilisateur_nom
        FROM paiements p JOIN eleves e ON p.eleve_id=e.id JOIN classes c ON e.classe_id=c.id
        LEFT JOIN utilisateurs u ON p.utilisateur_id=u.id WHERE p.id=%s""", (paiement_id,), one=True)
    if not p: flash('Introuvable', 'danger'); return redirect(url_for('liste_paiements'))
    return render_template('recu.html', paiement=p, config=get_config())

@app.route('/export/eleves')
@login_required
@perm_required("eleves")
def export_eleves():
    rows = query_db("""SELECT e.matricule,e.nom,e.prenom,e.date_naissance,e.genre,e.lieu_naissance,
        e.statut,c.nom_classe,e.nom_parent,e.telephone_parent,e.adresse,e.date_inscription,
        COALESCE(SUM(p.montant_paye),0) as total_paye
        FROM eleves e JOIN classes c ON e.classe_id=c.id
        LEFT JOIN paiements p ON p.eleve_id=e.id
        GROUP BY e.id,e.matricule,e.nom,e.prenom,e.date_naissance,e.genre,e.lieu_naissance,
        e.statut,c.nom_classe,e.nom_parent,e.telephone_parent,e.adresse,e.date_inscription
        ORDER BY c.nom_classe,e.nom""")
    out = StringIO(); w = csv.writer(out, delimiter=';')
    w.writerow(['Matricule','Nom','Prénom','DN','Genre','Lieu naissance','Statut',
                'Classe','Parent','Tél','Adresse','Inscription','Total payé'])
    for r in rows:
        w.writerow([r['matricule'] or '',r['nom'],r['prenom'],r['date_naissance'] or '',
                    r['genre'] or '',r['lieu_naissance'] or '',r['statut'] or 'Actif',
                    r['nom_classe'],r['nom_parent'],r['telephone_parent'],
                    r['adresse'] or '',r['date_inscription'],r['total_paye']])
    resp = make_response(out.getvalue())
    resp.headers['Content-Disposition'] = f'attachment; filename=eleves_{datetime.now().strftime("%Y%m%d")}.csv'
    resp.headers['Content-type'] = 'text/csv; charset=utf-8-sig'
    log_action('EXPORT_CSV', 'élèves')
    return resp

@app.route('/impression/classe/<int:classe_id>')
@login_required
@perm_required("classes")
def impression_classe(classe_id):
    classe = query_db('SELECT * FROM classes WHERE id=%s', (classe_id,), one=True)
    if not classe: flash('Introuvable', 'danger'); return redirect(url_for('liste_classes'))
    eleves = query_db("""SELECT e.*,COALESCE(SUM(p.montant_paye),0) as total_paye
        FROM eleves e LEFT JOIN paiements p ON p.eleve_id=e.id
        WHERE e.classe_id=%s GROUP BY e.id ORDER BY e.nom""", (classe_id,))
    frais = query_db('SELECT * FROM frais WHERE classe_id=%s', (classe_id,))
    return render_template('impression.html', classe=classe, eleves=eleves,
        total_du=sum(float(f['montant']) for f in frais) if frais else 0, config=get_config())

# ============================================================
# UTILISATEURS
# ============================================================
@app.route('/utilisateurs')
@login_required
@perm_required("utilisateurs")
def liste_utilisateurs():
    return render_template('utilisateurs.html',
        utilisateurs=query_db('SELECT * FROM utilisateurs ORDER BY role,nom_complet'))

@app.route('/utilisateur/ajouter', methods=['GET', 'POST'])
@login_required
@perm_required("utilisateurs_manage")
def ajouter_utilisateur():
    nb = query_db('SELECT COUNT(*) as c FROM utilisateurs', one=True)['c']
    if nb >= 10: flash('Limite 10 utilisateurs', 'warning'); return redirect(url_for('liste_utilisateurs'))
    if request.method == 'POST':
        nu=request.form.get('nom_utilisateur','').strip()
        mdp=request.form.get('mot_de_passe','')
        role=request.form.get('role','Secrétaire')
        nc=request.form.get('nom_complet','').strip()
        email=request.form.get('email','').strip()
        if not nu or not mdp or not nc:
            flash('Champs obligatoires manquants', 'danger')
            return render_template('ajouter_utilisateur.html')
        if len(mdp) < 8:
            flash('Mot de passe : 8 caractères minimum', 'danger')
            return render_template('ajouter_utilisateur.html')
        if query_db('SELECT id FROM utilisateurs WHERE nom_utilisateur=%s', (nu,), one=True):
            flash("Identifiant déjà pris", 'danger')
            return render_template('ajouter_utilisateur.html')
        uid = execute_db("""INSERT INTO utilisateurs(nom_utilisateur,mot_de_passe,role,nom_complet,email,date_creation)
            VALUES(%s,%s,%s,%s,%s,%s)""",
            (nu,hash_password(mdp),role,nc,email,datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        p = default_perms(role)
        cols = ["utilisateur_id"] + list(p.keys())
        vals = [uid] + list(p.values())
        execute_db(f"INSERT INTO permissions ({','.join(cols)}) VALUES ({','.join(['%s']*len(vals))})",
                   tuple(vals))
        log_action('AJOUT_UTILISATEUR', f"{nu} {role}")
        flash(f'Utilisateur {nu} créé', 'success')
        return redirect(url_for('liste_utilisateurs'))
    return render_template('ajouter_utilisateur.html')

@app.route('/utilisateur/<int:user_id>/supprimer', methods=['POST'])
@login_required
@perm_required("utilisateurs_manage")
def supprimer_utilisateur(user_id):
    if user_id == session['user_id']:
        flash('Impossible de vous supprimer vous-même', 'danger')
        return redirect(url_for('liste_utilisateurs'))
    u = query_db('SELECT * FROM utilisateurs WHERE id=%s', (user_id,), one=True)
    if not u: flash('Introuvable', 'danger'); return redirect(url_for('liste_utilisateurs'))
    db = get_db(); cur = db.cursor()
    try:
        cur.execute("UPDATE paiements SET utilisateur_id=NULL WHERE utilisateur_id=%s", (user_id,))
        cur.execute("UPDATE historique SET utilisateur_id=NULL WHERE utilisateur_id=%s", (user_id,))
        cur.execute("DELETE FROM permissions WHERE utilisateur_id=%s", (user_id,))
        cur.execute("DELETE FROM utilisateurs WHERE id=%s", (user_id,))
        db.commit()
    except Exception as e:
        db.rollback()
        flash(f"Erreur : {e}", 'danger')
        return redirect(url_for('liste_utilisateurs'))
    log_action('SUPPR_UTILISATEUR', u['nom_utilisateur'])
    flash('Utilisateur supprimé', 'success')
    return redirect(url_for('liste_utilisateurs'))

@app.route('/utilisateur/<int:user_id>/reset-password', methods=['POST'])
@login_required
@perm_required("utilisateurs_manage")
def reset_password(user_id):
    mdp = request.form.get('new_password', '')
    if len(mdp) < 8: flash('8 caractères minimum', 'danger'); return redirect(url_for('liste_utilisateurs'))
    execute_db('UPDATE utilisateurs SET mot_de_passe=%s WHERE id=%s', (hash_password(mdp), user_id))
    log_action('RESET_MDP', f"user {user_id}")
    flash('Mot de passe réinitialisé', 'success')
    return redirect(url_for('liste_utilisateurs'))

@app.route('/permissions')
@login_required
@admin_only
def permissions_index():
    ensure_permissions_schema()
    return render_template("permissions.html",
        utilisateurs=query_db('SELECT * FROM utilisateurs ORDER BY role,nom_complet'))

@app.route('/permissions/<int:user_id>', methods=['GET', 'POST'])
@login_required
@admin_only
def permissions_edit(user_id):
    ensure_permissions_schema()
    user = query_db("SELECT * FROM utilisateurs WHERE id=%s", (user_id,), one=True)
    if not user: flash("Introuvable", 'danger'); return redirect(url_for("permissions_index"))
    if request.method == "POST":
        updates = {c: (1 if request.form.get(c) == "on" else 0) for c in PERM_DEFAULTS}
        if user["role"] == "Admin": updates = {k: 1 for k in PERM_DEFAULTS}
        set_sql = ', '.join(f"{k}=%s" for k in updates)
        execute_db(f"UPDATE permissions SET {set_sql} WHERE utilisateur_id=%s",
                   tuple(updates.values()) + (user_id,))
        log_action("PERMISSIONS", user['nom_utilisateur'])
        flash("Permissions mises à jour", 'success')
        return redirect(url_for("permissions_index"))
    row = query_db("SELECT * FROM permissions WHERE utilisateur_id=%s", (user_id,), one=True)
    perms = {k: int(row[k]) for k in PERM_DEFAULTS} if row else {}
    return render_template("permissions_edit.html", user=user, perms=perms)

# ============================================================
# SAUVEGARDES / HISTORIQUE / CONFIG
# ============================================================
@app.route('/sauvegardes')
@login_required
@perm_required("parametres")
def liste_sauvegardes():
    return render_template('sauvegardes.html',
        sauvegardes=query_db('SELECT * FROM sauvegardes ORDER BY date_sauvegarde DESC'))

@app.route('/sauvegarder')
@login_required
@perm_required("parametres_manage")
def effectuer_sauvegarde():
    """Exporte toutes les données en CSV dans le dossier sauvegardes/."""
    os.makedirs(BACKUP_FOLDER, exist_ok=True)
    ts  = datetime.now().strftime('%Y%m%d_%H%M%S')
    nom = f"sauvegarde_{ts}.csv"
    chemin = os.path.join(BACKUP_FOLDER, nom)
    tables = ['utilisateurs','classes','frais','eleves','paiements']
    with open(chemin, 'w', encoding='utf-8-sig', newline='') as fout:
        w = csv.writer(fout, delimiter=';')
        for table in tables:
            rows = query_db(f"SELECT * FROM {table}")
            if rows:
                w.writerow([f"=== {table.upper()} ==="])
                w.writerow(list(rows[0].keys()))
                for r in rows: w.writerow(list(r.values()))
                w.writerow([])
    taille = f"{os.path.getsize(chemin)/1024:.1f} Ko"
    execute_db('INSERT INTO sauvegardes(date_sauvegarde,nom_fichier,taille,commentaire) VALUES(%s,%s,%s,%s)',
               (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), nom, taille, 'Sauvegarde manuelle'))
    log_action('SAUVEGARDE', nom)
    flash(f'Sauvegarde créée : {nom}', 'success')
    return redirect(url_for('liste_sauvegardes'))

@app.route('/historique')
@login_required
@perm_required("utilisateurs")
def voir_historique():
    page = request.args.get('page', 1, type=int)
    all_h = query_db("""SELECT h.*,u.nom_complet,u.nom_utilisateur FROM historique h
        LEFT JOIN utilisateurs u ON h.utilisateur_id=u.id
        ORDER BY h.date_heure DESC LIMIT 1000""")
    hist, pag = paginate(all_h, page, per_page=50)
    return render_template('historique.html', historique=hist, pagination=pag)

@app.route('/config', methods=['GET', 'POST'])
@login_required
@perm_required("parametres_manage")
def config_ecole():
    config = query_db('SELECT * FROM config_ecole WHERE id=1', one=True)
    if request.method == 'POST':
        nom=request.form.get('nom_ecole','').strip()
        adr=request.form.get('adresse','').strip()
        tel=request.form.get('telephone','').strip()
        email=request.form.get('email','').strip()
        dir_=request.form.get('directeur','').strip()
        lp = config['logo_path'] if config else None
        logo = request.files.get('logo')
        if logo and logo.filename:
            fn = secure_filename(logo.filename)
            if '.' in fn and fn.rsplit('.',1)[1].lower() in ALLOWED_LOGO:
                os.makedirs(UPLOAD_FOLDER, exist_ok=True)
                ext = fn.rsplit('.',1)[1].lower()
                fname = f"logo_{datetime.now().strftime('%Y%m%d%H%M%S')}.{ext}"
                logo.save(os.path.join(UPLOAD_FOLDER, fname)); lp = f"uploads/{fname}"
            else:
                flash("Format logo invalide", 'danger')
                return redirect(url_for("config_ecole"))
        if config:
            execute_db('UPDATE config_ecole SET nom_ecole=%s,adresse=%s,telephone=%s,email=%s,directeur=%s,logo_path=%s WHERE id=1',
                       (nom,adr,tel,email,dir_,lp))
        else:
            execute_db('INSERT INTO config_ecole(nom_ecole,adresse,telephone,email,directeur,logo_path) VALUES(%s,%s,%s,%s,%s,%s)',
                       (nom,adr,tel,email,dir_,lp))
        log_action('CONFIG_ECOLE', nom)
        flash('Configuration sauvegardée', 'success')
        return redirect(url_for('config_ecole'))
    return render_template('config_ecole.html', config=config)

# ============================================================
# DÉMARRAGE
# ============================================================
import webbrowser, threading

if __name__ == '__main__':
    os.makedirs(BACKUP_FOLDER, exist_ok=True)
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    with app.app_context():
        init_supabase()
        ensure_permissions_schema()
    threading.Timer(1, lambda: webbrowser.open('http://127.0.0.1:5000')).start()
    app.run(debug=False, host='0.0.0.0', port=5000)
