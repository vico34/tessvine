"""Capteurs et signalisation de la cave dans Home Assistant."""

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

REGLAGES_DEFAUT = {
    "nom_cave": "Tessvine",
    "notif_service": "",
    "ha_url": "",
    "ha_token": "",
    "capteur_temperature": "",
    "capteur_humidite": "",
    "temp_min": "10",
    "temp_max": "16",
    "hum_min": "60",
    "hum_max": "80",
    "ia_active": "1",
    "ia_entite": "",
    "ia_entite_garde": "",     # IA pour la garde et la valeur (1.28) : vide = la même que pour les étiquettes
    "ia_entite_secours": "",   # IA de secours pour la lecture d'étiquette si la première échoue (1.28)
    "detourage_qualite": "standard",
    "fond_defaut": "cave-voutee",
    "cadrage_defaut": "etiquette",
    "ia_garde_auto": "1",
    "langue": "",
    "devise": "",
    # bouton de retour vers Home Assistant (1.17) : affiché ou non, texte, page de destination
    "retour_actif": "1",
    "retour_libelle": "Aperçu",
    "retour_lien": "/",
    "ia_garde_derniere": "",
}

_cache = OrderedDict()
_verrou_cache = threading.Lock()
_TAILLE_CACHE_CLIMAT = 128
_FLASH_LED = 8  # Home Assistant : LightEntityFeature.FLASH


