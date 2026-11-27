"""Localisation physique : vrai HTTP local, sans commander de matériel."""

import json
from unittest.mock import patch

from test_ajout import FauxServeur
from test_api import BaseTest


class TestEclairage(BaseTest):
    api_key = "test-api-key"

    def appel(self, methode, chemin, *args, entetes=None, **kw):
        return super().appel(methode, chemin, *args, entetes={
            "X-API-Key": self.api_key, "Content-Type": "application/json", **(entetes or {})}, **kw)

    def setUp(self):
        env = patch.dict("os.environ", SUPERVISOR_TOKEN="", CAVE_LED_ENTITIES="light.zone_a, light.zone_b, script.zone_b")
        env.start()
        self.addCleanup(env.stop)
        super().setUp()
        self.etats = {
            "light.zone_a": {"state": "off", "attributes": {"supported_features": 8, "friendly_name": "Zone A"}},
            "light.zone_b": {"state": "on", "attributes": {"supported_features": 4}},
            "script.zone_b": {"state": "off", "attributes": {}},
            "switch.autre": {"state": "on", "attributes": {}},
        }

        def repondre(methode, chemin, corps):
            if methode == "GET" and chemin == "/api/states":
                return 200, [{"entity_id": k, **v} for k, v in self.etats.items()]
            if methode == "GET" and chemin.startswith("/api/states/"):
                etat = self.etats.get(chemin.rsplit("/", 1)[-1])
                return (200, etat) if etat else (404, {})
            return (200, []) if chemin in ("/api/services/light/turn_on", "/api/services/script/turn_on") else (404, {})

        self.ha = FauxServeur(repondre)
        self.addCleanup(self.ha.arreter)
        self.appel("PUT", "api/reglages", {"ha_url": self.ha.url, "ha_token": "ha-test", "ia_active": "0"}, attendu=200)
        self.cave = self.appel("POST", "api/caves", {"nom": "Garage", "rangees": 1, "colonnes": 1}, attendu=201)["id"]
        self.etagere = self.appel("POST", "api/caves", {"parent_id": self.cave, "rangees": 1,
                                                        "colonnes": 1, "position": "bas"}, attendu=201)["id"]
        self.vin = self.appel("POST", "api/vins", {"nom": "Test", "quantite": 1, "cave_id": self.etagere}, attendu=201)

    def configurer(self, zones, attendu=200):
        return self.appel("PUT", f"api/caves/{self.cave}/eclairage", {"zones": zones}, attendu=attendu)

    def signaler(self, zone, attendu=200):
        return self.appel("POST", f"api/caves/{zone}/localiser-led", {"vin_id": self.vin["id"]}, attendu=attendu)

    def commandes(self):
        return [(chemin, json.loads(corps), entetes["Authorization"]) for methode, chemin, corps, entetes in self.ha.requetes
                if methode == "POST"]

    def test_seule_la_zone_contenant_la_bouteille_est_commandee(self):
        cibles = self.appel("GET", "api/ha/eclairage", attendu=200)
        self.assertEqual({e["entity_id"] for e in cibles}, {"light.zone_a", "script.zone_b"})
        zones = {str(self.cave): "script.zone_b", str(self.etagere): "light.zone_a"}
        self.assertEqual(self.configurer(zones), {"zones": zones})
        self.signaler(self.cave, attendu=409)
        self.assertEqual(self.commandes(), [])
        self.signaler(self.etagere)
        self.assertEqual(self.commandes(), [("/api/services/light/turn_on", {"entity_id": "light.zone_a", "flash": "short"}, "Bearer ha-test")])
        self.assertEqual(self.appel("GET", f"api/vins/{self.vin['id']}", attendu=200)["bouteilles"], self.vin["bouteilles"])

    def test_script_et_capacite_non_supportee(self):
        self.configurer({str(self.etagere): "light.zone_b"})
        self.signaler(self.etagere, attendu=422)
        self.assertEqual(self.commandes(), [])
        self.configurer({str(self.etagere): "script.zone_b"})
        self.signaler(self.etagere)
        self.assertEqual(self.commandes(), [("/api/services/script/turn_on", {"entity_id": "script.zone_b"}, "Bearer ha-test")])

    def test_configuration_atomique_et_sauvegarde(self):
        self.configurer({str(self.etagere): "light.zone_a"})
        for zones in ({str(self.etagere): "switch.autre"}, {str(self.etagere): "", "999": "light.zone_a"},
                      {str(self.etagere): "light.zone_a/../"}):
            self.configurer(zones, attendu=400)
        sauvegarde = self.appel("GET", "api/export.json", attendu=200)
        self.configurer({str(self.etagere): ""})
        self.signaler(self.etagere, attendu=409)
        self.appel("POST", "api/import.json", sauvegarde, attendu=200)
        detail = self.appel("GET", f"api/caves/{self.cave}", attendu=200)
        self.assertEqual(detail["etageres"][0]["led_entite"], "light.zone_a")
        for zone in sauvegarde["caves"]:
            zone.pop("led_entite", None)
        self.appel("POST", "api/import.json", sauvegarde, attendu=200)
        self.signaler(self.etagere, attendu=409)
        self.assertEqual(self.commandes(), [])

    def test_action_refuse_un_formulaire_sans_json(self):
        self.configurer({str(self.etagere): "light.zone_a"})
        self.appel("POST", f"api/caves/{self.etagere}/localiser-led", {"vin_id": self.vin["id"]},
                   entetes={"Content-Type": "text/plain"}, attendu=415)
        self.assertEqual(self.commandes(), [])

    def test_entite_indisponible_ne_declenche_pas_de_service(self):
        self.configurer({str(self.etagere): "light.zone_a"})
        self.etats["light.zone_a"]["state"] = "unavailable"
        self.signaler(self.etagere, attendu=422)
        self.assertEqual(self.commandes(), [])


    def test_ingress_ne_peut_configurer_ni_importer_de_led_sans_cle(self):
        self.configurer({str(self.etagere): "light.zone_a"})
        sauvegarde = self.appel("GET", "api/export.json", attendu=200)
        with patch("app.server.INGRESS_IP", "127.0.0.1"):
            self.appel("PUT", f"api/caves/{self.cave}/eclairage", {"zones": {str(self.etagere): "script.zone_b"}},
                       entetes={"X-API-Key": ""}, attendu=401)
            self.appel("POST", "api/import.json", sauvegarde, entetes={"X-API-Key": ""}, attendu=401)
            self.appel("POST", f"api/caves/{self.etagere}/localiser-led", {"vin_id": self.vin["id"]},
                       entetes={"X-API-Key": ""}, attendu=200)
        self.assertEqual(self.commandes()[0][1]["entity_id"], "light.zone_a")

    def test_script_hors_liste_interdit_en_configuration_import_et_execution(self):
        self.etats["script.etranger"] = {"state": "off", "attributes": {}}
        liste = self.appel("GET", "api/ha/eclairage", attendu=200)
        self.assertNotIn("script.etranger", {e["entity_id"] for e in liste})
        self.configurer({str(self.etagere): "script.etranger"}, attendu=400)
        sauvegarde = self.appel("GET", "api/export.json", attendu=200)
        sauvegarde["caves"][-1]["led_entite"] = "script.etranger"
        self.appel("POST", "api/import.json", sauvegarde, attendu=400)
        with self.db.transaction() as conn:
            conn.execute("UPDATE caves SET led_entite = ? WHERE id = ?", ("script.etranger", self.etagere))
        self.signaler(self.etagere, attendu=403)
        self.assertEqual(self.commandes(), [])


class TestAccesEclairage(BaseTest):
    def test_hors_ingress_sans_cle_led_interdit_mais_plan_accessible(self):
        self.appel("GET", "api/caves", attendu=200)
        self.appel("PUT", "api/caves/1/eclairage", {"zones": {"1": "light.zone_a"}}, attendu=403)
        self.appel("POST", "api/caves/1/localiser-led", {"vin_id": 1}, attendu=403)
        with patch("app.server.INGRESS_IP", "127.0.0.1"):
            self.appel("GET", "api/ha/eclairage", attendu=403)
