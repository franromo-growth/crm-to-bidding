#!/usr/bin/env python3
"""Synthetic data generator for Tallybrook, a fictional B2B SaaS company.

Tallybrook sells expense and invoice software to companies with 20 to 500
employees in six European markets. Nothing here comes from a real company.

The generator is deterministic: the same seed always writes byte-identical
files. It uses only the Python standard library.

Usage:
    python data/synthetic/generate.py                # writes next to this file
    python data/synthetic/generate.py --out some/dir --seed 20250101

Three known problems are planted on purpose, so that anything built on top of
this data can be checked against a known truth (see ground_truth.json):

1. Italy: from 2025-11-03 the lead form loses exactly 30% of click IDs.
   The hashed email still arrives.
2. Netherlands: exactly 9 closed-won deals in the whole period.
3. Meta: reported lead conversions include view-through conversions that the
   CRM never attributes to Meta.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_SEED = 20250101
START = date(2025, 1, 1)
END = date(2026, 6, 30)
END_TS = datetime(2026, 6, 30, 23, 59, 59)

# Target number of leads over the whole period (realised count varies slightly).
TARGET_LEADS = 8000

# market: (language, share of leads, cost multiplier, demo-step modifier)
MARKETS = {
    "DE": ("de", 0.30, 1.25, 1.00),
    "FR": ("fr", 0.25, 1.10, 1.00),
    "ES": ("es", 0.15, 0.80, 1.05),
    "IT": ("it", 0.15, 0.80, 0.95),
    "BE": ("nl-fr", 0.10, 1.00, 1.00),
    "NL": ("nl", 0.05, 1.15, 1.00),
}

# channel: platform, campaign type, share of a market's leads, cost per lead,
# cost per click, click-through rate, response-curve elasticity, click-id type,
# funnel modifiers (mql, demo, opportunity, won)
CHANNELS = {
    "google_search_brand": dict(
        platform="google_ads",
        type="search_brand",
        share=0.14,
        cpl=45,
        cpc=1.2,
        ctr=0.18,
        elasticity=0.35,
        click_id="gclid",
        funnel=(1.35, 1.15, 1.05, 1.15),
    ),
    "google_search_generic": dict(
        platform="google_ads",
        type="search_generic",
        share=0.30,
        cpl=150,
        cpc=4.5,
        ctr=0.045,
        elasticity=0.65,
        click_id="gclid",
        funnel=(1.05, 1.05, 1.00, 1.00),
    ),
    "google_pmax": dict(
        platform="google_ads",
        type="performance_max",
        share=0.20,
        cpl=120,
        cpc=2.2,
        ctr=0.012,
        elasticity=0.70,
        click_id="gclid",
        funnel=(0.85, 0.95, 1.00, 0.95),
    ),
    "meta": dict(
        platform="meta_ads",
        type="lead_gen_website",
        share=0.22,
        cpl=95,
        cpc=1.6,
        ctr=0.009,
        elasticity=0.75,
        click_id="fbclid",
        funnel=(0.70, 0.85, 0.95, 0.90),
    ),
    "linkedin": dict(
        platform="linkedin_ads",
        type="sponsored_content",
        share=0.14,
        cpl=280,
        cpc=7.5,
        ctr=0.005,
        elasticity=0.80,
        click_id="li_fat_id",
        funnel=(1.10, 1.00, 1.00, 1.05),
    ),
    "microsoft_search": dict(
        platform="microsoft_ads",
        type="search_generic",
        share=0.08,
        cpl=130,
        cpc=3.2,
        ctr=0.04,
        elasticity=0.60,
        click_id="msclkid",
        funnel=(1.00, 1.00, 1.00, 1.00),
    ),
    "meta_retargeting": dict(
        platform="meta_ads",
        type="retargeting",
        share=0.04,
        cpl=60,
        cpc=1.1,
        ctr=0.02,
        elasticity=0.50,
        click_id="fbclid",
        funnel=(1.15, 1.05, 1.00, 1.05),
    ),
    "linkedin_retargeting": dict(
        platform="linkedin_ads",
        type="retargeting",
        share=0.02,
        cpl=170,
        cpc=6.0,
        ctr=0.009,
        elasticity=0.50,
        click_id="li_fat_id",
        funnel=(1.20, 1.05, 1.00, 1.05),
    ),
}
# Channels that do not run everywhere. Retargeting needs site traffic, so it
# only runs in the larger markets.
ONLY_IN = {
    "microsoft_search": {"DE"},
    "meta_retargeting": {"DE", "FR", "ES", "IT"},
    "linkedin_retargeting": {"DE", "FR"},
}

STAGES = ("lead", "mql", "demo", "opportunity", "won")
# Base conversion rate into each stage after "lead".
BASE_RATES = {"mql": 0.40, "demo": 0.35, "opportunity": 0.60, "won": 0.25}

# tier: employees band, annual contract value, share of leads, won-step modifier,
# days from lead to won (min, max)
TIERS = {
    "small": dict(band=(20, 49), acv=2400, lead_share=0.255, won_mod=1.15, cycle=(30, 55)),
    "mid": dict(band=(50, 199), acv=6000, lead_share=0.440, won_mod=1.00, cycle=(35, 65)),
    "large": dict(band=(200, 500), acv=18000, lead_share=0.305, won_mod=0.80, cycle=(45, 75)),
}

# Email type declared in the form: share of free-mail addresses by channel, and
# how each type changes the funnel (mql, demo, opportunity, won).
FREE_EMAIL_SHARE = {
    "google_search_brand": 0.08,
    "google_search_generic": 0.12,
    "google_pmax": 0.18,
    "meta": 0.32,
    "linkedin": 0.06,
    "microsoft_search": 0.12,
    "meta_retargeting": 0.20,
    "linkedin_retargeting": 0.05,
}
EMAIL_FUNNEL = {
    "business": (1.10, 1.00, 1.00, 1.04),
    "free": (0.50, 1.00, 1.00, 0.80),
}
FREE_EMAIL_DOMAINS = {
    "DE": ("gmail.com", "gmx.de", "web.de"),
    "FR": ("gmail.com", "orange.fr", "outlook.fr"),
    "ES": ("gmail.com", "hotmail.com", "outlook.es"),
    "IT": ("gmail.com", "libero.it", "hotmail.it"),
    "BE": ("gmail.com", "telenet.be", "outlook.be"),
    "NL": ("gmail.com", "ziggo.nl", "outlook.com"),
}

# Planted problems.
ITALY_FAULT_START = date(2025, 11, 3)
ITALY_CLICK_ID_LOSS = 0.30
BASELINE_CLICK_ID_LOSS = 0.03
NL_WON_DEALS = 9
META_VIEW_THROUGH_RATIO = 0.35

# Planted for the budget work. Sizes were fixed before any tool was run on them.
#
# 1. One budget split copied to every market. The share of spend per channel is
#    the same everywhere, but what a lead costs is not: relative cost per lead
#    by (channel, market), 1.0 where not listed.
COST_MATRIX = {
    ("meta", "ES"): 0.60,
    ("meta", "IT"): 0.60,
    ("meta", "DE"): 1.40,
    ("linkedin", "ES"): 1.50,
    ("linkedin", "IT"): 1.50,
    ("linkedin", "DE"): 0.85,
    ("linkedin", "NL"): 0.85,
}
# 2. Demand moves with the calendar, in every channel. Search spend follows it
#    (more searches, more clicks); the other budgets are set by decision.
SEASON = (  # (first month, first day, last month, last day, demand)
    (1, 6, 3, 31, 1.10),
    (8, 1, 8, 31, 0.75),
    (9, 1, 10, 31, 1.10),
    (12, 20, 12, 31, 0.65),
    (1, 1, 1, 5, 0.65),
)
SPEND_FOLLOWS_DEMAND = {"google_search_generic", "microsoft_search"}
# 3. Brand search collects demand that already exists. Its spend and its leads
#    both follow demand, and most of its leads would have come anyway.
BRAND_CHANNEL = "google_search_brand"
BRAND_INCREMENTAL_SHARE = 0.15
#    Retargeting does the same on a smaller scale: it shows ads to people the
#    site already has. Channel -> share of its leads that would be lost without it.
COLLECTS_DEMAND = {
    BRAND_CHANNEL: BRAND_INCREMENTAL_SHARE,
    "meta_retargeting": 0.30,
    "linkedin_retargeting": 0.30,
}
# 4. An experiment: brand search switched off in one market. Most of its clicks
#    and leads reappear as non-paid.
HOLDOUT = dict(market="FR", start=date(2026, 2, 2), end=date(2026, 3, 29))
ORGANIC_BRAND_CLICKS_PER_PAID = 3.0
NON_PAID_LEADS_PER_PAID = 0.9
# 5. Two incidents in the last weeks of the period.
BUDGET_CAP = dict(
    campaign_id="fr_google_pmax", start=date(2026, 6, 8), end=date(2026, 6, 11), spend=0.40
)
CPC_SPIKE = dict(
    campaign_id="de_google_search_generic",
    start=date(2026, 6, 15),
    end=date(2026, 6, 28),
    cpc=1.35,
)

# Meta ads. The number of ads follows the budget of each market. Three kinds
# of ad are planted where there is the volume to judge them:
#   false winner  an offer ad: leads at little more than half the usual cost,
#                 most of them on free email, and on any email they qualify
#                 half as often. Sized so that a qualified lead costs about
#                 1.7 times what it costs on the other ads of the campaign.
#   fatigued      a long-running ad whose leads fade over its last weeks
#   too new       launched in the last three weeks of the period
META_ADS_PER_MARKET = {"DE": 12, "FR": 10, "ES": 6, "IT": 6, "BE": 4, "NL": 2}
META_FORMATS = ("image", "video", "carousel")
META_ANGLES = ("pain_point", "product_demo", "customer_story", "offer", "comparison")
FALSE_WINNER = dict(
    markets=("DE", "FR", "ES"),
    launched=date(2026, 1, 12),
    weight=2.0,
    leads_per_euro=1.8,
    free_email_share=0.75,
    mql_factor=0.5,
)
FATIGUED = dict(
    markets=("DE", "FR", "IT"),
    launched=date(2025, 9, 1),
    weight=2.0,
    fades_from=date(2026, 4, 6),
    weekly_decay=0.07,
)
TOO_NEW = dict(markets=("DE", "FR", "ES"), launched=date(2026, 6, 10), weight=1.0)

# 6. How far each campaign can grow. A budget is only a lever while the
#    platform has somewhere to spend it.
#    Search: the campaign shows for a share of the searches it is eligible for.
#    What it misses is lost to budget (money buys it) or to rank (money does not).
#    Its ceiling is the spend at which nothing more is lost to budget.
SEARCH_CHANNELS = {"google_search_brand", "google_search_generic", "microsoft_search"}
SEARCH_SHARE = (0.40, 0.48)  # impression share at the reference spend
SEARCH_RANK_LOST = (0.20, 0.30)
BRAND_SHARE, BRAND_RANK_LOST = 0.93, 0.05
#    One search campaign has a good return and no room: it loses to rank.
RANK_LIMITED = dict(campaign_id="es_google_search_generic", share=0.39, rank_lost=0.60)
#    Social: the audience is finite. The ceiling is a multiple of the reference spend.
SOCIAL_CHANNELS = {"meta", "linkedin", "meta_retargeting", "linkedin_retargeting"}
AUDIENCE_CEILING = (2.0, 3.0)
#    One Meta campaign has cheap leads and an audience it has already used up.
AUDIENCE_EXHAUSTED = dict(campaign_id="es_meta", ceiling=1.05)
#    The two campaigns above have had steady budgets: nobody could push them further.
STEADY = {RANK_LIMITED["campaign_id"], AUDIENCE_EXHAUSTED["campaign_id"]}
BID_STRATEGY = {
    "google_search_brand": "target_impression_share",
    "google_search_generic": "maximize_conversions",
    "google_pmax": "maximize_conversion_value",
    "meta": "highest_volume",
    "linkedin": "maximum_delivery",
    "microsoft_search": "maximize_conversions",
    "meta_retargeting": "highest_volume",
    "linkedin_retargeting": "maximum_delivery",
}

# Share of leads the platform tag sees at form submit (consent, blockers).
# 7. Search terms. What people typed, by week, for every search campaign. The
#    platforms do not list every term, so part of the clicks has no row.
SEARCH_TERMS_VISIBLE = 0.82
# category: share of the listed clicks of a generic campaign, leads per click
# against the campaign's average, cost per click against it, and whether the
# clicks are wasted. Sizes fixed here, before any tool read the table.
TERM_CATEGORIES = {
    "core": dict(share=0.50, leads=1.3, cpc=1.15, waste=False),
    "adjacent": dict(share=0.16, leads=0.9, cpc=1.0, waste=False),
    # Words such as "free" or "excel" that a careless negative list blocks.
    "trial": dict(share=0.11, leads=1.6, cpc=1.25, waste=False),
    "compare": dict(share=0.07, leads=0.8, cpc=1.3, waste=False),
    "job": dict(share=0.025, leads=0.02, cpc=0.6, waste=True),
    # Converts now and then, with people who wanted a spreadsheet.
    "template": dict(share=0.055, leads=0.25, cpc=0.55, waste=True),
    "informational": dict(share=0.035, leads=0.05, cpc=0.5, waste=True),
    "consumer": dict(share=0.015, leads=0.03, cpc=0.6, waste=True),
    # The same word with another meaning: bank fees, shipping costs, health claims.
    "other_meaning": dict(share=0.02, leads=0.0, cpc=0.5, waste=True),
    "competitor_login": dict(share=0.01, leads=0.0, cpc=0.9, waste=True),
    # Brand campaigns only.
    "brand": dict(share=None, leads=1.2, cpc=1.0, waste=False),
    "customer": dict(share=None, leads=0.0, cpc=1.0, waste=True),
}
TERM_TRAPS = {"trial", "compare"}  # relevant, and easy to block by mistake
# A broad keyword added in one campaign: its template searches triple.
NEW_WASTE = dict(
    campaign_id="fr_google_search_generic", category="template", start=date(2026, 4, 6), factor=3.0
)
TERM_LANGUAGES = {"DE": {"de": 1.0}, "FR": {"fr": 1.0}, "ES": {"es": 1.0}, "IT": {"it": 1.0}}
TERM_LANGUAGES |= {"BE": {"nl": 0.55, "fr": 0.45}, "NL": {"nl": 1.0}}
SEARCH_TERMS = {
    "de": {
        "core": [
            "spesenabrechnung software",
            "reisekostenabrechnung software",
            "spesen app",
            "reisekosten app",
            "spesenabrechnung digital",
            "belege scannen app firma",
            "spesenmanagement tool",
            "reisekostenabrechnung online",
            "ausgabenverwaltung software",
            "spesentool kmu",
        ],
        "adjacent": [
            "rechnungsprogramm kleinunternehmen",
            "rechnungssoftware kmu",
            "eingangsrechnungen digitalisieren",
            "rechnungsfreigabe software",
            "belegerfassung software",
        ],
        "trial": [
            "spesenabrechnung software kostenlos testen",
            "reisekosten software preise",
            "spesen app kostenlose testversion",
            "spesenabrechnung excel ablösen",
        ],
        "compare": ["spendoro alternative", "ledgerly vs quittio", "spesensoftware vergleich"],
        "job": [
            "buchhalter stellenangebote",
            "reisekostenabrechnung job",
            "sachbearbeiter spesen gehalt",
            "ausbildung buchhaltung",
        ],
        "template": [
            "spesenabrechnung vorlage excel kostenlos",
            "reisekostenabrechnung formular pdf",
            "rechnung vorlage word",
            "spesenabrechnung muster",
            "quittung vorlage kostenlos",
        ],
        "informational": [
            "was ist eine spesenabrechnung",
            "verpflegungspauschale 2026",
            "kilometerpauschale berechnen",
            "reisekosten steuerlich absetzen",
        ],
        "consumer": ["haushaltsbuch app", "ausgaben tracker privat", "taschengeld app"],
        "other_meaning": [
            "spesen bank überweisung",
            "kontoführung spesen vergleich",
            "depot spesen",
            "spesenritter bedeutung",
        ],
        "competitor_login": ["spendoro login", "ledgerly kundenservice"],
    },
    "fr": {
        "core": [
            "logiciel note de frais",
            "application note de frais",
            "gestion des notes de frais",
            "logiciel frais professionnels",
            "note de frais dématérialisée",
            "scanner justificatifs application entreprise",
            "outil gestion des dépenses",
            "logiciel gestion des dépenses pme",
            "note de frais en ligne",
            "automatisation notes de frais",
        ],
        "adjacent": [
            "logiciel facturation pme",
            "logiciel factures fournisseurs",
            "dématérialisation factures",
            "validation factures logiciel",
            "saisie automatique factures",
        ],
        "trial": [
            "logiciel note de frais essai gratuit",
            "logiciel note de frais tarif",
            "application note de frais démo",
            "remplacer excel notes de frais",
        ],
        "compare": [
            "alternative spendoro",
            "ledgerly ou quittio",
            "comparatif logiciel note de frais",
        ],
        "job": [
            "offre emploi comptable",
            "gestionnaire notes de frais salaire",
            "formation comptabilité",
            "assistant comptable recrutement",
        ],
        "template": [
            "modèle note de frais excel gratuit",
            "note de frais pdf à imprimer",
            "modèle facture word",
            "exemple note de frais",
            "formulaire note de frais gratuit",
        ],
        "informational": [
            "qu'est-ce qu'une note de frais",
            "barème kilométrique 2026",
            "indemnités repas urssaf",
            "frais réels impôts",
        ],
        "consumer": [
            "application budget personnel",
            "suivi dépenses famille",
            "appli comptes perso",
        ],
        "other_meaning": [
            "frais de port colissimo",
            "frais de notaire calcul",
            "frais bancaires comparatif",
            "frais de scolarité",
        ],
        "competitor_login": ["spendoro connexion", "ledgerly service client"],
    },
    "es": {
        "core": [
            "software gestión de gastos",
            "app notas de gastos",
            "programa gastos de empresa",
            "gestión de gastos de viaje",
            "digitalizar tickets empresa",
            "software hojas de gastos",
            "control de gastos empleados",
            "gestión de gastos pymes",
            "liquidación de gastos online",
            "automatizar notas de gastos",
        ],
        "adjacent": [
            "programa de facturación pymes",
            "software facturas proveedores",
            "digitalización de facturas",
            "aprobación de facturas software",
            "factura electrónica programa",
        ],
        "trial": [
            "software gestión de gastos prueba gratis",
            "app notas de gastos precio",
            "programa gastos demo",
            "sustituir excel hoja de gastos",
        ],
        "compare": ["alternativa a spendoro", "ledgerly o quittio", "comparativa software gastos"],
        "job": [
            "ofertas empleo contable",
            "administrativo contable sueldo",
            "curso contabilidad",
            "trabajo auxiliar administrativo",
        ],
        "template": [
            "plantilla hoja de gastos excel gratis",
            "nota de gastos pdf",
            "plantilla factura word",
            "modelo nota de gastos",
            "plantilla recibo gratis",
        ],
        "informational": [
            "qué es una nota de gastos",
            "dietas exentas 2026",
            "kilometraje irpf",
            "gastos deducibles autónomos",
        ],
        "consumer": ["app gastos personales", "control gastos familia", "app ahorro"],
        "other_meaning": [
            "gastos de envío correos",
            "gastos de comunidad",
            "gastos hipoteca reclamar",
            "gastos de notaría",
        ],
        "competitor_login": ["spendoro iniciar sesión", "ledgerly atención al cliente"],
    },
    "it": {
        "core": [
            "software nota spese",
            "app nota spese",
            "gestione note spese",
            "software rimborsi spese",
            "nota spese digitale",
            "scansione scontrini app aziendale",
            "gestione spese aziendali",
            "software trasferte dipendenti",
            "nota spese online",
            "automazione note spese",
        ],
        "adjacent": [
            "programma fatturazione pmi",
            "software fatture fornitori",
            "digitalizzazione fatture",
            "approvazione fatture software",
            "fatturazione elettronica programma",
        ],
        "trial": [
            "software nota spese prova gratuita",
            "app nota spese prezzi",
            "software rimborsi spese demo",
            "sostituire excel nota spese",
        ],
        "compare": [
            "alternativa a spendoro",
            "ledgerly o quittio",
            "confronto software nota spese",
        ],
        "job": [
            "offerte lavoro contabile",
            "impiegato amministrativo stipendio",
            "corso contabilità",
            "lavoro addetto note spese",
        ],
        "template": [
            "modello nota spese excel gratis",
            "nota spese pdf da stampare",
            "modello fattura word",
            "fac simile nota spese",
            "modulo rimborso spese gratis",
        ],
        "informational": [
            "cos'è la nota spese",
            "rimborso chilometrico 2026",
            "trasferta esente tasse",
            "spese deducibili partita iva",
        ],
        "consumer": ["app spese personali", "bilancio familiare app", "app risparmio"],
        "other_meaning": [
            "spese bancarie conto corrente",
            "spese di spedizione poste",
            "spese condominiali",
            "spese notarili calcolo",
        ],
        "competitor_login": ["spendoro accesso", "ledgerly assistenza clienti"],
    },
    "nl": {
        "core": [
            "declaratie software",
            "onkosten app",
            "onkostendeclaratie software",
            "reiskosten declareren app",
            "digitaal declareren",
            "bonnetjes scannen app zakelijk",
            "uitgavenbeheer software",
            "declaraties mkb",
            "onkosten declareren online",
            "declaraties automatiseren",
        ],
        "adjacent": [
            "factuurprogramma mkb",
            "inkoopfacturen software",
            "facturen digitaliseren",
            "factuur goedkeuring software",
            "factuurverwerking automatisch",
        ],
        "trial": [
            "declaratie software gratis proberen",
            "onkosten app prijzen",
            "declaratie software demo",
            "excel declaraties vervangen",
        ],
        "compare": [
            "spendoro alternatief",
            "ledgerly of quittio",
            "declaratie software vergelijken",
        ],
        "job": [
            "vacature boekhouder",
            "administratief medewerker salaris",
            "opleiding boekhouden",
            "vacature financiële administratie",
        ],
        "template": [
            "declaratieformulier excel gratis",
            "onkostendeclaratie formulier pdf",
            "factuur sjabloon word",
            "voorbeeld declaratie",
            "kwitantie sjabloon gratis",
        ],
        "informational": [
            "wat is een onkostendeclaratie",
            "kilometervergoeding 2026",
            "onbelaste reiskostenvergoeding",
            "zakelijke kosten aftrekken",
        ],
        "consumer": ["huishoudboekje app", "uitgaven bijhouden privé", "spaar app"],
        "other_meaning": [
            "declaratie zorgverzekering indienen",
            "declaratie tandarts",
            "verzendkosten postnl",
            "notariskosten berekenen",
        ],
        "competitor_login": ["spendoro inloggen", "ledgerly klantenservice"],
    },
}
# Brand campaigns: (term, category, relative clicks). {words} differ by language.
BRAND_TERMS = (
    ("tallybrook", "brand", 10.0),
    ("tally brook", "brand", 1.5),
    ("tallybrook {price}", "brand", 2.0),
    ("tallybrook {reviews}", "brand", 1.5),
    ("tallybrook app", "brand", 1.5),
    ("tallybrook login", "customer", 3.5),
    ("tallybrook {support}", "customer", 1.5),
    ("tallybrook {cancel}", "customer", 0.4),
    ("tallybrook {careers}", "job", 0.6),
)
BRAND_WORDS = {
    "de": dict(price="preise", reviews="erfahrungen", support="hilfe", cancel="kündigen"),
    "fr": dict(price="tarifs", reviews="avis", support="assistance", cancel="résilier"),
    "es": dict(price="precios", reviews="opiniones", support="soporte", cancel="darse de baja"),
    "it": dict(price="prezzi", reviews="recensioni", support="assistenza", cancel="disdetta"),
    "nl": dict(price="prijzen", reviews="ervaringen", support="helpdesk", cancel="opzeggen"),
}
BRAND_CAREERS = dict(
    de="karriere", fr="recrutement", es="empleo", it="lavora con noi", nl="vacatures"
)

# The long tail. Most searches are typed a handful of times: a head term with a
# year, a town, "online". Each variant keeps the intent of its head term, shows
# in a few weeks only, and some are first typed late in the period.
TAIL_ANY = {
    "de": ("2026", "online", "berlin", "münchen", "hamburg"),
    "fr": ("2026", "en ligne", "paris", "lyon", "lille"),
    "es": ("2026", "online", "madrid", "barcelona", "valencia"),
    "it": ("2026", "online", "milano", "roma", "torino"),
    "nl": ("2026", "online", "amsterdam", "antwerpen", "utrecht"),
}
TAIL_BUYER = {
    "de": ("für kmu", "cloud", "beste", "für startups"),
    "fr": ("pour pme", "cloud", "meilleur", "pour startup"),
    "es": ("para pymes", "cloud", "mejor", "para startups"),
    "it": ("per pmi", "cloud", "migliore", "per startup"),
    "nl": ("voor mkb", "cloud", "beste", "voor startups"),
}
TAIL_OTHER = {
    "de": ("tipps", "beispiel", "forum"),
    "fr": ("conseils", "exemple", "forum"),
    "es": ("consejos", "ejemplo", "foro"),
    "it": ("consigli", "esempio", "forum"),
    "nl": ("tips", "voorbeeld", "forum"),
}
TAIL_WEIGHT = 0.12  # of its head term, in a week it shows
TAIL_SHOWS = 0.30  # share of weeks a variant shows in
TAIL_BORN_LATE = 0.35  # share of variants first typed after the period starts

# 8. Meta ads by day. A fatigued ad loses click-through as well as leads.
FATIGUE_CTR_DECAY = 0.04  # a week, from the day it starts to fade
#    Every ad loses some click-through as its audience gets used to it: most
#    of it in the first months, 12% in all.
AGE_CTR_LOSS, AGE_CTR_WEEKS = 0.12, 20

# 9. Monthly targets by market, set before the month: the plan's spend, and
#    the leads it should bring with a little stretch.
TARGET_STRETCH = 1.05

TAG_OBSERVATION_RATE = 0.95
# Share of hashed emails a platform could match (enhanced conversions for leads).
EMAIL_MATCH_PERCENT = 55

SPEND_WEEKDAY = (1.15, 1.15, 1.15, 1.15, 1.15, 0.625, 0.625)
LEAD_WEEKDAY = (1.25, 1.25, 1.25, 1.25, 1.25, 0.375, 0.375)
ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def rng_for(seed: int, name: str) -> random.Random:
    """Independent, reproducible random stream per component."""
    return random.Random(f"{seed}:{name}")


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def poisson_large(rng: random.Random, lam: float) -> int:
    """Poisson for means too large for the product method."""
    if lam < 30:
        return poisson(rng, lam)
    return max(0, round(rng.gauss(lam, math.sqrt(lam))))


def noise(rng: random.Random, sigma: float) -> float:
    """Log-normal multiplier with mean 1."""
    return rng.lognormvariate(-sigma * sigma / 2, sigma)


def season(day: date) -> float:
    key = (day.month, day.day)
    for m1, d1, m2, d2, level in SEASON:
        if (m1, d1) <= key <= (m2, d2):
            return level
    return 1.0


def demand_by_week() -> dict:
    """Demand index per week (Monday), mean 1 over the period."""
    raw = defaultdict(list)
    for d in days(START, END):
        raw[d - timedelta(days=d.weekday())].append(season(d))
    weekly = {week: sum(v) / len(v) for week, v in raw.items()}
    mean = sum(weekly.values()) / len(weekly)
    return {week: value / mean for week, value in weekly.items()}


def days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_email(email: str) -> str:
    """Google's formatting rules for an email address before hashing."""
    email = "".join(email.split()).lower()
    local, _, domain = email.partition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+")[0].replace(".", "")
    return f"{local}@{domain}"


