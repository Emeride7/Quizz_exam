# init_db.py
# -*- coding: utf-8 -*-
import sqlite3
import os
import hashlib
from datetime import datetime

DATABASE = 'pension.db'


def hash_password(password):
    return hashlib.sha256(password.encode('utf-8')).hexdigest()


def init_db():
    if os.path.exists(DATABASE):
        os.remove(DATABASE)
        print("Ancienne base supprimée")

    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")

    # TABLE UTILISATEURS
    cursor.execute('''CREATE TABLE utilisateurs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom_utilisateur TEXT UNIQUE NOT NULL,
        mot_de_passe TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('Admin', 'Secrétaire', 'Comptable')),
        nom_complet TEXT NOT NULL,
        email TEXT,
        date_creation TEXT NOT NULL
    )''')

    # TABLE CONFIG ÉCOLE
    cursor.execute('''CREATE TABLE config_ecole (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom_ecole TEXT DEFAULT 'Établissement Scolaire',
        adresse TEXT,
        telephone TEXT,
        email TEXT,
        directeur TEXT,
        logo_path TEXT
    )''')

    # TABLE CLASSES
    cursor.execute('''CREATE TABLE classes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom_classe TEXT NOT NULL,
        niveau TEXT,
        annee_scolaire TEXT NOT NULL
    )''')

    # TABLE FRAIS
    cursor.execute('''CREATE TABLE frais (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        classe_id INTEGER NOT NULL,
        type_frais TEXT NOT NULL,
        montant REAL NOT NULL,
        description TEXT,
        FOREIGN KEY (classe_id) REFERENCES classes(id) ON DELETE CASCADE
    )''')

    # TABLE ÉLÈVES
    cursor.execute('''CREATE TABLE eleves (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT NOT NULL,
        prenom TEXT NOT NULL,
        date_naissance TEXT,
        classe_id INTEGER NOT NULL,
        matricule TEXT UNIQUE,
        nom_parent TEXT NOT NULL,
        telephone_parent TEXT NOT NULL,
        adresse TEXT,
        date_inscription TEXT NOT NULL,
        FOREIGN KEY (classe_id) REFERENCES classes(id)
    )''')

    # TABLE PAIEMENTS
    cursor.execute('''CREATE TABLE paiements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        eleve_id INTEGER NOT NULL,
        type_frais TEXT NOT NULL,
        montant_paye REAL NOT NULL,
        date_paiement TEXT NOT NULL,
        trimestre INTEGER,
        annee_scolaire TEXT NOT NULL,
        recu_numero TEXT UNIQUE,
        mode_paiement TEXT DEFAULT 'Espèces',
        commentaire TEXT,
        utilisateur_id INTEGER,
        FOREIGN KEY (eleve_id) REFERENCES eleves(id) ON DELETE CASCADE,
        FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id)
    )''')

    # TABLE HISTORIQUE
    cursor.execute('''CREATE TABLE historique (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date_heure TEXT NOT NULL,
        utilisateur_id INTEGER,
        action TEXT NOT NULL,
        details TEXT,
        FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id)
    )''')

    # TABLE SAUVEGARDES
    cursor.execute('''CREATE TABLE sauvegardes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date_sauvegarde TEXT NOT NULL,
        nom_fichier TEXT NOT NULL,
        taille TEXT,
        commentaire TEXT
    )''')

    # TABLE PERMISSIONS (système avancé)
    cursor.execute('''CREATE TABLE permissions (
        utilisateur_id INTEGER PRIMARY KEY,

        dashboard INTEGER DEFAULT 1,
        classes INTEGER DEFAULT 0,
        eleves INTEGER DEFAULT 0,
        paiements INTEGER DEFAULT 0,
        utilisateurs INTEGER DEFAULT 0,
        rapports INTEGER DEFAULT 0,
        parametres INTEGER DEFAULT 0,

        classes_manage INTEGER DEFAULT 0,
        classes_delete INTEGER DEFAULT 0,

        eleves_manage INTEGER DEFAULT 0,
        eleves_delete INTEGER DEFAULT 0,

        paiements_manage INTEGER DEFAULT 0,
        paiements_delete INTEGER DEFAULT 0,

        utilisateurs_manage INTEGER DEFAULT 0,
        parametres_manage INTEGER DEFAULT 0,

        rapports_export INTEGER DEFAULT 0,

        FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id) ON DELETE CASCADE
    )''')

    conn.commit()
    print("Tables créées avec succès")

    # === DONNÉES PAR DÉFAUT ===
    # Admin
    cursor.execute('''INSERT INTO utilisateurs (nom_utilisateur, mot_de_passe, role, nom_complet, email, date_creation)
        VALUES (?, ?, ?, ?, ?, ?)''',
        ('admin', hash_password('admin123'), 'Admin', 'Administrateur', 'admin@ecole.com',
         datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    )
    admin_id = cursor.lastrowid

    # Permissions admin: tout
    cursor.execute('''INSERT INTO permissions (
        utilisateur_id, dashboard, classes, eleves, paiements, utilisateurs, rapports, parametres,
        classes_manage, classes_delete, eleves_manage, eleves_delete,
        paiements_manage, paiements_delete, utilisateurs_manage, parametres_manage, rapports_export
    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
        admin_id, 1, 1, 1, 1, 1, 1, 1,
        1, 1, 1, 1,
        1, 1, 1, 1, 1
    ))

    # Config école
    cursor.execute('''INSERT INTO config_ecole (nom_ecole, adresse, telephone, email, directeur)
        VALUES (?, ?, ?, ?, ?)''',
        ('Établissement Scolaire', 'Abidjan, Côte d\'Ivoire', '+225 00 00 00 00', 'contact@ecole.com', 'M. DIALLO')
    )

    # Classes
    cursor.execute("INSERT INTO classes (nom_classe, niveau, annee_scolaire) VALUES (?, ?, ?)", ('6ème A', 'Collège', '2024-2025'))
    cursor.execute("INSERT INTO classes (nom_classe, niveau, annee_scolaire) VALUES (?, ?, ?)", ('5ème A', 'Collège', '2024-2025'))
    cursor.execute("INSERT INTO classes (nom_classe, niveau, annee_scolaire) VALUES (?, ?, ?)", ('4ème A', 'Collège', '2024-2025'))
    cursor.execute("INSERT INTO classes (nom_classe, niveau, annee_scolaire) VALUES (?, ?, ?)", ('3ème A', 'Collège', '2024-2025'))
    conn.commit()

    # Frais
    frais_data = [
        (1, 'Inscription', 25000, 'Frais d\'inscription'), (1, 'Scolarité T1', 40000, 'Trimestre 1'),
        (1, 'Scolarité T2', 40000, 'Trimestre 2'), (1, 'Scolarité T3', 40000, 'Trimestre 3'),
        (1, 'Tenue scolaire', 15000, 'Tenue obligatoire'),
        (2, 'Inscription', 27000, 'Frais d\'inscription'), (2, 'Scolarité T1', 45000, 'Trimestre 1'),
        (2, 'Scolarité T2', 45000, 'Trimestre 2'), (2, 'Scolarité T3', 45000, 'Trimestre 3'),
        (2, 'Tenue scolaire', 15000, 'Tenue obligatoire'),
        (3, 'Inscription', 30000, 'Frais d\'inscription'), (3, 'Scolarité T1', 50000, 'Trimestre 1'),
        (3, 'Scolarité T2', 50000, 'Trimestre 2'), (3, 'Scolarité T3', 50000, 'Trimestre 3'),
        (3, 'APEE', 5000, 'Association des parents'),
        (4, 'Inscription', 30000, 'Frais d\'inscription'), (4, 'Scolarité T1', 55000, 'Trimestre 1'),
        (4, 'Scolarité T2', 55000, 'Trimestre 2'), (4, 'Scolarité T3', 55000, 'Trimestre 3'),
    ]
    for f in frais_data:
        cursor.execute('INSERT INTO frais (classe_id, type_frais, montant, description) VALUES (?, ?, ?, ?)', f)
    conn.commit()

    # Élèves (matricules présents dans les exemples ; pas d'auto-génération dans l'app)
    eleves_data = [
        ('KOUADIO', 'Jean', '2012-05-15', 1, 'EL2024001', 'KOUADIO Paul', '0102030405', 'Yamoussoukro', '2024-09-01'),
        ('KONE', 'Aminata', '2011-08-22', 1, 'EL2024002', 'KONE Fatou', '0702030406', 'Abidjan', '2024-09-01'),
        ('TOURE', 'Moussa', '2010-03-10', 2, 'EL2024003', 'TOURE Ali', '0502030407', 'Bouaké', '2024-09-01'),
        ('DIALLO', 'Aïcha', '2009-11-30', 2, 'EL2024004', 'DIALLO Oumar', '0102030408', 'Abidjan', '2024-09-01'),
        ('BAMBA', 'Ibrahim', '2010-07-20', 3, 'EL2024005', 'BAMBA Sekou', '0502030409', 'Abidjan', '2024-09-01'),
        ('OUATTARA', 'Fatoumata', '2009-04-15', 3, 'EL2024006', 'OUATTARA Moussa', '0102030410', 'Abidjan', '2024-09-01'),
        ('COULIBALY', 'David', '2008-12-01', 4, 'EL2024007', 'COULIBALY Yves', '0702030411', 'San-Pédro', '2024-09-01'),
    ]
    for e in eleves_data:
        cursor.execute('''INSERT INTO eleves (nom, prenom, date_naissance, classe_id, matricule, nom_parent, telephone_parent, adresse, date_inscription)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''', e)
    conn.commit()

    # Paiements (reçus présents dans exemples, mais non obligatoires dans l'app)
    paiements_data = [
        (1, 'Inscription', 25000, '2024-09-05', None, '2024-2025', 'REC2024-001', 'Espèces', '', admin_id),
        (1, 'Scolarité T1', 40000, '2024-09-10', 1, '2024-2025', 'REC2024-002', 'Espèces', '', admin_id),
    ]
    for p in paiements_data:
        cursor.execute('''INSERT INTO paiements (eleve_id, type_frais, montant_paye, date_paiement, trimestre, annee_scolaire, recu_numero, mode_paiement, commentaire, utilisateur_id)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', p)
    conn.commit()
    conn.close()

    if not os.path.exists('sauvegardes'):
        os.makedirs('sauvegardes')
    if not os.path.exists('static/uploads'):
        os.makedirs('static/uploads')

    print("✅ Base de données initialisée avec succès!")
    print("👤 Identifiants: admin / admin123")


if __name__ == '__main__':
    init_db()