class EclairageErreur(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def mode_addon():
    return bool(os.environ.get("SUPERVISOR_TOKEN"))


def connexion(reglages):
    """Renvoie (url_api, jeton) ou (None, None) si Home Assistant n'est pas configuré."""
    if mode_addon():
        return "http://supervisor/core/api", os.environ["SUPERVISOR_TOKEN"]
    url = (reglages.get("ha_url") or os.environ.get("HA_URL") or "").rstrip("/")
    jeton = reglages.get("ha_token") or os.environ.get("HA_TOKEN") or ""
    if not url or not jeton:
        return None, None
    return url + "/api", jeton


def lire_etat(url, jeton, entity_id, timeout=5):
    req = urllib.request.Request(f"{url}/states/{entity_id}",
                                 headers={"Authorization": f"Bearer {jeton}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as rep:
        return json.loads(rep.read().decode())


def _mesure(url, jeton, entity_id, mini, maxi):
    if not entity_id:
        return None
    try:
        etat = lire_etat(url, jeton, entity_id)
    except urllib.error.HTTPError as e:
        return {"entity_id": entity_id, "erreur": "Capteur introuvable" if e.code == 404 else f"Erreur HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError):
        return {"entity_id": entity_id, "erreur": "Home Assistant injoignable"}
    try:
        valeur = float(etat["state"])
    except (TypeError, ValueError, KeyError):
        return {"entity_id": entity_id, "erreur": f"Valeur indisponible ({etat.get('state')})"}
    alerte = None
    if mini is not None and valeur < mini:
        alerte = "basse"
    elif maxi is not None and valeur > maxi:
        alerte = "haute"
    attributs = etat.get("attributes", {})
    return {
        "entity_id": entity_id,
        "nom": attributs.get("friendly_name", entity_id),
        "valeur": valeur,
        "unite": attributs.get("unit_of_measurement", ""),
        "mis_a_jour": etat.get("last_updated"),
        "min": mini,
        "max": maxi,
        "alerte": alerte,
    }


def _nombre(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def climat(reglages, cache_secondes=30):
    url, jeton = connexion(reglages)
    if not url:
        return {"configure": False}
    temperature, humidite = reglages.get("capteur_temperature"), reglages.get("capteur_humidite")
    if not (temperature or humidite):
        return {"configure": False, "temperature": None, "humidite": None}
    t_min, t_max, h_min, h_max = (_nombre(reglages.get(champ)) for champ in ("temp_min", "temp_max", "hum_min", "hum_max"))
    # Ne réutilise jamais les mesures avec d'autres identifiants de connexion.
    cle = (url, hashlib.sha256(jeton.encode()).digest(), temperature, humidite, t_min, t_max, h_min, h_max)
    with _verrou_cache:
        entree = _cache.get(cle)
        if entree and time.monotonic() - entree[0] < cache_secondes:
            _cache.move_to_end(cle)
            return entree[1]
    valeur = {
        "configure": True,
        "temperature": _mesure(url, jeton, temperature, t_min, t_max),
        "humidite": _mesure(url, jeton, humidite, h_min, h_max),
    }
    with _verrou_cache:
        _cache[cle] = (time.monotonic(), valeur)
        _cache.move_to_end(cle)
        if len(_cache) > _TAILLE_CACHE_CLIMAT:
            _cache.popitem(last=False)
    return valeur


def capteurs_disponibles(reglages):
    """Liste des capteurs de température / humidité, pour les menus des réglages."""
    capteurs = []
    for e in _etats_disponibles(reglages):
        attrs = e.get("attributes", {})
        if e["entity_id"].startswith("sensor.") and attrs.get("device_class") in ("temperature", "humidity"):
            capteurs.append({"entity_id": e["entity_id"], "nom": attrs.get("friendly_name", e["entity_id"]),
                             "type": attrs["device_class"], "etat": e.get("state"),
                             "unite": attrs.get("unit_of_measurement", "")})
    return sorted(capteurs, key=lambda c: (c["type"], c["nom"].lower()))


def _etats_disponibles(reglages):
    url, jeton = connexion(reglages)
    if not url:
        return []
    req = urllib.request.Request(f"{url}/states", headers={"Authorization": f"Bearer {jeton}"})
    try:
        with urllib.request.urlopen(req, timeout=8) as rep:
            etats = json.loads(rep.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return []
    return etats if isinstance(etats, list) else []


def _flash_disponible(etat):
    fonctions = etat.get("attributes", {}).get("supported_features")
    return type(fonctions) is int and bool(fonctions & _FLASH_LED)


def eclairage_disponible(reglages, autorisees):
    if not autorisees:
        return []
    cibles = []
    for e in _etats_disponibles(reglages):
        entity_id = e["entity_id"]
        if entity_id not in autorisees:
            continue
        if entity_id.startswith("script.") or (entity_id.startswith("light.") and _flash_disponible(e)):
            cibles.append({"entity_id": entity_id, "nom": e.get("attributes", {}).get("friendly_name") or entity_id})
    return sorted(cibles, key=lambda c: c["nom"].casefold())


def signaler_led(reglages, entity_id):
    url, jeton = connexion(reglages)
    if not url:
        raise EclairageErreur("Connectez d’abord Tessvine à Home Assistant.", 422)
    domaine = "script" if entity_id.startswith("script.") else "light"
    try:
        etat = lire_etat(url, jeton, entity_id)
        if etat.get("state") not in ("on", "off"):
            raise EclairageErreur("Cette zone LED est indisponible dans Home Assistant.", 422)
        if domaine == "light" and not _flash_disponible(etat):
            raise EclairageErreur("Cette lumière ne sait pas clignoter directement. Utilisez un script Home Assistant.", 422)
        corps = {"entity_id": entity_id, **({"flash": "short"} if domaine == "light" else {})}
        req = urllib.request.Request(f"{url}/services/{domaine}/turn_on", method="POST",
                                     headers={"Authorization": f"Bearer {jeton}", "Content-Type": "application/json"},
                                     data=json.dumps(corps).encode())
        with urllib.request.urlopen(req, timeout=5):
            pass
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 404:
            raise EclairageErreur("Entité LED introuvable dans Home Assistant.", 422) from None
        raise EclairageErreur("Home Assistant a refusé la commande LED.") from None
    except (OSError, ValueError):
        raise EclairageErreur("Home Assistant n’a pas répondu à la commande LED.") from None