def hash_email(email: str) -> str:
    return hashlib.sha256(normalise_email(email).encode()).hexdigest()


def email_is_matchable(email_sha256: str) -> bool:
    """Deterministic stand-in for 'the platform knows this email'."""
    return int(email_sha256[:8], 16) % 100 < EMAIL_MATCH_PERCENT


def make_click_id(rng: random.Random, kind: str) -> str:
    if kind == "gclid":
        return "Cj0KCQ" + "".join(rng.choices(ALNUM, k=58))
    if kind == "gbraid":
        return "0AAAAA" + "".join(rng.choices(ALNUM, k=40))
    if kind == "fbclid":
        return "IwAR" + "".join(rng.choices(ALNUM, k=57))
    if kind == "msclkid":
        return "".join(rng.choices("0123456789abcdef", k=32))
    if kind == "li_fat_id":
        h = "".join(rng.choices("0123456789abcdef", k=32))
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
    raise ValueError(kind)


def stage_rates(market: str, channel: str, tier: str, email_type: str) -> dict:
    """Probability of reaching each stage from the previous one."""
    mods = CHANNELS[channel]["funnel"]
    email = EMAIL_FUNNEL[email_type]
    rates = {
        "mql": BASE_RATES["mql"] * mods[0] * email[0],
        "demo": BASE_RATES["demo"] * mods[1] * email[1] * MARKETS[market][3],
        "opportunity": BASE_RATES["opportunity"] * mods[2] * email[2],
        "won": BASE_RATES["won"] * mods[3] * email[3] * TIERS[tier]["won_mod"],
    }
    return {k: min(v, 0.95) for k, v in rates.items()}


