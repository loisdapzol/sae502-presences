"""Accès à la base MariaDB avec la même interface que sqlite3, pour garder le code SQL du site lisible.

- connexion.execute(sql, params) avec des « ? » comme marqueurs (convertis en %s pour PyMySQL) ;
- lignes accessibles par nom ou par numéro : r["nom"], r[0] (comme sqlite3.Row) ;
- curseur.fetchone(), fetchall(), lastrowid, rowcount (lignes trouvées, comme SQLite).

Paramètres de connexion : fichier .db_mariadb (écrit par installer_mariadb.sh, jamais sur GitHub),
ou variables d'environnement MARIADB_HOTE, MARIADB_BASE, MARIADB_UTILISATEUR, MARIADB_MDP.
"""
import os

import pymysql
from pymysql.constants import CLIENT

BASE = os.path.dirname(os.path.abspath(__file__))
FICHIER_CONFIG = os.path.join(BASE, ".db_mariadb")
IntegrityError = pymysql.err.IntegrityError


def config():
    valeurs = {"MARIADB_HOTE": "localhost", "MARIADB_BASE": "presences", "MARIADB_UTILISATEUR": "presences",
               "MARIADB_MDP": ""}
    if os.path.exists(FICHIER_CONFIG):
        with open(FICHIER_CONFIG) as fh:
            for ligne in fh:
                if "=" in ligne and not ligne.lstrip().startswith("#"):
                    cle, val = ligne.split("=", 1)
                    valeurs[cle.strip()] = val.strip()
    for cle in valeurs:
        valeurs[cle] = os.environ.get(cle, valeurs[cle])
    return valeurs


class Ligne(tuple):
    """Ligne de résultat lisible par nom de colonne ou par position."""

    def __new__(cls, valeurs, index):
        ligne = super().__new__(cls, valeurs)
        ligne._index = index
        return ligne

    def __getitem__(self, cle):
        if isinstance(cle, str):
            return super().__getitem__(self._index[cle])
        return super().__getitem__(cle)

    def keys(self):
        return list(self._index)


class Curseur:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = cur.lastrowid
        self.rowcount = cur.rowcount
        self._index = {d[0]: i for i, d in enumerate(cur.description or ())}

    def _ligne(self, r):
        return None if r is None else Ligne(r, self._index)

    def fetchone(self):
        return self._ligne(self._cur.fetchone())

    def fetchall(self):
        return [self._ligne(r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


def traduire(sql):
    """Marqueurs SQLite (?) → PyMySQL (%s), et INSERT OR IGNORE → INSERT IGNORE."""
    return sql.replace("%", "%%").replace("?", "%s").replace("INSERT OR IGNORE", "INSERT IGNORE")


class Connexion:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        cur.execute(traduire(sql), tuple(params))
        return Curseur(cur)

    def executemany(self, sql, lignes):
        cur = self._conn.cursor()
        cur.executemany(traduire(sql), [tuple(l) for l in lignes])
        return Curseur(cur)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def connecter(sans_base=False):
    c = config()
    conn = pymysql.connect(
        host=c["MARIADB_HOTE"], user=c["MARIADB_UTILISATEUR"], password=c["MARIADB_MDP"],
        database=None if sans_base else c["MARIADB_BASE"], charset="utf8mb4", autocommit=False,
        client_flag=CLIENT.FOUND_ROWS,   # rowcount = lignes trouvées (comme SQLite), pas seulement modifiées
        init_command="SET SESSION sql_mode = 'STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION', "
                     "SESSION transaction_isolation = 'READ-COMMITTED'",
        connect_timeout=5)
    return Connexion(conn)
