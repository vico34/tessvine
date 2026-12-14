import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import cave
from app.db import Database, SCHEMA


class TestSofts(unittest.TestCase):
    def test_collection_stock_filtre_et_envies(self):
        db = Database(':memory:')
        try:
            soft = cave.creer_vin(db, {'nom': 'Limonade', 'type_boisson': 'softs', 'format': '50 cl', 'quantite': 2})
            cave.creer_vin(db, {'nom': 'Vin'})
            self.assertEqual((soft['stock'], soft['format'], soft['statut'], soft['couleur']), (2, '50 cl', 'inconnu', 'autre'))
            self.assertEqual([x['nom'] for x in cave.lister_vins(db, {'type_boisson': 'softs'})], ['Limonade'])
            self.assertEqual(cave.creer_envie(db, {'nom': 'Soda', 'type_boisson': 'softs'})['type_boisson'], 'softs')
            actualise = cave.modifier_vin(db, soft['id'], {'nom': 'Citronnade', 'millesime': 2026,
                                                          'garde_fin': 2030, 'style_biere': 'IPA'})
            self.assertEqual((actualise['type_boisson'], actualise['nom']), ('softs', 'Citronnade'))
            self.assertEqual((actualise['millesime'], actualise['garde_fin'], actualise['style_biere']), (None, None, ''))
        finally:
            db.close()

    def test_migration_1285_preserve_stock_envies_sequence_et_objets(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / 'cave.sqlite'
            conn = sqlite3.connect(fichier)
            with conn:
                conn.executescript(SCHEMA)
                for table in ('vins', 'envies'):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN type_boisson TEXT CHECK (type_boisson IN ('vin', 'biere', 'spiritueux'))")
                conn.executescript("""
                    INSERT INTO vins (id,nom,created_at,updated_at,type_boisson) VALUES (7,'Gin','2025','2025','spiritueux');
                    INSERT INTO bouteilles (vin_id,date_entree) VALUES (7,'2025');
                    INSERT INTO envies (id,nom,created_at,type_boisson) VALUES (19,'IPA','2025','biere');
                    INSERT INTO envies (id,nom,created_at) VALUES (30,'Supprimé','2025');
                    DELETE FROM envies WHERE id=30;
                    CREATE INDEX idx_envies_nom_test ON envies (nom);
                    CREATE TRIGGER trg_envies_test AFTER INSERT ON envies BEGIN SELECT 1; END;
                """)
            conn.close()
            db = Database(fichier)
            try:
                self.assertEqual(cave.lire_vin(db, 7)['stock'], 1)
                self.assertEqual(db.scalar('SELECT type_boisson FROM envies WHERE id=19'), 'biere')
                self.assertEqual(db.scalar("SELECT count(*) FROM sqlite_master WHERE name IN ('idx_envies_nom_test', 'trg_envies_test')"), 2)
                self.assertEqual(db.all('PRAGMA foreign_key_check'), [])
                self.assertEqual(db.scalar('PRAGMA foreign_keys'), 1)
                self.assertGreater(cave.creer_envie(db, {'nom': 'Eau', 'type_boisson': 'softs'})['id'], 30)
                cave.creer_vin(db, {'nom': 'Jus', 'type_boisson': 'softs'})
                for table in ('vins', 'envies'):
                    with self.assertRaises(sqlite3.IntegrityError), db.transaction() as conn:
                        conn.execute(f"UPDATE {table} SET type_boisson='inconnu'")
            finally:
                db.close()
            db = Database(fichier)
            try:
                self.assertEqual(db.scalar("SELECT type_boisson FROM vins WHERE nom='Jus'"), 'softs')
            finally:
                db.close()