def build_campaigns() -> list[dict]:
    campaigns = []
    for market in MARKETS:
        channels = [c for c in CHANNELS if market in ONLY_IN.get(c, MARKETS)]
        # The split of spend is the same in every market. Where a channel costs
        # more per lead it simply brings fewer; the market keeps its lead share.
        relative = {c: CHANNELS[c]["share"] / COST_MATRIX.get((c, market), 1.0) for c in channels}
        market_leads = TARGET_LEADS / ((END - START).days + 1) * MARKETS[market][1]
        for channel in channels:
            spec = CHANNELS[channel]
            mult = MARKETS[market][2] * COST_MATRIX.get((channel, market), 1.0)
            daily_leads = market_leads * relative[channel] / sum(relative.values())
            daily_spend = daily_leads * spec["cpl"] * mult
            campaign_id = f"{market.lower()}_{channel}"
            rng = rng_for(0, f"room:{campaign_id}")  # the same in every version of the data
            share = rank_lost = ceiling = None
            if channel == BRAND_CHANNEL:
                share, rank_lost = BRAND_SHARE, BRAND_RANK_LOST
            elif campaign_id == RANK_LIMITED["campaign_id"]:
                share, rank_lost = RANK_LIMITED["share"], RANK_LIMITED["rank_lost"]
            elif channel in SEARCH_CHANNELS:
                share, rank_lost = rng.uniform(*SEARCH_SHARE), rng.uniform(*SEARCH_RANK_LOST)
            elif campaign_id == AUDIENCE_EXHAUSTED["campaign_id"]:
                ceiling = AUDIENCE_EXHAUSTED["ceiling"]
            elif channel in SOCIAL_CHANNELS and channel not in COLLECTS_DEMAND:
                ceiling = rng.uniform(*AUDIENCE_CEILING)
            if share and channel != BRAND_CHANNEL:
                ceiling = (1 - rank_lost) / share
            campaigns.append(
                dict(
                    campaign_id=campaign_id,
                    search_share=share,
                    rank_lost=rank_lost,
                    # Spend, as a multiple of the reference, beyond which leads stop growing.
                    ceiling=ceiling,
                    campaign_name=f"{market} | {channel.replace('_', ' ').title()}",
                    market=market,
                    channel=channel,
                    platform=spec["platform"],
                    campaign_type=spec["type"],
                    ref_daily_spend=daily_spend,
                    ref_daily_leads=daily_leads,
                    cost_mult=mult,
                    curve_b=spec["elasticity"],
                    curve_a=daily_leads / daily_spend ** spec["elasticity"],
                    # How much of a swing in demand shows in leads at a given spend.
                    # Where spend follows demand, part of it is already in the spend.
                    demand_exponent=(
                        round(1 - spec["elasticity"], 2) if channel in SPEND_FOLLOWS_DEMAND else 1.0
                    ),
                    incremental_share=COLLECTS_DEMAND.get(channel, 1.0),
                )
            )
    return campaigns


