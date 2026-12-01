"""Chemins et seuils du contrôle qualité. Les chemins se surchargent par variables d'environnement ;
les seuils sont lus à l'appel (`config.X`), le notebook peut donc les modifier pour tester."""
import os
from datetime import timedelta

# --- chemins ---------------------------------------------------------------------------------
BRONZE_DIR = os.getenv("BRONZE_DIR", "/data/bronze")      # items bruts JSON : <source>/<id>.json
SILVER_DIR = os.getenv("SILVER_DIR", "/data/silver")      # articles_propres.parquet, rejets.parquet
RAPPORTS_DIR = os.getenv("RAPPORTS_DIR", "/data/rapports")     # qualite-AAAA-MM-JJ.md
FEEDS_FILE = os.getenv("FEEDS_FILE", "/config/sources.yml")
COLLECTE_LOG = os.getenv("COLLECTE_LOG", "/data/logs/collecte.jsonl")
LOG_FILE = os.getenv("LOG_FILE", "/data/logs/qualite.jsonl")
ALERT_STATE = os.getenv("ALERT_STATE", "/data/logs/alerte_qualite.json")

# --- alerte mail (vide = aucun envoi) ----------------------------------------------------------
RESEND_API_URL = "https://api.resend.com/emails"
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
# onboarding@resend.dev : expéditeur de test, ne livre qu'à l'adresse du compte Resend
ALERT_MAIL_FROM = os.getenv("ALERT_MAIL_FROM") or "WHY <onboarding@resend.dev>"
ALERT_MAIL_TO = os.getenv("ALERT_MAIL_TO", "")     # destinataires, séparés par des virgules
ALERT_REPEAT_HOURS = 24   # un même problème n'est ré-envoyé qu'au bout de 24 h (sinon : seulement s'il change)

# --- seuils ------------------------------------------------------------------------------------
EXTRAIT_MAX = 500                       # caractères conservés pour l'extrait
TITRE_MIN = 3                           # en dessous, le titre est considéré vide
TOLERANCE_FUTUR = timedelta(minutes=10)  # décalage d'horloge admis entre l'éditeur et nous
JACCARD_SEUIL = 0.7                     # similarité (mots) à partir de laquelle deux titres sont « le même »
JACCARD_MIN_MOTS = 4                    # on ne compare pas les titres plus courts (trop de faux positifs)
FENETRE_DOUBLON = timedelta(hours=48)   # on ne compare que des items publiés à moins de 48 h d'écart
AGENCE_MIN_SOURCES = 3                  # un même titre dans >= 3 sources = dépêche d'agence reprise
TAUX_REJET_MAX = 0.80                   # contrôle : une source ne doit pas perdre plus de 80 % de ses items
TAUX_HAUSSE_MAX = 0.30                  # contrôle : ... ni voir ce taux bondir de 30 points ou plus d'un jour à l'autre
TAUX_HAUSSE_MIN_ITEMS = 10              # ... comparé seulement si la source a au moins 10 items chacun des deux jours
FUSEAU = "Europe/Paris"                 # fuseau qui découpe les jours de collecte
GOURMAND_PART_SOURCE = 0.30             # « règle gourmande » : écarte > 30 % d'une source
GOURMAND_PART_GLOBAL = 0.20             # ... ou > 20 % de l'ensemble
FRAICHEUR_MAX = timedelta(hours=2)      # contrôle : le dernier passage de collecte date de moins de 2 h