def simulate_performance(seed: int, campaign: dict, demand: dict):
    """Daily spend, clicks, impressions and lead counts for one campaign.

    Response curve (the truth a budget model should recover): within a week,
    expected leads per day = a * (mean daily spend that week) ** b * demand ** k.
    Brand search and retargeting are the exception: their spend and leads both
    follow demand. Above a campaign's ceiling, spend brings nothing more.
    """
    rng = rng_for(seed, f"performance:{campaign['campaign_id']}")
    spec = CHANNELS[campaign["channel"]]
    channel, market = campaign["channel"], campaign["market"]
    mult = campaign["cost_mult"]
    brand = channel in COLLECTS_DEMAND
    follows = brand or channel in SPEND_FOLLOWS_DEMAND
    held_out = channel == BRAND_CHANNEL and market == HOLDOUT["market"]
    steady = brand or campaign["campaign_id"] in STEADY
    capped = campaign["campaign_id"] == BUDGET_CAP["campaign_id"]
    spiked = campaign["campaign_id"] == CPC_SPIKE["campaign_id"]
    quarter_mult, week_mult, cost = {}, {}, {}
    for d in days(START, END):
        quarter = (d.year, (d.month - 1) // 3)
        week = d - timedelta(days=d.weekday())
        if quarter not in quarter_mult:
            # Nobody sets a brand budget: it spends what the searches cost.
            quarter_mult[quarter] = rng.uniform(0.90, 1.10) if steady else rng.uniform(0.65, 1.40)
        if week not in week_mult:
            week_mult[week] = noise(rng, 0.15)
        cost[d] = round(
            campaign["ref_daily_spend"]
            * quarter_mult[quarter]
            * week_mult[week]
            * (demand[week] if follows else 1.0)
            * SPEND_WEEKDAY[d.weekday()]
            * noise(rng, 0.06),
            2,
        )
    by_week = defaultdict(list)
    for d in cost:
        by_week[d - timedelta(days=d.weekday())].append(d)
    rows = []
    for week in sorted(by_week):
        mean_spend = sum(cost[d] for d in by_week[week]) / len(by_week[week])
        if brand:
            rate = campaign["ref_daily_leads"] * mean_spend / campaign["ref_daily_spend"]
        else:
            useful = mean_spend
            if campaign["ceiling"]:
                room = campaign["ceiling"] * campaign["ref_daily_spend"]
                useful = min(mean_spend, room * (demand[week] if follows else 1.0))
            rate = (
                campaign["curve_a"]
                * useful ** campaign["curve_b"]
                * demand[week] ** campaign["demand_exponent"]
            )
        for d in by_week[week]:
            spend, cpc, expected = cost[d], spec["cpc"] * mult, rate * LEAD_WEEKDAY[d.weekday()]
            if capped and BUDGET_CAP["start"] <= d <= BUDGET_CAP["end"]:
                spend = round(spend * BUDGET_CAP["spend"], 2)
                expected *= BUDGET_CAP["spend"] ** campaign["curve_b"]
            if spiked and CPC_SPIKE["start"] <= d <= CPC_SPIKE["end"]:
                cpc *= CPC_SPIKE["cpc"]
                expected /= CPC_SPIKE["cpc"]  # same spend, fewer clicks, fewer leads
            off = held_out and HOLDOUT["start"] <= d <= HOLDOUT["end"]
            leads = poisson(rng, expected)
            clicks = max(leads, round(spend / (cpc * noise(rng, 0.08))))
            impressions = max(clicks, round(clicks / (spec["ctr"] * noise(rng, 0.10))))
            rows.append(
                dict(
                    date=d,
                    cost=0.0 if off else spend,
                    clicks=0 if off else clicks,
                    impressions=0 if off else impressions,
                    leads=0 if off else leads,
                    expected=0.0 if off else expected,
                    # What the campaign would have done had it not been switched off.
                    withheld_clicks=clicks if off else 0,
                    withheld_cost=spend if off else 0.0,
                    withheld_expected=expected if off else 0.0,
                )
            )
    return rows


def simulate_delivery(seed: int, campaigns: list[dict], performance: dict, demand: dict) -> list:
    """What each platform says about a campaign's room to grow, by week.

    Budget and bid strategy for every campaign. Impression share and where it
    is lost for search. Frequency and the share of the audience already
    reached for Meta and LinkedIn.
    """
    rows = []
    for c in campaigns:
        rng = rng_for(seed, f"delivery:{c['campaign_id']}")
        channel, ref = c["channel"], c["ref_daily_spend"]
        collects = channel in COLLECTS_DEMAND
        spec = CHANNELS[channel]
        weekly_impressions = 7 * ref / (spec["cpc"] * c["cost_mult"]) / spec["ctr"]
        audience = ""
        if channel in SOCIAL_CHANNELS:
            # Sized so that at the ceiling each person is reached about 4.5 times a week.
            audience = int(round(weekly_impressions * (c["ceiling"] or 1.0) / 4.5, -2))
        by_week = defaultdict(list)
        for r in performance[c["campaign_id"]]:
            by_week[r["date"] - timedelta(days=r["date"].weekday())].append(r["cost"])
        for week in sorted(by_week):
            if len(by_week[week]) < 7:
                continue
            spend = sum(by_week[week]) / 7
            if spend <= 0:
                continue
            # Brand and retargeting have a budget they never reach.
            budget = ref * 1.3 if collects else spend / rng.uniform(0.95, 1.0)
            share = lost_budget = lost_rank = frequency = reached = ""
            if channel in SEARCH_CHANNELS:
                eligible = spend / (ref * demand[week])
                lost_rank = c["rank_lost"] * noise(rng, 0.05)
                share = min(1 - lost_rank, c["search_share"] * eligible * noise(rng, 0.03))
                lost_budget = max(0.0, 1 - share - lost_rank)
                share, lost_budget, lost_rank = (
                    f"{share:.3f}",
                    f"{lost_budget:.3f}",
                    f"{lost_rank:.3f}",
                )
            elif channel in SOCIAL_CHANNELS:
                if collects:
                    used = min(1.2, 0.95 * spend / (ref * demand[week]))
                else:
                    used = spend / (c["ceiling"] * ref)
                reached = f"{min(0.97, 0.9 * used**0.8 * noise(rng, 0.04)):.3f}"
                frequency = f"{(1 + 3.5 * used**1.5) * noise(rng, 0.05):.2f}"
            rows.append(
                (
                    week.isoformat(),
                    c["campaign_id"],
                    f"{budget:.2f}",
                    BID_STRATEGY[channel],
                    share,
                    lost_budget,
                    lost_rank,
                    frequency,
                    reached,
                    audience,
                )
            )
    return rows


def simulate_non_paid(seed: int, campaigns: list[dict], performance: dict, demand: dict) -> list:
    """Organic clicks on the brand name and leads that did not come from an ad, by week.

    During the brand holdout, most of the clicks and leads the brand campaign
    would have taken show up here instead.
    """
    recovered = 1 - BRAND_INCREMENTAL_SHARE
    rows = []
    for market in MARKETS:
        rng = rng_for(seed, f"non_paid:{market}")
        mine = [c for c in campaigns if c["market"] == market]
        brand = next(c for c in mine if c["channel"] == BRAND_CHANNEL)
        brand_clicks = brand["ref_daily_spend"] / (
            CHANNELS[BRAND_CHANNEL]["cpc"] * brand["cost_mult"]
        )
        paid_leads = sum(c["ref_daily_leads"] for c in mine)
        withheld = defaultdict(lambda: [0, 0.0])
        for r in performance[brand["campaign_id"]]:
            cell = withheld[r["date"] - timedelta(days=r["date"].weekday())]
            cell[0] += r["withheld_clicks"]
            cell[1] += r["withheld_expected"]
        for week in sorted(demand):
            if week < START or week + timedelta(days=6) > END:
                continue  # whole weeks only
            clicks = 7 * brand_clicks * ORGANIC_BRAND_CLICKS_PER_PAID * demand[week]
            leads = 7 * paid_leads * NON_PAID_LEADS_PER_PAID * demand[week]
            rows.append(
                (
                    week.isoformat(),
                    market,
                    round(clicks * noise(rng, 0.08) + recovered * withheld[week][0]),
                    poisson_large(rng, leads) + poisson(rng, recovered * withheld[week][1]),
                )
            )
    return rows


def build_meta_ads(seed: int, campaigns: list[dict]) -> list[dict]:
    """The ads inside each Meta campaign, with the planted ones."""
    ads = []
    for campaign in campaigns:
        if campaign["channel"] != "meta":
            continue
        market = campaign["market"]
        rng = rng_for(seed, f"ads:{campaign['campaign_id']}")
        count = META_ADS_PER_MARKET[market]
        planted = []
        if market in FALSE_WINNER["markets"]:
            planted.append("false_winner")
        if market in FATIGUED["markets"]:
            planted.append("fatigued")
        if market in TOO_NEW["markets"]:
            planted.append("too_new")
        ordinary = count - len(planted)
        specs = []
        for k in range(ordinary):
            # The first ad runs the whole period; the rest come and go.
            if k == 0:
                launched, paused = START, None
            else:
                launched = START + timedelta(days=7 * rng.randint(0, 60))
                paused = launched + timedelta(days=7 * rng.randint(16, 40))
                paused = None if paused > END - timedelta(days=28) else paused
            specs.append(dict(kind="", launched=launched, paused=paused, weight=1.0))
        for kind in planted:
            spec = {"false_winner": FALSE_WINNER, "fatigued": FATIGUED, "too_new": TOO_NEW}[kind]
            specs.append(
                dict(kind=kind, launched=spec["launched"], paused=None, weight=spec["weight"])
            )
        specs.sort(key=lambda a: (a["launched"], a["kind"]))
        for n, spec in enumerate(specs, 1):
            ads.append(
                dict(
                    ad_id=f"{campaign['campaign_id']}_ad{n:02d}",
                    campaign_id=campaign["campaign_id"],
                    market=market,
                    format=rng.choice(META_FORMATS),
                    angle=rng.choice(META_ANGLES),
                    leads_per_euro=noise(rng, 0.15),
                    free_email_share=FREE_EMAIL_SHARE["meta"],
                    mql_factor={"free": 1.0, "business": 1.0},
                    **spec,
                )
            )
    for ad in ads:
        if ad["kind"] == "false_winner":
            ad["leads_per_euro"] = FALSE_WINNER["leads_per_euro"]
            ad["free_email_share"] = FALSE_WINNER["free_email_share"]
            ad["mql_factor"] = dict.fromkeys(("free", "business"), FALSE_WINNER["mql_factor"])
    return ads


def ad_spend_weight(ad: dict, day: date) -> float:
    """Relative share of the campaign's spend the ad takes on a day; 0 when not running."""
    if day < ad["launched"] or (ad["paused"] and day >= ad["paused"]):
        return 0.0
    return ad["weight"]


def ad_lead_weight(ad: dict, day: date) -> float:
    """Relative share of the campaign's leads the ad brings on a day."""
    weight = ad_spend_weight(ad, day) * ad["leads_per_euro"]
    if ad["kind"] == "fatigued" and day >= FATIGUED["fades_from"]:
        weeks = (day - FATIGUED["fades_from"]).days // 7 + 1
        weight *= (1 - FATIGUED["weekly_decay"]) ** weeks
    return weight


def split_whole(total: int, weights: list[float]) -> list[int]:
    """Split a whole number in proportion to the weights, exactly."""
    # fsum: the plain sum of floats changed in Python 3.12, and a last digit
    # can move a whole unit from one part to another.
    whole = math.fsum(weights)
    if total <= 0 or whole <= 0:
        return [0] * len(weights)
    exact = [total * w / whole for w in weights]
    parts = [int(x) for x in exact]
    by_remainder = sorted(range(len(parts)), key=lambda i: (parts[i] - exact[i], i))
    for i in by_remainder[: total - sum(parts)]:
        parts[i] += 1
    return parts


def term_catalogue(campaign: dict) -> list[dict]:
    """The search terms a campaign can show for, with their relative clicks."""
    out = []
    for language, weight in TERM_LANGUAGES[campaign["market"]].items():
        if campaign["channel"] == BRAND_CHANNEL:
            words = dict(BRAND_WORDS[language], careers=BRAND_CAREERS[language])
            for template, category, clicks in BRAND_TERMS:
                out.append(
                    dict(
                        term=template.format(**words),
                        language=language,
                        category=category,
                        weight=weight * clicks,
                    )
                )
            continue
        for category, terms in SEARCH_TERMS[language].items():
            ranks = [1 / (n + 1) ** 0.7 for n in range(len(terms))]
            buyer = not TERM_CATEGORIES[category]["waste"]
            words = TAIL_ANY[language] + (TAIL_BUYER if buyer else TAIL_OTHER)[language]
            for term, rank in zip(terms, ranks, strict=True):
                head = weight * TERM_CATEGORIES[category]["share"] * rank / math.fsum(ranks)
                out.append(dict(term=term, language=language, category=category, weight=head))
                for word in words:
                    variant = f"{term} {word}"
                    # A fixed draw for each variant, the same on every run.
                    draw = int(hashlib.sha256(variant.encode()).hexdigest()[:8], 16) / 16**8
                    late = draw < TAIL_BORN_LATE
                    out.append(
                        dict(
                            term=variant,
                            language=language,
                            category=category,
                            weight=head * TAIL_WEIGHT,
                            tail=True,
                            born=START + timedelta(days=7 * int(draw / TAIL_BORN_LATE * 70))
                            if late
                            else START,
                        )
                    )
    # The plain brand name is the same search in every language.
    merged = {}
    for row in out:
        if row["term"] in merged:
            merged[row["term"]]["weight"] += row["weight"]
        else:
            merged[row["term"]] = row
    return list(merged.values())


def simulate_search_terms(seed: int, campaigns: list[dict], performance: dict) -> list[tuple]:
    """Weekly search terms of each search campaign, inside the campaign's own totals."""
    rows = []
    for campaign in campaigns:
        if campaign["channel"] not in SEARCH_CHANNELS:
            continue
        rng = rng_for(seed, f"search_terms:{campaign['campaign_id']}")
        catalogue = term_catalogue(campaign)
        weeks = defaultdict(lambda: dict(clicks=0, impressions=0, cost=0.0, leads=0))
        for row in performance[campaign["campaign_id"]]:
            week = weeks[row["date"] - timedelta(days=row["date"].weekday())]
            for key in ("clicks", "impressions", "cost", "leads"):
                week[key] += row[key]
        for start in sorted(weeks):
            week = weeks[start]
            if week["clicks"] == 0:
                continue
            weights = []
            for term in catalogue:
                w = term["weight"] * noise(rng, 0.35)
                if term.get("tail") and (start < term["born"] or rng.random() >= TAIL_SHOWS):
                    w = 0.0
                if (
                    campaign["campaign_id"] == NEW_WASTE["campaign_id"]
                    and term["category"] == NEW_WASTE["category"]
                    and start >= NEW_WASTE["start"]
                ):
                    w *= NEW_WASTE["factor"]
                weights.append(w)
            clicks = split_whole(round(week["clicks"] * SEARCH_TERMS_VISIBLE), weights)
            spec = [TERM_CATEGORIES[t["category"]] for t in catalogue]
            cost = split_whole(
                round(week["cost"] * SEARCH_TERMS_VISIBLE * 100),
                [c * s["cpc"] for c, s in zip(clicks, spec, strict=True)],
            )
            # Wasted searches are clicked less often, so they take more impressions.
            shown = split_whole(
                round(week["impressions"] * SEARCH_TERMS_VISIBLE),
                [c * (2.0 if s["waste"] else 1.0) for c, s in zip(clicks, spec, strict=True)],
            )
            # The week's leads fall on the listed terms, or on the clicks with no row.
            pull = [c * s["leads"] for c, s in zip(clicks, spec, strict=True)]
            pull.append(week["clicks"] - sum(clicks))
            leads = [0] * len(pull)
            for _ in range(week["leads"]):
                leads[rng.choices(range(len(pull)), pull)[0]] += 1
            for i, term in enumerate(catalogue):
                if clicks[i] == 0:
                    continue
                rows.append(
                    (
                        start.isoformat(),
                        campaign["campaign_id"],
                        term["term"],
                        max(shown[i], clicks[i]),
                        clicks[i],
                        f"{cost[i] / 100:.2f}",
                        min(leads[i], clicks[i]),
                    )
                )
    return rows


def simulate_meta_ads_daily(seed: int, ads: list[dict], performance: dict) -> list[tuple]:
    """Each Meta campaign's day, split between the ads running that day."""
    by_campaign = defaultdict(list)
    for ad in ads:
        by_campaign[ad["campaign_id"]].append(ad)
    rows = []
    for campaign_id, mine in by_campaign.items():
        rng = rng_for(seed, f"ads_daily:{campaign_id}")
        for day in performance[campaign_id]:
            spend = [ad_spend_weight(ad, day["date"]) * noise(rng, 0.15) for ad in mine]
            if sum(spend) == 0:
                continue
            ctr = []
            for ad in mine:
                age = max(0, (day["date"] - ad["launched"]).days) / 7
                factor = 1 - AGE_CTR_LOSS * (1 - math.exp(-age / AGE_CTR_WEEKS))
                if ad["kind"] == "fatigued" and day["date"] >= FATIGUED["fades_from"]:
                    weeks = (day["date"] - FATIGUED["fades_from"]).days // 7 + 1
                    factor *= (1 - FATIGUE_CTR_DECAY) ** weeks
                ctr.append(factor)
            cost = split_whole(round(day["cost"] * 100), spend)
            shown = split_whole(day["impressions"], spend)
            clicks = split_whole(day["clicks"], [s * c for s, c in zip(spend, ctr, strict=True)])
            for i, ad in enumerate(mine):
                if spend[i] == 0:
                    continue
                rows.append(
                    (
                        day["date"].isoformat(),
                        ad["ad_id"],
                        max(shown[i], clicks[i]),
                        clicks[i],
                        f"{cost[i] / 100:.2f}",
                    )
                )
    return sorted(rows)


def _search_terms_truth(campaigns: list[dict], rows: list[tuple]) -> dict:
    """What each listed term is, and how much of the listed spend is wasted."""
    terms, of_campaign = {}, {}
    for campaign in campaigns:
        if campaign["channel"] in SEARCH_CHANNELS:
            for t in term_catalogue(campaign):
                waste = TERM_CATEGORIES[t["category"]]["waste"]
                terms[t["term"]] = dict(
                    # The plain brand name is typed alike everywhere.
                    language="any" if t["term"] in ("tallybrook", "tally brook") else t["language"],
                    category=t["category"],
                    waste=waste,
                    easy_to_block_by_mistake=t["category"] in TERM_TRAPS,
                )
                of_campaign[(campaign["campaign_id"], t["term"])] = waste
    spend = defaultdict(lambda: [0.0, 0.0])
    for _, campaign_id, term, _, _, cost, _ in rows:
        cell = spend[campaign_id]
        cell[0] += float(cost)
        cell[1] += float(cost) if of_campaign[(campaign_id, term)] else 0.0
    return dict(
        listed_share_of_clicks=SEARCH_TERMS_VISIBLE,
        categories={
            k: dict(waste=v["waste"], leads_per_click_against_average=v["leads"])
            for k, v in TERM_CATEGORIES.items()
        },
        new_waste=dict(
            campaign_id=NEW_WASTE["campaign_id"],
            category=NEW_WASTE["category"],
            start=NEW_WASTE["start"].isoformat(),
            factor=NEW_WASTE["factor"],
        ),
        wasted_share_of_listed_cost={
            campaign_id: round(wasted / total, 4) for campaign_id, (total, wasted) in spend.items()
        },
        terms=terms,
    )


def monthly_targets(campaigns: list[dict], performance: dict) -> list[tuple]:
    """Budget and lead target by month and market, as planned before the month.

    The plan knows the calendar and not the accidents: it has no budget cap,
    no price rise and no campaign switched off for a test.
    """
    plan = defaultdict(lambda: [0.0, 0.0])
    for campaign in campaigns:
        capped = campaign["campaign_id"] == BUDGET_CAP["campaign_id"]
        spiked = campaign["campaign_id"] == CPC_SPIKE["campaign_id"]
        for row in performance[campaign["campaign_id"]]:
            cost = row["cost"] + row["withheld_cost"]
            leads = row["expected"] + row["withheld_expected"]
            if capped and BUDGET_CAP["start"] <= row["date"] <= BUDGET_CAP["end"]:
                cost /= BUDGET_CAP["spend"]
                leads /= BUDGET_CAP["spend"] ** campaign["curve_b"]
            if spiked and CPC_SPIKE["start"] <= row["date"] <= CPC_SPIKE["end"]:
                leads *= CPC_SPIKE["cpc"]
            cell = plan[(row["date"].strftime("%Y-%m"), campaign["market"])]
            cell[0] += cost
            cell[1] += leads
    order = list(MARKETS)
    return [
        (month, market, round(cost / 100) * 100, round(leads * TARGET_STRETCH))
        for (month, market), (cost, leads) in sorted(
            plan.items(), key=lambda item: (item[0][0], order.index(item[0][1]))
        )
    ]


def balance_free_email(ads: list[dict], performance: dict) -> None:
    """Keep each Meta campaign's share of free-email leads where the channel has it.

    A false winner brings mostly free-email leads, and its leads qualify less
    often. The other ads of its campaign are set so that the campaign as a
    whole keeps the channel's share of free email and the channel's rate of
    qualified leads for each kind of email, and the value of a Meta lead by
    market does not move.
    """
    by_campaign = defaultdict(list)
    for ad in ads:
        by_campaign[ad["campaign_id"]].append(ad)
    for campaign_id, mine in by_campaign.items():
        share = defaultdict(float)
        total = 0.0
        for row in performance[campaign_id]:
            weights = [ad_lead_weight(ad, row["date"]) for ad in mine]
            for ad, w in zip(mine, weights, strict=True):
                share[ad["ad_id"]] += row["expected"] * w / math.fsum(weights)
            total += row["expected"]
        planted = math.fsum(
            share[a["ad_id"]] * a["free_email_share"] for a in mine if a["kind"] == "false_winner"
        )
        rest = math.fsum(share[a["ad_id"]] for a in mine if a["kind"] != "false_winner")
        for ad in mine:
            if ad["kind"] != "false_winner":
                ad["free_email_share"] = (FREE_EMAIL_SHARE["meta"] * total - planted) / rest
        if not any(ad["kind"] == "false_winner" for ad in mine):
            continue
        for email in ("free", "business"):
            of_email = {
                a["ad_id"]: share[a["ad_id"]]
                * (a["free_email_share"] if email == "free" else 1 - a["free_email_share"])
                for a in mine
            }
            whole = math.fsum(of_email.values())
            weak = math.fsum(of_email[a["ad_id"]] for a in mine if a["kind"] == "false_winner")
            factor = (whole - FALSE_WINNER["mql_factor"] * weak) / (whole - weak)
            for ad in mine:
                if ad["kind"] != "false_winner":
                    ad["mql_factor"] = dict(ad["mql_factor"], **{email: factor})


def simulate_leads(
    seed: int, campaigns: list[dict], performance: dict, ads: list[dict]
) -> list[dict]:
    """One record per lead, with its full (uncensored) funnel path."""
    leads, serial = [], 0
    tier_names = list(TIERS)
    tier_weights = [TIERS[t]["lead_share"] for t in tier_names]
    for campaign in campaigns:
        rng = rng_for(seed, f"leads:{campaign['campaign_id']}")
        # A stream of its own, so that an ad's quality moves nothing else.
        quality = rng_for(seed, f"lead_quality:{campaign['campaign_id']}")
        market, channel = campaign["market"], campaign["channel"]
        mine = [ad for ad in ads if ad["campaign_id"] == campaign["campaign_id"]]
        for row in performance[campaign["campaign_id"]]:
            weights = [ad_lead_weight(ad, row["date"]) for ad in mine]
            for _ in range(row["leads"]):
                serial += 1
                created = datetime.combine(row["date"], datetime.min.time()) + timedelta(
                    seconds=int(rng.triangular(7, 21, 11) * 3600)
                )
                tier = rng.choices(tier_names, tier_weights)[0]
                ad = rng.choices(mine, weights)[0] if mine else None
                free_share = ad["free_email_share"] if ad else FREE_EMAIL_SHARE[channel]
                if rng.random() < free_share:
                    email_type = "free"
                    domain = rng.choice(FREE_EMAIL_DOMAINS[market])
                    tag = "+work" if rng.random() < 0.1 else ""
                    email = f"First.Last{serial}{tag}@{domain}"
                else:
                    email_type = "business"
                    email = f"contact{serial}@company{serial}.{market.lower()}.example"
                kind = CHANNELS[channel]["click_id"]
                if kind == "gclid" and rng.random() < 0.08:
                    kind = "gbraid"
                rates = stage_rates(market, channel, tier, email_type)
                reached = ["lead"]
                for stage in STAGES[1:]:
                    if rng.random() >= rates[stage]:
                        break
                    reached.append(stage)
                factor = ad["mql_factor"][email_type] if ad else 1.0
                if factor < 1 and len(reached) > 1:
                    # Some leads that would have qualified do not.
                    if quality.random() >= factor:
                        reached = ["lead"]
                elif factor > 1 and len(reached) == 1:
                    # Some leads that would not have qualified do.
                    extra = (factor - 1) * rates["mql"] / (1 - rates["mql"])
                    if quality.random() < extra:
                        reached.append("mql")
                        for stage in STAGES[2:]:
                            if quality.random() >= rates[stage]:
                                break
                            reached.append(stage)
                cycle = rng.uniform(*TIERS[tier]["cycle"])
                offsets = {
                    "mql": cycle * rng.uniform(0.03, 0.10),
                    "demo": cycle * rng.uniform(0.20, 0.35),
                    "opportunity": cycle * rng.uniform(0.45, 0.65),
                    "won": cycle,
                }
                times = {s: created + timedelta(days=offsets[s]) for s in STAGES[1:]}
                times["lead"] = created
                leads.append(
                    dict(
                        created=created,
                        market=market,
                        campaign_id=campaign["campaign_id"],
                        channel=channel,
                        ad_id=ad["ad_id"] if ad else "",
                        tier=tier,
                        employees=rng.randint(*TIERS[tier]["band"]),
                        email_sha256=hash_email(email),
                        email_type=email_type,
                        click_id_type=kind,
                        click_id=make_click_id(rng, kind),
                        reached=reached,
                        times=times,
                        lost_after=timedelta(days=rng.uniform(15, 50)),
                        tag_observed=rng.random() < TAG_OBSERVATION_RATE,
                        baseline_loss=rng.random() < BASELINE_CLICK_ID_LOSS,
                    )
                )
    leads.sort(key=lambda lead: (lead["created"], lead["campaign_id"], lead["email_sha256"]))
    for i, lead in enumerate(leads, 1):
        lead["lead_id"] = f"L{i:06d}"
    return leads


def is_won(lead: dict) -> bool:
    return lead["reached"][-1] == "won" and lead["times"]["won"] <= END_TS


def plant_netherlands(seed: int, leads: list[dict]) -> None:
    """Force exactly NL_WON_DEALS closed-won deals in the Netherlands."""
    rng = rng_for(seed, "plant:netherlands")
    nl = [lead for lead in leads if lead["market"] == "NL"]
    won = [lead for lead in nl if is_won(lead)]
    if len(won) > NL_WON_DEALS:
        for lead in rng.sample(won, len(won) - NL_WON_DEALS):
            lead["reached"] = lead["reached"][:-1]
    elif len(won) < NL_WON_DEALS:
        pool = [
            lead
            for lead in nl
            if lead["reached"][-1] == "opportunity" and lead["times"]["won"] <= END_TS
        ]
        need = NL_WON_DEALS - len(won)
        if len(pool) < need:
            raise RuntimeError("Not enough Dutch opportunities to plant 9 wins")
        for lead in rng.sample(pool, need):
            lead["reached"] = lead["reached"] + ["won"]


def plant_italy(seed: int, leads: list[dict]) -> dict:
    """Drop exactly 30% of click IDs on Italian leads after the fault date."""
    rng = rng_for(seed, "plant:italy")
    affected = [
        lead
        for lead in leads
        if lead["market"] == "IT" and lead["created"].date() >= ITALY_FAULT_START
    ]
    dropped = set(
        id(lead) for lead in rng.sample(affected, round(ITALY_CLICK_ID_LOSS * len(affected)))
    )
    affected_ids = set(id(lead) for lead in affected)
    for lead in leads:
        lost = id(lead) in dropped if id(lead) in affected_ids else lead["baseline_loss"]
        if lost:
            lead["click_id_type"], lead["click_id"] = "", ""
    return dict(leads_after_fault=len(affected), click_ids_lost=len(dropped))


def write_csv(path: Path, header: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def expected_stage_values(campaigns: list[dict], leads: list[dict]) -> dict:
    """Expected revenue per record at each stage, from the model parameters.

    This is the 'true' value a conversion-value model should approximate. For
    every market and stage it gives the value over all records and by segment:
    contract tier, email type, and both together.
    """
    lead_count = defaultdict(int)
    for lead in leads:
        lead_count[lead["campaign_id"]] += 1

    def value(market: str, stage_index: int, tiers: list[str], emails: list[str]) -> float:
        weight_sum, value_sum = 0.0, 0.0
        for c in (c for c in campaigns if c["market"] == market):
            for email in emails:
                share = FREE_EMAIL_SHARE[c["channel"]]
                email_share = share if email == "free" else 1 - share
                for tier in tiers:
                    rates = stage_rates(market, c["channel"], tier, email)
                    weight = lead_count[c["campaign_id"]] * email_share * TIERS[tier]["lead_share"]
                    for s in STAGES[1 : stage_index + 1]:
                        weight *= rates[s]
                    p_win = 1.0
                    for s in STAGES[stage_index + 1 :]:
                        p_win *= rates[s]
                    weight_sum += weight
                    value_sum += weight * p_win * TIERS[tier]["acv"]
        return round(value_sum / weight_sum, 2)

    all_tiers, all_emails = list(TIERS), list(EMAIL_FUNNEL)
    out = {}
    for market in MARKETS:
        out[market] = {}
        for i, stage in enumerate(STAGES[:-1]):
            segments = {"all": value(market, i, all_tiers, all_emails)}
            for tier in all_tiers:
                segments[tier] = value(market, i, [tier], all_emails)
            for email in all_emails:
                segments[email] = value(market, i, all_tiers, [email])
            for tier in all_tiers:
                for email in all_emails:
                    segments[f"{tier}/{email}"] = value(market, i, [tier], [email])
            out[market][stage] = segments
    return out


def generate(out_dir: Path, seed: int = DEFAULT_SEED) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    campaigns = build_campaigns()
    by_id = {c["campaign_id"]: c for c in campaigns}
    demand = demand_by_week()
    performance = {c["campaign_id"]: simulate_performance(seed, c, demand) for c in campaigns}
    non_paid = simulate_non_paid(seed, campaigns, performance, demand)
    ads = build_meta_ads(seed, campaigns)
    balance_free_email(ads, performance)
    leads = simulate_leads(seed, campaigns, performance, ads)
    plant_netherlands(seed, leads)
    italy = plant_italy(seed, leads)

    write_csv(
        out_dir / "markets.csv",
        ["market", "language", "lead_share"],
        [(m, v[0], v[1]) for m, v in MARKETS.items()],
    )
    write_csv(
        out_dir / "campaigns.csv",
        ["campaign_id", "campaign_name", "market", "platform", "channel", "campaign_type"],
        [
            (
                c["campaign_id"],
                c["campaign_name"],
                c["market"],
                c["platform"],
                c["channel"],
                c["campaign_type"],
            )
            for c in campaigns
        ],
    )
    write_csv(
        out_dir / "daily_performance.csv",
        ["date", "campaign_id", "impressions", "clicks", "cost_eur"],
        [
            (
                r["date"].isoformat(),
                c["campaign_id"],
                r["impressions"],
                r["clicks"],
                f"{r['cost']:.2f}",
            )
            for c in campaigns
            for r in performance[c["campaign_id"]]
        ],
    )
    write_csv(
        out_dir / "leads.csv",
        [
            "lead_id",
            "created_at",
            "market",
            "campaign_id",
            "ad_id",
            "click_id_type",
            "click_id",
            "email_sha256",
            "email_type",
            "employees",
            "company_size_band",
        ],
        [
            (
                lead["lead_id"],
                ts(lead["created"]),
                lead["market"],
                lead["campaign_id"],
                lead["ad_id"],
                lead["click_id_type"],
                lead["click_id"],
                lead["email_sha256"],
                lead["email_type"],
                lead["employees"],
                "{}-{}".format(*TIERS[lead["tier"]]["band"]),
            )
            for lead in leads
        ],
    )

    write_csv(
        out_dir / "meta_ads.csv",
        ["ad_id", "campaign_id", "ad_name", "format", "angle", "launched_on", "paused_on"],
        [
            (
                ad["ad_id"],
                ad["campaign_id"],
                f"{ad['market']} | {ad['angle'].replace('_', ' ')} | {ad['format']}",
                ad["format"],
                ad["angle"],
                ad["launched"].isoformat(),
                ad["paused"].isoformat() if ad["paused"] else "",
            )
            for ad in ads
        ],
    )
    write_csv(
        out_dir / "delivery_weekly.csv",
        [
            "week_start",
            "campaign_id",
            "daily_budget_eur",
            "bid_strategy",
            "search_impression_share",
            "search_lost_is_budget",
            "search_lost_is_rank",
            "frequency_7d",
            "audience_reached_share",
            "audience_size",
        ],
        simulate_delivery(seed, campaigns, performance, demand),
    )
    write_csv(
        out_dir / "non_paid_weekly.csv",
        ["week_start", "market", "organic_brand_clicks", "non_paid_leads"],
        non_paid,
    )
    search_terms = simulate_search_terms(seed, campaigns, performance)
    write_csv(
        out_dir / "search_terms.csv",
        ["week_start", "campaign_id", "search_term", "impressions", "clicks", "cost_eur", "leads"],
        search_terms,
    )
    write_csv(
        out_dir / "meta_ads_daily.csv",
        ["date", "ad_id", "impressions", "clicks", "cost_eur"],
        simulate_meta_ads_daily(seed, ads, performance),
    )
    targets = monthly_targets(campaigns, performance)
    write_csv(
        out_dir / "targets_monthly.csv",
        ["month", "market", "budget_eur", "target_leads"],
        targets,
    )

    # Funnel events and deals, censored at the end of the period.
    events, deals = [], []
    for lead in leads:
        for stage in lead["reached"]:
            if lead["times"][stage] <= END_TS:
                events.append((lead["lead_id"], stage, lead["times"][stage]))
        opened = lead["times"]["opportunity"]
        if "opportunity" in lead["reached"] and opened <= END_TS:
            status, closed = "open", None
            if lead["reached"][-1] == "won":
                if lead["times"]["won"] <= END_TS:
                    status, closed = "won", lead["times"]["won"]
            elif opened + lead["lost_after"] <= END_TS:
                status, closed = "lost", opened + lead["lost_after"]
            deals.append(dict(lead=lead, opened=opened, status=status, closed=closed))
    write_csv(
        out_dir / "funnel_events.csv",
        ["lead_id", "stage", "occurred_at"],
        [(a, b, ts(c)) for a, b, c in events],
    )
    deals.sort(key=lambda d: (d["opened"], d["lead"]["lead_id"]))
    write_csv(
        out_dir / "deals.csv",
        [
            "deal_id",
            "lead_id",
            "market",
            "created_at",
            "status",
            "acv_tier",
            "acv_eur",
            "closed_at",
        ],
        [
            (
                f"D{i:05d}",
                d["lead"]["lead_id"],
                d["lead"]["market"],
                ts(d["opened"]),
                d["status"],
                d["lead"]["tier"],
                TIERS[d["lead"]["tier"]]["acv"],
                ts(d["closed"]) if d["closed"] else "",
            )
            for i, d in enumerate(deals, 1)
        ],
    )

    # What each platform reports. "lead" comes from the tag at form submit;
    # later stages are offline conversions, which need a click ID to be uploaded.
    reported = defaultdict(lambda: [0, 0, 0])  # conversions, view-through, value
    for lead in leads:
        if lead["tag_observed"]:
            reported[(lead["created"].date(), lead["campaign_id"], "lead")][0] += 1
        if lead["click_id"]:
            for stage in lead["reached"][1:]:
                when = lead["times"][stage]
                if when <= END_TS:
                    cell = reported[(when.date(), lead["campaign_id"], stage)]
                    cell[0] += 1
                    if stage == "won":
                        cell[2] += TIERS[lead["tier"]]["acv"]
    view_through_total = 0
    for c in campaigns:
        if c["platform"] != "meta_ads":
            continue
        rng = rng_for(seed, f"view_through:{c['campaign_id']}")
        for r in performance[c["campaign_id"]]:
            extra = poisson(rng, META_VIEW_THROUGH_RATIO * r["expected"])
            if extra:
                cell = reported[(r["date"], c["campaign_id"], "lead")]
                cell[0] += extra
                cell[1] += extra
                view_through_total += extra
    write_csv(
        out_dir / "platform_conversions.csv",
        [
            "date",
            "campaign_id",
            "platform",
            "conversion_action",
            "conversions",
            "of_which_view_through",
            "conversion_value_eur",
        ],
        [
            (d.isoformat(), cid, by_id[cid]["platform"], action, *cell)
            for (d, cid, action), cell in sorted(
                reported.items(), key=lambda kv: (kv[0][0], kv[0][1], STAGES.index(kv[0][2]))
            )
        ],
    )

    # Ground truth.
    stage_counts = {m: dict.fromkeys(STAGES, 0) for m in MARKETS}
    lead_market = {lead["lead_id"]: lead["market"] for lead in leads}
    for lead_id_, stage, _ in events:
        stage_counts[lead_market[lead_id_]][stage] += 1
    won = [d for d in deals if d["status"] == "won"]
    meta_crm_leads = sum(
        1 for lead in leads if by_id[lead["campaign_id"]]["platform"] == "meta_ads"
    )
    meta_reported = sum(
        cell[0]
        for (d, cid, action), cell in reported.items()
        if action == "lead" and by_id[cid]["platform"] == "meta_ads"
    )
    truth = dict(
        company="Tallybrook (fictional)",
        seed=seed,
        period=dict(start=START.isoformat(), end=END.isoformat()),
        currency="EUR",
        timezone="UTC",
        parameters=dict(
            base_stage_rates=BASE_RATES,
            channel_funnel_modifiers={
                k: dict(zip(STAGES[1:], v["funnel"], strict=True)) for k, v in CHANNELS.items()
            },
            market_demo_modifiers={m: v[3] for m, v in MARKETS.items()},
            tiers={
                t: dict(
                    employees=list(s["band"]),
                    acv_eur=s["acv"],
                    lead_share=s["lead_share"],
                    won_modifier=s["won_mod"],
                    days_lead_to_won=list(s["cycle"]),
                )
                for t, s in TIERS.items()
            },
            free_email_share_by_channel=FREE_EMAIL_SHARE,
            email_funnel_modifiers={
                k: dict(zip(STAGES[1:], v, strict=True)) for k, v in EMAIL_FUNNEL.items()
            },
            tag_observation_rate=TAG_OBSERVATION_RATE,
            baseline_click_id_loss=BASELINE_CLICK_ID_LOSS,
        ),
        planted_problems=dict(
            italy_click_id_loss=dict(
                market="IT",
                start=ITALY_FAULT_START.isoformat(),
                rate=ITALY_CLICK_ID_LOSS,
                **italy,
                note="Exact by construction. The hashed email still arrives.",
            ),
            netherlands_low_volume=dict(
                market="NL", won_deals=NL_WON_DEALS, note="Exact by construction."
            ),
            meta_view_through=dict(
                platform="meta_ads",
                expected_ratio_to_crm_leads=META_VIEW_THROUGH_RATIO,
                view_through_leads=view_through_total,
                crm_leads=meta_crm_leads,
                platform_reported_leads=meta_reported,
                reported_to_crm_ratio=round(meta_reported / meta_crm_leads, 4),
            ),
        ),
        planted_for_budget=dict(
            cost_per_lead_by_channel_and_market=[
                dict(channel=c, market=m, relative_cost_per_lead=v)
                for (c, m), v in COST_MATRIX.items()
            ],
            seasonal_demand=dict(
                index_by_week={w.isoformat(): round(v, 4) for w, v in demand.items()},
                spend_follows_demand=sorted(SPEND_FOLLOWS_DEMAND | set(COLLECTS_DEMAND)),
            ),
            brand_search=dict(
                channel=BRAND_CHANNEL,
                incremental_share=BRAND_INCREMENTAL_SHARE,
                note="Spend and leads both follow demand. Leads are proportional to spend, "
                "but only this share of them would be lost without the campaign.",
            ),
            brand_holdout=dict(
                market=HOLDOUT["market"],
                start=HOLDOUT["start"].isoformat(),
                end=HOLDOUT["end"].isoformat(),
                paid_clicks_withheld=sum(
                    r["withheld_clicks"] for rows in performance.values() for r in rows
                ),
                paid_leads_withheld=round(
                    sum(r["withheld_expected"] for rows in performance.values() for r in rows), 1
                ),
                share_recovered_as_non_paid=1 - BRAND_INCREMENTAL_SHARE,
            ),
            room_to_grow=dict(
                rank_limited=dict(
                    campaign_id=RANK_LIMITED["campaign_id"],
                    note="Good return, but it loses its impressions to rank, not to budget.",
                ),
                audience_exhausted=dict(
                    campaign_id=AUDIENCE_EXHAUSTED["campaign_id"],
                    note="Cheap leads, but it already reaches nearly all of its audience.",
                ),
                collect_demand={
                    channel: dict(incremental_share=share)
                    for channel, share in COLLECTS_DEMAND.items()
                },
            ),
            incidents=[
                dict(
                    kind="budget_cap",
                    campaign_id=BUDGET_CAP["campaign_id"],
                    start=BUDGET_CAP["start"].isoformat(),
                    end=BUDGET_CAP["end"].isoformat(),
                    spend_multiplier=BUDGET_CAP["spend"],
                ),
                dict(
                    kind="cpc_spike",
                    campaign_id=CPC_SPIKE["campaign_id"],
                    start=CPC_SPIKE["start"].isoformat(),
                    end=CPC_SPIKE["end"].isoformat(),
                    cpc_multiplier=CPC_SPIKE["cpc"],
                ),
            ],
        ),
        meta_ads=dict(
            note="A false winner's leads are weak twice over: most are on free email, which "
            "becomes an MQL half as often, and on any email they qualify at mql_factor times "
            "the usual rate. The other ads of its campaign make up the difference, so each "
            "campaign as a whole keeps the channel's free-email share and MQL rates.",
            ads={
                ad["ad_id"]: dict(
                    planted=ad["kind"] or None,
                    relative_leads_per_euro=round(ad["leads_per_euro"], 3),
                    free_email_share=round(ad["free_email_share"], 3),
                    mql_factor={k: round(v, 3) for k, v in ad["mql_factor"].items()},
                    crm_leads=sum(1 for lead in leads if lead["ad_id"] == ad["ad_id"]),
                )
                for ad in ads
            },
        ),
        search_terms=_search_terms_truth(campaigns, search_terms),
        targets=dict(
            stretch=TARGET_STRETCH,
            note="Budget and leads of the plan: the calendar's demand, and none of the "
            "incidents or the brand test.",
        ),
        email_matching=dict(
            rule="int(email_sha256[:8], 16) % 100 < match_percent",
            match_percent=EMAIL_MATCH_PERCENT,
            note="Stand-in for whether a platform can match the hashed email.",
        ),
        realised=dict(
            leads=len(leads),
            won_deals=len(won),
            won_acv_eur=sum(TIERS[d["lead"]["tier"]]["acv"] for d in won),
            cost_eur=round(sum(r["cost"] for rows in performance.values() for r in rows), 2),
            stage_counts_by_market=stage_counts,
            won_deals_by_tier={t: sum(1 for d in won if d["lead"]["tier"] == t) for t in TIERS},
        ),
        expected_value_per_stage_eur=expected_stage_values(campaigns, leads),
        response_curves=dict(
            formula="expected leads per day in a week = "
            "a * (mean daily spend that week) ** b * (demand index that week) ** demand_exponent",
            campaigns={
                c["campaign_id"]: dict(
                    a=round(
                        c["ref_daily_leads"] / c["ref_daily_spend"]
                        if c["channel"] in COLLECTS_DEMAND
                        else c["curve_a"],
                        6,
                    ),
                    b=1.0 if c["channel"] in COLLECTS_DEMAND else c["curve_b"],
                    demand_exponent=0.0
                    if c["channel"] in COLLECTS_DEMAND
                    else c["demand_exponent"],
                    incremental_share=c["incremental_share"],
                    # Brand spend is what the searches cost. A larger budget is not spent.
                    spend_set_by_demand=c["channel"] in COLLECTS_DEMAND,
                    # Daily spend, in a week of average demand, above which leads stop growing.
                    spend_ceiling_eur=(
                        round(c["ceiling"] * c["ref_daily_spend"], 2) if c["ceiling"] else None
                    ),
                    reference_daily_spend_eur=round(c["ref_daily_spend"], 2),
                )
                for c in campaigns
            },
        ),
    )
    with (out_dir / "ground_truth.json").open("w", encoding="utf-8") as f:
        json.dump(truth, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return truth


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    truth = generate(args.out, args.seed)
    r = truth["realised"]
    print(f"Tallybrook data written to {args.out}")
    print(
        f"  leads {r['leads']}, won deals {r['won_deals']}, "
        f"ACV {r['won_acv_eur']} EUR, spend {r['cost_eur']} EUR"
    )


if __name__ == "__main__":
    main()
